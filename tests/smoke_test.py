"""End-to-end check of the store, importers and report against the sample files in fixtures/.

Run from anywhere: python tests/smoke_test.py   (prints "0 failure(s)" when all is well)
"""
import base64
import json
import os
import sys
import tempfile
from pathlib import Path

APP = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).resolve().parent.parent  # the repo root
FIX = Path(__file__).parent / "fixtures"
sys.path.insert(0, str(APP))
import store  # noqa: E402

db = os.path.join(tempfile.mkdtemp(), "t.db")
store.init(db)
c = store.connect(db)


def payload(name, **kw):
    return {"filename": name, "content": base64.b64encode((FIX / name).read_bytes()).decode(), **kw}


def acct(name, typ, ext=None):
    return store.save_account(c, {"name": name, "type": typ, "external_id": ext})


chase = acct("Chase Sapphire", "credit_card")
amex = acct("Amex Gold", "credit_card")
ally = acct("Ally Savings", "savings")
venmo = acct("Venmo", "venmo")
valley_cu = acct("Valley CU Checking", "checking")
fid = acct("Fidelity Individual", "brokerage", "Z12345678")
roth = acct("Fidelity Roth", "retirement", "4567890")

fails = []


def check(label, cond, detail=""):
    print(("PASS " if cond else "FAIL ") + label + (f"  [{detail}]" if detail and not cond else ""))
    if not cond:
        fails.append(label)


def run(name, account=None, expect_format=None, **kw):
    p = payload(name, **kw)
    if account:
        p["accounts"] = {"0": account}
    pv = store.import_preview(c, p)
    if expect_format:
        check(f"{name}: detected {expect_format}", pv["format"] == expect_format, pv["format"])
    results = []
    for s in pv["sections"]:
        sel = [r["i"] for r in s["rows"] if r["status"] != "duplicate"]
        p2 = dict(p, section=s["index"], selected=sel)
        if s["account_id"] is None and not s["account_names"]:
            results.append(("no-account", s))
            continue
        results.append((store.import_commit(c, p2), s))
    return pv, results


# Chase card: suggests by filename last4? Not yet (no ext). Choose explicitly.
pv, res = run("Chase1234_Activity20261123.CSV", chase, "chase_card")
rows = pv["sections"][0]["rows"]
check("chase: 7 rows", len(rows) == 7, len(rows))
cats = {r["payee"]: r["category"] for r in rows}
check("chase: Costco -> Groceries", cats["COSTCO WHSE #0123"] == "Groceries", cats)
check("chase: payment -> Transfer", cats["Payment Thank You-Mobile"] == "Transfer", cats)
check("chase: Shell -> Gas & Fuel", cats["SHELL OIL 57444"] == "Gas & Fuel", cats)
check("chase: Netflix -> Utilities (bank says Bills & Utilities)", cats["NETFLIX.COM"] == "Utilities", cats)
check("chase: imported 7 incl. same-day twin", res[0][0]["added"] == 7, res[0][0])
check("chase: account remembered last4", c.execute("select external_id from accounts where id=?", (chase,)).fetchone()[0] == "1234")

# Re-import: all duplicates, account auto-suggested from filename last4
pv2 = store.import_preview(c, payload("Chase1234_Activity20261123.CSV"))
s = pv2["sections"][0]
check("chase re-import: suggests account", s["account_id"] == chase, s["account_id"])
check("chase re-import: 7 duplicates", s["counts"].get("duplicate") == 7, s["counts"])

pv, res = run("activity.csv", amex, "amex")
rows = pv["sections"][0]["rows"]
amts = {r["payee"]: r["amount"] for r in rows}
check("amex: charge is negative", amts["DELTA AIR LINES"] == -41230, amts)
check("amex: payment positive + Transfer", amts["AUTOPAY PAYMENT - THANK YOU"] == 80000 and
      [r for r in rows if r["payee"].startswith("AUTOPAY")][0]["category"] == "Transfer", rows)
check("amex: groceries via Amex category", [r for r in rows if r["payee"].startswith("SMITHS")][0]["category"] == "Groceries")
check("amex: travel", [r for r in rows if r["payee"].startswith("DELTA")][0]["category"] == "Travel")

pv, res = run("transactions.csv", ally, "ally")
rows = {r["payee"]: r for r in pv["sections"][0]["rows"]}
check("ally: payroll -> Paycheck", rows["EMPLOYER INC PAYROLL"]["category"] == "Paycheck", rows["EMPLOYER INC PAYROLL"])
check("ally: interest", rows["Interest Paid"]["category"] == "Interest & Dividends")
check("ally: venmo -> Transfer", rows["VENMO PAYMENT 1032"]["category"] == "Transfer")
check("ally: transfer", rows["Internet transfer to Online Savings account XXXXXX1234"]["category"] == "Transfer")

pv, res = run("venmo_statement.csv", None, "venmo")
s = pv["sections"][0]
check("venmo: auto-picks the Venmo account", s["account_id"] == venmo, s["account_id"])
check("venmo: 4 complete rows (pending skipped)", len(s["rows"]) == 4, len(s["rows"]))
check("venmo: ending balance 31.50", s["balance"] and s["balance"]["amount"] == 3150, s["balance"])
by = {r["payee"]: r for r in s["rows"]}
check("venmo: counterparty names", "Alex Rivera" in by and "Sam Lee" in by, list(by))
check("venmo: charge from Alex is money out", [r for r in s["rows"] if r["notes"] == "dinner split"][0]["amount"] == -1850)
check("venmo: transfer -> Transfer", [r for r in s["rows"] if "transfer" in r["payee"].lower()][0]["category"] == "Transfer")
check("venmo: funding note", "paid from Ally Bank" in [r for r in s["rows"] if r["amount"] == -2500][0]["notes"])

pv, res = run("valley_cu.qfx", valley_cu, "ofx")
s = pv["sections"][0]
check("ofx: 4 rows", len(s["rows"]) == 4, len(s["rows"]))
check("ofx: balance 5234.18", s["balance"]["amount"] == 523418, s["balance"])
check("ofx: &amp; unescaped", any(r["payee"] == "SMITHS FOOD & DRUG" for r in s["rows"]), [r["payee"] for r in s["rows"]])
check("ofx: card autopay -> Transfer", [r for r in s["rows"] if "AUTOPAY" in r["payee"]][0]["category"] == "Transfer")
check("ofx: payroll -> Paycheck", [r for r in s["rows"] if "PAYROLL" in r["payee"]][0]["category"] == "Paycheck")
pv2 = store.import_preview(c, payload("valley_cu.qfx"))
check("ofx re-import: account matched by ACCTID", pv2["sections"][0]["account_id"] == valley_cu, pv2["sections"][0]["account_id"])
check("ofx re-import: all duplicates", pv2["sections"][0]["counts"] == {"duplicate": 4}, pv2["sections"][0]["counts"])

pv, res = run("Portfolio_Positions_Nov-23-2026.csv", None, "fidelity_positions")
check("positions: 2 accounts", len(pv["sections"]) == 2, len(pv["sections"]))
by = {s["account_ref"]: s for s in pv["sections"]}
check("positions: Z12345678 total", by["Z12345678"]["balance"]["amount"] == 2257033, by["Z12345678"]["balance"])
check("positions: matched brokerage", by["Z12345678"]["account_id"] == fid)
check("positions: roth matched by last 4", by["234567890"]["account_id"] == roth, by["234567890"]["account_id"])
check("positions: date from filename", by["Z12345678"]["balance"]["date"] == "2026-11-23")

pv, res = run("fullview_export.csv", None, "mapped")
s = pv["sections"][0]
check("mapped: guessed mapping", pv["mapping"].get("account") == "account" and pv["mapping"].get("category") == "category", pv["mapping"])
check("mapped: account names matched existing", s["account_names"] == {"Chase Sapphire": chase, "Valley CU Checking": valley_cu}, s["account_names"])
check("mapped: new categories listed", set(s["new_categories"]) == {"Rent", "Paychecks/Salary", "Credit Card Payments"}, s["new_categories"])
check("mapped: committed 4", res[0][0]["added"] == 4, res[0][0])
kinds = {r["name"]: r["kind"] for r in store.categories(c)}
check("mapped: Credit Card Payments is transfer", kinds.get("Credit Card Payments") == "transfer", kinds.get("Credit Card Payments"))
check("mapped: Paychecks/Salary is income", kinds.get("Paychecks/Salary") == "income")
pv2 = store.import_preview(c, payload("fullview_export.csv"))
check("mapped: mapping remembered", pv2.get("saved") is True, pv2.get("saved"))
check("mapped: re-import all dup", pv2["sections"][0]["counts"] == {"duplicate": 4}, pv2["sections"][0]["counts"])

# Flip toggle
pv = store.import_preview(c, payload("activity.csv", flip=True, accounts={"0": amex}))
check("flip: flips signs", [r for r in pv["sections"][0]["rows"] if r["payee"].startswith("DELTA")][0]["amount"] == 41230)

# Splits + date edit
costco = c.execute("select id, amount from transactions where payee like 'COSTCO%'").fetchone()
shopping = c.execute("select id from categories where name='Shopping'").fetchone()[0]
groceries = c.execute("select id from categories where name='Groceries'").fetchone()[0]
reimb = c.execute("select id from categories where name='Reimbursable'").fetchone()[0]
try:
    store.set_splits(c, costco["id"], [{"category_id": groceries, "amount": -20000}, {"category_id": shopping, "amount": -4000}])
    check("split: rejects bad total", False)
except store.UserError:
    check("split: rejects bad total", True)
t = store.set_splits(c, costco["id"], [{"category_id": groceries, "amount": -15000}, {"category_id": shopping, "amount": -4567},
                                       {"category_id": reimb, "amount": -5000}])
check("split: saved 3 lines", len(t["splits"]) == 3)

# Hiding one split line: it stops counting anywhere; the rest of the transaction still counts
line_sum = lambda: c.execute("select coalesce(sum(amount),0) from lines where transaction_id=?", (costco["id"],)).fetchone()[0]
check("split lines all count", line_sum() == costco["amount"])
t = store.set_splits(c, costco["id"], [{"category_id": groceries, "amount": -15000}, {"category_id": None, "amount": -4567, "hidden": True},
                                       {"category_id": reimb, "amount": -5000}])
check("hidden split line saved", [s["hidden"] for s in t["splits"]] == [0, 1, 0], t["splits"])
check("hidden split line leaves the totals", line_sum() == costco["amount"] + 4567, line_sum())
check("an uncategorized hidden line isn't 'uncategorized'",
      costco["id"] not in [x["id"] for x in store.transactions(c, {"category_id": "none"})["transactions"]])
check("export marks the hidden line", ",yes,yes," in store.export_csv(c) if hasattr(store, "export_csv") else True)
t = store.set_splits(c, costco["id"], [{"category_id": groceries, "amount": -15000}, {"category_id": shopping, "amount": -4567},
                                       {"category_id": reimb, "amount": -5000}])
check("unhidden again", line_sum() == costco["amount"])
t = store.update_transaction(c, costco["id"], {"date": "2026-12-01"})
check("date edit keeps bank date", t["date"] == "2026-12-01" and t["original_date"] == "2026-11-20", t)

d = store.dashboard(c)
print("dashboard:", json.dumps({k: d[k] for k in ("net_worth", "assets", "liabilities", "income", "spending", "owed", "uncategorized")}))
check("dashboard: owed 50 from Reimbursable", d["owed"] == 5000, d["owed"])
nov = store.budget(c, "2026-11")
g = [r for r in nov["rows"] if r["name"] == "Groceries"][0]
# Nov groceries: Amex Smiths 87.45 only (Valley CU Smiths has no bank category -> uncategorized; Costco moved to Dec)
check("budget: Nov groceries excludes moved Costco", g["actual"] == 8745, g)
dec = store.budget(c, "2026-12")
g = [r for r in dec["rows"] if r["name"] == "Groceries"][0]
check("budget: Dec groceries has Costco split share", g["actual"] == 15000, g)

r = store.transactions(c, {"category_id": str(groceries)})
check("txn filter by split category totals use split line", r["totals"]["outflow"] == -(8745 + 15000 + 8812), r["totals"])
r = store.transactions(c, {"q": "245.67"})
check("search by amount", r["totals"]["count"] == 1, r["totals"])

# Rule + apply
store.save_rule(c, {"match_text": "chipotle", "category_id": c.execute("select id from categories where name='Dining Out'").fetchone()[0]})
chip = c.execute("select id from transactions where payee like 'CHIPOTLE%'").fetchone()[0]
c.execute("update transactions set category_id=NULL where id=?", (chip,)); c.commit()
check("apply rules", store.apply_rules(c) >= 1)

# Undo import
imp = store.imports(c)
n_before = c.execute("select count(*) from transactions").fetchone()[0]
removed = store.undo_import(c, imp[0]["id"])
check("undo import removed rows", removed == 4 and c.execute("select count(*) from transactions").fetchone()[0] == n_before - 4)

tr = store.trends(c)
check("trends has rows", len(tr["rows"]) > 0)
csv_text = store.export_csv(c)
check("export has split lines", csv_text.count(",yes,") == 3, csv_text.count(",yes,"))

# Delete category with move
store.delete_category(c, shopping, groceries)
check("category merge moved split", c.execute("select count(*) from splits where category_id=?", (groceries,)).fetchone()[0] == 2)

# ---- sub-categories, hiding, rules, transfers, report
food = c.execute("select id from categories where name='Food' and parent_id is null").fetchone()[0]
dining = c.execute("select id from categories where name='Dining Out'").fetchone()[0]
store.save_category(c, {"budget": 30000}, groceries)
store.save_category(c, {"budget": 5000}, dining)
b = store.budget(c, "2026-11")
frow = [r for r in b["rows"] if r["category_id"] == food][0]
grow = [r for r in b["rows"] if r["category_id"] == groceries][0]
check("rollup: Food actual includes Groceries + Dining", frow["actual"] == grow["actual"] + [r for r in b["rows"] if r["category_id"] == dining][0]["actual"], (frow, grow))
check("budget total sums sub budgets", store.Tree(c).budget_total() == 35000, store.Tree(c).budget_total())
store.save_category(c, {"budget": 60000}, food)
check("parent budget overrides subs", store.Tree(c).budget_total() == 60000, store.Tree(c).budget_total())
sub = store.save_category(c, {"name": "Costco", "parent_id": food})
check("new sub-category inherits kind", c.execute("select kind from categories where id=?", (sub,)).fetchone()[0] == "expense")
try:
    store.save_category(c, {"parent_id": sub}, food); check("2-level limit", False)
except store.UserError:
    check("2-level limit", True)
try:
    store.delete_category(c, food); check("can't delete parent with subs", False)
except store.UserError:
    check("can't delete parent with subs", True)
r = store.transactions(c, {"category_id": str(food)})
check("filter by parent includes subs", r["totals"]["count"] >= 2, r["totals"])

# Several accounts or categories at once, or all but some
ids_of = lambda q: {x["id"] for x in store.transactions(c, dict(q, limit="5000"))["transactions"]}
everything = ids_of({})
accts = [a["id"] for a in store.accounts(c) if ids_of({"account_id": str(a["id"])})][:2]
one, two = (ids_of({"account_id": str(a)}) for a in accts)
check("several accounts: the union", len(accts) == 2 and ids_of({"account_id": f"{accts[0]},{accts[1]}"}) == one | two)
check("all accounts but some", ids_of({"account_not": f"{accts[0]},{accts[1]}"}) == everything - one - two)
out = lambda q: store.transactions(c, q)["totals"]["outflow"]
for picked in (str(groceries), f"{food},none", "none"):
    check(f"categories {picked}: shown + left out = everything (totals)",
          out({"category_id": picked}) + out({"category_not": picked}) == out({}),
          (out({"category_id": picked}), out({"category_not": picked}), out({})))
fam = set(store.Tree(c).family(food))
rows_not = store.transactions(c, {"category_not": str(food), "limit": "5000"})["transactions"]
check("leaving out a parent leaves out its subs", not any(not x["splits"] and x["category_id"] in fam for x in rows_not))
check("leaving out a category keeps uncategorized ones",
      ids_of({"category_id": "none"}) <= ids_of({"category_not": str(food)}))
check("leaving out Uncategorized", not ids_of({"category_not": "none"}) & (ids_of({"category_id": "none"}) - ids_of({"category_id": str(food)})))
check("several categories: the union", ids_of({"category_id": f"{groceries},none"})
      == ids_of({"category_id": str(groceries)}) | ids_of({"category_id": "none"}))

amazon = c.execute("select id from transactions where payee like 'AMAZON%' limit 1").fetchone()[0]
nov_spending = lambda: store._summarize(store._month_lines(c, "2026-11-01", "2026-11-30"))[1]  # not "this month": the samples are November
before = nov_spending()
store.update_transaction(c, amazon, {"hidden": True})
after = nov_spending()
check("hidden txn leaves spending", before - after == 3299, (before, after))
r = store.transactions(c, {"hidden": "1"})
check("hidden filter", r["totals"]["hidden"] == 1 and len(r["transactions"]) == 1, r["totals"])
store.bulk_update(c, [amazon], {"hidden": False})

# Multi-term rule with punctuation-insensitive matching, re-categorizing already-categorized rows
c.execute("insert into transactions(account_id,date,original_date,payee,original_description,amount,category_id,dedupe_key) values (?,?,?,?,?,?,?,?)",
          (chase, "2026-11-21", "2026-11-21", "WAL-MART #1234", "WAL-MART #1234", -4210, shopping if False else groceries, "x1"))
c.execute("insert into transactions(account_id,date,original_date,payee,original_description,amount,category_id,dedupe_key) values (?,?,?,?,?,?,?,?)",
          (chase, "2026-11-22", "2026-11-22", "WM SUPERCENTER #99", "WM SUPERCENTER #99", -1800, None, "x2"))
c.execute("insert into transactions(account_id,date,original_date,payee,original_description,amount,category_id,dedupe_key) values (?,?,?,?,?,?,?,?)",
          (chase, "2026-11-22", "2026-11-22", "WALMART.COM", "WALMART.COM 8009256278", -2500,
           c.execute("select id from categories where name='Kids'").fetchone()[0], "x3"))
c.commit()
pv = store.rule_preview(c, "walmart, wm supercenter")
check("rule preview counts 3", pv["count"] == 3, pv)
rid = store.save_rule(c, {"match_text": "walmart, wm supercenter", "category_id": sub})
n = store.apply_rules(c, rid, overwrite=True)
check("apply to all re-categorizes 3", n == 3, n)
check("WAL-MART matched by 'walmart'", c.execute("select category_id from transactions where payee='WAL-MART #1234'").fetchone()[0] == sub)
check("quoted term matches only as typed", store._match_len(['"walmart #3208"'], "WALMART #3208") == 13
      and store._match_len(['"walmart #3208"'], "WAL-MART #3208") == 0 and store._match_len(["walmart #3208"], "WAL-MART #3208") > 0)
check("short terms don't squash-match", store._match_len(["att"], "MATTRESS FIRM") == 3 and store._match_len(["at&t"], "MATTRESS FIRM") == 0)
# A pasted description with a location: the commas make "OH" and "US" terms of their own, which would match
# nearly everything ("bonus", "Mktp US"). Terms under 3 characters are ignored, and the preview says so.
c.execute("insert into transactions(account_id,date,original_date,payee,original_description,amount,dedupe_key) values (?,?,?,?,?,?,?)",
          (chase, "2026-11-23", "2026-11-23", "Greens Riverto", "Greens Riverto RIVERTON, OH, US", -3300, "x4"))
c.execute("insert into transactions(account_id,date,original_date,payee,original_description,amount,dedupe_key) values (?,?,?,?,?,?,?)",
          (chase, "2026-11-23", "2026-11-23", "AMZN Mktp US", "AMZN Mktp US*1A2B3C", -1000, "x5"))
c.commit()
pv = store.rule_preview(c, "Greens Riverto RIVERTON, OH, US")
check("a pasted location doesn't match everything", pv["count"] == 1 and pv["ignored"] == ["OH", "US"], pv)
check("terms under 3 characters are dropped", store._terms("costco, bp, ut,  us , abc") == ["costco", "abc"])
check("a comma inside double quotes is part of the term",
      store._terms('"riverton, oh", walmart') == ['"riverton, oh"', "walmart"]
      and store.rule_preview(c, '"riverton, oh, us"')["count"] == 1)
check("a quoted two-letter term is still too short", store._terms('"us"') == [])

# Rules with an amount: two Zelle payees, told apart by amount; other Zelle amounts follow the plain rule
catid = lambda n: c.execute("select id from categories where name=?", (n,)).fetchone()[0]
for i, (desc, amt) in enumerate([("Zelle payment to Pat Lee", -1599), ("Zelle payment to Pat Lee", -4500),
                                  ("Zelle payment to Pat Lee", -6200), ("Zelle payment from Pat Lee", 1599)]):
    c.execute("insert into transactions(account_id,date,original_date,payee,original_description,amount,dedupe_key) values (?,?,?,?,?,?,?)",
              (chase, "2026-11-25", "2026-11-25", desc, desc, amt, f"z{i}"))
c.commit()
store.save_rule(c, {"match_text": "zelle", "category_id": catid("Transfer")})
netflix = store.save_rule(c, {"match_text": "zelle", "category_id": catid("Entertainment"), "amount_min": 1599, "amount_max": 1599})
store.save_rule(c, {"match_text": "zelle", "category_id": catid("Phone & Internet"), "amount_min": 6000, "amount_max": 4000})  # swapped: kept as 40-60
check("rule amounts saved, range put in order", tuple(c.execute("select amount_min, amount_max from rules where category_id=?",
                                                          (catid("Phone & Internet"),)).fetchone()) == (4000, 6000))
check("preview counts only matching amounts", store.rule_preview(c, "zelle", None, 1599, 1599)["count"] == 2)
store.apply_rules(c)
zcat = dict(c.execute("select original_description || amount, category_id from transactions where dedupe_key like 'z%'").fetchall())
check("exact amount rule wins", zcat["Zelle payment to Pat Lee-1599"] == catid("Entertainment"), zcat)
check("range rule", zcat["Zelle payment to Pat Lee-4500"] == catid("Phone & Internet"), zcat)
check("outside any amount: plain rule", zcat["Zelle payment to Pat Lee-6200"] == catid("Transfer"), zcat)
check("amount matches money in too", zcat["Zelle payment from Pat Lee1599"] == catid("Entertainment"), zcat)
cz = store.Categorizer(c)
check("import uses the amount", cz.categorize({"description": "ZELLE PAYMENT TO PAT LEE", "amount": -1599}, chase)[0] == catid("Entertainment")
      and cz.categorize({"description": "ZELLE PAYMENT TO PAT LEE", "amount": -100}, chase)[0] == catid("Transfer"))
try:
    store.save_rule(c, {"match_text": "zelle", "category_id": catid("Phone & Internet"), "amount_min": "abc"}); check("bad amount refused", False)
except store.UserError:
    check("bad amount refused", True)
c.execute("delete from rules where match_text='zelle'"); c.commit()

# Amex's "Internet Purchase" is shopping, not Phone & Internet; renamed starter categories still get bank categories
c.execute("insert into categories(name, kind, parent_id) values ('Shopping', 'expense', (select id from categories where name='Lifestyle'))")
c.commit()  # (Shopping was merged away above)
cz = store.Categorizer(c)
check("amex internet purchase -> Shopping", cz.bank_category("Merchandise & Supplies-Internet Purchase") == catid("Shopping"))
check("amex cable & internet -> Phone & Internet", cz.bank_category("Communications-Cable & Internet Comm") == catid("Phone & Internet"))
check("amex insurance -> Insurance", cz.bank_category("Business Services-Insurance Services") == catid("Insurance"))
c.execute("update categories set name='Shopping/Clothing' where name='Shopping'"); c.commit()
check("renamed category still found", store.Categorizer(c).bank_category("Shopping") == catid("Shopping/Clothing"))
c.execute("update categories set name='Shopping' where name='Shopping/Clothing'"); c.commit()

# A rule can leave matches uncategorized (Amazon: sort each one by hand), overriding the bank's category
for i, amt in enumerate([-2599, -1250]):
    c.execute("insert into transactions(account_id,date,original_date,payee,original_description,amount,category_id,dedupe_key) values (?,?,?,?,?,?,?,?)",
              (chase, "2026-11-26", "2026-11-26", "AMAZON MKTPL*AB12", "AMAZON MKTPL*AB12 Amzn.com/bill WA", amt, catid("Shopping"), f"am{i}"))
c.commit()
amz = store.save_rule(c, {"match_text": "amazon, amzn", "uncategorize": True, "category_id": catid("Groceries")})
check("uncategorize rule saved without a category", tuple(c.execute("select category_id, uncategorize from rules where id=?", (amz,)).fetchone()) == (None, 1))
would = store.apply_rules(c, amz, overwrite=True, dry_run=True)  # the sample files have Amazon purchases too
check("dry run counts without changing", would >= 2
      and c.execute("select count(*) from transactions where dedupe_key like 'am%' and category_id is not null").fetchone()[0] == 2, would)
check("uncategorized-only apply leaves them", store.apply_rules(c, amz) == 0)
check("all-matches apply clears them", store.apply_rules(c, amz, overwrite=True) == would
      and c.execute("select count(*) from transactions where dedupe_key like 'am%' and category_id is null").fetchone()[0] == 2)
check("import ignores the bank's category", store.Categorizer(c).categorize(
    {"description": "AMAZON.COM*XY", "amount": -500, "bank_category": "Merchandise & Supplies-Internet Purchase"}, chase)[0] is None)
c.execute("delete from rules where id=?", (amz,)); c.commit()

# Transfer pairing: Valley CU autopay (-950) is Transfer; a matching +950 card payment should pair
c.execute("insert into transactions(account_id,date,original_date,payee,original_description,amount,dedupe_key) values (?,?,?,?,?,?,?)",
          (chase, "2026-11-17", "2026-11-17", "ONLINE PMT RECEIVED", "ONLINE PMT RECEIVED", 95000, "x4"))
c.commit()
pid = c.execute("select id from transactions where payee='ONLINE PMT RECEIVED'").fetchone()[0]
valley_cu_pay = c.execute("select id from transactions where payee like 'CHASE CREDIT CRD%'").fetchone()[0]
m = store.transfer_match(c, valley_cu_pay)
check("transfer_match finds other side", m and m["id"] == pid, m)
check("import pairs with existing transfer", store._transfer_partner(c, chase, "2026-11-17", 95000) is not None)

# Seasonal budgets: each month follows the same month in past years, unless you set it
util = catid("Utilities")
store.save_category(c, {"budget": 15000}, util)
for i, (d, amt) in enumerate([("2025-07-12", -23456), ("2025-01-14", -9000), ("2024-01-15", -11000)]):
    c.execute("insert into transactions(account_id,date,original_date,payee,original_description,amount,category_id,dedupe_key) values (?,?,?,?,?,?,?,?)",
              (chase, d, d, "POWER CO", "POWER CO", amt, util, f"util{i}"))
c.commit()
check("not seasonal: the fixed budget every month", store.Tree(c, "2026-07").cats[util]["budget"] == 15000)
store.save_seasonal(c, util, {"seasonal": True})
sb = lambda m: store.Tree(c, m).cats[util]["budget"]
check("summer follows last July, rounded up to $10", sb("2026-07") == 24000, sb("2026-07"))
check("winter averages the Januaries Wealthwright has", sb("2026-01") == 10000, sb("2026-01"))
check("no history for the month: the fixed budget", sb("2026-03") == 15000, sb("2026-03"))
store.save_seasonal(c, util, {"months": {"7": 30000}})
check("a month you set wins, every year", sb("2026-07") == 30000 and sb("2027-07") == 30000)
row = next(r for r in store.budget(c, "2026-07")["rows"] if r["category_id"] == util)
check("budget page shows the month's amount", row["budget"] == 30000 and row["seasonal"] and row["fixed_budget"] == 15000, row)
plan = store.seasonal_plan(c, util)
check("plan covers 12 months", len(plan["months"]) == 12 and plan["seasonal"])
store.save_seasonal(c, util, {"months": {"7": None}})
check("clearing a month goes back to history", sb("2026-07") == 24000)
store.save_seasonal(c, util, {"seasonal": False})
check("turned off: fixed budget again", sb("2026-07") == 15000 and sb("2026-01") == 15000)
try:
    store.save_seasonal(c, util, {"months": {"13": 100}}); check("month 13 refused", False)
except store.UserError:
    check("month 13 refused", True)

# Savings buckets: money set aside monthly, spent in chunks; the budget counts what goes in
kb = store.save_category(c, {"name": "Kids Bucket", "parent_id": catid("Family")})
store.save_fund(c, kb, {"fund": True, "monthly": 30000, "balance": 100000, "as_of": "2026-09-15"})
for i, (d, amt) in enumerate([("2026-09-10", -1000), ("2026-09-20", -5000), ("2026-10-10", -60000), ("2026-11-03", -2000)]):
    c.execute("insert into transactions(account_id,date,original_date,payee,original_description,amount,category_id,dedupe_key) values (?,?,?,?,?,?,?,?)",
              (chase, d, d, "KIDS STUFF", "KIDS STUFF", amt, kb, f"kb{i}"))
c.commit()
fs = lambda m: store.fund_status(c, store.Tree(c, m), kb, m)
check("bucket: month of the balance", (fs("2026-09")["start"], fs("2026-09")["added"], fs("2026-09")["spent"], fs("2026-09")["end"]) == (71000, 30000, 6000, 95000), fs("2026-09"))
check("bucket: a big month", (fs("2026-10")["start"], fs("2026-10")["added"], fs("2026-10")["spent"], fs("2026-10")["end"]) == (95000, 30000, 60000, 65000), fs("2026-10"))
check("bucket: next month carries on", (fs("2026-11")["start"], fs("2026-11")["end"]) == (65000, 93000), fs("2026-11"))
check("bucket: before the balance date, no balance", fs("2026-08")["end"] is None)
rows_ = {r["category_id"]: r for r in store.budget(c, "2026-10")["rows"]}
check("bucket counts what goes in, shows what came out", rows_[kb]["counted"] == 30000 and rows_[kb]["actual"] == 60000 and rows_[kb]["budget"] == 30000, rows_[kb])
fam_ = rows_[catid("Family")]
check("parent counts the bucket's set-aside, not the big purchase", fam_["counted"] == sum(r["counted"] for r in rows_.values() if r["parent_id"] == catid("Family")), fam_)
# What to move out of the bucket since you last did it; "Moved" resets it without changing the balance
check("owed since the balance date", fs("2026-11")["owed"] == 67000, fs("2026-11"))
store.save_fund(c, kb, {"drained": store.today(), "moved": True})
check("moved: nothing owed, same balance", fs("2026-11")["owed"] == 0 and fs("2026-11")["end"] == 93000, fs("2026-11"))
# Ally showed $1,000 on Sep 15 but the $10 purchase on Sep 10 hadn't been covered yet: available is $990
store.save_fund(c, kb, {"balance": 100000, "as_of": "2026-09-15", "drained": "2026-09-01"})
check("uncovered purchase before the balance date comes off", fs("2026-09")["end"] == 94000 and fs("2026-11")["owed"] == 68000, fs("2026-09"))
store.save_fund(c, kb, {"drained": store.today(), "moved": True})
check("moved after an uncovered stretch keeps the balance", fs("2026-11")["owed"] == 0 and fs("2026-09")["end"] == 94000, fs("2026-09"))
# A new monthly amount applies from this month; earlier months keep theirs
this_m = store.today()[:7]
before = {m: fs(m)["end"] for m in ("2026-10",)}
store.save_fund(c, kb, {"monthly": 50000})
check("monthly change leaves earlier months alone", fs("2026-10")["end"] == before["2026-10"] and fs("2026-10")["added"] == 30000, fs("2026-10"))
check("monthly change applies from this month", fs(this_m)["added"] == 50000 and store.Tree(c, this_m).cats[kb]["budget"] == 50000
      and store.Tree(c, "2026-10").cats[kb]["budget"] == 30000, fs(this_m))
store.save_fund(c, kb, {"monthly": 30000})
# What really went in one month, and moving more or less than was spent
b4 = {m: fs(m)["end"] for m in ("2026-09", "2026-10", "2026-11")}
inv = store.to_invest(c, "2026-10")["amount"]
store.save_fund_month(c, {"month": "2026-10", "amounts": {str(kb): 25000}})
check("one month's amount: that month and the balances after it", fs("2026-10")["added"] == 25000 and fs("2026-10")["monthly"] == 30000
      and fs("2026-11")["added"] == 30000 and [b4[m] - fs(m)["end"] for m in b4] == [0, 5000, 5000], (b4, fs("2026-10"), fs("2026-11")))
check("one month's amount: the budget and To invest", store.Tree(c, "2026-10").cats[kb]["budget"] == 25000
      and store.to_invest(c, "2026-10")["amount"] == inv + 5000)
store.save_fund_month(c, {"month": "2026-10", "amounts": {str(kb): 0}})
check("one month's amount: nothing went in", fs("2026-10")["added"] == 0 and fs("2026-11")["added"] == 30000)
store.save_fund_month(c, {"month": "2026-10", "amounts": {str(kb): 30000}})
check("one month's amount: back to the plan", {m: fs(m)["end"] for m in b4} == b4 and not c.execute("SELECT 1 FROM fund_months").fetchone())
store.save_fund_month(c, {"month": this_m, "amounts": {str(kb): 20000}})
store.save_fund_month(c, {"month": this_m, "amounts": {str(kb): 35000}, "from_now_on": True})
check("from now on: the monthly amount changes, earlier months don't", fs(this_m)["put"] == fs(this_m)["monthly"] == 35000
      and fs(store._month_add(this_m, 2))["put"] == 35000 and fs("2026-10")["put"] == 30000, fs(this_m))
store.save_fund(c, kb, {"monthly": 30000})
for bad in ({"month": "2026-10", "amounts": {str(kb): -5}}, {"month": "2026-10", "amounts": {str(kb): None}}, {"month": "x", "amounts": {}},
            {"month": "2026-10", "amounts": {str(kb): 5}, "from_now_on": True}, {"month": "2026-10", "amounts": {str(catid("Family")): 5}}):
    try:
        store.save_fund_month(c, bad); check("one month's amount: refuses bad input", False, bad)
    except store.UserError:
        pass
store.save_fund(c, kb, {"balance": 100000, "as_of": "2026-09-15", "drained": "2026-09-15"})  # 67000 spent since
end = fs("2026-11")["end"]
store.save_fund(c, kb, {"drained": "2026-10-31", "moved": True, "amount": 50000})  # 65000 by then
check("moved less: the rest is still to move", fs("2026-11")["owed"] == 17000 and fs("2026-11")["carry"] == 15000 and fs("2026-11")["end"] == end, fs("2026-11"))
store.save_fund(c, kb, {"drained": store.today(), "moved": True, "amount": 20000})
check("moved more: it comes off the next one", fs("2026-11")["owed"] == -3000 and fs("2026-11")["end"] == end, fs("2026-11"))
check("the checklist's bucket note can record a move", {"name", "carry", "since", "owed"} <= set(store._checklist_hint(c, f"bucket:{kb}", this_m)))
check("moved more: the checklist has nothing to move", store._checklist_hint(c, f"bucket:{kb}", this_m)["ok"] is True)
bank = fs(this_m)["end"] + fs(this_m)["owed"]
store.save_fund(c, kb, {"balance": bank, "as_of": store.today(), "drained": store.today()})
check("typing in the bank's balance keeps the difference", fs(this_m)["owed"] == -3000 and fs(this_m)["end"] == bank + 3000, fs(this_m))
try:
    store.save_fund(c, kb, {"drained": "2026-10-01", "moved": True, "amount": 100}); check("a move before the last one is refused", False)
except store.UserError:
    check("a move before the last one is refused", True)
store.save_fund(c, kb, {"drained": store.today(), "moved": True})
check("moved with no amount covers everything", fs(this_m)["owed"] == 0)


def bucket_txn(d, amt, key):
    c.execute("insert into transactions(account_id,date,original_date,payee,original_description,amount,category_id,dedupe_key) values (?,?,?,?,?,?,?,?)",
              (chase, d, d, "KIDS STUFF", "KIDS STUFF", amt, kb, key))
    c.commit()


# Files that come in after the balance was typed, or after a move, with purchases from before it
store.save_fund(c, kb, {"balance": 200000, "as_of": "2026-09-15", "drained": "2026-09-01"})
a0 = fs(this_m)
bucket_txn("2026-09-12", -20528, "late1")
check("a purchase imported later, from before the balance, comes off it", a0["end"] - fs(this_m)["end"] == 20528 and fs(this_m)["owed"] - a0["owed"] == 20528, (a0, fs(this_m)))
store.save_fund(c, kb, {"drained": store.today(), "moved": True, "amount": fs(this_m)["owed"]})
a1 = fs(this_m)
bucket_txn("2026-10-20", -700, "late2")
check("a purchase imported after a move, from before it, is still to move", a1["owed"] == 0 and fs(this_m)["owed"] == 700
      and fs(this_m)["carry"] == 700 and a1["end"] - fs(this_m)["end"] == 700, fs(this_m))
past = {m: fs(m)["end"] for m in ("2026-09", "2026-10")}
store.save_fund(c, kb, {"balance": 123456, "as_of": store.today(), "drained": fs(this_m)["drained"]})
check("typing a new balance: the bank's number, less what's still to move", fs(this_m)["end"] == 123456 - 700 and fs(this_m)["owed"] == 700, fs(this_m))
check("typing a new balance: past months keep theirs", {m: fs(m)["end"] for m in past} == past, (past, fs("2026-10")))
s_ = fs(this_m)
check("typing a new balance: its month still adds up", s_["start"] + s_["added"] - s_["spent"] == s_["end"] and s_["added"] == s_["put"], s_)
# A database from before fund_from keeps the numbers it showed
for old_ in ("2026-09-01", "2026-10-15"):
    c.execute("DELETE FROM fund_past")
    c.execute("UPDATE categories SET fund_balance=90000, fund_as_of='2026-09-15', fund_drained=?, fund_from=NULL, fund_carry=0, fund_moved=0 WHERE id=?", (old_, kb))
    store._upgrade_funds(c)
    check(f"older data ({old_}): same balance and same to move", fs("2026-09")["end"] == 90000 - store._spent_between(c, [kb], "2026-09-15", "2026-09-30")
          and fs(this_m)["owed"] == store._spent_between(c, [kb], old_, store.today()), fs("2026-09"))
c.execute("DELETE FROM transactions WHERE dedupe_key IN ('late1','late2')")
c.commit()
store.save_fund(c, kb, {"balance": 100000, "as_of": "2026-09-15", "drained": "2026-09-01"})
store.save_fund(c, kb, {"drained": store.today(), "moved": True})
store.save_seasonal(c, kb, {"seasonal": True})
check("seasonal turns a bucket off", not store.Tree(c).cats[kb]["fund"])
store.save_fund(c, kb, {"fund": True})
check("bucket turns seasonal off", not store.Tree(c).cats[kb]["seasonal"] and store.Tree(c).cats[kb]["fund"])

# To invest = income − spending, where a savings bucket counts what went in, not what was spent from it
inv = store.to_invest(c, "2026-10")
b10 = store.budget(c, "2026-10")
real_spend = sum(r["actual"] for r in b10["rows"] if r["kind"] == "expense" and not r["parent_id"])
check("to invest uses bucket set-asides, not bucket purchases", inv["into_buckets"] == 30000
      and inv["spending"] == real_spend - 60000 + 30000 and inv["amount"] == inv["income"] - inv["spending"], (inv, real_spend))
check("invest history ends with this month", [m["month"] for m in store.invest_history(c, 3)][-1] == store.today()[:7])

# Which rules match a transaction, the one that's used first
c.execute("savepoint which")
rt = c.execute("""insert into transactions(account_id, date, original_date, payee, original_description, amount, dedupe_key)
                  values ((select min(id) from accounts), '2026-01-05', '2026-01-05', 'Zebra', 'ZEBRA MART 0042', -1599, 'which')""").lastrowid
c.execute("delete from rules")
for text_, acct_only, lo_ in (("zebra", None, None), ("zebra mart", None, None), ("zebra mart", None, 1599), ("zebra mart", None, 5000), ("giraffe", None, None)):
    c.execute("insert into rules(match_text, account_id, category_id, amount_min) values (?,?,1,?)", (text_, acct_only, lo_))
got_ = store.transaction_rules(c, rt)
check("rules matching a transaction, the used one first", [(r["match_text"], r["amount_min"]) for r in got_] ==
      [("zebra mart", 1599), ("zebra mart", None), ("zebra", None)] and "terms" not in got_[0], got_)
check("the first is the one that's applied", store.Categorizer(c).rule_for("ZEBRA MART 0042 Zebra", 1, -1599)["id"] == got_[0]["id"])
c.execute("delete from rules")
check("no rule matches", store.transaction_rules(c, rt) == [])
c.execute("rollback to which"); c.execute("release which")

# Checklist: weekly items tick per ISO week, end-of-month items per month (last month until the 25th)
wk, mo = store._checklist_periods("2026-11-25")
check("checklist periods", wk["key"] == "2026-W48" and wk["start"] == "2026-11-23" and mo["key"] == "2026-11"
      and store._checklist_periods("2026-12-03")[1]["key"] == "2026-11")
a1 = store.save_checklist_item(c, {"text": "Pay tithing"})
a2 = store.save_checklist_item(c, {"text": "Work out what to invest", "freq": "monthly", "auto": "invest",
                                   "links": [{"label": "Receipts", "url": "https://drive.google.com/x"}, {"label": "", "url": ""}]})
a3 = store.save_checklist_item(c, {"text": "Categorize", "auto": "uncategorized"})
cl = store.checklist(c, "2026-11-25")
by_ = {i["id"]: i for i in cl["items"]}
check("checklist items and links", by_[a2]["links"] == [{"label": "Receipts", "url": "https://drive.google.com/x"}] and by_[a1]["freq"] == "weekly")
check("invest hint", by_[a2]["hint"]["amount"] == by_[a2]["hint"]["income"] - by_[a2]["hint"]["spending"])
check("uncategorized hint", "text" in by_[a3]["hint"])
store.tick_checklist(c, a1, by_[a1]["period"], True)
check("ticked this week", next(i for i in store.checklist(c, "2026-11-25")["items"] if i["id"] == a1)["done"])
check("fresh next week", not next(i for i in store.checklist(c, "2026-12-01")["items"] if i["id"] == a1)["done"])
store.move_checklist_item(c, a3, -1)
check("move up (among weekly items)", [i["id"] for i in store.checklist(c, "2026-11-25")["items"] if i["freq"] == "weekly"] == [a3, a1])
# Sub-items: indent under the main item above; moving stays among siblings
try:
    store.indent_checklist_item(c, a2, True); check("monthly item with nothing above can't indent", False)
except store.UserError:
    check("monthly item with nothing above can't indent", True)
b1 = store.save_checklist_item(c, {"text": "Kids bucket"})
b2 = store.save_checklist_item(c, {"text": "Home bucket"})
store.indent_checklist_item(c, b1, True)
store.indent_checklist_item(c, b2, True)
par = lambda i: c.execute("select parent_id from checklist_items where id=?", (i,)).fetchone()[0]
check("sub-items go under the main item above", par(b1) == a1 and par(b2) == a1, (par(b1), par(b2)))
store.move_checklist_item(c, b2, -1)
order = [i["id"] for i in store.checklist(c, "2026-11-25")["items"]]
check("moving a sub-item stays among its siblings", order.index(b2) < order.index(b1) and par(b2) == a1, order)
store.indent_checklist_item(c, b2, False)
check("un-indent", par(b2) is None)
try:
    store.save_checklist_item(c, {"text": "x", "links": [{"label": "bad", "url": "javascript:alert(1)"}]}); check("bad link refused", False)
except store.UserError:
    check("bad link refused", True)
# A percent of the income since the last giving (tithing)
c.execute("savepoint give")
give_cat = c.execute("select id from categories where name='Giving'").fetchone()[0]
pay_cat = c.execute("select id from categories where name='Paycheck'").fetchone()[0]
acct_ = c.execute("select id from accounts where track_spending=1").fetchone()[0]
c.execute("delete from transactions where category_id=? or date >= '2026-01-01'", (give_cat,))
def give_txn(day, cents, cat, hidden=0):
    c.execute("""insert into transactions(account_id, date, original_date, payee, original_description, amount, category_id, hidden, dedupe_key)
                 values (?,?,?,'x','x',?,?,?,?)""", (acct_, day, day, cents, cat, hidden, f"{day}{cents}{cat}{hidden}"))
real_today, store.today = store.today, lambda: "2026-03-20"
hint_ = lambda auto=f"give:{give_cat}:10": store._checklist_hint(c, auto, "2026-02")
give_txn("2026-02-27", 90000, pay_cat); give_txn("2026-03-06", 100005, pay_cat)
h_ = hint_(); check("nothing given yet: this month's income", (h_["amount"], h_["last"], h_["since"]) == (10001, None, "2026-03-01"), h_)
give_txn("2026-03-06", -19000, give_cat); give_txn("2026-03-05", 700000, pay_cat)
h_ = hint_(); check("same-day income counts toward the next giving, earlier income doesn't", h_["amount"] == 10001 and h_["n"] == 1 and h_["last"] == "2026-03-06", h_)
give_txn("2026-03-13", 50000, pay_cat); give_txn("2026-03-14", 80000, pay_cat, 1); give_txn("2026-03-15", 2500, give_cat); give_txn("2026-03-16", 3000, None)
h_ = hint_(); check("hidden left out, a refund isn't a giving, uncategorized deposits pointed out",
                    (h_["amount"], h_["income"], h_["uncategorized"], h_["last"]) == (15001, 150005, 1, "2026-03-06"), h_)
check("other percents", hint_(f"give:{give_cat}:2.5")["amount"] == 3750)
give_txn("2026-03-17", -15001, give_cat)
h_ = hint_(); check("nothing to give after giving", h_["amount"] == 0 and h_["ok"], h_)
check("a deleted category says so", "gone" in hint_("give:999999:10")["text"])
store.today = real_today
c.execute("rollback to give"); c.execute("release give")
g_ = store.save_checklist_item(c, {"text": "Give", "auto": f"give:{give_cat}:10"})
auto_ = lambda: c.execute("select auto from checklist_items where id=?", (g_,)).fetchone()[0]
store.save_checklist_item(c, {"text": "Give more"}, g_); check("rewording keeps the live note", auto_() == f"give:{give_cat}:10")
for bad in (f"give:{give_cat}:0", f"give:{give_cat}:101", f"give:{give_cat}:", f"give:{pay_cat}:10", "give:999999:10"):
    try:
        store.save_checklist_item(c, {"text": "Give", "auto": bad}, g_); check("bad percent or category refused", False, bad)
    except store.UserError:
        check("bad percent or category refused", auto_() == f"give:{give_cat}:10")
store.save_checklist_item(c, {"text": "Give", "auto": None}, g_); check("the amount can be turned off", auto_() is None)
c.execute("delete from checklist_items"); c.commit()

import report  # noqa: E402
d_ = report.data(c, "2026-10")
check("report lists the bucket", [f["name"] for f in d_["funds"]] == ["Kids Bucket"] and d_["set_aside"] == 30000 and d_["from_funds"] == 60000, d_["funds"])
check("report's bucket isn't over budget", all(o["name"] != "Kids Bucket" for o in d_["over"]))
h_ = report.render_html(d_)
check("email has a Savings buckets section", "Savings buckets" in h_ and "Kids Bucket" in h_ and "$640" in h_)
check("plain-text email has buckets", "Kids Bucket:" in report.render_text(d_))
c.execute("delete from transactions where dedupe_key like 'kb%'"); store.delete_category(c, kb); c.commit()
d = report.data(c, "2026-11")
check("report: food over budget listed or under", isinstance(d["over"], list) and d["categories"], d["over"])
eml = report.eml(d, "Partner <partner@example.com>", "Nice month!")
check("report eml has X-Unsent and To", b"X-Unsent: 1" in eml and b"partner@example.com" in eml and b"text/html" in eml)
html_out = report.render_html(d, "<script>x</script>")
check("report escapes note", "<script>" not in html_out)

cmp = store.compare(c, ["2026-11", "2026-10", "bad", "2026-12"])
nov_b, oct_b = store.budget(c, "2026-11"), store.budget(c, "2026-10")
check("compare keeps the months asked for, in order", cmp["months"] == ["2026-11", "2026-10", "2026-12"], cmp["months"])
food = next(r for r in cmp["rows"] if r["name"] == "Food")
check("compare matches each month's budget numbers",
      food["values"][:2] == [next(r["actual"] for r in b_["rows"] if r["name"] == "Food") for b_ in (nov_b, oct_b)], food)
check("compare totals spending per month",
      cmp["spending"][0] == sum(r["actual"] for r in nov_b["rows"] if r["kind"] == "expense" and not r["parent_id"]))
try:
    store.compare(c, ["nope"])
    check("compare needs a month", False)
except store.UserError:
    check("compare needs a month", True)

print("\n%d failure(s)" % len(fails))
sys.exit(1 if fails else 0)
