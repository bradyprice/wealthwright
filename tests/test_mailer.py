"""Sending the report through Gmail and the automatic monthly send, with a fake mail server.

Run: python tests/test_mailer.py   (sends nothing, and doesn't create a scheduled task)
"""
import smtplib
import sys
import tempfile
import datetime as dt
import xml.etree.ElementTree as ET
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import mailer  # noqa: E402
import report  # noqa: E402
import store  # noqa: E402
from store import UserError  # noqa: E402

fails = []


def check(label, cond, detail=""):
    print(("PASS " if cond else "FAIL ") + label + (f"  [{detail}]" if detail and not cond else ""))
    if not cond:
        fails.append(label)


class FakeSMTP:
    sent, good = [], ("us@gmail.com", "abcdabcdabcdabcd")

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def login(self, user, pw):
        if (user, pw) != self.good:
            raise smtplib.SMTPAuthenticationError(535, b"bad")

    def send_message(self, msg):
        FakeSMTP.sent.append(msg)


# Keep the real password store out of most tests.
vault = {}
real_save, real_load, real_delete = mailer.save_password, mailer.load_password, mailer.delete_password
mailer.save_password = lambda u, p: vault.update(pw=p)
mailer.load_password = lambda: vault.get("pw")
mailer.delete_password = lambda: vault.pop("pw", None)
mailer.save_oauth = lambda email, data: vault.update(oauth=data)
mailer.load_oauth = lambda: vault.get("oauth")
mailer.delete_oauth = lambda: vault.pop("oauth", None)
mailer.unschedule = lambda: None

db = str(Path(tempfile.mkdtemp()) / "t.db")
store.init(db)
c = store.connect(db)
chase = store.save_account(c, {"name": "Chase Sapphire", "type": "credit_card"})
store.save_account(c, {"name": "Cash", "type": "cash"})  # never imported: mustn't hold the report up
fid = store.save_account(c, {"name": "Fidelity", "type": "brokerage"})
for acct, when in [(chase, "2026-11-20 09:00"), (fid, "2026-10-01 09:00")]:
    c.execute("INSERT INTO imports(account_id, filename, format, imported_at) VALUES (?,?,?,?)", (acct, "f.csv", "csv", when))
c.commit()
store.create_transaction(c, {"account_id": chase, "date": "2026-11-12", "payee": "Costco", "amount": -8000})

# Connecting Gmail
try:
    mailer.save_account(c, "us@gmail.com", "wrong", smtp=FakeSMTP)
    check("wrong app password is refused", False)
except UserError:
    check("wrong app password is refused", "pw" not in vault and not store.get_settings(c).get("report_from"))
mailer.save_account(c, " us@gmail.com ", "abcd abcd abcd abcd", smtp=FakeSMTP)
check("app password saved without Google's spaces", vault.get("pw") == "abcdabcdabcdabcd")
check("Gmail address saved", store.get_settings(c).get("report_from") == "us@gmail.com")

# Turning auto-send on needs a recipient
mailer.schedule = lambda path: None
try:
    mailer.set_auto(c, True, db, 5)
    check("auto-send needs a recipient", False)
except UserError:
    check("auto-send needs a recipient", True)
store.save_settings(c, {"report_to": "Sam <sam@example.com>", "household": "Lee & Sons"})
mailer.set_auto(c, True, db, 5)

st = mailer.auto_status(c, dt.date(2026, 12, 3))
check("before the send day it's scheduled", st["state"] == "scheduled" and st["month"] == "2026-11", st)
st = mailer.auto_status(c, dt.date(2026, 12, 6))
check("waits on the account with no file since the month ended", st["state"] == "waiting" and st["waiting_on"] == ["Chase Sapphire"], st)
check("waiting run sends nothing", mailer.run_auto(c, dt.date(2026, 12, 6), smtp=FakeSMTP) == "waiting" and not FakeSMTP.sent)

# An old file imported after the month ended doesn't make an account complete
venmo = store.save_account(c, {"name": "Venmo", "type": "venmo"})
c.execute("INSERT INTO imports(account_id, filename, format, imported_at) VALUES (?,?,?,?)", (venmo, "jan.csv", "venmo", "2026-12-05 10:00"))
c.commit()
store.create_transaction(c, {"account_id": venmo, "date": "2026-01-15", "payee": "Pizza", "amount": -2000})
check("an old file imported late still waits", "Venmo" in mailer.waiting_on(c, "2026-11"), mailer.waiting_on(c, "2026-11"))
check("checklist sees the old data", next(a for a in store.accounts(c) if a["id"] == venmo)["data_through"] == "2026-01-15")
store.set_balance(c, venmo, "2026-11-30", 1000, "import")  # November's statement: no payments, but a balance
check("a statement's balance counts as data", "Venmo" not in mailer.waiting_on(c, "2026-11"), mailer.waiting_on(c, "2026-11"))

# A file with nothing new leaves no import, but a report waiting for files counts it (and "Nothing new") as a look
check("in January it waits for December's file", "Venmo" in mailer.waiting_on(c, "2026-12"))
store._note_check(c, venmo, "file", "2026-12-31", "2026-12-31 20:00:00")
check("one downloaded before the month was over isn't enough", "Venmo" in mailer.waiting_on(c, "2026-12"))
store._note_check(c, venmo, "file", "2026-12-31", "2027-01-02 09:00:00")
check("one with nothing new, from after it, is", "Venmo" not in mailer.waiting_on(c, "2026-12"), mailer.waiting_on(c, "2026-12"))
check("and for a so-far report", "Venmo" not in mailer.stale_accounts(c, "2026-12-28") and "Venmo" in mailer.stale_accounts(c, "2027-01-08"))
c.execute("DELETE FROM account_checks")
cash = store.save_account(c, {"name": "Wallet", "type": "cash"})
store._note_check(c, cash, "you", "2026-01-01", "2026-01-01 09:00:00")
check("an account never fed by files still holds nothing up", "Wallet" not in mailer.waiting_on(c, "2026-12") + mailer.stale_accounts(c, "2027-01-08"))
store.delete_account(c, cash) if hasattr(store, "delete_account") else c.execute("DELETE FROM accounts WHERE id=?", (cash,))
c.execute("UPDATE accounts SET closed = 1 WHERE id = ?", (venmo,))
c.commit()

c.execute("INSERT INTO imports(account_id, filename, format, imported_at) VALUES (?,?,?,?)", (chase, "g.csv", "csv", "2026-12-07 10:00"))
c.commit()
res = mailer.run_auto(c, dt.date(2026, 12, 7), smtp=FakeSMTP)
check("sends once every account is in", res.startswith("sent") and len(FakeSMTP.sent) == 1, res)
msg = FakeSMTP.sent[0]
check("email is addressed and from Gmail", "sam@example.com" in msg["To"] and msg["From"] == "us@gmail.com", (msg["To"], msg["From"]))
check("subject names last month", "November 2026" in msg["Subject"], msg["Subject"])
check("email has the report", "Lee &amp; Sons · Monthly report" in msg.get_body(("html",)).get_content())
check("records the month as sent", store.get_settings(c).get("report_last_sent") == "2026-11")
check("never sends the same month twice", mailer.run_auto(c, dt.date(2026, 12, 8), smtp=FakeSMTP) == "sent" and len(FakeSMTP.sent) == 1)

# December has no transactions at all (say, before Wealthwright was in use): nothing to report, so nothing goes out
c.execute("INSERT INTO imports(account_id, filename, format, imported_at) VALUES (?,?,?,?)", (chase, "h.csv", "csv", "2027-01-02 10:00"))
c.commit()
check("a month with no transactions isn't sent", mailer.run_auto(c, dt.date(2027, 1, 6), smtp=FakeSMTP) == "empty"
      and len(FakeSMTP.sent) == 1)

# Sending by hand counts too
FakeSMTP.sent.clear()
store.save_settings(c, {"report_last_sent": "2026-10"})
mailer.send(c, "2026-11", "Big month", smtp=FakeSMTP)
check("Send now marks the month sent", store.get_settings(c).get("report_last_sent") == "2026-11")
check("Send now includes the note", "Big month" in FakeSMTP.sent[0].get_body(("plain",)).get_content())

# "So far this month" reports on the 15th and 25th, once every account has a file from the last week
mailer.set_auto(c, True, db, 5, "25, 15, 40")
check("progress days saved and cleaned", store.get_settings(c)["progress_days"] == "15,25")
p = mailer.progress_status(c, dt.date(2026, 12, 10))
check("before the 15th it's scheduled", p["state"] == "scheduled" and p["date"] == "2026-12-15", p)
store.create_transaction(c, {"account_id": chase, "date": "2026-12-10", "payee": "Target", "amount": -4500})
FakeSMTP.sent.clear()
res = mailer.run_auto(c, dt.date(2026, 12, 15), smtp=FakeSMTP)
check("so-far report goes out on the 15th", len(FakeSMTP.sent) == 1 and "so far" in res
      and FakeSMTP.sent[0]["Subject"].startswith("December so far (through Dec 15)"), (res, [m["Subject"] for m in FakeSMTP.sent]))
html_ = FakeSMTP.sent[0].get_body(("html",)).get_content()
check("so-far email says how many days are left", "So far this month" in html_ and "16 days to go" in html_)
check("so-far report doesn't count as the monthly one", store.get_settings(c)["report_last_sent"] == "2026-11"
      and store.get_settings(c)["progress_last_sent"] == "2026-12-15")
mailer.run_auto(c, dt.date(2026, 12, 15), smtp=FakeSMTP)
mailer.run_auto(c, dt.date(2026, 12, 20), smtp=FakeSMTP)
check("each so-far report goes once", len(FakeSMTP.sent) == 1)
store.save_settings(c, {"report_last_sent": "2026-12"})
p = mailer.progress_status(c, dt.date(2027, 1, 15))
check("stale data: the so-far report waits", p["state"] == "waiting" and p["waiting_on"] == ["Chase Sapphire"], p)
mailer.run_auto(c, dt.date(2027, 1, 15), smtp=FakeSMTP)
check("waiting sends nothing", len(FakeSMTP.sent) == 1)
c.execute("INSERT INTO imports(account_id, filename, format, imported_at) VALUES (?,?,?,?)", (chase, "j.csv", "csv", "2027-01-24 10:00"))
store.create_transaction(c, {"account_id": chase, "date": "2027-01-20", "payee": "Costco", "amount": -9000})
mailer.run_auto(c, dt.date(2027, 1, 25), smtp=FakeSMTP)
check("the 25th goes once the data is in (the 15th is skipped)", len(FakeSMTP.sent) == 2
      and "through Jan 25" in FakeSMTP.sent[1]["Subject"], [m["Subject"] for m in FakeSMTP.sent])
mailer.set_auto(c, True, db, 5, "")
check("no days: no so-far reports", mailer.progress_status(c, dt.date(2027, 2, 15))["state"] == "off")
store.save_settings(c, {"report_last_sent": "2026-11"})

# Turning it on partway through a month: "next" starts with the month under way, so nothing goes out that evening
real_today, store.today = store.today, lambda: "2026-12-20"
store.save_settings(c, {"report_last_sent": "", "progress_last_sent": ""})
mailer.set_auto(c, True, db, 5, "15,25", start="next")
store.today = real_today
st = mailer.auto_status(c, dt.date(2026, 12, 20))
check("starting with the next one holds last month's back", st["state"] == "later" and st["first"] == "December 2026", st)
check("and the so-far day that's just gone", st["progress"]["state"] == "scheduled" and st["progress"]["date"] == "2026-12-25", st["progress"])
sent_before = len(FakeSMTP.sent)
res = mailer.run_auto(c, dt.date(2026, 12, 20), smtp=FakeSMTP)
check("so nothing goes out that evening", len(FakeSMTP.sent) == sent_before, res)
check("the month it started in is due as usual", mailer.auto_status(c, dt.date(2027, 1, 6))["state"] != "later")
mailer.set_auto(c, True, db, 5, "15")
check("other changes leave the start alone", mailer.auto_status(c, dt.date(2026, 12, 20))["state"] == "later")
check("past the last day, the next one is next month's", mailer.progress_status(c, dt.date(2026, 12, 20))["date"] == "2027-01-15")
mailer.set_auto(c, True, db, 5, "", start="now")
check("starting now doesn't", mailer.auto_status(c, dt.date(2026, 12, 20))["state"] != "later")

# A test goes only to the sender, and doesn't count as the month's report
FakeSMTP.sent.clear()
check("a test goes to yourself", mailer.send(c, "2026-11", smtp=FakeSMTP, test=True) == "us@gmail.com"
      and [m["To"] for m in FakeSMTP.sent] == ["us@gmail.com"] and FakeSMTP.sent[0]["Subject"].startswith("Test: "))
check("a test isn't remembered", not store.get_settings(c)["report_last_sent"] and "sam@example.com" in store.get_settings(c)["report_to"])

# A changed password shows up as a failed run, not a crash
store.save_settings(c, {"report_last_sent": "2026-10"})
vault["pw"] = "revoked"
res = mailer.run_auto(c, dt.date(2026, 12, 9), smtp=FakeSMTP)
check("revoked app password is reported", res.startswith("failed") and "failed" in store.get_settings(c)["auto_send_last_run"], res)

mailer.set_auto(c, False, db)
check("turned off, it does nothing", mailer.run_auto(c, dt.date(2026, 12, 9), smtp=FakeSMTP) == "off")

# The list of what was sent and what wasn't
c.execute("DELETE FROM report_log"); c.commit()
store.save_settings(c, {"report_last_sent": "2026-10", "progress_last_sent": "2026-11-25", "auto_from": ""})
mailer.set_auto(c, True, db, 5, "15,25")
hist = lambda day: {i["label"] + (i["due"][7:] if i["kind"] == "progress" else ""): i for i in mailer.auto_status(c, day)["history"]}
real_send, mailer.send = mailer.send, lambda *a, **k: (_ for _ in ()).throw(store.UserError("Gmail said no."))
mailer.run_auto(c, dt.date(2026, 12, 9), smtp=FakeSMTP)
mailer.send = real_send
g = hist(dt.date(2026, 12, 9))
check("history: a failed try says why", g["November 2026"]["state"] == "failed" and g["November 2026"]["error"] == "Gmail said no.", g.get("November 2026"))
check("history: known from the last one sent", g["October 2026"]["state"] == "sent" and not g["October 2026"]["sent_at"]
      and g["November 2026 so far-25"]["state"] == "sent" and "September 2026" not in g and "November 2026 so far-15" not in g, list(g))
check("history: what's coming up, once each", g["December 2026 so far-15"]["state"] == "scheduled" and "December 2026 so far-25" not in g
      and g["December 2026"]["state"] == "scheduled", {k: v["state"] for k, v in g.items()})
g = hist(dt.date(2026, 12, 26))
check("history: one that was passed over wasn't sent", g["December 2026 so far-15"]["state"] == "missed", g["December 2026 so far-15"])
c.execute("DELETE FROM report_log"); c.commit()
mailer._log(c, "progress", "2026-12-15", waited="Chase Sapphire")
g = hist(dt.date(2026, 12, 26))
check("history: and says what it waited for", g["December 2026 so far-15"]["waited"] == "Chase Sapphire")
store.save_settings(c, {"report_to": "sam@example.com"})
FakeSMTP.sent.clear()
real_login, mailer._login = mailer._login, lambda *a: None
mailer.send(c, "2026-12", smtp=FakeSMTP, through="2026-12-26", how="auto", period="2026-12-25")
mailer.send(c, "2026-11", smtp=FakeSMTP, test=True)
g = hist(dt.date(2026, 12, 26))
one = g["December 2026 so far-25"]
check("history: a so-far report sent late is under its day", one["state"] == "sent" and one["sent_to"] == "sam@example.com" and one["how"] == "auto" and one["sent_at"], one)
check("history: a test isn't listed as sent", g["November 2026"]["state"] != "sent", g["November 2026"])
mailer.send(c, "2026-11", smtp=FakeSMTP)
check("history: sent by hand", hist(dt.date(2026, 12, 26))["November 2026"]["how"] == "you")
mailer._login = real_login

# Who they go to: everyone on the list, and sending one by hand to someone else doesn't change it
store.save_settings(c, {"report_to": "sam@example.com, alex@example.com"})
real_login, mailer._login = mailer._login, lambda *a: None
FakeSMTP.sent.clear()
mailer.send(c, "2026-11", to="kit@example.com", smtp=FakeSMTP)
check("sending one by hand leaves the list alone", FakeSMTP.sent[0]["To"] == "kit@example.com"
      and store.get_settings(c)["report_to"] == "sam@example.com, alex@example.com")
mailer.send(c, "2026-11", smtp=FakeSMTP, how="auto")
check("an automatic one goes to everyone on the list", FakeSMTP.sent[1]["To"] == "sam@example.com, alex@example.com", FakeSMTP.sent[1]["To"])

# With the transactions in it, each person gets their own copy
store.save_settings(c, {"report_details": "1"})
FakeSMTP.sent.clear()
res = mailer.send(c, "2026-11", smtp=FakeSMTP, how="auto")
check("each person gets their own copy", [m["To"] for m in FakeSMTP.sent] == ["sam@example.com", "alex@example.com"]
      and res == "sam@example.com, alex@example.com" and all("text/x-amp-html" in [p.get_content_type() for p in m.walk()] for m in FakeSMTP.sent), res)


class HalfSMTP(FakeSMTP):
    bad = ("sam@example.com",)

    def send_message(self, msg):
        if msg["To"] in self.bad:
            raise smtplib.SMTPDataError(550, b"no such person")
        super().send_message(msg)


FakeSMTP.sent.clear()
res = mailer.send(c, "2026-11", smtp=HalfSMTP, how="auto")
row = dict(c.execute("SELECT * FROM report_log WHERE kind = 'month' AND period = '2026-11'").fetchone())
check("if one doesn't go, the others do and the list says who missed it", res == row["sent_to"] == "alex@example.com" and "sam@example.com" in row["error"], row)
HalfSMTP.bad = ("sam@example.com", "alex@example.com")
try:
    mailer.send(c, "2026-11", smtp=HalfSMTP, how="auto")
    check("if none go, it's an error, so it's tried again", False)
except UserError:
    check("if none go, it's an error, so it's tried again", True)
mailer.send(c, "2026-11", smtp=FakeSMTP, how="auto")
check("a later one that goes to everyone clears the error", c.execute("SELECT error FROM report_log WHERE kind = 'month' AND period = '2026-11'").fetchone()[0] is None)
store.save_settings(c, {"report_details": ""})

store.save_settings(c, {"report_to": ""})
mailer.send(c, "2026-11", to="sam@example.com", smtp=FakeSMTP)
check("the first one sets the list", store.get_settings(c)["report_to"] == "sam@example.com")
mailer._login = real_login

# Checking every half hour the PC is on, shared between Windows' task and the open app
at_ = lambda s: store.save_settings(c, {"auto_send_last_run": '{"at": "%s", "result": "waiting"}' % s})
at_("2026-12-20T18:00")
check("check: the first time the PC is on in days", mailer.check_due(c, dt.datetime(2026, 12, 25, 14, 0)))
at_("2026-12-25T13:50")
check("check: not again right away", not mailer.check_due(c, dt.datetime(2026, 12, 25, 14, 0)) and mailer.check_due(c, dt.datetime(2026, 12, 25, 14, 20)))
check("check: not in the middle of the night", not mailer.check_due(c, dt.datetime(2026, 12, 26, 0, 30)) and mailer.check_due(c, dt.datetime(2026, 12, 26, 6, 0)))
at_("2027-03-01T10:00")
check("check: a clock that was wrong doesn't stop it", mailer.check_due(c, dt.datetime(2026, 12, 26, 14, 0)))

# Not waiting for files: it goes on its day with what's there, and says who's behind
store.save_settings(c, {"report_last_sent": "2026-12", "progress_last_sent": "2026-12-25"})
c.execute("DELETE FROM report_log"); c.commit()
real_login, mailer._login = mailer._login, lambda *a: None
FakeSMTP.sent.clear()
day = dt.date(2027, 2, 16)
store.save_settings(c, {"report_last_sent": "2027-01"})
store.create_transaction(c, {"account_id": chase, "date": "2027-02-03", "payee": "Target", "amount": -1200})
check("waiting is on unless turned off", mailer.auto_status(c, day)["wait"] and mailer.progress_status(c, day)["state"] == "waiting")
mailer.set_auto(c, True, db, 5, "15,25", wait=False)
mailer.run_auto(c, day, smtp=FakeSMTP)
body = FakeSMTP.sent[0].get_body(("plain",)).get_content() if FakeSMTP.sent else ""
check("not waiting: it goes the day after its day, and says who's behind", len(FakeSMTP.sent) == 1 and "Not every account is up to date: " in body and "Chase Sapphire" in body, body[:200])
mailer.run_auto(c, day, smtp=FakeSMTP)
check("not waiting: still only once", len(FakeSMTP.sent) == 1)
check("not waiting: nothing brought in for the month, nothing to send", mailer.progress_status(c, dt.date(2027, 3, 15))["state"] == "empty")
mailer.set_auto(c, True, db)
check("other changes leave it as it was", not mailer.auto_status(c, day)["wait"])
mailer.set_auto(c, True, db, wait=True)
mailer._login = real_login
store.save_settings(c, {"auto_send_claim": dt.datetime.now().isoformat()})
check("two checks at once: the second leaves it alone", mailer.run_auto(c, dt.date(2026, 12, 26), smtp=FakeSMTP) == "already checking")
store.save_settings(c, {"auto_send_claim": (dt.datetime.now() - dt.timedelta(hours=1)).isoformat()})
check("a check that was cut off doesn't block the next", mailer.run_auto(c, dt.date(2026, 12, 26), smtp=FakeSMTP) != "already checking"
      and not store.get_settings(c)["auto_send_claim"])
mailer.set_auto(c, False, db)
check("check: not when it's off", not mailer.check_due(c, dt.datetime(2026, 12, 26, 10, 0)))

# The .eml draft is unchanged
check(".eml draft is still marked unsent", b"X-Unsent: 1" in report.eml(report.data(c, "2026-11"), "a@b.com"))

# Scheduled task definition
xml = mailer._task_xml(r"C:\Some Folder\finance.db")
root = ET.fromstring(xml.split("?>", 1)[1])
ns = {"t": "http://schemas.microsoft.com/windows/2004/02/mit/task"}
args = root.find(".//t:Arguments", ns).text
check("task runs --send-report on this database", "--send-report" in args and r'"C:\Some Folder\finance.db"' in args, args)
check("task looks every half hour from 6am", (root.find(".//t:Interval", ns).text, root.find(".//t:Duration", ns).text, root.find(".//t:StartBoundary", ns).text[11:]) == ("PT30M", "PT18H", "06:00:00"))
check("task catches up after the PC was off", root.find(".//t:StartWhenAvailable", ns).text == "true")

# Google sign-in, against a fake Google
import base64  # noqa: E402
import json  # noqa: E402
import urllib.parse  # noqa: E402

CID = "123-abc.apps.googleusercontent.com"
calls = []
google = {"refresh_ok": True, "scope": "openid https://www.googleapis.com/auth/userinfo.email https://www.googleapis.com/auth/gmail.send"}


def fake_post(url, data):
    calls.append((url, data))
    if url == mailer.TOKEN_URL and data.get("grant_type") == "authorization_code":
        claims = base64.urlsafe_b64encode(json.dumps({"email": "alex@gmail.com"}).encode()).decode().rstrip("=")
        return {"access_token": "at1", "refresh_token": "rt1", "scope": google["scope"], "id_token": f"x.{claims}.y"}
    if url == mailer.TOKEN_URL and data.get("grant_type") == "refresh_token":
        if not google["refresh_ok"]:
            raise mailer.GoogleError(400, {"error": "invalid_grant", "error_description": "Token has been expired or revoked."})
        return {"access_token": "at2"}
    if url == mailer.SEND_URL:
        return {"id": "m1"}
    if url == mailer.REVOKE_URL:
        return {}
    raise AssertionError(url)


mailer._post = fake_post
for bad in ("nope", ""):
    try:
        mailer.parse_client(bad, "s")
        check(f"rejects client id {bad!r}", False)
    except UserError:
        check(f"rejects client id {bad!r}", True)
check("accepts the downloaded JSON", mailer.parse_client(json.dumps({"installed": {"client_id": CID, "client_secret": "sec"}}))
      == (CID, "sec"))

url = mailer.start_google(CID, "sec", "http://127.0.0.1:8765/api/oauth/callback")
qs = dict(urllib.parse.parse_qsl(urllib.parse.urlparse(url).query))
check("sign-in asks only to send mail, with PKCE and offline access",
      "gmail.send" in qs["scope"] and "readonly" not in qs["scope"] and qs["code_challenge_method"] == "S256"
      and qs["access_type"] == "offline" and qs["redirect_uri"].startswith("http://127.0.0.1:"), qs)
try:
    mailer.finish_google(c, {"state": "forged", "code": "x"})
    check("refuses a sign-in it didn't start", False)
except UserError:
    check("refuses a sign-in it didn't start", True)

url = mailer.start_google(CID, "sec", "http://127.0.0.1:8765/api/oauth/callback")
state = dict(urllib.parse.parse_qsl(urllib.parse.urlparse(url).query))["state"]
try:
    mailer.finish_google(c, {"state": state, "error": "access_denied"})
    check("cancelled sign-in is reported", False)
except UserError as e:
    check("cancelled sign-in is reported", "cancelled" in str(e), e)

url = mailer.start_google(CID, "sec", "http://127.0.0.1:8765/api/oauth/callback")
state = dict(urllib.parse.parse_qsl(urllib.parse.urlparse(url).query))["state"]
vault["pw"] = "old app password"
email = mailer.finish_google(c, {"state": state, "code": "abc"})
s = store.get_settings(c)
check("sign-in saves the address and switches to Google", email == "alex@gmail.com" and s["report_from"] == email
      and s["mail_method"] == "google", s)
check("refresh token saved, old app password dropped", vault.get("oauth", {}).get("refresh_token") == "rt1" and "pw" not in vault)
check("token request sent the PKCE verifier", calls[-1][1].get("code_verifier"))

calls.clear()
store.save_settings(c, {"report_last_sent": "2026-10"})
mailer.send(c, "2026-11", "Hi")
sent = [d for u, d in calls if u == mailer.SEND_URL]
check("sends through the Gmail API with a fresh token", len(sent) == 1 and sent[0]["headers"]["Authorization"] == "Bearer at2")
raw = base64.urlsafe_b64decode(json.loads(sent[0]["__json__"])["raw"])
check("Gmail API message is addressed, from the signed-in address", b"sam@example.com" in raw and b"From: alex@gmail.com" in raw)

google["refresh_ok"] = False
try:
    mailer.send(c, "2026-11")
    check("expired sign-in says to sign in again", False)
except UserError as e:
    check("expired sign-in says to sign in again", "Sign in with Google again" in str(e), e)

calls.clear()
mailer.remove_account(c)
check("disconnect cancels at Google and forgets everything", any(u == mailer.REVOKE_URL for u, _ in calls)
      and "oauth" not in vault and not store.get_settings(c).get("report_from"))

# Windows Credential Manager round trip, under a test name
if sys.platform == "win32":
    mailer.OAUTH_TARGET = "Wealthwright test sign-in (safe to delete)"
    mailer._cred_save(mailer.OAUTH_TARGET, "t@example.com", json.dumps({"refresh_token": "1//" + "x" * 200}))
    check("Credential Manager holds a sign-in", json.loads(mailer._cred_load(mailer.OAUTH_TARGET))["refresh_token"].startswith("1//"))
    mailer._cred_delete(mailer.OAUTH_TARGET)
    check("Credential Manager forgets a sign-in", mailer._cred_load(mailer.OAUTH_TARGET) is None)
    mailer.CRED_TARGET = "Wealthwright test credential (safe to delete)"
    real_save("test@example.com", "secret pw")
    check("Credential Manager saves and reads back", real_load() == "secret pw")
    real_delete()
    check("Credential Manager deletes", real_load() is None)

print(f"\n{len(fails)} failure(s)")
sys.exit(1 if fails else 0)
