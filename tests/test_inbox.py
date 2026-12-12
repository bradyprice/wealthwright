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

print("\n%d failure(s)" % len(fails))
sys.exit(1 if fails else 0)
