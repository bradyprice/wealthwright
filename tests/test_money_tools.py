"""Recurring charges, the forecast, the Review list, tags, reports, statement checks and moving from another app,
all on made-up data (the demo household, and small files written here).

Run from anywhere: python tests/test_money_tools.py
"""
import base64
import datetime as dt
import io
import sqlite3
import sys
import tempfile
import zipfile
from pathlib import Path

APP = Path(__file__).resolve().parent.parent
FIX = Path(__file__).resolve().parent / "fixtures"
sys.path.insert(0, str(APP))
import demo  # noqa: E402
import importers  # noqa: E402
import insights  # noqa: E402
import store  # noqa: E402

tmp = Path(tempfile.mkdtemp())
fails = []


def check(label, cond, detail=""):
    print(("PASS " if cond else "FAIL ") + label + (f"  [{detail}]" if detail and not cond else ""))
    if not cond:
        fails.append(label)


def expect_error(label, fn):
    try:
        fn()
    except store.UserError:
        check(label, True)
    else:
        check(label, False, "no error")


# ================================================================ the demo household
dc = store.connect(demo.build(tmp / "demo.db"))
today = dt.date.today()

found = insights.find(dc)
items = {i["name"]: i for i in found["items"]}
check("recurring: finds the demo's bills, yearly charges, income and transfers", len(items) >= 20, len(items))
check("recurring: a monthly subscription", items.get("TuneCrate Family", {}).get("cadence") == "month")
check("recurring: a yearly membership", items.get("Bright Owl Plus membership", {}).get("group") == "yearly")
check("recurring: the vehicle registration is yearly", items.get("State Vehicle Registration", {}).get("cadence") == "year")
check("recurring: a paycheck every 2 weeks", items.get("Brightside Design Payroll", {}).get("cadence") == "2weeks")
check("recurring: a paycheck twice a month, on its two days",
      items.get("Cedar Valley Schools Payroll", {}).get("days") == [15, 28], items.get("Cedar Valley Schools Payroll", {}).get("days"))
check("recurring: income is grouped as income", items.get("Cedar Valley Schools Payroll", {}).get("group") == "income")
check("recurring: the savings transfer is a transfer", items.get("Transfer to High-Yield Savings", {}).get("group") == "transfer")
check("recurring: the other side of a transfer isn't listed", "Transfer from Everyday Checking" not in items)
check("recurring: shops aren't recurring", "Green Basket Market" not in items and "Everything Depot" not in items)
stream = items.get("StreamNest", {})
check("recurring: a price rise is noticed", stream.get("change") and stream["change"]["from"] == -1599 and stream["change"]["to"] == -1799, stream.get("change"))
check("recurring: a new subscription is new", items.get("PixelPlay Games", {}).get("new") is True)
check("recurring: an old one isn't new", items.get("TuneCrate Family", {}).get("new") is False)
check("recurring: the power bill varies", items.get("Valley Power & Water", {}).get("varies") is True)
check("recurring: next dates are after the last ones", all(i["next"] > i["last"] for i in found["items"]))

key = items["Harbor Daily News"]["key"]
insights.mark(dc, key, "not")
after = insights.find(dc)
check("not recurring: left out", "Harbor Daily News" not in {i["name"] for i in after["items"]})
check("not recurring: listed to put back", [r["name"] for r in after["ignored"]] == ["Harbor Daily News"], after["ignored"])
insights.mark(dc, key, None)
check("put back: listed again", "Harbor Daily News" in {i["name"] for i in insights.find(dc)["items"]})
expect_error("mark: unknown choice refused", lambda: insights.mark(dc, key, "maybe"))

once = dc.execute("SELECT id FROM transactions WHERE payee='Juniper Lane'").fetchone()[0]
insights.mark_transaction(dc, once, "month")
jl = {i["name"]: i for i in insights.find(dc)["items"]}.get("Juniper Lane")
check("Repeats…: a one-off you say is monthly is listed", jl and jl["cadence"] == "month" and jl["kept"], jl)

f = insights.forecast(dc)
check("forecast: checking first", f["accounts"][0]["name"] == "Everyday Checking", f["accounts"])
check("forecast: starts from a balance", f["start"] is not None)
check("forecast: warns below $1,500 unless you say", f["floor"] == 150000)
mortgage = [e for e in f["events"] if e["name"] == "Harborlight Mortgage"]
check("forecast: the mortgage comes every month", len(mortgage) == 3 and all(e["amount"] == -198500 for e in mortgage), mortgage)
check("forecast: only the next 90 days", all(today.isoformat() < e["date"] <= (today + dt.timedelta(days=90)).isoformat() for e in f["events"]))
check("forecast: only this account's charges", not any(e["name"] == "TuneCrate Family" for e in f["events"]))
power = [e for e in f["events"] if e["name"] == "Valley Power & Water"]
check("forecast: a bill that varies is a guess", power and all(e["guess"] for e in power), power)
store.save_settings(dc, {"forecast_account": str(f["accounts"][1]["id"]), "forecast_floor": "50000"})
f2 = insights.forecast(dc)
check("forecast: the account and warning you chose", f2["account_id"] == f["accounts"][1]["id"] and f2["floor"] == 50000)

rv = insights.review(dc)
by = {(i["kind"], i.get("payee") or i["recurring"]["name"]): i for i in rv["items"]}
hammer = by.get(("large", "Hammer & Hue Hardware"))
check("review: a large one-off", hammer and hammer["over"] and hammer["unusual"], hammer)
check("review: a new subscription", ("new", "PixelPlay Games") in by)
check("review: a price change", ("change", "StreamNest") in by)
check("review: recurring charges aren't 'large'", ("large", "Harborlight Mortgage") not in by)
check("review: transfers aren't 'large'", not any(k[1] == "Rewards Visa Payment" for k in by))
check("review: everything is open", rv["open"] == len(rv["items"]))
insights.set_seen(dc, hammer["id"])
rv2 = insights.review(dc)
check("review: looked at is no longer open", rv2["open"] == rv["open"] - 1 and
      next(i for i in rv2["items"] if i["id"] == hammer["id"])["reviewed_at"])
insights.set_seen(dc, hammer["id"], False)
check("review: move back", insights.review(dc)["open"] == rv["open"])
insights.save_review_settings(dc, {"review_large": 200000})
rv3 = insights.review(dc)
check("review: a higher limit leaves only the unusual", ("large", "Hammer & Hue Hardware") in {(i["kind"], i.get("payee")) for i in rv3["items"]}
      and not any(i["kind"] == "large" and not i["unusual"] for i in rv3["items"]))
expect_error("review: a limit must be a number", lambda: insights.save_review_settings(dc, {"review_large": "lots"}))

start = f"{today.year}-01-01"
rep = insights.period_report(dc, start, today.isoformat())
check("report: left over = in − spent − saved", rep["left"] == rep["money_in"] - rep["spent"] - rep["saved"])
invest = -dc.execute("""SELECT SUM(l.amount) FROM lines l JOIN categories c ON c.id = l.category_id
                         WHERE c.name='Investing' AND l.date BETWEEN ? AND ?""", (start, today.isoformat())).fetchone()[0]
check("report: savings categories are saved, not spent", rep["saved"] == invest, (rep["saved"], invest))
check("report: spending rows add up", sum(r["amount"] for r in rep["spending"]) == rep["spent"])
check("report: income rows add up", sum(r["amount"] for r in rep["income"]) == rep["money_in"])
check("report: compares with the days before", rep["prev_end"] == (dt.date.fromisoformat(start) - dt.timedelta(days=1)).isoformat())
check("report: Giving counts for taxes", any(t["label"].startswith("Giving") and t["amount"] > 0 for t in rep["tax"]), rep["tax"])
check("report: a tax tag counts for taxes", any(t.get("tag") == "HSA" for t in rep["tax"]))
check("report: totals by tag", any(g["name"] == "Deck project" for g in rep["tags"]))
rep_swap = insights.period_report(dc, today.isoformat(), start)
check("report: dates the wrong way round are swapped", rep_swap["start"] == start)
csv_text = insights.report_csv(dc, start, today.isoformat())
check("report CSV: a header and the totals", csv_text.startswith("section,name,amount") and "totals,Money in," in csv_text)
expect_error("report: a bad date is refused", lambda: insights.period_report(dc, "soon", "later"))

checks = {a["account"]: a for a in insights.statement_checks(dc)}
visa = checks["Rewards Visa"]["latest"]
check("statements: checking agrees", checks["Everyday Checking"]["latest"]["agrees"])
check("statements: the Visa with a missing week doesn't", not visa["agrees"] and visa["difference"] > 0, visa["difference"])
check("statements: the gap is found", visa["gap"] and visa["gap"]["days"] >= 5, visa["gap"])
check("statements: no statement yet", checks["Travel Card"]["latest"] is None)
travel = checks["Travel Card"]["account_id"]
s0, s1 = (today - dt.timedelta(days=60)).isoformat(), (today - dt.timedelta(days=30)).isoformat()
flow = dc.execute("SELECT COALESCE(SUM(amount), 0) FROM transactions WHERE account_id=? AND original_date BETWEEN ? AND ?",
                  (travel, s0, s1)).fetchone()[0]
ok = insights.save_statement(dc, {"account_id": travel, "start_date": s0, "end_date": s1, "opening": 50000, "closing": 50000 - flow})
check("statements: a card's typed statement agrees (owed goes up with charges)", ok["agrees"], ok)
off = insights.save_statement(dc, {"account_id": travel, "start_date": s0, "end_date": s1, "opening": 50000, "closing": 50000 - flow + 1234})
check("statements: the same dates replace it", dc.execute("SELECT COUNT(*) FROM statements WHERE account_id=?", (travel,)).fetchone()[0] == 1)
check("statements: off by $12.34", off["difference"] == 1234 and not off["agrees"])
insights.delete_statement(dc, off["id"])
check("statements: removed", not insights.statements_for(dc, travel))
expect_error("statements: both balances needed", lambda: insights.save_statement(dc, {"account_id": travel, "start_date": s0, "end_date": s1, "opening": 1}))
expect_error("statements: start before end", lambda: insights.save_statement(dc, {"account_id": travel, "start_date": s1, "end_date": s0, "opening": 1, "closing": 1}))

# ---- tags
t1, t2 = [r[0] for r in dc.execute("SELECT id FROM transactions WHERE payee='Green Basket Market' ORDER BY id LIMIT 2")]
store.set_tags(dc, t1, ["  Block   party ", "block party", "Picnic,"])
dc.commit()
check("tags: tidied and not doubled", store.transactions(dc, {"q": "", "limit": "5", "tag": "block party", "start": "", "end": ""})["transactions"][0]["tags"]
      == ["Block party", "Picnic"])
check("tags: one with a comma is cleaned", any(t["name"] == "Picnic" for t in store.tag_list(dc)))
store.update_transaction(dc, t1, {"tags": ["Picnic"]})
check("tags: replaced", store.transactions(dc, {"tag": "Picnic"})["transactions"][0]["tags"] == ["Picnic"])
check("tags: an unused tag goes away", not any(t["name"] == "Block party" for t in store.tag_list(dc)))
n = store.bulk_update(dc, [t1, t2], {"add_tag": "Picnic"})
check("tags: added to several (once each)", n == 1 and len(store.transactions(dc, {"tag": "Picnic"})["transactions"]) == 2, n)
check("tags: search finds a tag", store.transactions(dc, {"q": "picnic"})["totals"]["count"] == 2)
store.bulk_update(dc, [t1, t2], {"remove_tag": "picnic"})
check("tags: taken off", store.transactions(dc, {"tag": "Picnic"})["totals"]["count"] == 0)
exp = store.export_csv(dc, {"tag": "Deck project"})
lines = exp.strip().splitlines()
check("export: a tags column", lines[0].endswith(",tags"))
check("export: only the filtered ones", len(lines) - 1 == store.transactions(dc, {"tag": "Deck project"})["totals"]["count"], len(lines))
health = dc.execute("SELECT id FROM categories WHERE name='Health & Medical'").fetchone()[0]
rid = store.save_rule(dc, {"match_text": "LAKESIDE PEDIATRICS", "category_id": health, "tag": "Kids doctor"})
tagged = store.tag_rule_matches(dc, rid)
check("rule tag: given to past matches", tagged > 0 and tagged == store.transactions(dc, {"tag": "Kids doctor"})["totals"]["count"], tagged)
rid2 = store.save_rule(dc, {"match_text": "PINEWOOD BOWLING", "tag": "Fun"})
check("rule: a tag alone is enough", bool(rid2))
dc.close()

# ================================================================ moving from another app
c = store.connect(str(tmp / "apps.db"))
store.init(str(tmp / "apps.db"))
c = store.connect(str(tmp / "apps.db"))
checking = store.save_account(c, {"name": "Everyday Checking", "type": "checking", "external_id": "4410"})
visa_id = store.save_account(c, {"name": "Rewards Visa", "type": "credit_card", "external_id": "1907"})
cat = {r["name"]: r["id"] for r in c.execute("SELECT id, name FROM categories")}


def payload(name, text, **kw):
    raw = text if isinstance(text, bytes) else text.encode()
    return {"filename": name, "content": base64.b64encode(raw).decode(), **kw}


def run(name, text, **kw):
    pv = store.import_preview(c, payload(name, text, **kw))
    s = pv["sections"][0]
    res = store.import_commit(c, payload(name, text, section=0, selected=[r["i"] for r in s["rows"] if r["status"] != "duplicate"], **kw))
    return pv, s, res


# A charge already in from the bank's own file: the app's copy of it is the same charge.
bank = c.execute("INSERT INTO imports(account_id, filename, format) VALUES (?, 'visa.qfx', 'ofx')", (visa_id,)).lastrowid
c.execute("""INSERT INTO transactions(account_id, date, original_date, payee, original_description, amount, dedupe_key, import_id)
             VALUES (?, '2024-03-02', '2024-03-02', 'GREEN BASKET 22', 'GREEN BASKET 22', -5410, 'x', ?)""", (visa_id, bank))
store.save_rule(c, {"match_text": "MORNING BELL", "category_id": cat["Shopping"], "tag": "Coffee"})
c.commit()

MONARCH = """Date,Merchant,Category,Account,Original Statement,Notes,Amount,Tags
2024-03-02,Green Basket Market,Groceries,Summit Visa (...1907),GREEN BASKET 22,,-54.10,
2024-03-03,Morning Bell Coffee,Coffee Shops,Summit Visa (...1907),MORNING BELL,,-6.25,Work trip
2024-03-04,Brightside Design,Paychecks,Summit CU Checking (...4410),BRIGHTSIDE PAYROLL,,2480.00,
2024-03-05,Pawsome Pets,Pets,Old Store Card (...5120),PAWSOME PETS,new leash,-22.00,"Pets, Dog"
2024-03-06,Summit Visa,Credit Card Payment,Summit CU Checking (...4410),VISA PMT,,-500.00,
"""
pv, s, res = run("monarch-transactions.csv", MONARCH)
check("Monarch: recognised", pv["format"] == "monarch", pv["format"])
check("Monarch: accounts matched by last 4", s["account_names"]["Summit Visa (...1907)"] == visa_id and s["account_names"]["Summit CU Checking (...4410)"] == checking, s["account_names"])
check("Monarch: an unknown account is new", s["account_names"]["Old Store Card (...5120)"] == "new")
cn = s["category_names"]
check("Monarch: same-name category", cn["Groceries"] == {"id": cat["Groceries"], "how": "same", "count": 1}, cn["Groceries"])
check("Monarch: guesses", cn["Coffee Shops"]["id"] == cat["Dining Out"] and cn["Paychecks"]["id"] == cat["Paycheck"]
      and cn["Credit Card Payment"]["id"] == cat["Transfer"] and cn["Coffee Shops"]["how"] == "guess", cn)
check("Monarch: nothing like it is new", cn["Pets"]["how"] == "new")
rows = {r["payee"]: r for r in s["rows"]}
check("Monarch: the charge already in from the bank is skipped", rows["Green Basket Market"]["status"] == "duplicate" and rows["Green Basket Market"]["twin"])
check("Monarch: your rules come first", rows["Morning Bell Coffee"]["category_id"] == cat["Shopping"])
check("Monarch: imported", res["added"] == 4, res)
old = c.execute("SELECT name, external_id FROM accounts WHERE external_id='5120'").fetchone()
check("Monarch: a new account keeps its last 4 apart from its name", old and old["name"] == "Old Store Card", dict(old) if old else None)
pets = store.transactions(c, {"q": "Pawsome"})["transactions"][0]
check("Monarch: notes and tags come along", pets["notes"] == "new leash" and pets["tags"] == ["Dog", "Pets"], pets)
coffee = store.transactions(c, {"q": "Morning Bell"})["transactions"][0]
check("Monarch: a rule's tag and the file's", coffee["tags"] == ["Coffee", "Work trip"], coffee["tags"])
check("Monarch: a new category for Pets", c.execute("SELECT 1 FROM categories WHERE name='Pets'").fetchone() is not None)
pv2 = store.import_preview(c, payload("monarch-transactions.csv", MONARCH))
check("Monarch: importing again adds nothing", pv2["sections"][0]["counts"] == {"duplicate": 5}, pv2["sections"][0]["counts"])
pv3 = store.import_preview(c, payload("m.csv", MONARCH.replace("Coffee Shops", "Cafés"), category_map={"Cafés": str(cat["Gifts"]), "Pets": "new"}))
check("Monarch: your choice of category", pv3["sections"][0]["category_names"]["Cafés"] == {"id": cat["Gifts"], "how": "chosen", "count": 1})

YNAB = '''"Account","Flag","Date","Payee","Category Group/Category","Category Group","Category","Memo","Outflow","Inflow","Cleared"
"Everyday Checking","Red","03/10/2024","Corner Fuel","Transportation: Gas","Transportation","Gas","","$41.20","$0.00","Cleared"
"Everyday Checking","","03/11/2024","Brightside Design","Inflow: Ready to Assign","Inflow","Ready to Assign","","$0.00","$2,480.00","Cleared"
"Everyday Checking","","03/12/2024","Transfer : Rewards Visa","","","","card","$300.00","$0.00","Cleared"
'''
pv, s, res = run("Budget - Register.csv", YNAB)
r = {x["payee"]: x for x in s["rows"]}
check("YNAB: recognised", pv["format"] == "ynab", pv["format"])
check("YNAB: outflow is money out", r["Corner Fuel"]["amount"] == -4120 and r["Corner Fuel"]["category_id"] == cat["Gas & Fuel"], r["Corner Fuel"])
check("YNAB: Ready to Assign is income", r["Brightside Design"]["amount"] == 248000 and r["Brightside Design"]["category"] == "Income")
check("YNAB: a transfer", r["Transfer : Rewards Visa"]["category_id"] == cat["Transfer"])
check("YNAB: the account matched by name", s["account_names"] == {"Everyday Checking": checking})
check("YNAB: a flag becomes a tag", store.transactions(c, {"tag": "Red flag"})["totals"]["count"] == 1)
buf = io.BytesIO()
with zipfile.ZipFile(buf, "w") as z:
    z.writestr("My Plan as of 2024-03-31 - Plan.csv", "Month,Category Group/Category\n")
    z.writestr("My Plan as of 2024-03-31 - Register.csv", YNAB)
zpv = store.import_preview(c, payload("My Plan.zip", buf.getvalue()))
check("YNAB zip: the register inside is read", zpv["format"] == "ynab" and zpv["sections"][0]["counts"] == {"duplicate": 3}, zpv["sections"][0]["counts"])
bad = importers.parse("x.zip", b"PK\x03\x04not really a zip")
check("zip: a broken one says so", bad["sections"] == [] and bad["warnings"], bad["warnings"])

MINT = '''"Date","Description","Original Description","Amount","Transaction Type","Category","Account Name","Labels","Notes"
"3/14/2024","Luna Taqueria","LUNA TAQUERIA 4","23.50","debit","Restaurants","Rewards Visa","Date night",""
"3/15/2024","Refund","SHOP REFUND","10.00","credit","Shopping","Rewards Visa","",""
'''
pv, s, res = run("transactions.csv", MINT)
r = {x["payee"]: x for x in s["rows"]}
check("Mint: recognised", pv["format"] == "mint", pv["format"])
check("Mint: debit is money out, credit money in", r["Luna Taqueria"]["amount"] == -2350 and r["Refund"]["amount"] == 1000)
check("Mint: the bank's own words kept", r["Luna Taqueria"]["description"] == "LUNA TAQUERIA 4")

COPILOT = """date,name,amount,status,category,parent category,excluded,tags,type,account,account mask,note,recurring
2024-03-20,Pebble Mobile,82.00,posted,Phone,Bills,false,,regular,Rewards Visa,1907,,Pebble
2024-03-21,Fern & Finch,40.00,posted,Shopping,,true,,regular,Rewards Visa,1907,gift,
2024-03-22,Brightside Design,2480.00,posted,Paycheck,,false,,income,Everyday Checking,4410,,
2024-03-23,Pending thing,9.00,pending,Shopping,,false,,regular,Rewards Visa,1907,,
"""
pv, s, res = run("copilot.csv", COPILOT)
r = {x["payee"]: x for x in s["rows"]}
check("Copilot: recognised", pv["format"] == "copilot", pv["format"])
check("Copilot: spending listed as positive is turned around", r["Pebble Mobile"]["amount"] == -8200 and pv["warnings"], pv["warnings"])
check("Copilot: income stays money in", r["Brightside Design"]["amount"] == 248000)
check("Copilot: excluded ones are hidden", r["Fern & Finch"]["hidden"] is True)
check("Copilot: pending ones are left out", "Pending thing" not in r)
check("Copilot: accounts matched by the mask", s["account_names"]["Rewards Visa (…1907)"] == visa_id, s["account_names"])

EMPOWER = """Date,Account,Description,Category,Tags,Amount
2024-03-25,Rewards Visa - Ending in 1907,Starlight Cinema,Entertainment,Date night,-30.00
2024-03-26,Everyday Checking - Ending in 4410,Interest,Interest,,1.25
"""
pv, s, res = run("Transactions.csv", EMPOWER)
check("Empower: recognised", pv["format"] == "empower", pv["format"])
check("Empower: signs as they are", {x["payee"]: x["amount"] for x in s["rows"]} == {"Starlight Cinema": -3000, "Interest": 125})
check("Empower: accounts by last 4", set(s["account_names"].values()) == {visa_id, checking}, s["account_names"])

QIF = """!Account
NEveryday Checking
TBank
^
!Type:Bank
D3/27'24
T-1,985.00
PHarborlight Mortgage
LHousing:Mortgage
^
D03/28/2024
T-200.00
PTo savings
L[High-Yield Savings]
MMonthly
^
D3/29'24
^
!Type:Memorized
T-5.00
PIgnored
^
"""
qp = importers.parse("export.qif", QIF.encode())
check("QIF: recognised", qp["format"] == "qif")
qr = qp["sections"][0]["rows"]
check("QIF: two transactions", len(qr) == 2, qr)
check("QIF: date, amount, payee, account", qr[0]["date"] == "2024-03-27" and qr[0]["amount"] == -198500 and qr[0]["account_name"] == "Everyday Checking", qr[0])
check("QIF: the sub-category", qr[0]["category_name"] == "Mortgage")
check("QIF: [Account] is a transfer", qr[1]["category_name"] == "Transfer" and qr[1]["notes"] == "Monthly")
check("QIF: one with no amount is counted out loud", any("left out" in w for w in qp["warnings"]))
check("QIF: guessed to Rent / Mortgage", store.import_preview(c, payload("export.qif", QIF))["sections"][0]["category_names"]["Mortgage"]["id"] == cat["Rent / Mortgage"])

generic = store.import_preview(c, payload("fullview_export.csv", (FIX / "fullview_export.csv").read_bytes()))
check("a plain CSV still maps columns, with no guesses", generic["format"] == "mapped" and generic["sections"][0]["category_names"] == {})

# ---- statement PDFs bring their balances
chase = importers.parse("20260104-statements-4321-.pdf", (FIX / "20260104-statements-4321-.pdf").read_bytes())
st = chase["sections"][0].get("statement")
check("Chase PDF: the statement's dates and balances", st == {"start": "2025-12-05", "end": "2026-01-04", "opening": 120418, "closing": 9566}, st)
disc = importers.parse("Discover-Statement-20250111-9876.pdf", (FIX / "Discover-Statement-20250111-9876.pdf").read_bytes())
st = disc["sections"][0].get("statement")
check("Discover PDF: the statement's balances", st and st["opening"] == 123456 and st["closing"] == 20118, st)
ally = importers.parse("0f1e2d3c-4b5a-6978-8a9b-0c1d2e3f4a5b.pdf", (FIX / "0f1e2d3c-4b5a-6978-8a9b-0c1d2e3f4a5b.pdf").read_bytes())
sts = [x.get("statement") for x in ally["sections"]]
check("Ally PDF: each account's beginning and ending balance",
      [(x["opening"], x["closing"], x["start"], x["end"]) for x in sts if x] == [(100000, 132741, "2025-01-01", "2025-01-31"), (1000000, 1053510, "2025-01-01", "2025-01-31")], sts)
card = store.save_account(c, {"name": "Chase card", "type": "credit_card", "external_id": "4321"})
raw = (FIX / "20260104-statements-4321-.pdf").read_bytes()
cpv = store.import_preview(c, payload("20260104-statements-4321-.pdf", raw))
cres = store.import_commit(c, payload("20260104-statements-4321-.pdf", raw, section=0, selected=[r["i"] for r in cpv["sections"][0]["rows"]]))
check("statement PDF: its balances are kept for checking", cres["statement"] and insights.statements_for(c, card), cres.get("statement"))
got = insights.statements_for(c, card)[0]
check("statement PDF: and it adds up", got["agrees"], {k: got[k] for k in ("opening", "closing", "wealthwright", "difference")})

# ---- an older database gets rules.tag
old_db = tmp / "old.db"
store.init(str(old_db))
o = sqlite3.connect(old_db)
try:
    o.execute("ALTER TABLE rules DROP COLUMN tag")
    o.commit()
    o.close()
    store.init(str(old_db))
    o = sqlite3.connect(old_db)
    check("migration: rules get a tag column", "tag" in {r[1] for r in o.execute("PRAGMA table_info(rules)")})
except sqlite3.OperationalError:
    print("SKIP migration (this SQLite can't drop a column)")
o.close()

print(f"\n{len(fails)} failure(s)")
sys.exit(1 if fails else 0)
