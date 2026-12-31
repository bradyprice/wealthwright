"""Send the monthly report through Gmail, by hand or automatically once a month.

Two ways to connect Gmail:
- Google sign-in (OAuth): the user makes their own Google Cloud "Desktop app" client, signs in once, and Wealthwright
  sends through the Gmail API with the `gmail.send` scope. Works when app passwords aren't offered.
- An app password, sent over SMTP.

Either way the secret (refresh token or app password) lives in Windows Credential Manager, never in the
database (which may be synced or backed up). The automatic send runs from a Windows scheduled task:
`python app.py --send-report`.
"""
import base64
import datetime as dt
import hashlib
import json
import os
import secrets
import smtplib
import ssl
import subprocess
import sys
import tempfile
import urllib.error
import urllib.parse
import urllib.request
from email.utils import formataddr, getaddresses
from pathlib import Path
from xml.sax.saxutils import escape

import report
import simplefin
import store
from store import UserError

CRED_TARGET = "Wealthwright Gmail app password"
OAUTH_TARGET = "Wealthwright Google sign-in"
TASK_NAME = "Wealthwright monthly report"
SMTP_HOST, SMTP_PORT = "smtp.gmail.com", 465
AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
REVOKE_URL = "https://oauth2.googleapis.com/revoke"
SEND_URL = "https://gmail.googleapis.com/gmail/v1/users/me/messages/send"
SCOPES = "openid email https://www.googleapis.com/auth/gmail.send"
DEFAULT_DAY = 5


# ---------------------------------------------------------------- Windows Credential Manager

def _cred_api():
    if os.name != "nt":
        raise UserError("Saving Gmail sign-in details needs Windows.")
    import ctypes
    from ctypes import wintypes

    class FILETIME(ctypes.Structure):
        _fields_ = [("lo", wintypes.DWORD), ("hi", wintypes.DWORD)]

    class CREDENTIAL(ctypes.Structure):
        _fields_ = [("Flags", wintypes.DWORD), ("Type", wintypes.DWORD), ("TargetName", wintypes.LPWSTR),
                    ("Comment", wintypes.LPWSTR), ("LastWritten", FILETIME), ("CredentialBlobSize", wintypes.DWORD),
                    ("CredentialBlob", ctypes.POINTER(ctypes.c_ubyte)), ("Persist", wintypes.DWORD),
                    ("AttributeCount", wintypes.DWORD), ("Attributes", ctypes.c_void_p),
                    ("TargetAlias", wintypes.LPWSTR), ("UserName", wintypes.LPWSTR)]

    adv = ctypes.WinDLL("advapi32", use_last_error=True)
    adv.CredWriteW.argtypes = [ctypes.POINTER(CREDENTIAL), wintypes.DWORD]
    adv.CredReadW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.POINTER(ctypes.POINTER(CREDENTIAL))]
    adv.CredDeleteW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD]
    adv.CredFree.argtypes = [ctypes.c_void_p]
    return ctypes, CREDENTIAL, adv


def _cred_save(target, user, secret):
    ctypes, CREDENTIAL, adv = _cred_api()
    blob = secret.encode("utf-16-le")
    buf = (ctypes.c_ubyte * len(blob)).from_buffer_copy(blob)
    cred = CREDENTIAL(Type=1, TargetName=target, UserName=user, CredentialBlobSize=len(blob),
                      CredentialBlob=ctypes.cast(buf, ctypes.POINTER(ctypes.c_ubyte)), Persist=2)
    if not adv.CredWriteW(ctypes.byref(cred), 0):
        raise UserError(f"Windows couldn't save the sign-in details (error {ctypes.get_last_error()}).")


def _cred_load(target):
    if os.name != "nt":
        return None
    ctypes, CREDENTIAL, adv = _cred_api()
    p = ctypes.POINTER(CREDENTIAL)()
    if not adv.CredReadW(target, 1, 0, ctypes.byref(p)):
        return None
    try:
        c = p.contents
        return ctypes.string_at(c.CredentialBlob, c.CredentialBlobSize).decode("utf-16-le")
    finally:
        adv.CredFree(p)


def _cred_delete(target):
    if os.name == "nt":
        _, _, adv = _cred_api()
        adv.CredDeleteW(target, 1, 0)


def save_password(user, password):
    _cred_save(CRED_TARGET, user, password)


def load_password():
    """The saved app password, or None."""
    return _cred_load(CRED_TARGET)


def delete_password():
    _cred_delete(CRED_TARGET)


def save_oauth(email, data):
    _cred_save(OAUTH_TARGET, email, json.dumps(data))


def load_oauth():
    """{client_id, client_secret, refresh_token}, or None."""
    raw = _cred_load(OAUTH_TARGET)
    try:
        return json.loads(raw) if raw else None
    except ValueError:
        return None


def delete_oauth():
    _cred_delete(OAUTH_TARGET)


def method(settings):
    return "google" if settings.get("mail_method") == "google" else "password"


def connected(settings):
    if not settings.get("report_from"):
        return False
    return bool(load_oauth() if method(settings) == "google" else load_password())


# ---------------------------------------------------------------- Google sign-in (OAuth for a desktop app)

def _post(url, data):
    """POST a form and return the JSON reply. Replaced in tests."""
    body = urllib.parse.urlencode(data).encode() if isinstance(data, dict) else data["__json__"]
    headers = {"Content-Type": "application/x-www-form-urlencoded"} if isinstance(data, dict) else data["headers"]
    req = urllib.request.Request(url, body, headers)
    try:
        with urllib.request.urlopen(req, timeout=30, context=ssl.create_default_context()) as r:
            return json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        try:
            err = json.loads(e.read() or b"{}")
        except ValueError:
            err = {}
        raise GoogleError(e.code, err)
    except OSError as e:
        raise UserError(f"Couldn't reach Google: {e}")


class GoogleError(Exception):
    def __init__(self, status, body):
        self.status, self.body = status, body
        e = body.get("error")
        if isinstance(e, dict):  # Gmail API errors
            self.code, self.text = e.get("status", ""), e.get("message") or f"HTTP {status}"
        else:  # OAuth errors
            self.code, self.text = e or "", body.get("error_description") or e or f"HTTP {status}"
        super().__init__(self.text)


_pending = {}  # state -> sign-in in progress; lives only in the running app


def parse_client(client_id, client_secret=""):
    """Accept the Client ID and secret, or the whole JSON file Google offers to download."""
    text = (client_id or "").strip()
    if text.startswith("{"):
        try:
            j = json.loads(text)
            j = j.get("installed") or j.get("web") or j
            text, client_secret = j.get("client_id", ""), j.get("client_secret", "")
        except ValueError:
            raise UserError("That doesn't look like the JSON file from Google Cloud.")
    client_secret = (client_secret or "").strip()
    if not text.endswith(".apps.googleusercontent.com"):
        raise UserError("The Client ID ends in .apps.googleusercontent.com. Copy it from Google Cloud → Clients.")
    if not client_secret:
        raise UserError("Paste the Client secret too.")
    return text, client_secret


def start_google(client_id, client_secret, redirect_uri):
    """Begin sign-in: returns the Google page to send the browser to."""
    cid, secret = parse_client(client_id, client_secret)
    state = secrets.token_urlsafe(24)
    verifier = secrets.token_urlsafe(64)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    _pending.clear()
    _pending[state] = {"client_id": cid, "client_secret": secret, "verifier": verifier, "redirect_uri": redirect_uri}
    return AUTH_URL + "?" + urllib.parse.urlencode({
        "client_id": cid, "redirect_uri": redirect_uri, "response_type": "code", "scope": SCOPES, "state": state,
        "code_challenge": challenge, "code_challenge_method": "S256", "access_type": "offline", "prompt": "consent"})


def finish_google(conn, q):
    """Google sent the browser back with a code: swap it for a refresh token and save it. Returns the address."""
    p = _pending.pop(q.get("state") or "", None)
    if q.get("error"):
        raise UserError("Google sign-in was cancelled." if q["error"] == "access_denied" else f"Google said: {q['error']}")
    if not p:
        raise UserError("This sign-in link is out of date. Start again from Wealthwright.")
    try:
        tok = _post(TOKEN_URL, {"code": q.get("code", ""), "client_id": p["client_id"], "client_secret": p["client_secret"],
                                "redirect_uri": p["redirect_uri"], "grant_type": "authorization_code",
                                "code_verifier": p["verifier"]})
    except GoogleError as e:
        raise UserError(f"Google didn't finish the sign-in: {e.text}")
    if "gmail.send" not in tok.get("scope", ""):
        raise UserError("Wealthwright needs the “Send email on your behalf” permission. Sign in again and tick that box.")
    if not tok.get("refresh_token"):
        raise UserError("Google didn't give Wealthwright a lasting sign-in. Remove Wealthwright at myaccount.google.com/permissions, then try again.")
    email = _email_from_id_token(tok.get("id_token", ""))
    if not email:
        raise UserError("Google didn't say which address you signed in with.")
    save_oauth(email, {"client_id": p["client_id"], "client_secret": p["client_secret"], "refresh_token": tok["refresh_token"]})
    delete_password()
    store.save_settings(conn, {"report_from": email, "mail_method": "google"})
    return email


def _email_from_id_token(token):
    # Straight from Google's token endpoint over HTTPS, so reading it without checking the signature is fine.
    try:
        payload = token.split(".")[1]
        return json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4))).get("email", "")
    except (IndexError, ValueError):
        return ""


def _access_token(creds):
    try:
        return _post(TOKEN_URL, {"client_id": creds["client_id"], "client_secret": creds["client_secret"],
                                 "refresh_token": creds["refresh_token"], "grant_type": "refresh_token"})["access_token"]
    except GoogleError as e:
        if e.code == "invalid_grant":
            raise UserError("Google sign-in has expired or was removed. Sign in with Google again on the Rules & categories page.")
        raise UserError(f"Google refused the sign-in: {e.text}")


def _send_google(msg):
    creds = load_oauth()
    if not creds:
        raise UserError("Sign in with Google first (Rules & categories → Monthly report).")
    token = _access_token(creds)
    raw = base64.urlsafe_b64encode(msg.as_bytes()).decode()
    try:
        _post(SEND_URL, {"__json__": json.dumps({"raw": raw}).encode(),
                         "headers": {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}})
    except GoogleError as e:
        if e.status == 403 and ("has not been used" in e.text or "disabled" in e.text):
            raise UserError("The Gmail API is turned off in your Google Cloud project. Enable it, wait a minute, and try again.")
        raise UserError(f"Gmail didn't send it: {e.text}")


# ---------------------------------------------------------------- app password (SMTP)

def _smtp():
    return smtplib.SMTP_SSL(SMTP_HOST, SMTP_PORT, context=ssl.create_default_context(), timeout=30)


def _login(server, user, password):
    try:
        server.login(user, password)
    except smtplib.SMTPAuthenticationError:
        raise UserError("Gmail didn't accept that address and app password. Check both, or make a new app password.")


def save_account(conn, user, password, smtp=_smtp):
    """Check the Gmail address and app password by logging in, then save them."""
    user = (user or "").strip()
    password = "".join((password or "").split())  # Google shows it in groups of four
    if "@" not in user:
        raise UserError("Enter your Gmail address.")
    if not password:
        raise UserError("Enter the app password.")
    try:
        with smtp() as server:
            _login(server, user, password)
    except OSError as e:
        raise UserError(f"Couldn't reach Gmail: {e}")
    save_password(user, password)
    delete_oauth()
    store.save_settings(conn, {"report_from": user, "mail_method": "password"})


# ---------------------------------------------------------------- sending

def remove_account(conn):
    creds = load_oauth()
    if creds:
        try:  # also cancel the permission at Google; fine if it fails
            _post(REVOKE_URL, {"token": creds["refresh_token"]})
        except (GoogleError, UserError):
            pass
    delete_oauth()
    delete_password()
    store.save_settings(conn, {"report_from": "", "mail_method": "", "auto_send": ""})
    unschedule()


def send(conn, month, note="", to=None, smtp=_smtp, through=None, test=False, how="you", period=None):
    """Email the report for `month` now (with `through`, the month so far). Returns the address(es) it went to.
    A test goes only to the address it's sent from, and isn't remembered, so the real one still goes out.
    `period`: the day a so-far report was for, which can be earlier than the day it's sent."""
    s = store.get_settings(conn)
    to = (to if to is not None else s.get("report_to") or "").strip()
    user = s.get("report_from")
    if not user or not connected(s):
        raise UserError("Connect Gmail first (Rules & categories → Monthly report).")
    if test:
        to = user
    if not to:
        raise UserError("Add who the report goes to first.")
    d = report.data(conn, month, through=through)
    msg = report.message(d, to, note, sender=user)
    if not msg["To"]:
        raise UserError("That doesn't look like an email address.")
    # Gmail only opens categories inside the email when the sender isn't also on the To line, so with the transactions
    # in it, each person gets their own copy.
    each = [formataddr(x) for x in getaddresses([msg["To"]])] if d.get("details") else []
    msgs = [report.message(d, x, note, sender=user) for x in each] if len(each) > 1 else [msg]
    if test:
        for m in msgs:
            subject = m["Subject"]
            del m["Subject"]
            m["Subject"] = f"Test: {subject}"
    gone, missed = [], []

    def each_one(deliver):
        for m in msgs:
            try:
                deliver(m)
                gone.append(m["To"])
            except (UserError, OSError) as e:
                if not gone and m is msgs[-1]:  # nobody got it, so it's tried again later
                    raise
                missed.append((m["To"], str(e)))
    if method(s) == "google":
        each_one(_send_google)
    else:
        try:
            with smtp() as server:
                _login(server, user, load_password())
                each_one(server.send_message)
        except OSError as e:
            if not gone:
                raise UserError(f"Couldn't reach Gmail: {e}")
    sent_to = ", ".join(gone)
    if test:
        return sent_to
    if not (s.get("report_to") or "").strip():  # the first one sets who they go to; later ones by hand don't change it
        store.save_settings(conn, {"report_to": to})
    if through:  # a progress report: remembered by its date, so each scheduled day goes once
        store.save_settings(conn, {"progress_last_sent": max(s.get("progress_last_sent") or "", through)})
    else:
        store.save_settings(conn, {"report_last_sent": max(s.get("report_last_sent") or "", d["month"])})
    _log(conn, "progress" if through else "month", (period or through) if through else d["month"],
         error="; ".join(f"It didn't go to {who}: {why}" for who, why in missed) or None,
         sent_at=dt.datetime.now().isoformat(timespec="minutes"), sent_to=sent_to, how=how)
    return sent_to


# ---------------------------------------------------------------- automatic sending

def send_day(settings):
    try:
        return min(28, max(1, int(settings.get("auto_send_day") or DEFAULT_DAY)))
    except ValueError:
        return DEFAULT_DAY


def progress_days(settings):
    """Days of the month for "so far this month" reports, e.g. "15,25" -> [15, 25]."""
    days = set()
    for x in str(settings.get("progress_days") or "").replace(" ", "").split(","):
        if x.isdigit() and 1 <= int(x) <= 28:
            days.add(int(x))
    return sorted(days)


def waits(settings):
    """Hold a report until every account's files are in? Otherwise it goes on its day and says which are behind."""
    return settings.get("report_wait") != "0"


# The last time an account's file came in or its site was checked, counting a file with nothing new in it, which leaves no import.
_CHECKED = "COALESCE((SELECT MAX(at) FROM account_checks WHERE account_id = a.id), '') AS checked"


def _last_look(a):
    """"" for an account never fed by files (cash, typed in by hand): it doesn't hold a report up."""
    return max(a["last_import"], a["checked"])[:10] if a["last_import"] else ""


def stale_accounts(conn, since):
    """Accounts fed by bank files not looked at on or after `since` (a date): a progress report waits for them."""
    out = []
    for a in conn.execute(f"""
        SELECT a.name, {_CHECKED}, MAX(COALESCE((SELECT MAX(imported_at) FROM imports WHERE account_id = a.id), ''),
                           COALESCE((SELECT MAX(i.imported_at) FROM transactions t JOIN imports i ON i.id = t.import_id
                                      WHERE t.account_id = a.id), ''),
                           COALESCE((SELECT MAX(last_sync) FROM simplefin_accounts WHERE account_id = a.id), '')) AS last_import
          FROM accounts a WHERE a.closed = 0 AND a.track_spending = 1
         ORDER BY a.sort_order, a.name COLLATE NOCASE"""):
        if _last_look(a) and _last_look(a) < since:
            out.append(a["name"])
    return out


PROGRESS_FRESH_DAYS = 7  # a progress report waits until every account has a file from the last week


def progress_status(conn, today=None):
    """The "so far this month" report: due from each of its days until the next one (if the data isn't fresh by
    then, that one is skipped), once every account has an import from the last week."""
    s = store.get_settings(conn)
    today = today or dt.date.today()
    days = progress_days(s)
    st = {"days": days, "last_sent": s.get("progress_last_sent") or "", "waiting_on": [], "date": None}
    if not days:
        st["state"] = "off"
        return st
    start = s.get("auto_from") or ""  # nothing due on or before this day: they asked to start with the next one
    past = [d for d in days if d <= today.day and today.replace(day=d).isoformat() > start]
    if not past:
        later = [d for d in days if d > today.day]
        next_month = (today.replace(day=1) + dt.timedelta(days=32)).replace(day=days[0])
        st.update(state="scheduled", date=(today.replace(day=later[0]) if later else next_month).isoformat())
        return st
    day = today.replace(day=max(past)).isoformat()
    st["date"] = day
    if st["last_sent"] >= day:
        st["state"] = "sent"
        later = [d for d in days if d > today.day]
        if later:
            st["next"] = today.replace(day=later[0]).isoformat()
        return st
    st["waiting_on"] = stale_accounts(conn, (today - dt.timedelta(days=PROGRESS_FRESH_DAYS)).isoformat())
    st["state"] = "waiting" if st["waiting_on"] and waits(s) else "due" if _has_data(conn, today.strftime("%Y-%m")) else "empty"
    return st


def waiting_on(conn, month):
    """Accounts fed by bank files that aren't complete for `month`: not looked at since it ended, or known only up to
    a day so old that the file must have been an old one (an account can be quiet for a month, not two)."""
    end = store._month_end(month)
    stale = store._month_add(month, -1) + "-01"
    out = []
    for a in conn.execute(f"""
        SELECT a.name, {store.COVERED_THROUGH} AS covered, {_CHECKED},
               MAX(COALESCE((SELECT MAX(imported_at) FROM imports WHERE account_id = a.id), ''),
                   COALESCE((SELECT MAX(i.imported_at) FROM transactions t JOIN imports i ON i.id = t.import_id
                              WHERE t.account_id = a.id), ''),
                   COALESCE((SELECT MAX(last_sync) FROM simplefin_accounts WHERE account_id = a.id), '')) AS last_import
          FROM accounts a
         WHERE a.closed = 0 AND a.track_spending = 1
         ORDER BY a.sort_order, a.name COLLATE NOCASE"""):
        if _last_look(a) and (_last_look(a) <= end or (a["covered"] or "") < stale):
            out.append(a["name"])
    return out


def auto_status(conn, today=None):
    """Where the automatic send stands, for the page and for the scheduled task."""
    s = store.get_settings(conn)
    today = today or dt.date.today()
    month = store._month_add(today.strftime("%Y-%m"), -1)
    day = send_day(s)
    st = {"enabled": s.get("auto_send") == "1", "wait": waits(s), "day": day, "month": month, "label": report.month_label(month),
          "from": s.get("report_from") or "", "connected": connected(s), "method": method(s), "to": s.get("report_to") or "",
          "last_sent": s.get("report_last_sent") or "", "waiting_on": [], "last_run": None}
    try:
        st["last_run"] = json.loads(s.get("auto_send_last_run") or "null")
    except ValueError:
        pass
    st["progress"] = progress_status(conn, today)
    first = (s.get("auto_from") or "")[:7]  # the first month they asked for
    if (s.get("report_last_sent") or "") >= month:
        st["state"] = "sent"
    elif month < first:
        st.update(state="later", first=report.month_label(first))
    elif today.day < day:
        st["state"] = "scheduled"
    else:
        st["waiting_on"] = waiting_on(conn, month)
        st["state"] = "waiting" if st["waiting_on"] and waits(s) else "due" if _has_data(conn, month) else "empty"
    st["history"] = history(conn, st, today)
    return st


def _month_due(settings, month):
    return f"{store._month_add(month, 1)}-{send_day(settings):02d}"


def _log(conn, kind, period, **values):
    """Remember how an emailed report is getting on, for the list on Reports → Emailed report."""
    due = _month_due(store.get_settings(conn), period) if kind == "month" else period
    conn.execute("INSERT OR IGNORE INTO report_log(kind, period, due) VALUES (?,?,?)", (kind, period, due))
    conn.execute(f"UPDATE report_log SET {', '.join(k + '=?' for k in values)} WHERE kind=? AND period=?",
                 (*values.values(), kind, period))
    conn.commit()


def history(conn, st, today=None):
    """Every report that has gone out, didn't, or is coming up, newest first. `st` is auto_status(). Reports sent
    before this was kept are only known from the last one, so older ones than that are left out."""
    s = store.get_settings(conn)
    today = today or dt.date.today()
    now = today.isoformat()
    logged = {(r["kind"], r["period"]): dict(r) for r in conn.execute("SELECT * FROM report_log")}
    out = []

    def add(kind, period, due, passed, current=None):
        """passed: the next one has come due (or its month is over), so this one won't go out any more."""
        r = logged.pop((kind, period), None) or {}
        last = s.get("report_last_sent" if kind == "month" else "progress_last_sent") or ""
        it = {"kind": kind, "period": period, "due": due, "waited": r.get("waited"), "error": r.get("error"),
              "sent_at": r.get("sent_at"), "sent_to": r.get("sent_to"), "how": r.get("how"),
              "label": report.month_label(period[:7]) + (" so far" if kind == "progress" else "")}
        if r.get("sent_at") or period == last or (current or {}).get("state") == "sent":
            it["state"] = "sent"
        elif passed:
            if not r and period < last or not r and not last:
                return  # from before this was kept, or before they turned it on
            it["state"] = "missed"
        elif due > now:
            it["state"] = "scheduled"
        else:
            it["state"] = "failed" if it["error"] and current["state"] == "due" else current["state"]
            if current["state"] == "waiting":
                it["waited"] = ", ".join(current["waiting_on"])
        out.append(it)

    if st["enabled"]:
        first = s.get("auto_from") or ""
        for k in range(-1, 12):
            m = store._month_add(st["month"], -k)
            if m < first[:7] or k < 0 and today.day < st["day"]:  # one coming up is enough
                continue
            add("month", m, _month_due(s, m), k > 0, st if k == 0 else None)
        days = st["progress"]["days"]
        dates = [today.replace(day=d).isoformat() for d in days]
        dates += [f"{store._month_add(now[:7], -k)}-{d:02d}" for k in range(1, 7) for d in days]
        coming = [d for d in dates if d > now] or [f"{store._month_add(now[:7], 1)}-{d:02d}" for d in days[:1]]
        for d in [x for x in dates if x <= now] + coming[:1]:
            if d > first:
                mine = d == st["progress"]["date"]
                add("progress", d, d, d <= now and not mine, st["progress"] if mine else None)
    for kind, period in list(logged):  # sent by hand, or on days no longer picked
        add(kind, period, logged[(kind, period)]["due"], True)
    return sorted(out, key=lambda i: (i["due"] or "", i["kind"]), reverse=True)[:15]


def _has_data(conn, month):
    """Any counted transactions that month? (Not, say, the month before they started using Wealthwright.)"""
    return bool(conn.execute("""SELECT 1 FROM lines l JOIN accounts a ON a.id = l.account_id AND a.track_spending = 1
                                 WHERE l.date BETWEEN ? AND ? LIMIT 1""",
                             (month + "-01", store._month_end(month))).fetchone())


def run_auto(conn, today=None, smtp=_smtp):
    """What the scheduled task runs: send last month's report if it's time, everything's in, and it hasn't gone;
    then the "so far this month" report on its days, once the data is fresh."""
    if not _claim(conn):
        return "already checking"
    try:
        return _run_auto(conn, today, smtp)
    finally:
        store.save_settings(conn, {"auto_send_claim": ""})


def _claim(conn):
    """One check at a time: Windows' and the open app's could otherwise both send the same report."""
    now = dt.datetime.now()
    conn.commit()
    conn.execute("BEGIN IMMEDIATE")
    held = store.get_settings(conn).get("auto_send_claim") or ""
    if held > (now - dt.timedelta(minutes=10)).isoformat():  # (an older one was cut off partway)
        conn.rollback()
        return False
    store.save_settings(conn, {"auto_send_claim": now.isoformat()})
    conn.commit()
    return True


CHECK_EVERY = 30  # minutes
CHECK_FROM = 6    # o'clock: a PC left on overnight doesn't email anyone at midnight


def check_due(conn, now=None, every=CHECK_EVERY):
    """Is it time to look for reports to send? Windows' task and the open app share the last check, so only one does it."""
    now = now or dt.datetime.now()
    s = store.get_settings(conn)
    if s.get("auto_send") != "1" or now.hour < CHECK_FROM:
        return False
    try:
        last = json.loads(s.get("auto_send_last_run") or "null")
        return not last or not dt.timedelta(0) <= now - dt.datetime.fromisoformat(last["at"]) < dt.timedelta(minutes=every)
    except (ValueError, KeyError, TypeError):
        return True


def keep_going(path, stop, first=60, every=300):
    """While the app is open: look for reports to send, starting a minute after it's opened."""
    wait = first
    while not stop.wait(wait):
        wait = every
        try:
            conn = store.connect(path)
            try:
                if check_due(conn):
                    run_auto(conn)
            finally:
                conn.close()
        except Exception as e:  # the page has to keep working whatever happens here
            print(f"Couldn't check for reports to send: {e}")


def _behind(names):
    """What an automatic report says when it went out without waiting for these accounts."""
    return f"Not every account is up to date: {', '.join(names)}. Their latest charges may be missing." if names else ""


def _run_auto(conn, today, smtp):
    today = today or dt.date.today()
    st = auto_status(conn, today)
    if not st["enabled"]:
        result = "off"
    else:
        if simplefin.due(conn) and any(x["state"] in ("waiting", "due") and x["waiting_on"] for x in (st, st["progress"])):  # it may have what's missing
            try:
                simplefin.sync(conn)
                st = auto_status(conn, today)
            except UserError:
                pass  # the Import page shows why; the report keeps waiting
        checked = dt.datetime.now().isoformat(timespec="minutes")
        if st["state"] == "waiting":
            _log(conn, "month", st["month"], waited=", ".join(st["waiting_on"]), checked_at=checked)
        if st["state"] != "due":
            result = st["state"]
        else:
            try:
                result = f"sent to {send(conn, st['month'], _behind(st['waiting_on']), smtp=smtp, how='auto')}"
            except UserError as e:
                result = f"failed: {e}"
                _log(conn, "month", st["month"], error=str(e), checked_at=checked)
        p = progress_status(conn, today)
        if p["state"] == "due":
            try:
                result += f"; {report.month_label(today.strftime('%Y-%m'))} so far sent to " + \
                    send(conn, today.strftime("%Y-%m"), _behind(p["waiting_on"]), smtp=smtp, through=today.isoformat(), how="auto", period=p["date"])
            except UserError as e:
                result += f"; so-far report failed: {e}"
                _log(conn, "progress", p["date"], error=str(e), checked_at=checked)
        elif p["state"] != "off":
            result += f"; so-far report {p['state']}"
            if p["state"] == "waiting":
                _log(conn, "progress", p["date"], waited=", ".join(p["waiting_on"]), checked_at=checked)
    store.save_settings(conn, {"auto_send_last_run": json.dumps({"at": dt.datetime.now().isoformat(timespec="minutes"),
                                                                 "result": result})})
    return result


# ---------------------------------------------------------------- Windows scheduled task

def _task_xml(db_path):
    app = Path(__file__).resolve().parent
    exe = Path(sys.executable)
    quiet = exe.with_name("pythonw.exe")
    exe = quiet if quiet.exists() else exe
    user = f"{os.environ.get('USERDOMAIN', '')}\\{os.environ.get('USERNAME', '')}".lstrip("\\")
    args = f'"{app / "app.py"}" --send-report --db "{db_path}"'
    # Checks every half hour the PC is on, from 6am; after it was off, as soon as it's back. run_auto decides whether to send.
    return f"""<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <RegistrationInfo><Description>Emails the Wealthwright monthly report once last month's bank files are in.</Description></RegistrationInfo>
  <Triggers>
    <CalendarTrigger><Repetition><Interval>PT{CHECK_EVERY}M</Interval><Duration>PT{24 - CHECK_FROM}H</Duration></Repetition><StartBoundary>2026-01-01T{CHECK_FROM:02d}:00:00</StartBoundary><ScheduleByDay><DaysInterval>1</DaysInterval></ScheduleByDay></CalendarTrigger>
  </Triggers>
  <Principals><Principal id="Author"><UserId>{escape(user)}</UserId><LogonType>InteractiveToken</LogonType><RunLevel>LeastPrivilege</RunLevel></Principal></Principals>
  <Settings>
    <StartWhenAvailable>true</StartWhenAvailable>
    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>
    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>
    <RunOnlyIfNetworkAvailable>true</RunOnlyIfNetworkAvailable>
    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>
    <ExecutionTimeLimit>PT10M</ExecutionTimeLimit>
  </Settings>
  <Actions Context="Author"><Exec><Command>{escape(str(exe))}</Command><Arguments>{escape(args)}</Arguments><WorkingDirectory>{escape(str(app))}</WorkingDirectory></Exec></Actions>
</Task>
"""


def _schtasks(*args):
    if os.name != "nt":
        raise UserError("Automatic sending needs Windows.")
    return subprocess.run(["schtasks", *args], capture_output=True, text=True, creationflags=subprocess.CREATE_NO_WINDOW)


def schedule(db_path):
    """Create or refresh the scheduled task, pointing at this copy of the app and this database."""
    fd, path = tempfile.mkstemp(suffix=".xml")
    os.close(fd)
    try:
        Path(path).write_text(_task_xml(db_path), encoding="utf-16")
        r = _schtasks("/Create", "/TN", TASK_NAME, "/XML", path, "/F")
    finally:
        os.unlink(path)
    if r.returncode:
        raise UserError(f"Windows couldn't create the scheduled task: {(r.stderr or r.stdout).strip()}")


def unschedule():
    if os.name == "nt":
        _schtasks("/Delete", "/TN", TASK_NAME, "/F")


def set_auto(conn, enabled, db_path, day=None, progress=None, start=None, wait=None):
    """`start`: "next" begins with the month that's under way, "now" with last month; None leaves it as it was."""
    if enabled:
        s = store.get_settings(conn)
        if not connected(s):
            raise UserError("Set up Gmail sending first.")
        if not (s.get("report_to") or "").strip():
            raise UserError("Add who the report goes to first.")
        schedule(db_path)
    else:
        unschedule()
    data = {"auto_send": "1" if enabled else ""}
    if start is not None:
        data["auto_from"] = store.today() if start == "next" else ""
    if wait is not None:
        data["report_wait"] = "1" if wait else "0"
    if day is not None:
        data["auto_send_day"] = str(send_day({"auto_send_day": day}))
    if progress is not None:
        data["progress_days"] = ",".join(str(d) for d in progress_days({"progress_days": progress}))
    store.save_settings(conn, data)
