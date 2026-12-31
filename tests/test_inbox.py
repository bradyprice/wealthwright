"""Auto-import from a watched folder, against copies of the fixtures in a temporary folder.

Run from anywhere: python tests/test_inbox.py   (never touches the real Downloads folder)
"""
import base64
import os
import shutil
import sys
import tempfile
import time
from pathlib import Path

APP = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).resolve().parent.parent  # the repo root
FIX = Path(__file__).parent / "fixtures"
sys.path.insert(0, str(APP))
import inbox  # noqa: E402
import store  # noqa: E402

tmp = Path(tempfile.mkdtemp())
db, downloads = str(tmp / "t.db"), tmp / "Downloads"
downloads.mkdir()
store.init(db)
c = store.connect(db)
fails = []


def check(label, cond, detail=""):
    print(("PASS " if cond else "FAIL ") + label + (f"  [{detail}]" if detail and not cond else ""))
    if not cond:
        fails.append(label)


def drop(name, text=None, as_name=None):
    target = downloads / (as_name or name)
    if text is None:
        shutil.copy(FIX / name, target)
    else:
        target.write_text(text, encoding="utf-8")
    old = time.time() - 30  # look like a finished download
    os.utime(target, (old, old))
    return target


ids = {n: store.save_account(c, {"name": n, "type": t, "external_id": e}) for n, t, e in [
    ("Chase Sapphire", "credit_card", None), ("Amex Gold", "credit_card", None), ("Ally Savings", "savings", None),
    ("Venmo", "venmo", None), ("Valley CU Checking", "checking", None),
    ("Fidelity Individual", "brokerage", "Z12345678"), ("Fidelity Roth", "retirement", "234567890")]}
store.save_settings(c, {"watch_enabled": "1", "watch_folder": str(downloads)})

for f in ["Chase1234_Activity20261123.CSV", "activity.csv", "transactions.csv", "venmo_statement.csv", "valley_cu.qfx",
          "Portfolio_Positions_Nov-23-2026.csv", "fullview_export.csv"]:
    drop(f)
drop("x", "Employee ID,Name,Hours\n1,A,40\n", as_name="timesheet.csv")  # a work file: must be ignored
(downloads / "notes.txt").write_text("hi")

r = inbox.scan(c)
by = {n["filename"]: n for n in r["new"]}
print({k: (v["status"], v["message"]) for k, v in by.items()})
check("venmo auto-imported", by["venmo_statement.csv"]["status"] == "imported" and by["venmo_statement.csv"]["added"] == 4)
check("fidelity positions auto-imported (balances)", by["Portfolio_Positions_Nov-23-2026.csv"]["status"] == "imported")
check("fidelity balances recorded", c.execute("select count(*) from balances where source='import' and account_id in (?,?)",
                                              (ids["Fidelity Individual"], ids["Fidelity Roth"])).fetchone()[0] == 2)
check("chase waits for first account pick", by["Chase1234_Activity20261123.CSV"]["status"] == "review")
check("qfx waits for first account pick", by["valley_cu.qfx"]["status"] == "review")
check("amex waits", by["activity.csv"]["status"] == "review")
check("ally csv (no account number) goes to the only Ally account", by["transactions.csv"]["status"] == "imported"
      and c.execute("select count(*) from transactions where account_id=?", (ids["Ally Savings"],)).fetchone()[0] > 0,
      by["transactions.csv"])
check("unmapped csv ignored", "fullview_export.csv" not in by and "timesheet.csv" not in by)
check("skipped files not listed", all(i["status"] != "skipped" for i in inbox.items(c)))

# Second scan: nothing new
skipped = c.execute("select count(*) from inbox_files where status='skipped'").fetchone()[0]
check("rescan does nothing", inbox.scan(c)["new"] == [])
check("a running Wealthwright remembers what it skipped", skipped and
      c.execute("select count(*) from inbox_files where status='skipped'").fetchone()[0] == skipped)
inbox._retried = False  # as if Wealthwright had restarted (say, after an update)
inbox.scan(c)
check("a restarted Wealthwright looks at skipped files again, and skips them again",
      c.execute("select count(*) from inbox_files where status='skipped'").fetchone()[0] == skipped
      and c.execute("select min(id) from inbox_files where status='skipped'").fetchone()[0]
      > c.execute("select max(id) from inbox_files where status!='skipped'").fetchone()[0])

# Review the Chase file once (pick the account) -> the account learns last4 1234
item = next(i for i in inbox.items(c) if i["filename"].startswith("Chase"))
payload = inbox.file_payload(c, item["id"])
pv = store.import_preview(c, dict(payload, accounts={"0": ids["Chase Sapphire"]}))
store.import_commit(c, dict(payload, accounts={"0": ids["Chase Sapphire"]}, section=0, selected=[r["i"] for r in pv["sections"][0]["rows"]]))
inbox.set_status(c, item["id"], "imported")
check("chase account learned last4", c.execute("select external_id from accounts where id=?", (ids["Chase Sapphire"],)).fetchone()[0] == "1234")

# Same for the QFX
item = next(i for i in inbox.items(c) if i["filename"] == "valley_cu.qfx")
payload = inbox.file_payload(c, item["id"])
store.import_commit(c, dict(payload, accounts={"0": ids["Valley CU Checking"]}, section=0, selected=[0, 1, 2, 3]))

# Next month's Chase download (overlaps the old one + one new row) imports by itself
new_chase = (FIX / "Chase1234_Activity20261123.CSV").read_text() + "11/22/2026,11/23/2026,TRADER JOES #123,Groceries,Sale,-61.40,\n"
drop("x", new_chase, as_name="Chase1234_Activity20261222.CSV")
new_qfx = (FIX / "valley_cu.qfx").read_text().replace("</BANKTRANLIST>",
    "<STMTTRN><TRNTYPE>DEBIT<DTPOSTED>20261122<TRNAMT>-42.00<FITID>202611220001<NAME>DOMINION ENERGY</STMTTRN>\n</BANKTRANLIST>")
drop("x", new_qfx, as_name="valley_cu (1).qfx")
r = inbox.scan(c)
by = {n["filename"]: n for n in r["new"]}
print({k: (v["status"], v["message"]) for k, v in by.items()})
check("second chase file auto-imports 1 new", by["Chase1234_Activity20261222.CSV"]["status"] == "imported" and by["Chase1234_Activity20261222.CSV"]["added"] == 1)
check("second qfx auto-imports 1 new + balance", by["valley_cu (1).qfx"]["status"] == "imported" and by["valley_cu (1).qfx"]["added"] == 1)

# Same amount as an earlier Chase purchase a day later, different shop: just another purchase, still automatic
lookalike = new_chase + "11/19/2026,11/20/2026,QDOBA 88,Food & Drink,Sale,-14.25,\n"
drop("x", lookalike, as_name="Chase1234_Activity20261223.CSV")
b2 = {n["filename"]: n for n in inbox.scan(c)["new"]}
check("same-file-type lookalike imports by itself", b2["Chase1234_Activity20261223.CSV"]["status"] == "imported"
      and b2["Chase1234_Activity20261223.CSV"]["added"] == 1, b2)
# But one that matches a transaction typed in by hand waits, in case it's the same purchase
store.create_transaction(c, {"account_id": ids["Chase Sapphire"], "date": "2026-11-21", "payee": "Farmers market", "amount": -2000})
drop("x", lookalike + "11/22/2026,11/22/2026,SQ *FARM STAND,Groceries,Sale,-20.00,\n", as_name="Chase1234_Activity20261224.CSV")
b2 = {n["filename"]: n for n in inbox.scan(c)["new"]}
check("lookalike of a hand-typed transaction waits", b2["Chase1234_Activity20261224.CSV"]["status"] == "review", b2)

# A second Ally account (matched by its bank, not its name): the next Ally CSV can't be placed, so it waits
store.save_account(c, {"name": "Joint Checking", "institution": "Ally Bank", "type": "checking"})
drop("x", (FIX / "transactions.csv").read_text() + "2026-11-23,08:00:00,-12.00,Withdrawal,NEW THING\n", as_name="transactions (1).csv")
r = inbox.scan(c)
by = {n["filename"]: n for n in r["new"]}
check("ally csv waits when there are two Ally accounts", by["transactions (1).csv"]["status"] == "review", by)

# Venmo: the first statement taught the account its @username, so a partner's statement isn't put in it
check("venmo account learned its @username",
      c.execute("select external_id from accounts where id=?", (ids["Venmo"],)).fetchone()[0] == "@jsmith")
partner = (FIX / "venmo_statement.csv").read_text().replace("@jsmith", "@kim-smith").replace(",40123", ",50123")
drop("x", partner, as_name="venmo_partner.csv")
by = {n["filename"]: n for n in inbox.scan(c)["new"]}
check("partner's venmo statement waits", by["venmo_partner.csv"]["status"] == "review", by)
kim = store.save_account(c, {"name": "Kim Venmo", "type": "venmo", "external_id": "@Kim-Smith"})
drop("x", partner, as_name="venmo_partner (1).csv")
by = {n["filename"]: n for n in inbox.scan(c)["new"]}
check("partner's venmo statement goes to her account", by["venmo_partner (1).csv"]["status"] == "imported"
      and c.execute("select count(*) from transactions where account_id=?", (kim,)).fetchone()[0] == 4, by)

# Disabled -> no scan
inbox.save_settings(c, {"enabled": False})
drop("venmo_statement.csv", as_name="venmo2.csv")
check("disabled does nothing", inbox.scan(c)["new"] == [])
try:
    inbox.save_settings(c, {"folder": str(tmp / "nope")}); check("bad folder rejected", False)
except store.UserError:
    check("bad folder rejected", True)

# accounts() exposes last import
a = next(a for a in store.accounts(c) if a["id"] == ids["Chase Sapphire"])
check("accounts list has the last file type", a["last_format"] == "chase_card", a)
check("accounts list has last_import", bool(a["last_import"]) and a["last_txn_date"] == "2026-11-22", a)

# A quiet account: a file with nothing new in it still says how far the account is complete
import datetime as dt  # noqa: E402
import importers  # noqa: E402

real_today, today = store.today, dt.date.today()
day = lambda n: (today - dt.timedelta(days=n)).isoformat()  # noqa: E731
acct = lambda i: next(a for a in store.accounts(c) if a["id"] == i)  # noqa: E731
due = lambda i: acct(i)["name"] in store._checklist_hint(c, "downloads", day(0)[:7])["text"]  # noqa: E731
HEAD, MONTHS = (FIX / "venmo_statement.csv").read_text().split("\n")[:3], ["", "January", "February", "March", "April", "May", "June",
                "July", "August", "September", "October", "November", "December"]


def statement(on, ident):  # one payment on a day
    return "\n".join(HEAD + [f",{ident},{on}T10:00:00,Payment,Complete,lunch,J Smith,Alex Rivera,- $5.00,,0,,0,,Venmo balance,,,,,Venmo,,",
                             "," * 17 + "$9.00,$0.00,,$0.00,"])


def name(d):  # the month a day is in
    return f"VenmoStatement_{MONTHS[int(d[5:7])]}_{d[:4]}"


check("a Venmo file name gives its month", importers._venmo_month("VenmoStatement_December_2026 (2).csv") == ("2026-12-01", "2026-12-31")
      and importers._venmo_month("VenmoStatement_Feb_2028.csv") == ("2028-02-01", "2028-02-29")
      and importers._venmo_month("venmo_statement.csv") is None and importers._venmo_month("VenmoStatement_Total_2026.csv") is None)

inbox.save_settings(c, {"enabled": True})
quiet = store.save_account(c, {"name": "Quiet Venmo", "type": "venmo", "external_id": "@quiet"})
HEAD[0] = HEAD[0].replace("@jsmith", "@quiet")
old, first = day(40), today.replace(day=1).isoformat()
drop("x", statement(old, 91), as_name=name(old) + ".csv")
inbox.scan(c)
month_end = importers._venmo_month(name(old) + ".csv")[1]
check("a past month's file reaches the end of that month, not today", acct(quiet)["covered_through"] == month_end
      and acct(quiet)["data_through"] == old, acct(quiet))
check("so the account is due" if month_end < day(7) else "within a week of the month's end it isn't due", due(quiet) == (month_end < day(7)))
drop("x", "\n".join(HEAD + ["," * 17 + "$9.00,$0.00,,$0.00,"]), as_name=name(day(0)) + ".csv")  # this month's: nothing in it
r = inbox.scan(c)["new"]
check("this month's file with nothing in it: complete through today", acct(quiet)["covered_through"] == day(0) and not due(quiet), (r, acct(quiet)["covered_through"]))
n = c.execute("SELECT COUNT(*) FROM imports WHERE account_id=?", (quiet,)).fetchone()[0]
check("and it leaves no empty import in the history", n == 1, n)
seen = acct(quiet)["file_checked"]
check("it remembers when that file was downloaded", seen[:10] in (day(0), day(1)), seen)

# An old file says nothing about now, and one downloaded a while ago reaches only to then
other = store.save_account(c, {"name": "Second Venmo", "type": "venmo", "external_id": "@second"})
HEAD[0] = HEAD[0].replace("@quiet", "@second")
send = lambda text, fname, back=None: (lambda p: store.import_commit(c, dict(p, section=0, selected=[  # noqa: E731
    r["i"] for r in store.import_preview(c, p)["sections"][0]["rows"] if r["status"] == "new"])))(
    {"filename": fname, "content": base64.b64encode(text.encode()).decode()}
    | ({} if back is None else {"downloaded": time.time() - back * 86400}))
send(statement(day(20), 92), name(day(20)) + ".csv", back=15)
through = acct(other)["covered_through"]
check("a file downloaded 15 days ago reaches at most to then", through == min(day(15), importers._venmo_month(name(day(20)) + ".csv")[1]) and due(other), through)
send(statement(day(100), 93), name(day(100)) + ".csv", back=0)
check("an old month downloaded today changes nothing", acct(other)["covered_through"] == through and due(other), acct(other))
c.execute("DELETE FROM account_checks WHERE account_id=?", (other,))
send("\n".join(HEAD), name(day(0)) + ".csv")
check("this month's file without a download date isn't guessed at", acct(other)["covered_through"] == day(20), acct(other))

# "Nothing new", for files that don't say what they cover
store.nothing_new(c, other)
check("Nothing new: up to date from today", not due(other) and acct(other)["covered_through"] == day(0) and acct(other)["you_checked"][:10] == day(0))
store.today = lambda: (today + dt.timedelta(days=8)).isoformat()
check("and due again after a week", due(other))
store.today = real_today
store.undo_nothing_new(c, other)
check("undo puts it back", due(other) and not acct(other)["you_checked"])
try:
    store.nothing_new(c, 99999); check("Nothing new needs an account", False)
except store.UserError:
    check("Nothing new needs an account", True)

# Undoing an import takes back what its file said
last = c.execute("SELECT MAX(id) FROM imports WHERE account_id=?", (quiet,)).fetchone()[0]
store.undo_import(c, last)
check("undoing an import forgets how far it reached", not acct(quiet)["file_checked"], acct(quiet))

# A bank CSV with no balance and nothing new is remembered too (it goes straight past the import)
c.execute("DELETE FROM account_checks")
chase_csv = (FIX / "Chase1234_Activity20261123.CSV").read_text().split("\n")[0] + "\n{0},{0},CORNER SHOP,Shopping,Sale,-4.00,\n".format(
    (today - dt.timedelta(days=9)).strftime("%m/%d/%Y"))
drop("x", chase_csv, as_name="Chase1234_Activity_a.CSV")
inbox.scan(c)
c.execute("DELETE FROM account_checks")
store.create_transaction(c, {"account_id": ids["Chase Sapphire"], "date": day(8), "payee": "Typed in by hand", "amount": -100})
p = drop("x", chase_csv, as_name="Chase1234_Activity_b.CSV")
got = {n["filename"]: n for n in inbox.scan(c)["new"]}[p.name]
a = acct(ids["Chase Sapphire"])
check("a CSV with nothing new counts as a look, only as far as its rows", got["added"] == 0 and got["status"] == "imported"
      and a["file_checked"] and a["covered_through"] == a["data_through"], (got, a))

print("\n%d failure(s)" % len(fails))
sys.exit(1 if fails else 0)
