"""Optional automatic bank sync through SimpleFIN Bridge, a paid service the user signs up for themselves.

They connect their banks on SimpleFIN's site and paste a one-time setup token here. It's traded for an access URL,
which can read balances and transactions but can't move money. That URL is kept in Windows Credential Manager, never
in the database. Bank passwords never come near this app.

Each account's new transactions go through the same import as a downloaded file (categories, rules, duplicates,
undo). Anything that looks like a possible duplicate waits on the Import page instead.
"""
import base64
import datetime as dt
import json
import re
import ssl
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

import importers
import store
from store import UserError

TARGET = "Wealthwright SimpleFIN access"
MAX_DAYS = 88        # how far back the first sync goes
CHUNK_DAYS = 44      # SimpleFIN asks for no more than 45 days at a time
OVERLAP_DAYS = 10    # banks post late, so look back a little each time
HOURS_BETWEEN = 8    # automatic syncs; SimpleFIN allows about 24 requests a day
CALLS_A_DAY = 20


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):  # following one could hand the sign-in to another site
        return None


def _moved(old, new):
    """Where a redirect leads, if it's safe to take the sign-in there: https, and the same site (bridge.x.org to
    beta-bridge.x.org is fine, anywhere else isn't)."""
    new = urllib.parse.urljoin(old, new or "")
    a, b = urllib.parse.urlsplit(old), urllib.parse.urlsplit(new)
    same = a.hostname.split(".")[-2:] == (b.hostname or "").split(".")[-2:]
    return new if b.scheme == "https" and same and new != old else None


def _http(method, url, headers=None, hops=2):
    """(status, body text). Replaced in tests."""
    # Their site turns away Python's usual name for itself.
    headers = {"User-Agent": "budget-app/1.0", **(headers or {})}
    req = urllib.request.Request(url, data=b"" if method == "POST" else None, headers=headers, method=method)
    opener = urllib.request.build_opener(_NoRedirect, urllib.request.HTTPSHandler(context=ssl.create_default_context()))
    try:
        with opener.open(req, timeout=60) as r:
            return r.status, r.read(30_000_000).decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        if method == "GET" and e.code in (301, 302, 307, 308) and hops and (to := _moved(url, e.headers.get("Location"))):
            return _http(method, to, headers, hops - 1)
        return e.code, ""
    except OSError as e:
        raise UserError(f"Couldn't reach SimpleFIN ({type(getattr(e, 'reason', None) or e).__name__}). Check your internet connection.")


def _save_access(url):
    import mailer
    mailer._cred_save(TARGET, "simplefin", url)


def _load_access():
    import mailer
    return mailer._cred_load(TARGET)


def _delete_access():
    import mailer
    mailer._cred_delete(TARGET)


def connected(conn):
    # The setting ties the saved access to this database, so a demo or test database never syncs a real bank.
    return store.get_settings(conn).get("simplefin_on") == "1"


# ---------------------------------------------------------------- connecting

def claim(token):
    """Trade a setup token for the access URL. A token works once."""
    try:
        url = base64.b64decode("".join((token or "").split()), validate=True).decode("ascii")
    except ValueError:
        url = ""
    if not re.match(r"https://[\w.-]+/", url):
        raise UserError("That isn't a SimpleFIN setup token. Copy the whole token from SimpleFIN Bridge and paste it here.")
    status, body = _http("POST", url, {"Content-Length": "0"})
    if status == 403:
        raise UserError("SimpleFIN says that token was already used or doesn't exist. If you didn't use it yourself, turn it "
                        "off on SimpleFIN's site, then make a new one.")
    access = body.strip()
    u = urllib.parse.urlsplit(access)
    if status != 200 or u.scheme != "https" or not u.hostname or not u.username:
        raise UserError(f"SimpleFIN didn't accept the token (reply {status}). Make a new one and try again.")
    return access


def _get(conn, access, params):
    s = store.get_settings(conn)
    day, _, n = (s.get("simplefin_calls") or "").partition(":")
    n = int(n or 0) if day == store.today() else 0
    if n >= CALLS_A_DAY:
        raise UserError("That's all the syncs SimpleFIN allows for today. It starts again tomorrow.")
    store.save_settings(conn, {"simplefin_calls": f"{store.today()}:{n + 1}"})
    u = urllib.parse.urlsplit(access)
    host = u.hostname + (f":{u.port}" if u.port else "")
    auth = base64.b64encode(f"{urllib.parse.unquote(u.username)}:{urllib.parse.unquote(u.password or '')}".encode()).decode()
    status, body = _http("GET", f"https://{host}{u.path.rstrip('/')}/accounts?" + urllib.parse.urlencode({"version": 2, **params}),
                         {"Authorization": f"Basic {auth}", "Accept": "application/json"})
    if status == 403:
        raise UserError("SimpleFIN turned down the connection. It may have been switched off on their site. Disconnect here, "
                        "then connect again with a new token.")
    if status == 402:
        raise UserError("SimpleFIN says the subscription needs paying. Check your account on their site.")
    if status != 200:
        raise UserError(f"SimpleFIN had a problem (reply {status}). Try again later.")
    try:
        data = json.loads(body)
        data["accounts"] = [a for a in data.get("accounts") or [] if isinstance(a, dict) and a.get("id")]
        return data
    except (ValueError, AttributeError, TypeError):
        raise UserError("SimpleFIN sent something this app couldn't read. Try again later.")


def _since(conn, access, start):
    """Everything since a date, asked for in pieces SimpleFIN is happy with, as one answer."""
    def epoch(d):
        return int(dt.datetime(d.year, d.month, d.day, tzinfo=dt.timezone.utc).timestamp())
    end, out = dt.date.fromisoformat(store.today()) + dt.timedelta(days=2), None
    while start < end:
        stop = min(start + dt.timedelta(days=CHUNK_DAYS), end)
        data = _get(conn, access, {"start-date": epoch(start), "end-date": epoch(stop)})
        if out:  # the latest answer has today's balances; add the earlier transactions to it
            before = {a["id"]: a.get("transactions") or [] for a in out["accounts"]}
            for a in data["accounts"]:
                now = a.get("transactions") or []
                ids = {t.get("id") for t in now if isinstance(t, dict)}
                a["transactions"] = [t for t in before.get(a["id"], []) if isinstance(t, dict) and t.get("id") not in ids] + now
        out, start = data, stop
    return out


def _errors(data):
    return [e for e in data.get("errlist") or [] if isinstance(e, dict)]


def _messages(data):
    """SimpleFIN's notes for the user, as plain short text."""
    out = [str(e.get("msg") or "") for e in _errors(data)] or [str(e) for e in data.get("errors") or []]
    return [re.sub(r"\s+", " ", m).strip()[:200] for m in out if m.strip()]


def _bank(data, a):
    for con in data.get("connections") or []:
        if isinstance(con, dict) and con.get("conn_id") == a.get("conn_id"):
            return str(con.get("name") or con.get("org_name") or "")
    org = a.get("org") or {}
    return str(org.get("name") or org.get("domain") or "")


def _remember(conn, data):
    """Add accounts not seen before, with a guess at which of the app's accounts each one is (same last 4 digits)."""
    mine = [a for a in store.accounts(conn) if not a["closed"]]
    for a in data["accounts"]:
        name, bank = str(a.get("name") or "Account")[:120], _bank(data, a)[:120]
        if conn.execute("SELECT 1 FROM simplefin_accounts WHERE id=?", (a["id"],)).fetchone():
            conn.execute("UPDATE simplefin_accounts SET name=?, bank=? WHERE id=?", (name, bank, a["id"]))
            continue
        digits = re.findall(r"(\d{4})\b", name)
        hit = [m["id"] for m in mine if digits and (m["external_id"] or "")[-4:] == digits[-1]]
        conn.execute("INSERT INTO simplefin_accounts(id, name, bank, guess_id) VALUES (?,?,?,?)",
                     (a["id"], name, bank, hit[0] if len(hit) == 1 else None))
    conn.commit()


def connect(conn, token):
    access = claim(token)
    _save_access(access)  # first: the token can't be used again
    store.save_settings(conn, {"simplefin_on": "1", "simplefin_last": "", "simplefin_note": ""})
    _remember(conn, _get(conn, access, {"balances-only": 1}))
    return status(conn)


def disconnect(conn):
    _delete_access()
    store.save_settings(conn, {"simplefin_on": "", "simplefin_last": "", "simplefin_note": ""})
    conn.execute("DELETE FROM simplefin_accounts")
    conn.commit()


def status(conn):
    s = store.get_settings(conn)
    return {"connected": connected(conn), "last": s.get("simplefin_last") or None, "note": s.get("simplefin_note") or None,
            "accounts": store.rows(conn.execute("""SELECT f.*, a.name AS account_name FROM simplefin_accounts f
                                                   LEFT JOIN accounts a ON a.id = f.account_id ORDER BY f.bank, f.name"""))}


def match(conn, items):
    """Say where each SimpleFIN account goes: {"id", "to": an account's id, "new" or "skip"}, with "type" for a new one."""
    known = {r["id"]: r for r in store.rows(conn.execute("SELECT * FROM simplefin_accounts"))}
    items = [i for i in items or [] if i.get("id") in known]
    picked = [str(i["to"]) for i in items if str(i.get("to") or "").isdigit()]
    if len(picked) != len(set(picked)):
        raise UserError("Two SimpleFIN accounts can't go to the same account.")
    for i in items:
        r, to = known[i["id"]], i.get("to")
        if to == "new":
            digits = re.findall(r"(\d{4})\b", r["name"])
            to = store.save_account(conn, {"name": r["name"], "institution": r["bank"], "external_id": digits[-1] if digits else "",
                                           "type": i.get("type") or store._guess_account_type(f"{r['name']} {r['bank']}")})
        account = int(to) if str(to or "").isdigit() else None
        if account and not conn.execute("SELECT 1 FROM accounts WHERE id=?", (account,)).fetchone():
            raise UserError("That account isn't there any more.")
        conn.execute("UPDATE simplefin_accounts SET account_id=?, skip=? WHERE id=?", (account, int(to == "skip"), r["id"]))
    conn.commit()
    return status(conn)


# ---------------------------------------------------------------- syncing

def _date(epoch):
    return dt.datetime.fromtimestamp(int(epoch), dt.timezone.utc).date().isoformat()  # posted times are noon or midnight UTC


def _as_file(a, name, is_debt, held, first):
    """One SimpleFIN account in the shape importers.parse_simplefin reads."""
    rows = []
    for t in a.get("transactions") or []:
        if not isinstance(t, dict) or t.get("pending") or not int(t.get("posted") or 0) or str(t.get("id")) in held:
            continue
        cents, date = importers.parse_amount(t.get("amount")), _date(t["posted"])
        if cents is None or date < first:
            continue
        text = str(t.get("description") or t.get("payee") or "Transaction")
        memo = str(t.get("memo") or "")
        rows.append({"id": f"sf-{t['id']}", "date": date, "amount": cents, "description": text,
                     "payee": str(t.get("payee") or text), "notes": memo if memo != text else ""})
    bal = importers.parse_amount(a.get("balance"))
    if bal is not None and is_debt:
        bal = -bal  # SimpleFIN shows what you owe as a negative balance; this app keeps it as a positive amount owed
    return {"simplefin": 1, "name": name, "rows": rows, "balance": bal,
            "balance_date": _date(a["balance-date"]) if a.get("balance-date") else store.today()}


def _payload(data, account_id):
    return {"filename": "SimpleFIN sync", "content": base64.b64encode(json.dumps(data).encode()).decode(), "accounts": {"0": account_id}}


def _hold(conn, acct, data, rows):
    """Put possible duplicates on the Import page's review list, once; later syncs leave them alone."""
    folder = Path(next(r[2] for r in conn.execute("PRAGMA database_list") if r[1] == "main")).parent / "simplefin"
    folder.mkdir(exist_ok=True)
    f = folder / f"{acct['id']}-{dt.datetime.now():%Y%m%d-%H%M%S-%f}.json"
    f.write_text(json.dumps(dict(data, rows=rows, balance=None)), encoding="utf-8")
    st, n = f.stat(), len(rows)
    conn.execute("INSERT INTO inbox_files(path, size, mtime, filename, status, format, message) VALUES (?,?,?,?,?,?,?)",
                 (str(f), st.st_size, int(st.st_mtime), f"SimpleFIN: {acct['name']}", "review", "simplefin",
                  f"{n} transaction{'s' if n != 1 else ''} that may already be in {acct['name']}. Import only the new ones."))
    conn.executemany("INSERT OR IGNORE INTO simplefin_held(sf_account, txn_id) VALUES (?,?)", [(acct["sf"], r["id"][3:]) for r in rows])


def due(conn, now=None):
    last = store.get_settings(conn).get("simplefin_last")
    return connected(conn) and (not last or dt.datetime.fromisoformat(last) < (now or dt.datetime.now()) - dt.timedelta(hours=HOURS_BETWEEN))


def sync(conn, force=False):
    """Bring in what's new. Returns {ran, added, held, parts (one line per account), messages}."""
    out = {"ran": False, "added": 0, "held": 0, "parts": [], "messages": []}
    if not connected(conn) or not (force or due(conn)):
        return out
    linked = store.rows(conn.execute(f"""SELECT f.id AS sf, f.last_sync, a.id, a.name, a.is_liability, {store.DATA_THROUGH} AS data_through
                                         FROM simplefin_accounts f JOIN accounts a ON a.id = f.account_id WHERE a.closed = 0"""))
    if not linked:
        return out
    access = _load_access()
    if not access:
        raise UserError("The SimpleFIN connection isn't saved on this computer. Disconnect, then connect again with a new token.")
    oldest = dt.date.fromisoformat(store.today()) - dt.timedelta(days=MAX_DAYS)

    def since(a):
        have = (a["last_sync"] or a["data_through"] or "")[:10]
        return max(dt.date.fromisoformat(have) - dt.timedelta(days=OVERLAP_DAYS), oldest) if have else oldest
    start = min(since(a) for a in linked)
    # Counted as a try even if it fails, so a broken connection isn't hammered every time the page opens.
    store.save_settings(conn, {"simplefin_last": dt.datetime.now().isoformat(timespec="minutes")})
    try:
        data = _since(conn, access, start)
    except UserError as e:
        store.save_settings(conn, {"simplefin_note": str(e)})
        raise
    _remember(conn, data)
    out.update(ran=True, messages=_messages(data))
    # An account SimpleFIN couldn't refresh isn't up to date, so the automatic report keeps waiting for it.
    bad_accounts = {e.get("account_id") for e in _errors(data)}
    bad_banks = {e.get("conn_id") for e in _errors(data) if e.get("conn_id") and not e.get("account_id")}
    by_id = {a["id"]: a for a in data["accounts"]}
    for acct in linked:
        a = by_id.get(acct["sf"])
        if not a:
            continue
        if str(a.get("currency") or "USD").upper() != "USD":
            out["messages"].append(f"{acct['name']} isn't in US dollars, so it was left out.")
            continue
        held = {r[0] for r in conn.execute("SELECT txn_id FROM simplefin_held WHERE sf_account=?", (acct["sf"],))}
        file = _as_file(a, acct["name"], acct["is_liability"], held, since(acct).isoformat())
        payload = _payload(file, acct["id"])
        rows = store.import_preview(conn, payload)["sections"][0]["rows"]
        maybe = [file["rows"][r["i"]] for r in rows if r["status"] == "possible"]
        r = store.import_commit(conn, dict(payload, section=0, selected=[r["i"] for r in rows if r["status"] == "new"]))
        if maybe:
            _hold(conn, acct, file, maybe)
        if a["id"] not in bad_accounts and a.get("conn_id") not in bad_banks:
            conn.execute("UPDATE simplefin_accounts SET last_sync=? WHERE id=?", (dt.datetime.now().isoformat(" ", "seconds"), acct["sf"]))
        conn.commit()
        out["added"] += r["added"]
        out["held"] += len(maybe)
        if r["added"] or maybe:
            out["parts"].append(f"{acct['name']}: {r['added']} new" + (f", {len(maybe)} to check" if maybe else ""))
    store.save_settings(conn, {"simplefin_note": " ".join(out["messages"])})
    return out
