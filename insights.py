"""Looking ahead and checking up: recurring charges, the cash-flow forecast, the Review list, reports for any
stretch of dates, and checking accounts against their statements.

Everything here is worked out from the transactions each time it's asked for. What's kept is only what you
said: recurring_marks ("not recurring", or how often something repeats), recurring_shares (your part of a shared
bill), recurring_amounts (what a bill is from now on), review_seen (what you've looked at), review_expected (payees not to flag) and statements (balances to check against). All amounts are integer cents.
"""
import bisect
import csv
import datetime as dt
import io
import re
import statistics
from collections import Counter, defaultdict

import store
from store import UserError

HISTORY_DAYS = 800          # how far back to look for repeating charges
REVIEW_DAYS = 60            # how far back the Review page looks
LARGE_DEFAULT = 50000       # "flag any charge over $500"
TIMES_DEFAULT = 3           # "or 3x what's usual at that shop"

# key, label, shortest and longest gap in days, times a year
CADENCES = [
    ("week", "Every week", 5, 9, 52),
    ("2weeks", "Every 2 weeks", 12, 16, 26),
    ("semimonth", "Twice a month", 12, 19, 24),
    ("month", "Monthly", 26, 35, 12),
    ("quarter", "Every 3 months", 80, 100, 4),
    ("half", "Twice a year", 170, 195, 2),
    ("year", "Yearly", 350, 380, 1),
]
CADENCE = {c[0]: c for c in CADENCES}
SELDOM = ("quarter", "half", "year")


def _today():
    return dt.date.fromisoformat(store.today())


def _norm(payee):
    """The words of a payee, without store numbers: 'NETFLIX.COM #123' and 'Netflix.com 456' are one payee."""
    p = re.sub(r"[#*\d]+", " ", (payee or "").lower())
    return re.sub(r"\s+", " ", p).strip() or (payee or "").lower()


def key_of(account_id, payee, amount):
    return f"{account_id}:{_norm(payee)}:{'out' if amount < 0 else 'in'}"


def _add_months(d, n):
    m = d.month - 1 + n
    y, m = d.year + m // 12, m % 12 + 1
    return dt.date(y, m, min(d.day, int(store._month_end(f"{y:04d}-{m:02d}")[8:])))


def _next(cadence, last, days=None):
    """The date after `last` for a cadence. days: the two days of the month for 'twice a month'."""
    if cadence == "semimonth" and days:
        for k in range(0, 3):
            m = _add_months(last.replace(day=1), k)
            for d in sorted(days):
                cand = m.replace(day=min(d, int(store._month_end(m.isoformat()[:7])[8:])))
                if cand > last:
                    return cand
    months = {"month": 1, "quarter": 3, "half": 6, "year": 12}.get(cadence)
    if months:
        return _add_months(last, months)
    return last + dt.timedelta(days={"week": 7, "2weeks": 14, "semimonth": 15}.get(cadence, 30))


def _same(amounts, tol=0.01):
    a = [abs(x) for x in amounts]
    return bool(a) and max(a) <= min(a) * (1 + tol)


# ---------------------------------------------------------------- recurring

def marks(conn):
    return {r["key"]: dict(r) for r in conn.execute("SELECT * FROM recurring_marks")}


def mark(conn, key, status, cadence=None):
    """status 'not' (not recurring), 'yes' (keep tracking it; with cadence, it repeats that often), or None to forget."""
    if status not in ("not", "yes", None):
        raise UserError("Unknown choice.")
    if cadence and cadence not in CADENCE:
        raise UserError("Pick how often it repeats.")
    if status is None:
        conn.execute("DELETE FROM recurring_marks WHERE key=?", (key,))
    else:
        conn.execute("""INSERT INTO recurring_marks(key, status, cadence) VALUES (?,?,?)
                        ON CONFLICT(key) DO UPDATE SET status=excluded.status, cadence=excluded.cadence""", (key, status, cadence))
    conn.commit()


def save_share(conn, key, pct=None, cents=None):
    """Your part of a bill you split with someone: a percentage or a fixed amount each time. Neither: all of it."""
    key = str(key or "")
    if not key:
        raise UserError("Pick a bill.")
    if pct not in (None, ""):
        if not str(pct).isdigit() or not 1 <= int(pct) <= 99:
            raise UserError("Your share has to be between 1% and 99%.")
        conn.execute("INSERT OR REPLACE INTO recurring_shares(key, pct, cents) VALUES (?,?,NULL)", (key, int(pct)))
    elif cents not in (None, ""):
        if not isinstance(cents, int) or cents <= 0:
            raise UserError("Type how much you pay each time.")
        conn.execute("INSERT OR REPLACE INTO recurring_shares(key, pct, cents) VALUES (?,NULL,?)", (key, cents))
    else:
        conn.execute("DELETE FROM recurring_shares WHERE key=?", (key,))
    conn.commit()


def save_amount(conn, key, cents=None):
    """What a bill is each time from now on, instead of what its past charges suggest. None: back to those."""
    key = str(key or "")
    if not key:
        raise UserError("Pick a bill.")
    if cents is None:
        conn.execute("DELETE FROM recurring_amounts WHERE key=?", (key,))
    elif not isinstance(cents, int) or isinstance(cents, bool) or cents <= 0:
        raise UserError("Type what it is each time.")
    else:
        conn.execute("INSERT OR REPLACE INTO recurring_amounts(key, cents, since) VALUES (?,?,?)", (key, cents, store.today()))
    conn.commit()


def _apply_amount(r, s):
    """r['set']: the amount you typed, used until its charges since then settle on a different one."""
    r["set"], r["past"] = None, {"usual": r["usual"], "varies": r["varies"]}
    if not s:
        return
    new = [h["amount"] for h in r["history"] if h["date"] > s["since"]][-(2 if r["cadence"] in SELDOM else 3):]
    if len(new) >= (2 if r["cadence"] in SELDOM else 3) and _same(new) and not _same([new[-1], s["cents"]]):
        return
    r["set"], r["varies"] = {"cents": s["cents"], "since": s["since"]}, False
    r["usual"] = s["cents"] * (-1 if r["usual"] < 0 else 1)


def _apply_share(r, s):
    """r['mine']: what's yours of each charge."""
    r["share"], r["mine"] = None, r["usual"]
    if s and s["pct"]:
        r["share"], r["mine"] = {"pct": s["pct"]}, round(r["usual"] * s["pct"] / 100)
    elif s and s["cents"]:
        r["share"] = {"cents": s["cents"]}
        r["mine"] = min(s["cents"], abs(r["usual"])) * (-1 if r["usual"] < 0 else 1)


def mark_transaction(conn, txn_id, cadence):
    """'Repeats…' on a transaction: it's recurring, this often."""
    t = conn.execute("SELECT account_id, payee, amount FROM transactions WHERE id=?", (txn_id,)).fetchone()
    if not t:
        raise UserError("Transaction not found.")
    key = key_of(t["account_id"], t["payee"], t["amount"])
    mark(conn, key, "yes", cadence)
    return key


def attach_recurring(conn, txns, today=None):
    """Adds `recurring` to each transaction, for the marker on Transactions: the item it belongs to (found or marked),
    'No set schedule' for a payee whose large charges are expected (`expected`), or None."""
    if not txns:
        return txns
    by, said = defaultdict(list), marks(conn)
    for r in find(conn, today)["items"]:
        by[r["of"]].append(r)
    expected = {r["key"] for r in conn.execute("SELECT key FROM review_expected")}
    for t in txns:
        key, t["recurring"] = key_of(t["account_id"], t["payee"], t["amount"]), None
        items, m = by.get(key), said.get(key)
        if items:  # a payee with several fixed amounts: the one this is, or all of them when paid at once
            r = next((r for r in items if r["key"] == f"{key}#{abs(t['amount'])}"), items[0])
            t["recurring"] = {"key": r["key"] if r["key"].endswith(f"#{abs(t['amount'])}") else key,
                              "cadence": r["cadence"], "how": r["how"], "next": r["next"]}
        elif m and m["status"] == "yes" and m["cadence"]:  # marked, but not something Recurring lists (a refund, say)
            t["recurring"] = {"key": key, "cadence": m["cadence"], "how": CADENCE[m["cadence"]][1], "next": None}
        elif t["amount"] < 0 and _norm(t["payee"]) in expected:
            t["recurring"] = {"key": _norm(t["payee"]), "cadence": None, "how": "No set schedule", "next": None, "expected": True}
    return txns


def _groups(conn, today):
    since = (today - dt.timedelta(days=HISTORY_DAYS)).isoformat()
    sav = store.savings_ids(conn)
    groups = defaultdict(list)
    for t in conn.execute("""SELECT t.id, t.account_id, t.date, t.payee, t.amount, t.category_id, t.hidden,
                                    a.name AS account_name, c.name AS category_name, c.kind
                               FROM transactions t JOIN accounts a ON a.id = t.account_id
                               LEFT JOIN categories c ON c.id = t.category_id
                              WHERE t.date >= ? AND t.amount != 0 ORDER BY t.date, t.id""", (since,)):
        t = dict(t)
        t["savings"] = t["category_id"] in sav
        groups[key_of(t["account_id"], t["payee"], t["amount"])].append(t)
    return groups


def _lanes(ts):
    """A payee paid two or more fixed amounts in the same months (two contributions to one plan, say): one list
    per amount, so each is its own bill. A payment of them all at once counts for each. None for a single charge,
    including one whose price changed (its amounts come one after another, never in the same month)."""
    n = Counter(t["amount"] for t in ts)
    amounts = [a for a, c in n.items() if c >= 3]
    total = sum(amounts)
    lanes = [a for a in amounts if not (len(amounts) >= 3 and 2 * a == total)]  # drop the "all at once" amount
    if len(lanes) < 2:
        return None
    whole = sum(lanes)
    months = defaultdict(set)
    for t in ts:
        months[t["date"][:7]].add(t["amount"])
    together = sum(whole in months[m] or sum(a in months[m] for a in lanes) >= 2 for m in sorted(months)[-4:])
    if together < 2:
        return None
    return [(a, sorted([t for t in ts if t["amount"] == a] + [dict(t, amount=a) for t in ts if t["amount"] == whole],
                       key=lambda t: (t["date"], t["id"]))) for a in sorted(lanes)]


def _series(key, ts, today, said):
    """One recurring charge from a payee's transactions in one account, or None if they don't repeat."""
    by_day = defaultdict(list)
    for t in ts:
        by_day[t["date"]].append(t)
    forced = said.get("cadence") if said and said["status"] == "yes" else None
    if not forced and sum(len(v) > 1 for v in by_day.values()) > len(by_day) * 0.1:
        return None  # often several a day: a shop, not a bill
    dates = [dt.date.fromisoformat(d) for d in sorted(by_day)]
    amts = [sum(t["amount"] for t in by_day[d.isoformat()]) for d in dates]
    days = None
    if forced:
        cad = CADENCE[forced]
        if forced == "semimonth":
            days = sorted({d.day for d in dates[-4:]})[-2:] or None
    else:
        if len(dates) < 2:
            return None
        gaps = [(b - a).days for a, b in zip(dates, dates[1:])]
        med = statistics.median(gaps)
        doms = sorted({d.day for d in dates[-8:]})
        cad = None
        if len(dates) >= 4 and len(doms) == 2 and all(12 <= g <= 19 for g in gaps[-6:]) and doms[1] - doms[0] >= 7:
            cad, days = CADENCE["semimonth"], doms  # the 15th and the last day, say
        else:
            cad = next((c for c in CADENCES if c[0] != "semimonth" and c[2] <= med <= c[3]), None)
        if not cad:
            return None
        if sum(cad[2] <= g <= cad[3] for g in gaps) / len(gaps) < 0.75:
            return None
        if len(dates) < (2 if cad[0] in ("half", "year") else 3):
            return None
    seldom = cad[0] in SELDOM
    steady = _same(amts[-2:], 0.15) if seldom else _same(amts[-3:])
    if seldom and not steady and not forced:
        return None
    per = 365 / cad[4]
    if not forced and (today - dates[-1]).days > per * 1.5 + 5:
        return None  # it stopped
    last = ts[-1]
    out = last["amount"] < 0
    if not out and last["kind"] not in ("income", None):
        return None  # the other side of a transfer, or refunds
    group = ("income" if not out else
             "transfer" if last["kind"] in ("transfer",) or last["savings"] or last["hidden"] else
             "yearly" if seldom else "bill")
    usual = amts[-1] if steady else round(statistics.mean(amts[-6:]))
    change = None
    moved = [i for i in range(1, len(amts)) if abs(amts[i] - amts[i - 1]) > abs(amts[i - 1]) * 0.01]
    if moved:
        i = moved[-1]
        before = amts[max(0, i - 2):i]
        if _same(amts[i:]) and _same(before) and (today - dates[i]).days <= (400 if seldom else 120):
            change = {"from": amts[i - 1], "to": amts[-1], "since": dates[i].isoformat()}
    nxt = _next(cad[0], dates[-1], days)
    return {
        "key": key, "name": last["payee"], "account": last["account_name"], "account_id": last["account_id"],
        "category": last["category_name"], "category_id": last["category_id"], "group": group,
        "cadence": cad[0], "how": cad[1], "per_year": cad[4], "usual": usual, "varies": not steady,
        "last": dates[-1].isoformat(), "next": nxt.isoformat(), "days": days, "count": len(dates),
        "since": dates[0].isoformat(), "change": change, "kept": bool(said and said["status"] == "yes"),
        "new": not seldom and (today - dates[0]).days < 100 and not (said and said["status"] == "yes"),
        "history": [{"date": d.isoformat(), "amount": a} for d, a in zip(dates[-12:], amts[-12:])],
    }


def find(conn, today=None):
    """Recurring charges and income: {'items': [...], 'ignored': [...]} ('Not recurring' ones, to undo)."""
    today = today or _today()
    said = marks(conn)
    shares = {r["key"]: dict(r) for r in conn.execute("SELECT * FROM recurring_shares")}
    amounts = {r["key"]: dict(r) for r in conn.execute("SELECT * FROM recurring_amounts")}
    items, ignored = [], []
    for key, ts in _groups(conn, today).items():
        found = []
        lanes = _lanes(ts)
        if lanes:  # each amount its own bill; their key is the payee's plus the amount
            found = [r for r in (_series(f"{key}#{abs(a)}", lts, today, said.get(f"{key}#{abs(a)}") or said.get(key))
                                 for a, lts in lanes) if r]
            # an amount you used to pay and don't any more, even when you've said how often it repeats
            found = [r for r in found if (today - dt.date.fromisoformat(r["last"])).days <= 365 / r["per_year"] * 1.5 + 5]
            found = found if len(found) >= 2 else []
        if not found:
            r = _series(key, ts, today, said.get(key))
            found = [r] if r else []
        for r in found:
            r["of"] = key  # the payee's key, which a transaction's key_of() matches
            s = said.get(r["key"]) or said.get(key)
            if s and s["status"] == "not":
                ignored.append({"key": r["key"], "name": r["name"], "account": r["account"]})
                continue
            _apply_amount(r, amounts.get(r["key"]))
            _apply_share(r, shares.get(r["key"]))
            items.append(r)
    items.sort(key=lambda r: r["next"])
    return {"items": items, "ignored": sorted(ignored, key=lambda r: r["name"].lower())}


# ---------------------------------------------------------------- forecast

def forecast_accounts(conn):
    return [dict(a) for a in conn.execute("""SELECT a.id, a.name, a.type,
                                                    (SELECT COUNT(*) FROM transactions t WHERE t.account_id = a.id
                                                       AND t.date >= date('now', '-90 days')) AS recent
                                               FROM accounts a WHERE a.closed = 0 AND a.type IN ('checking', 'savings')
                                              ORDER BY a.type = 'checking' DESC, recent DESC, a.id""")]


def _giving(conn, account_id, today):
    """Regular giving worked out on the checklist (a percent of income) that's paid from this account:
    [{pct, category, ids, amount (to give now), income, since}]."""
    out, tree = [], store.Tree(conn)
    for auto in {r[0] for r in conn.execute("SELECT auto FROM checklist_items WHERE auto LIKE 'give:%'")}:
        cid, pct = store._give_parts(auto) or (None, None)
        if cid not in tree.cats:
            continue
        ids = tree.family(cid)
        last = conn.execute(f"""SELECT account_id FROM lines WHERE amount < 0 AND date <= ? AND category_id IN ({",".join("?" * len(ids))})
                                 ORDER BY date DESC LIMIT 1""", (today.isoformat(), *ids)).fetchone()
        if last and last[0] != account_id:
            continue
        g = store._to_give(conn, auto)
        out.append({"pct": pct, "category": g["category"], "ids": set(ids), "amount": g["amount"], "income": g["income"], "since": g["since"]})
    return sorted(out, key=lambda g: g["category"])


def forecast(conn, account_id=None, days=90, today=None):
    """What's expected to come in and go out of one account, from its recurring charges, plus its usual day-to-day
    spending. The page draws the balance from `start` day by day."""
    today = today or _today()
    settings = store.get_settings(conn)
    accts = forecast_accounts(conn)
    ids = [a["id"] for a in accts]
    if not account_id and str(settings.get("forecast_account") or "").isdigit() and int(settings["forecast_account"]) in ids:
        account_id = int(settings["forecast_account"])
    account_id = int(account_id) if account_id and int(account_id) in ids else (ids[0] if ids else None)
    floor = int(settings["forecast_floor"]) if str(settings.get("forecast_floor") or "").lstrip("-").isdigit() else 150000
    out = {"accounts": [{"id": a["id"], "name": a["name"]} for a in accts], "account_id": account_id, "floor": floor,
           "today": today.isoformat(), "days": days, "events": [], "start": None}
    if not account_id:
        return out
    bal = conn.execute("SELECT date, balance FROM balances WHERE account_id=? ORDER BY date DESC LIMIT 1", (account_id,)).fetchone()
    if not bal:
        out["needs_balance"] = True
        return out
    after = conn.execute("SELECT COALESCE(SUM(amount), 0), MAX(original_date) FROM transactions WHERE account_id=? AND original_date > ?",
                         (account_id, bal["date"])).fetchone()
    out["start"] = bal["balance"] + after[0]
    out["as_of"] = max(bal["date"], after[1] or bal["date"])

    every = find(conn, today)["items"]
    end = today + dt.timedelta(days=days)
    cards = card_plans(conn, today, end, every)
    mine = [c for c in cards if c["pay_from"] == account_id and c["close_day"]]
    # A card's payment comes from its statement now, so the payments it used to be a recurring item for are left out.
    paid_keys = {k for c in mine for k in c["paid_keys"]}
    paid_ids = {i for c in mine for i in c["paid_ids"]}
    giving = _giving(conn, account_id, today)
    given = {k for g in giving for k in g["ids"]}  # it follows the income instead of its own past dates
    rec = [r for r in every if r["account_id"] == account_id and r["of"] not in paid_keys
           and not (r["category_id"] in given and r["usual"] < 0)]
    by_month = defaultdict(int)  # payee words and month -> total, for bills that vary with the season
    for t in conn.execute("SELECT payee, date, amount FROM transactions WHERE account_id=? AND date >= ?",
                          (account_id, (today - dt.timedelta(days=430)).isoformat())):
        by_month[(_norm(t["payee"]), t["date"][:7])] += t["amount"]

    def amount_for(r, when):
        if not r["varies"]:
            return r["usual"], False
        if r["group"] in ("bill", "yearly") and r["key"] == r["of"]:  # a payee's month total is for its whole bill
            last_year = by_month.get((_norm(r["name"]), _add_months(when, -12).isoformat()[:7]))
            if last_year:
                return last_year, True
        return round(statistics.mean(h["amount"] for h in r["history"][-3:])), True

    def coming(r):
        events, d, per = [], dt.date.fromisoformat(r["next"]), 365 / r["per_year"]
        while d <= end:
            amt, guess = amount_for(r, d)
            if d > today:
                events.append({"date": d.isoformat(), "name": r["name"], "amount": amt, "key": r["key"], "guess": guess})
            elif (today - d).days <= per / 2:  # due already but not in yet (files come in later): expect it now
                events.append({"date": (today + dt.timedelta(days=1)).isoformat(), "name": r["name"], "amount": amt,
                               "key": r["key"], "guess": guess, "late": d.isoformat()})
            d = _next(r["cadence"], d, r["days"])
        return events

    events = [e for c in mine for e in c["events"]] + [e for r in rec for e in coming(r)]
    kinds = {c["id"]: c["kind"] for c in conn.execute("SELECT id, kind FROM categories")}
    if giving:  # what's to give now goes out tomorrow; after that, the day after each paycheck, whichever account it's in
        tracked = {a["id"] for a in conn.execute("SELECT id FROM accounts WHERE track_spending = 1")}
        paydays = defaultdict(list)
        for r in every:
            if kinds.get(r["category_id"]) == "income" and r["usual"] > 0 and r["account_id"] in tracked:
                for e in coming(r):
                    paydays[(dt.date.fromisoformat(e["date"]) + dt.timedelta(days=1)).isoformat()].append(e)
        for g in giving:
            part = lambda cents, pct=g["pct"]: -((cents * round(pct * 100) + 5000) // 10000)  # noqa: E731
            if g["amount"]:
                events.append({"date": (today + dt.timedelta(days=1)).isoformat(), "name": g["category"], "amount": -g["amount"],
                               "guess": False, "give": {"pct": g["pct"], "income": g["income"], "since": g["since"]}})
            for day, es in paydays.items():
                if day <= end.isoformat():
                    income = sum(e["amount"] for e in es)
                    events.append({"date": day, "name": g["category"], "amount": part(income), "guess": any(e["guess"] for e in es),
                                   "give": {"pct": g["pct"], "income": income, "from": [e["name"] for e in es]}})
    events.sort(key=lambda e: (e["date"], e["amount"]))
    keys = {r["of"] for r in rec} | paid_keys
    other = conn.execute("SELECT id, payee, amount, category_id FROM transactions WHERE account_id=? AND date > ? AND date <= ?",
                         (account_id, (today - dt.timedelta(days=90)).isoformat(), today.isoformat())).fetchall()
    other = [t for t in other if t["id"] not in paid_ids and key_of(account_id, t["payee"], t["amount"]) not in keys]
    total = sum(t["amount"] for t in other)
    if giving:  # past giving is out of the average, but income that isn't regular still has its share given
        ph = ",".join("?" * len(given))
        total -= conn.execute(f"""SELECT COALESCE(SUM(amount), 0) FROM lines WHERE amount < 0 AND category_id IN ({ph})
                                   AND transaction_id IN ({",".join(str(t["id"]) for t in other) or "NULL"})""", tuple(given)).fetchone()[0]
        extra = sum(t["amount"] for t in other if t["amount"] > 0 and kinds.get(t["category_id"]) == "income")
        total -= sum(extra * g["pct"] / 100 for g in giving)
    out["daily_other"] = round(total / 90)
    out["giving"] = [{"pct": g["pct"], "category": g["category"]} for g in giving]
    out["events"] = events
    names = {a["id"]: a["name"] for a in conn.execute("SELECT id, name FROM accounts")}
    out["cards"] = [{k: v for k, v in c.items() if k not in ("events", "paid_keys", "paid_ids")}
                    | {"pay_from_name": names.get(c["pay_from"])} for c in cards]
    return out


# ---------------------------------------------------------------- card statements and their payments

def _on(y, m, day):
    """Day `day` of a month, or its last day when the month is shorter."""
    return dt.date(y, m, min(day, int(store._month_end(f"{y:04d}-{m:02d}")[8:])))


def _month(d, k):
    m = d.month - 1 + k
    return d.year + m // 12, m % 12 + 1


def _close_on_or_before(d, close_day):
    c = _on(d.year, d.month, close_day)
    return c if c <= d else _on(*_month(d, -1), close_day)


def _next_close(c, close_day):
    return _on(*_month(c, 1), close_day)


def _due_after(close, due_day):
    d = _on(close.year, close.month, due_day)
    return d if d > close else _on(*_month(close, 1), due_day)


def _day(v):
    try:
        v = int(v)
    except (TypeError, ValueError):
        return None
    return v if 1 <= v <= 31 else None


def _card_payments(conn, card_id, since):
    """Payments into a card (transfers in), each with the transaction that paid it from another account, if found:
    the same amount going out of a checking or savings account within 5 days."""
    pays = [dict(p) for p in conn.execute("""SELECT t.id, t.date, t.amount FROM transactions t JOIN categories c ON c.id = t.category_id
                                              WHERE t.account_id=? AND t.amount > 0 AND c.kind = 'transfer' AND t.date >= ?
                                              ORDER BY t.date""", (card_id, since))]
    for p in pays:
        m = conn.execute("""SELECT t.id, t.account_id, t.payee, t.amount FROM transactions t JOIN accounts a ON a.id = t.account_id
                             WHERE a.is_liability = 0 AND t.account_id != ? AND t.amount = ?
                               AND t.date BETWEEN date(?, '-5 days') AND date(?, '+5 days')
                             ORDER BY abs(julianday(t.date) - julianday(?)) LIMIT 1""",
                          (card_id, -p["amount"], p["date"], p["date"], p["date"])).fetchone()
        p["from"] = dict(m) if m else None
    return pays


def _usual_day(dates):
    """The day of the month a card is paid: the one that comes up in the most months, so an autopay on the 11th
    stands out from extra payments made now and then. A day or two off (weekends) still counts, for less."""
    days = [int(d[8:]) for d in dates]
    middle = statistics.median(days)

    def score(day):
        best = defaultdict(float)
        for d, n in zip(dates, days):
            off = min(abs(n - day), 30 - abs(n - day))
            best[d[:7]] = max(best[d[:7]], {0: 1, 1: 0.5, 2: 0.25}.get(off, 0))
        return sum(best.values())
    return max(set(days), key=lambda day: (score(day), -abs(day - middle), -day))


def _known_through(conn, account_id):
    """The last day an account's balance or transactions reach."""
    return conn.execute("""SELECT MAX(d) FROM (SELECT MAX(date) AS d FROM balances WHERE account_id=?
                                               UNION ALL SELECT MAX(original_date) FROM transactions WHERE account_id=?)""",
                        (account_id, account_id)).fetchone()[0]


def _owed(conn, card_id):
    """What's owed on a card now: its latest balance, plus everything on it since. None without a balance."""
    b = conn.execute("SELECT date, balance FROM balances WHERE account_id=? ORDER BY date DESC LIMIT 1", (card_id,)).fetchone()
    if not b:
        return None
    return b["balance"] - conn.execute("SELECT COALESCE(SUM(amount), 0) FROM transactions WHERE account_id=? AND original_date > ?",
                                       (card_id, b["date"])).fetchone()[0]


def card_cycle(conn, card_id, pays=None, today=None):
    """When a card's statement closes, when it's due and what pays it: as the user set it, or guessed from its
    statements (closing day, and the due date Chase and Discover print) and its payments (the usual day, and the
    account the money came from)."""
    today = today or _today()
    if pays is None:
        pays = _card_payments(conn, card_id, (today - dt.timedelta(days=400)).isoformat())
    st = conn.execute("SELECT end_date, due_date FROM statements WHERE account_id=? ORDER BY end_date DESC LIMIT 1",
                      (card_id,)).fetchone()
    close_day = due_day = None
    source = None
    if st:
        close_day, source = int(st["end_date"][8:]), "statement"
        if st["due_date"]:
            due_day = int(st["due_date"][8:])
    if due_day is None and pays:
        months = sorted({p["date"][:7] for p in pays})[-6:]
        due_day = _usual_day([p["date"] for p in pays if p["date"][:7] in months])
        source = source or "payments"
    if close_day is None and due_day:
        close_day = (due_day - 26) % 30 + 1  # statements usually close about 25 days before they're due
    froms = Counter(p["from"]["account_id"] for p in pays if p["from"])
    guess = {"close_day": close_day, "due_day": due_day, "pay_from": froms.most_common(1)[0][0] if froms else None}
    saved = conn.execute("SELECT * FROM card_cycles WHERE account_id=?", (card_id,)).fetchone()
    if saved:
        return {"close_day": saved["close_day"], "due_day": saved["due_day"],
                "pay_from": saved["pay_from"] if saved["pay_from"] is not None else guess["pay_from"],
                "saved": True, "source": "you", "guess": guess}
    return guess | {"saved": False, "source": source if close_day else None, "guess": guess}


def save_card_cycle(conn, card_id, data):
    card = conn.execute("SELECT type FROM accounts WHERE id=?", (card_id,)).fetchone()
    if not card or card["type"] != "credit_card":
        raise UserError("That isn't a credit card.")
    close_day, due_day = _day(data.get("close_day")), _day(data.get("due_day"))
    if not close_day or not due_day:
        raise UserError("Choose the day the statement closes and the day the payment is due.")
    pay_from = data.get("pay_from")
    if pay_from not in (None, ""):
        pay_from = int(pay_from)
        if pay_from not in {a["id"] for a in forecast_accounts(conn)}:
            raise UserError("Choose the checking or savings account that pays it.")
    else:
        pay_from = None
    conn.execute("""INSERT INTO card_cycles(account_id, close_day, due_day, pay_from) VALUES (?,?,?,?)
                    ON CONFLICT(account_id) DO UPDATE SET close_day=excluded.close_day, due_day=excluded.due_day,
                    pay_from=excluded.pay_from""", (card_id, close_day, due_day, pay_from))
    conn.commit()


def forget_card_cycle(conn, card_id):
    conn.execute("DELETE FROM card_cycles WHERE account_id=?", (card_id,))
    conn.commit()


def save_card_due(conn, card_id, amount, today=None):
    """What the bank says is left to pay on a card's last statement today (None goes back to working it out).
    It counts for that statement only; payments dated after today come off it."""
    card = conn.execute("SELECT type FROM accounts WHERE id=?", (card_id,)).fetchone()
    if not card or card["type"] != "credit_card":
        raise UserError("That isn't a credit card.")
    if amount is None:
        conn.execute("DELETE FROM card_due WHERE account_id=?", (card_id,))
    else:
        try:
            amount = int(amount)
        except (TypeError, ValueError):
            raise UserError("Enter the amount.")
        if not 0 <= amount <= 10 ** 11:
            raise UserError("Enter an amount of zero or more.")
        conn.execute("""INSERT INTO card_due(account_id, amount, as_of) VALUES (?,?,?) ON CONFLICT(account_id)
                        DO UPDATE SET amount=excluded.amount, as_of=excluded.as_of""", (card_id, amount, (today or _today()).isoformat()))
    conn.commit()


def card_cycle_info(conn, card_id):
    a = conn.execute("SELECT id, name, type FROM accounts WHERE id=?", (card_id,)).fetchone()
    if not a or a["type"] != "credit_card":
        raise UserError("That isn't a credit card.")
    return card_cycle(conn, card_id) | {"account_id": a["id"], "name": a["name"],
                                         "pay_accounts": [{"id": x["id"], "name": x["name"]} for x in forecast_accounts(conn)]}


def card_plans(conn, today, end, every):
    """Every open credit card: its statement cycle, its last statement (and whether it's paid), the one still open,
    and the payments due by `end`. Paying in full is assumed: a statement is what was charged in its period (or
    its balance, when the statement itself was imported or typed in), less anything already paid after it closed.
    Extra payments made before a statement closes come off it too, which shows in what's owed on the card now.
    Once the paying account's data is past a due date, that payment is taken as made. What the user typed from the
    bank (card_due) beats all of that for the statement it was typed for."""
    out = []
    typed = {r["account_id"]: r for r in conn.execute("SELECT * FROM card_due")}
    for card in conn.execute("SELECT id, name FROM accounts WHERE type='credit_card' AND closed=0 ORDER BY sort_order, name"):
        cid = card["id"]
        pays = _card_payments(conn, cid, (today - dt.timedelta(days=400)).isoformat())
        cyc = card_cycle(conn, cid, pays, today)
        plan = {"account_id": cid, "name": card["name"], **{k: cyc[k] for k in ("close_day", "due_day", "pay_from", "saved", "source")},
                "events": [], "paid_keys": set(), "paid_ids": set(), "last": None, "current": None}
        out.append(plan)
        for p in pays:
            if p["from"] and p["from"]["account_id"] == cyc["pay_from"]:
                plan["paid_ids"].add(p["from"]["id"])
                plan["paid_keys"].add(key_of(p["from"]["account_id"], p["from"]["payee"], p["from"]["amount"]))
        if not cyc["close_day"] or not cyc["due_day"]:
            continue
        C, D = cyc["close_day"], cyc["due_day"]
        since = (today - dt.timedelta(days=200)).isoformat()
        txns = conn.execute("""SELECT t.payee, t.date, t.amount, COALESCE(c.kind, '') AS kind FROM transactions t
                                 LEFT JOIN categories c ON c.id = t.category_id WHERE t.account_id=? AND t.date >= ?""",
                            (cid, since)).fetchall()
        charges = [t for t in txns if not (t["amount"] > 0 and t["kind"] == "transfer")]
        through = max((t["date"] for t in txns), default=since)
        through = dt.date.fromisoformat(min(through, today.isoformat()))
        rec = [r for r in every if r["account_id"] == cid and r["group"] in ("bill", "yearly") and r["usual"] < 0]
        rec_keys = {r["of"] for r in rec}
        window = (through - dt.timedelta(days=90)).isoformat()
        daily = -sum(t["amount"] for t in charges if window < t["date"] <= through.isoformat()
                     and key_of(cid, t["payee"], t["amount"]) not in rec_keys) / 90
        stmts = {s["end_date"]: s["closing"] for s in conn.execute("SELECT end_date, closing FROM statements WHERE account_id=?", (cid,))}

        def expected(a, b):
            """About how much more is charged after day a, through day b."""
            if b <= a:
                return 0
            more = daily * (b - a).days
            for r in rec:
                d = dt.date.fromisoformat(r["last"])
                while d <= b:
                    d = _next(r["cadence"], d, r["days"])
                    if a < d <= b:
                        more += -r["usual"]
            return round(more)

        owed = _owed(conn, cid)
        known = _known_through(conn, cyc["pay_from"]) if cyc["pay_from"] else None
        known = dt.date.fromisoformat(min(known, today.isoformat())) if known else None
        waiting = 0  # closed statements not paid yet, which are part of what's owed

        c = _close_on_or_before(today - dt.timedelta(days=45), C)
        while True:
            start = _on(*_month(c, -1), C) + dt.timedelta(days=1)
            due = _due_after(c, D)
            nxt = _next_close(c, C)
            charged = -sum(t["amount"] for t in charges if start.isoformat() <= t["date"] <= min(c, through).isoformat())
            if c.isoformat() in stmts:
                amount, more, exact = stmts[c.isoformat()], 0, True
            else:
                more = expected(max(start - dt.timedelta(days=1), through), c)
                amount, exact = charged + more, more == 0
            paid = sum(p["amount"] for p in pays if c.isoformat() < p["date"] <= nxt.isoformat())
            left = amount - paid
            is_open = c >= today
            said = typed.get(cid)
            said = said if said and not is_open and c.isoformat() < said["as_of"] <= nxt.isoformat() else None
            if said:  # what they'd paid by that day is already out of it
                later = sum(p["amount"] for p in pays if said["as_of"] < p["date"] <= nxt.isoformat())
                left, amount = said["amount"] - later, said["amount"] - later + paid
            elif owed is not None and c.isoformat() not in stmts:
                if not is_open:  # what's owed, less what's been charged since it closed
                    left = min(left, owed + sum(t["amount"] for t in charges if t["date"] > c.isoformat()))
                elif plan["current"] is None:
                    toward = max(0, min(charged, owed - waiting))
                    amount, left, charged = toward + more, toward + more, toward
            # A few days for the payment to reach the account it comes from.
            assumed = not is_open and known is not None and due + dt.timedelta(days=3) <= known and left > max(100, amount // 100)
            if assumed:
                left = 0
            if not is_open:
                waiting += max(0, left)
            exact = bool(said) or c.isoformat() in stmts  # otherwise it's worked out from the transactions
            settled = not is_open and left <= max(100, amount // 100)
            info = {"start": start.isoformat(), "close": c.isoformat(), "due": due.isoformat(), "amount": amount,
                    "so_far": amount if c.isoformat() in stmts else charged, "expected": more, "paid": paid,
                    "left": max(0, left), "exact": exact, "from_statement": c.isoformat() in stmts, "open": is_open,
                    "settled": settled, "assumed": assumed,
                    "typed": said["as_of"] if said else None}
            if is_open and plan["current"] is None:
                plan["current"] = info
            elif not is_open:
                plan["last"] = info
            if left > max(100, amount // 100) and due <= end:
                if due > today:
                    plan["events"].append(_card_event(card, info, due, left))
                elif (today - due).days <= 10:  # due already, payment not in yet (files come in later): expect it now
                    plan["events"].append(_card_event(card, info, today + dt.timedelta(days=1), left, late=due))
            if is_open and due > end:
                break
            c = nxt
    return out


def _card_event(card, info, when, left, late=None):
    e = {"date": when.isoformat(), "name": f"{card['name']} payment", "amount": -left, "key": f"card:{card['id']}",
         "guess": not info["exact"], "card_id": card["id"], "period": [info["start"], info["close"]],
         "so_far": info["so_far"], "expected": info["expected"], "open": info["open"], "typed": info["typed"], "left": left}
    if late:
        e["late"] = late.isoformat()
    return e


# ---------------------------------------------------------------- review

def review(conn, today=None):
    """Charges worth a second look: large ones, new recurring ones, and recurring ones whose price changed."""
    today = today or _today()
    s = store.get_settings(conn)
    large = int(s["review_large"]) if str(s.get("review_large") or "").isdigit() else LARGE_DEFAULT
    times = int(s["review_times"]) if str(s.get("review_times") or "").isdigit() else TIMES_DEFAULT
    since = (today - dt.timedelta(days=REVIEW_DAYS)).isoformat()
    rec = find(conn, today)["items"]
    members = {r["of"] for r in rec}
    seen = {r["item"]: r["reviewed_at"] for r in conn.execute("SELECT * FROM review_seen")}
    expected = {r["key"]: dict(r) for r in conn.execute("SELECT key, name, amount FROM review_expected ORDER BY name COLLATE NOCASE")}
    sav = store.savings_ids(conn)

    usual = defaultdict(list)  # payee words -> what was spent there before the window
    for t in conn.execute("SELECT payee, amount FROM transactions WHERE amount < 0 AND date < ? AND date >= ?",
                          (since, (today - dt.timedelta(days=HISTORY_DAYS)).isoformat())):
        usual[_norm(t["payee"])].append(-t["amount"])
    items = []
    for t in conn.execute("""SELECT t.id, t.date, t.payee, t.amount, t.account_id, t.category_id, a.name AS account,
                                    c.name AS category, c.kind,
                                    EXISTS (SELECT 1 FROM splits s WHERE s.transaction_id = t.id) AS split
                               FROM transactions t JOIN accounts a ON a.id = t.account_id
                               LEFT JOIN categories c ON c.id = t.category_id
                              WHERE t.date >= ? AND t.amount <= -10000 AND t.hidden = 0 ORDER BY t.date DESC""", (since,)):
        if t["kind"] in ("transfer",) or t["category_id"] in sav or key_of(t["account_id"], t["payee"], t["amount"]) in members:
            continue
        amt, hist = -t["amount"], usual.get(_norm(t["payee"]), [])
        known = expected.get(_norm(t["payee"]))
        if known and amt < times * known["amount"]:
            continue
        typical = round(statistics.median(hist)) if len(hist) >= 4 else None
        over, unusual = amt >= large, bool(typical and amt >= times * typical)
        if over or unusual:
            items.append({"id": f"L{t['id']}", "kind": "large", "date": t["date"], "transaction_id": t["id"],
                          "payee": t["payee"], "account": t["account"], "amount": t["amount"],
                          "category": "Split" if t["split"] else t["category"], "usual": typical,
                          "over": over, "unusual": unusual, "expected": known["amount"] if known else None})
    for r in rec:
        if r["new"]:
            items.append({"id": f"N{r['key']}", "kind": "new", "date": r["last"], "recurring": r})
        if r["change"] and r["last"] >= since:  # charged at the new price lately
            items.append({"id": f"C{r['key']}@{r['change']['since']}", "kind": "change", "date": r["change"]["since"], "recurring": r})
    for i in items:
        i["reviewed_at"] = seen.get(i["id"])
    return {"items": items, "open": sum(1 for i in items if not i["reviewed_at"]), "large": large, "times": times,
            "expected": list(expected.values())}


def expect_transaction(conn, txn_id):
    """'No set schedule' on a large charge: its payee's charges are expected, so Review leaves them out from now on,
    in any account, unless one is `review_times` × this one or more."""
    t = conn.execute("SELECT payee, amount FROM transactions WHERE id=?", (txn_id,)).fetchone()
    if not t:
        raise UserError("Transaction not found.")
    key = _norm(t["payee"])
    conn.execute("""INSERT INTO review_expected(key, name, amount) VALUES (?,?,?)
                    ON CONFLICT(key) DO UPDATE SET amount=MAX(amount, excluded.amount)""", (key, t["payee"], abs(t["amount"])))
    conn.commit()
    return key


def forget_expected(conn, key):
    conn.execute("DELETE FROM review_expected WHERE key=?", (key,))
    conn.commit()


def set_seen(conn, item, seen=True):
    if seen:
        conn.execute("INSERT OR REPLACE INTO review_seen(item) VALUES (?)", (item,))
    else:
        conn.execute("DELETE FROM review_seen WHERE item=?", (item,))
    conn.commit()


def save_review_settings(conn, data):
    for k in ("review_large", "review_times"):
        if k in data:
            v = data[k]
            if not str(v).isdigit() or int(v) <= 0 or (k == "review_times" and int(v) > 20):
                raise UserError("Use a whole number above zero.")
            store.save_settings(conn, {k: str(int(v))})


# ---------------------------------------------------------------- reports

TAX_WORDS = re.compile(r"tax|deduct|hsa|fsa|charit|donat|medical", re.I)


def _bucket_map(conn):
    """Savings buckets that are spending (not savings categories): {category id: its bucket}, subs included."""
    tree = store.Tree(conn)
    sav = store.savings_ids(conn)
    funds = [c for c in tree.cats.values() if c["fund"] and c["kind"] == "expense" and c["id"] not in sav]
    return funds, {k: f["id"] for f in funds for k in ([f["id"]] if f["parent_id"] else tree.family(f["id"]))}


def _set_aside(conn, funds, start, end):
    """What went into each bucket between two dates: its monthly amount, a part month by its share of days,
    plus what was put in (or taken out) once on those dates."""
    a, b = dt.date.fromisoformat(start), dt.date.fromisoformat(end)
    out = {}
    for f in funds:
        rates, total, m = store._fund_rates(conn, f["id"], f["fund_monthly"]), 0, start[:7]
        while m <= end[:7]:
            first, last = dt.date.fromisoformat(m + "-01"), dt.date.fromisoformat(store._month_end(m))
            days = (min(b, last) - max(a, first)).days + 1
            total += (store._rate_in(rates, m) or 0) * days / ((last - first).days + 1)
            m = store._month_add(m, 1)
        out[f["id"]] = round(total) + sum(x["amount"] for x in store.fund_extras(conn, f["id"], start, end))
    return out


def _totals(conn, start, end):
    sav = store.savings_ids(conn)
    cats = {c["id"]: c for c in store.categories(conn)}
    _, bucket_of = _bucket_map(conn)
    income, spend, saved, n_unc = defaultdict(int), defaultdict(int), 0, 0
    pulled, pulled_in = defaultdict(int), defaultdict(int)  # spent from each bucket; and by the top category it shows in
    for l in conn.execute("""SELECT l.category_id, l.amount FROM lines l JOIN accounts a ON a.id = l.account_id AND a.track_spending = 1
                              WHERE l.date BETWEEN ? AND ?""", (start, end)):
        c = cats.get(l["category_id"])
        if not c:
            n_unc += 1
        elif l["category_id"] in sav:
            saved -= l["amount"]
        elif c["kind"] == "income":
            income[l["category_id"]] += l["amount"]
        elif c["kind"] == "expense":
            spend[c["parent_id"] or c["id"]] -= l["amount"]
            if l["category_id"] in bucket_of:
                pulled[bucket_of[l["category_id"]]] -= l["amount"]
                pulled_in[c["parent_id"] or c["id"]] -= l["amount"]
    return {"income": dict(income), "spend": dict(spend), "saved": saved, "uncategorized": n_unc,
            "money_in": sum(income.values()), "spent": sum(spend.values()),
            "pulled": dict(pulled), "pulled_in": dict(pulled_in), "from_buckets": sum(pulled.values())}


def period_report(conn, start, end):
    """Where the money came from and went between two dates, beside the same number of days just before."""
    start, end = store.valid_date(start), store.valid_date(end)
    if start > end:
        start, end = end, start
    a, b = dt.date.fromisoformat(start), dt.date.fromisoformat(end)
    span = (b - a).days + 1
    prev_end, prev_start = a - dt.timedelta(days=1), a - dt.timedelta(days=span)
    cur, prev = _totals(conn, start, end), _totals(conn, prev_start.isoformat(), prev_end.isoformat())
    names = {c["id"]: c["name"] for c in store.categories(conn)}
    months = max(1, round(span / 30.44))

    tags = []
    for g in conn.execute(f"""SELECT g.name, COUNT(DISTINCT l.transaction_id) AS n, SUM(l.amount) AS amount
                               FROM lines l JOIN tags g ON g.id IN {store.line_tags('l.transaction_id', 'l.split_id')}
                              WHERE l.date BETWEEN ? AND ? GROUP BY g.id ORDER BY SUM(l.amount)""", (start, end)):
        tags.append(dict(g))
    giving_id = store.Categorizer(conn).named("giving")
    tax = []
    if giving_id:
        tree = store.Tree(conn)
        fam = tree.family(giving_id) if giving_id in tree.cats else [giving_id]
        amt = -(conn.execute(f"""SELECT COALESCE(SUM(amount), 0) FROM lines WHERE date BETWEEN ? AND ?
                                  AND category_id IN ({','.join('?' * len(fam))})""", [start, end] + fam).fetchone()[0])
        n = conn.execute(f"""SELECT COUNT(DISTINCT transaction_id) FROM lines WHERE date BETWEEN ? AND ?
                              AND category_id IN ({','.join('?' * len(fam))})""", [start, end] + fam).fetchone()[0]
        tax.append({"label": f"{names[giving_id]} (category)", "amount": amt, "n": n, "category_id": giving_id})
    for g in tags:
        if TAX_WORDS.search(g["name"]):
            tax.append({"label": f"Tagged {g['name']}", "amount": -g["amount"], "n": g["n"], "tag": g["name"]})

    def rows_of(d, sign=1):
        return sorted(({"category_id": k, "name": names.get(k, "?"), "amount": v * sign} for k, v in d.items() if v),
                      key=lambda r: -r["amount"])
    # Savings buckets, counted like the budget: what was set aside in them is money out, what was spent from them
    # was already set aside. So Left over = money in − spending outside the buckets − set aside − saved (To invest).
    funds, bucket_of = _bucket_map(conn)
    into = _set_aside(conn, funds, start, end)
    fam = defaultdict(list)
    for k, f in bucket_of.items():
        fam[f].append(k)
    buckets = [{"category_id": f["id"], "name": f["name"], "ids": fam[f["id"]], "into": into[f["id"]],
                "out": cur["pulled"].get(f["id"], 0)} for f in funds]
    into_total = sum(into.values())
    spending = rows_of(cur["spend"])
    for r in spending:
        r["from_bucket"] = cur["pulled_in"].get(r["category_id"], 0)
    return {"start": start, "end": end, "days": span, "months": months,
            "prev_start": prev_start.isoformat(), "prev_end": prev_end.isoformat(),
            "money_in": cur["money_in"], "spent": cur["spent"], "saved": cur["saved"],
            "into_buckets": into_total, "from_buckets": cur["from_buckets"], "buckets": buckets,
            "left": cur["money_in"] - (cur["spent"] - cur["from_buckets"]) - into_total - cur["saved"],
            "uncategorized": cur["uncategorized"],
            "income": rows_of(cur["income"]), "spending": spending,
            "before": {"money_in": prev["money_in"], "spent": prev["spent"], "saved": prev["saved"],
                       "spending": {k: v for k, v in prev["spend"].items()}},
            "tags": tags, "tax": tax}


def _ids(v):
    if isinstance(v, (list, tuple)):
        v = ",".join(str(x) for x in v)
    return [int(x) for x in str(v or "").split(",") if x.strip().isdigit()]


# Net worth by kind of account, in the order the chart stacks them; debts go below zero.
NW_GROUPS = [("cash", "Cash", {"checking", "savings", "venmo", "cash"}), ("retire", "Retirement", {"retirement"}),
             ("home", "Home & vehicles", {"property"}), ("invest", "Investments", {"brokerage", "hsa"}),
             ("edu", "529 & other", {"education", "other"}), ("loans", "Mortgage & loans", {"mortgage", "loan"}),
             ("cards", "Credit cards", {"credit_card"})]
NW_GAP = 45  # days: balances further apart than this are joined by a straight line (not cash or cards, which don't drift)


def _between(days, vals, day, drifts):
    """The balance on a day: the last one, or on the way to the next when that's a long time coming. None before any."""
    i = bisect.bisect_right(days, day) - 1
    if i < 0:
        return None
    if drifts and i + 1 < len(days) and vals[i + 1]:  # a zero is an account that closed or was paid off that day
        a, b, d = (dt.date.fromisoformat(x) for x in (days[i], days[i + 1], day))
        if (b - a).days > NW_GAP:
            return vals[i] + round((vals[i + 1] - vals[i]) * (d - a).days / (b - a).days)
    return vals[i]


def networth_history(conn, today=None, fine=False):
    """Every account's balance at each month's end and today, as far back as any goes: {dates, groups, accounts}. `fine`
    adds every Sunday and every day a balance was recorded, and `updates`: which accounts had one, by day. Debts
    are below zero, so a column of `values` adds up to net worth; None before an account's first balance (not zero: it
    isn't known). A balance stands until the next one, as on the Dashboard, except that homes, investments and loans
    with balances far apart (one a year from old statements) move in a straight line between them, not in one jump. The
    page does the filtering."""
    today = (today or _today()).isoformat()
    nw = store.NetWorth(conn)
    out = {"dates": [], "accounts": [], "updates": {}, "groups": [{"key": k, "name": n} for k, n, _ in NW_GROUPS]}
    first = nw.first_date()
    if not first or first > today:
        return out
    m = first[:7]
    while m < today[:7]:
        out["dates"].append(store._month_end(m))
        m = store._month_add(m, 1)
    out["dates"].append(today)
    if fine:
        for aid in nw.accounts:
            for d in nw.series[aid][0] if aid in nw.series else ():
                if d <= today:
                    out["updates"].setdefault(d, []).append(aid)
        day = dt.date.fromisoformat(first)
        day += dt.timedelta(days=6 - day.weekday())
        sundays = []
        while day.isoformat() < today:
            sundays.append(day.isoformat())
            day += dt.timedelta(days=7)
        out["dates"] = sorted({*out["dates"], *out["updates"], *sundays})
    order = [k for k, _, _ in NW_GROUPS]
    for aid, a in nw.accounts.items():
        days, vals = nw.series[aid] if aid in nw.series else ((), ())
        if not days or days[0] > today:
            continue
        n = bisect.bisect_right(days, today)  # one dated later says nothing yet
        days, vals = days[:n], vals[:n]
        sign = -1 if a["is_liability"] else 1
        group = next((k for k, _, types in NW_GROUPS if a["type"] in types), "edu")
        at = [_between(days, vals, d, group not in ("cash", "cards")) for d in out["dates"]]
        out["accounts"].append({"id": aid, "name": a["name"], "closed": a["closed"], "debt": a["is_liability"], "first": days[0],
                                "group": group, "values": [None if v is None else sign * v for v in at]})
    out["accounts"].sort(key=lambda a: (order.index(a["group"]), -abs(a["values"][-1]), a["name"].lower()))
    return out


def networth_csv(conn, by="month", today=None):
    """One row a month's end, or with `by` a week's end (Sunday) or each day a balance was recorded; then today."""
    h = networth_history(conn, today, fine=by in ("week", "update"))
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    w.writerow(["date"] + [a["name"] for a in h["accounts"]] + ["net worth"])
    for i, d in enumerate(h["dates"]):
        if d != h["dates"][-1] and (by == "week" and dt.date.fromisoformat(d).weekday() != 6 or by == "update" and d not in h["updates"]):
            continue
        col = [a["values"][i] for a in h["accounts"]]
        w.writerow([d] + ["" if v is None else f"{v / 100:.2f}" for v in col] + [f"{sum(v or 0 for v in col) / 100:.2f}"])
    return buf.getvalue()


def history_filter(q):
    """The Spending over time pickers from a query: categories, accounts and tags, each "only these" or "all except"."""
    return {k: _ids(q.get(k)) for k in ("cats", "accts", "tags")} | \
        {k: str(q.get(k) or "") in ("1", "true") for k in ("cats_out", "accts_out", "tags_out")}


def spending_history(conn, today=None, f=None):
    """Spent and money in, month by month, as far back as there's anything: for spending that creeps up over the
    years. Counted like the rest of Reports: savings categories apart, transfers and hidden transactions out.
    f (history_filter) narrows it: categories (a parent brings its subs; a savings category counts when picked),
    accounts, and tags (any of them). Picking only spending categories leaves money in whole, so it stays a share of
    everything that came in."""
    today = today or _today()
    f = f or {}
    sav = store.savings_ids(conn)
    cats = {c["id"]: c for c in store.categories(conn)}
    picked = set(f.get("cats") or [])
    picked |= {c["id"] for c in cats.values() if c["parent_id"] in picked}
    cats_out = bool(f.get("cats_out"))
    some_income = any(cats.get(i, {}).get("kind") == "income" for i in picked)
    where, args = ["l.date <= ?"], [today.isoformat()]
    if f.get("accts"):
        where.append(f"l.account_id {'NOT ' if f.get('accts_out') else ''}IN ({','.join('?' * len(f['accts']))})")
        args += f["accts"]
    if f.get("tags"):
        where.append(f"""{'NOT ' if f.get('tags_out') else ''}EXISTS (SELECT 1 FROM tags g WHERE g.id IN ({','.join('?' * len(f['tags']))})
                          AND g.id IN {store.line_tags('l.transaction_id', 'l.split_id')})""")
        args += f["tags"]
    spent, income = defaultdict(int), defaultdict(int)
    for l in conn.execute(f"""SELECT substr(l.date, 1, 7) AS m, l.category_id, SUM(l.amount) AS amount FROM lines l
                               JOIN accounts a ON a.id = l.account_id AND a.track_spending = 1
                              WHERE {' AND '.join(where)} GROUP BY m, l.category_id""", args):
        cid = l["category_id"]
        c = cats.get(cid)
        if not c:
            continue
        if picked:
            hit = cid in picked
            if cats_out and hit:
                continue
            if not cats_out and not hit and (c["kind"] != "income" or some_income):
                continue
            if cid in sav and not (hit and not cats_out):
                continue
        elif cid in sav:
            continue
        if c["kind"] == "expense":
            spent[l["m"]] -= l["amount"]
        elif c["kind"] == "income":
            income[l["m"]] += l["amount"]
    out = {"months": [], "years": [], "complete_from": None, "late_account": None, "today": today.isoformat()}
    if not spent:
        return out
    this, m = today.isoformat()[:7], min(spent)
    while m <= this:
        out["months"].append({"month": m, "spent": spent.get(m, 0), "income": income.get(m, 0)})
        m = _add_months(dt.date.fromisoformat(m + "-01"), 1).isoformat()[:7]
    # Months before every account in use now has transactions are missing some spending (or the account is new).
    starts = conn.execute("""SELECT a.id, a.name, MIN(t.date) AS first FROM transactions t JOIN accounts a ON a.id = t.account_id
                              WHERE a.track_spending = 1 AND a.closed = 0 GROUP BY a.id HAVING MAX(t.date) >= ?""",
                          ((today - dt.timedelta(days=90)).isoformat(),)).fetchall()
    if f.get("accts"):  # only the accounts in the chart can leave months of it short
        starts = [r for r in starts if (r["id"] in f["accts"]) != bool(f.get("accts_out"))]
    late = None
    for r in sorted(starts, key=lambda r: r["first"], reverse=True):  # the last to start that carries real spending
        since = conn.execute("""SELECT l.account_id = ? AS mine, SUM(l.amount) AS amount FROM lines l
                                  JOIN accounts a ON a.id = l.account_id AND a.track_spending = 1
                                  JOIN categories c ON c.id = l.category_id AND c.kind = 'expense'
                                 WHERE l.date >= ? GROUP BY mine""", (r["id"], r["first"])).fetchall()
        part = {x["mine"]: -x["amount"] for x in since}
        if part.get(1, 0) >= 0.1 * sum(part.values()):
            late = r
            break
    if late and late["first"][:7] > out["months"][0]["month"]:  # all histories start partway into some month
        full = late["first"][:7] if late["first"].endswith("-01") else \
            _add_months(dt.date.fromisoformat(late["first"][:7] + "-01"), 1).isoformat()[:7]
        if full > out["months"][0]["month"]:
            out["complete_from"], out["late_account"] = min(full, this), late["name"]
    for y in sorted({x["month"][:4] for x in out["months"]}):
        ms = [x for x in out["months"] if x["month"][:4] == y]
        n = len(ms)
        if y == this[:4]:  # this month counts for the part of it that's gone by
            n += today.day / int(store._month_end(this)[8:]) - 1
        out["years"].append({"year": int(y), "spent": sum(x["spent"] for x in ms), "income": sum(x["income"] for x in ms),
                             "months": round(n, 3), "from": ms[0]["month"], "so_far": y == this[:4]})
    return out


def report_csv(conn, start, end):
    r = period_report(conn, start, end)
    buf = io.StringIO()
    w = csv.writer(buf)
    money = lambda c: f"{c / 100:.2f}"  # noqa: E731
    w.writerow(["section", "name", "amount", "a_month", "share", "days_before"])
    w.writerow(["period", f"{r['start']} to {r['end']}", "", "", "", f"{r['prev_start']} to {r['prev_end']}"])
    for k, label in (("money_in", "Money in"), ("spent", "Spent"), ("saved", "Saved and invested")):
        w.writerow(["totals", label, money(r[k]), money(r[k] / r["months"]), "", money(r["before"][k])])
    if r["buckets"]:
        w.writerow(["totals", "Spent from buckets", money(r["from_buckets"]), money(r["from_buckets"] / r["months"]), "", ""])
        w.writerow(["totals", "Into buckets", money(r["into_buckets"]), money(r["into_buckets"] / r["months"]), "", ""])
    w.writerow(["totals", "Left over", money(r["left"]), money(r["left"] / r["months"]), "", ""])
    for x in r["income"]:
        w.writerow(["income", x["name"], money(x["amount"]), money(x["amount"] / r["months"]), "", ""])
    for x in r["spending"]:
        share = f"{x['amount'] / r['spent'] * 100:.0f}%" if r["spent"] else ""
        w.writerow(["spending", x["name"], money(x["amount"]), money(x["amount"] / r["months"]), share,
                    money(r["before"]["spending"].get(x["category_id"], 0))])
    for g in r["tags"]:
        w.writerow(["tag", g["name"], money(g["amount"]), "", f"{g['n']} transactions", ""])
    for t in r["tax"]:
        w.writerow(["taxes", t["label"], money(t["amount"]), "", f"{t['n']} transactions", ""])
    return buf.getvalue()


# ---------------------------------------------------------------- statements

def save_statement(conn, data, source="typed"):
    """Record a statement's dates and balances (what's owed, for a card or loan) and check it."""
    aid = int(data.get("account_id") or 0)
    if not conn.execute("SELECT 1 FROM accounts WHERE id=?", (aid,)).fetchone():
        raise UserError("Choose the account.")
    start, end = store.valid_date(data.get("start_date")), store.valid_date(data.get("end_date"))
    if start > end:
        raise UserError("The statement starts after it ends.")
    try:
        opening, closing = int(data["opening"]), int(data["closing"])
    except (KeyError, TypeError, ValueError):
        raise UserError("Type both balances from the statement.")
    conn.execute("""INSERT INTO statements(account_id, start_date, end_date, opening, closing, source) VALUES (?,?,?,?,?,?)
                    ON CONFLICT(account_id, end_date) DO UPDATE SET start_date=excluded.start_date, opening=excluded.opening,
                    closing=excluded.closing, source=excluded.source""", (aid, start, end, opening, closing, source))
    conn.commit()
    sid = conn.execute("SELECT id FROM statements WHERE account_id=? AND end_date=?", (aid, end)).fetchone()[0]
    return check(conn, sid)


def delete_statement(conn, sid):
    conn.execute("DELETE FROM statements WHERE id=?", (sid,))
    conn.commit()


def check(conn, sid):
    """Does a statement agree with the account's transactions? With a clue to what's missing when it doesn't."""
    s = conn.execute("""SELECT s.*, a.name AS account, a.is_liability FROM statements s JOIN accounts a ON a.id = s.account_id
                         WHERE s.id=?""", (sid,)).fetchone()
    if not s:
        raise UserError("Statement not found.")
    s = dict(s)
    txns = conn.execute("""SELECT original_date, amount FROM transactions WHERE account_id=? AND original_date BETWEEN ? AND ?
                            ORDER BY original_date""", (s["account_id"], s["start_date"], s["end_date"])).fetchall()
    flow = sum(t["amount"] for t in txns)
    change = -flow if s["is_liability"] else flow
    expected = s["opening"] + change
    s.update(count=len(txns), change=change, wealthwright=expected, difference=s["closing"] - expected,
             agrees=s["closing"] == expected, gap=None)
    first = conn.execute("SELECT MIN(original_date) FROM transactions WHERE account_id=?", (s["account_id"],)).fetchone()[0]
    if first and first > s["start_date"]:
        s["history_starts"] = first
    if not s["agrees"]:
        dates = sorted({dt.date.fromisoformat(t["original_date"]) for t in txns})
        start, end = dt.date.fromisoformat(s["start_date"]), dt.date.fromisoformat(s["end_date"])
        longest, prev = (None, None, 0), start - dt.timedelta(days=1)
        for d in dates + [end + dt.timedelta(days=1)]:
            g = (d - prev).days - 1
            if g > longest[2]:
                longest = (prev + dt.timedelta(days=1), d - dt.timedelta(days=1), g)
            prev = d
        before = [dt.date.fromisoformat(r[0]) for r in conn.execute(
            """SELECT DISTINCT original_date FROM transactions WHERE account_id=? AND original_date BETWEEN ? AND ?
                ORDER BY original_date""", (s["account_id"], (start - dt.timedelta(days=120)).isoformat(), s["end_date"]))]
        usual = statistics.median([(b - a).days for a, b in zip(before, before[1:])]) if len(before) > 3 else None
        if usual and longest[2] >= max(5, 3 * usual):
            s["gap"] = {"from": longest[0].isoformat(), "to": longest[1].isoformat(), "days": longest[2], "usual": usual}
    return s


def statement_checks(conn):
    """Each open account that tracks spending, with its latest statement's check (or none yet)."""
    out = []
    for a in conn.execute("SELECT id, name, is_liability FROM accounts WHERE closed = 0 AND track_spending = 1 ORDER BY sort_order, id"):
        latest = conn.execute("SELECT id FROM statements WHERE account_id=? ORDER BY end_date DESC LIMIT 1", (a["id"],)).fetchone()
        n = conn.execute("SELECT COUNT(*) FROM statements WHERE account_id=?", (a["id"],)).fetchone()[0]
        out.append({"account_id": a["id"], "account": a["name"], "is_liability": bool(a["is_liability"]),
                    "statements": n, "latest": check(conn, latest["id"]) if latest else None})
    return out


def statements_for(conn, account_id):
    return [check(conn, r["id"]) for r in conn.execute(
        "SELECT id FROM statements WHERE account_id=? ORDER BY end_date DESC LIMIT 24", (account_id,))]
