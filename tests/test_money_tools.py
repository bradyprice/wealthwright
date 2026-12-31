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
visa_card = next(x for x in f["cards"] if x["name"] == "Rewards Visa")
check("forecast: the Visa's dates are guessed (closes the 17th, paid the 24th from checking)",
      (visa_card["close_day"], visa_card["due_day"], visa_card["pay_from_name"]) == (17, 24, "Everyday Checking"), visa_card)
check("forecast: the Visa payment comes from its statement", any(e.get("card_id") == visa_card["account_id"] for e in f["events"]))
check("forecast: not also as a recurring transfer", not any(e["name"] == "Rewards Visa Payment" for e in f["events"]))
# Paid by its due date; on the days between closing and due it's still to pay.
check("forecast: last month's statement is paid, or not due yet",
      visa_card["last"]["settled"] or visa_card["last"]["due"] > dt.date.today().isoformat(), visa_card["last"])
store.save_settings(dc, {"forecast_account": str(f["accounts"][1]["id"]), "forecast_floor": "50000"})
f2 = insights.forecast(dc)
check("forecast: the account and warning you chose", f2["account_id"] == f["accounts"][1]["id"] and f2["floor"] == 50000)

# Giving a percent of income (the demo's checklist has 10% to Giving)
store.save_settings(dc, {"forecast_account": ""})
g_auto = dc.execute("SELECT auto FROM checklist_items WHERE auto LIKE 'give:%'").fetchone()[0]
g_cat = int(g_auto.split(":")[1])
chk_id = f["account_id"]
dc.execute("INSERT INTO transactions(account_id,date,original_date,payee,original_description,amount,category_id,dedupe_key) VALUES (?,?,?,?,?,?,?,?)",
           (chk_id, today.isoformat(), today.isoformat(), "SIDE JOB", "SIDE JOB", 77700, next(i["category_id"] for i in insights.find(dc)["items"] if i["group"] == "income"), "side1"))
dc.commit()
fg = insights.forecast(dc)
gives = [e for e in fg["events"] if e.get("give")]
due_now = store._to_give(dc, g_auto)["amount"]
tomorrow = (today + dt.timedelta(days=1)).isoformat()
check("giving: what's to give now goes out tomorrow", due_now >= 7770 and [e["amount"] for e in gives if e["give"].get("since")] == [-due_now]
      and next(e for e in gives if e["give"].get("since"))["date"] == tomorrow, (due_now, gives[:2]))
pay_ = [e for e in fg["events"] if e.get("key") and e["amount"] > 0]
later = [e for e in gives if e["give"].get("from")]
check("giving: then 10% the day after each paycheck", later and all(abs(-e["amount"] - e["give"]["income"] / 10) <= 0.5 for e in later)
      and all(any((dt.date.fromisoformat(p["date"]) + dt.timedelta(days=1)).isoformat() == e["date"] for p in pay_) for e in later), (later, pay_))
dc.execute("INSERT INTO transactions(account_id,date,original_date,payee,original_description,amount,category_id,dedupe_key) VALUES (?,?,?,?,?,?,?,?)",
           (chk_id, tomorrow, tomorrow, "GIVEN", "GIVEN", -due_now, g_cat, "give1"))
dc.commit()
check("giving: gone once the payment is in", not [e for e in insights.forecast(dc, today=today + dt.timedelta(days=1))["events"] if e.get("give", {}).get("since")])
dc.execute("DELETE FROM transactions WHERE dedupe_key IN ('side1', 'give1')")
dc.commit()
check("giving: only on the account it's paid from", not [e for e in insights.forecast(dc, f["accounts"][1]["id"])["events"] if e.get("give")])
dc.execute("UPDATE checklist_items SET auto=NULL WHERE auto=?", (g_auto,)); dc.commit()
f0 = insights.forecast(dc)
check("giving: nothing without a checklist item for it", not [e for e in f0["events"] if e.get("give")] and f0["giving"] == [])
dc.execute("UPDATE checklist_items SET auto=? WHERE text LIKE 'Give %'", (g_auto,)); dc.commit()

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
# Expected charges with no schedule: not flagged again, unless far above the one you said it about
hkey = insights.expect_transaction(dc, hammer["transaction_id"])
rx = insights.review(dc)
check("review: an expected payee isn't flagged", not any(i.get("payee") == hammer["payee"] for i in rx["items"])
      and rx["open"] == rv["open"] - 1 and [x["key"] for x in rx["expected"]] == [hkey], rx["expected"])
def big(amount, acct=None):
    tid = dc.execute("""INSERT INTO transactions(account_id, date, original_date, payee, original_description, amount, dedupe_key)
                         VALUES (?,?,?,?,?,?,?)""", (acct or dc.execute("SELECT account_id FROM transactions WHERE id=?", (hammer["transaction_id"],)).fetchone()[0],
                     today.isoformat(), today.isoformat(), hammer["payee"] + " #4411", "x", amount, f"big{amount}{acct}")).lastrowid
    hit = next((i for i in insights.review(dc)["items"] if i.get("transaction_id") == tid), None)
    dc.execute("DELETE FROM transactions WHERE id=?", (tid,)); dc.commit()
    return hit
check("review: nor its next charge, another store number or account", big(hammer["amount"] - 5000) is None and big(hammer["amount"], 1) is None)
far = big(hammer["amount"] * rv["times"])
check("review: but one far above it is", far and far["expected"] == -hammer["amount"], far)
insights.forget_expected(dc, hkey)
check("review: flag it again", insights.review(dc)["open"] == rv["open"] and not insights.review(dc)["expected"])
rkey = insights.mark_transaction(dc, hammer["transaction_id"], "month")
rx = insights.review(dc)
check("review: marked as recurring, it isn't a large charge or a new one", not any((i.get("payee") or i["recurring"]["name"]) == hammer["payee"] and i["kind"] != "change" for i in rx["items"]))
def marker(tid):
    t = store.get_transaction(dc, tid)
    return insights.attach_recurring(dc, [t])[0]["recurring"]
check("marker: marked by hand", marker(hammer["transaction_id"]) and marker(hammer["transaction_id"])["how"] == "Monthly", marker(hammer["transaction_id"]))
insights.mark(dc, rkey, None)
check("marker: gone once it's undone", marker(hammer["transaction_id"]) is None)
ekey = insights.expect_transaction(dc, hammer["transaction_id"])
check("marker: no set schedule", marker(hammer["transaction_id"]) == {"key": ekey, "cadence": None, "how": "No set schedule", "next": None, "expected": True})
insights.forget_expected(dc, ekey)
mort = [r[0] for r in dc.execute("SELECT id FROM transactions WHERE payee='Harborlight Mortgage' ORDER BY date DESC LIMIT 3")]
check("marker: found without being marked, on every charge", mort and all((marker(i) or {}).get("cadence") == "month" for i in mort))
insights.mark(dc, marker(mort[0])["key"], "not")
check("marker: 'Not recurring' takes it off", marker(mort[0]) is None)
insights.mark(dc, insights.key_of(*dc.execute("SELECT account_id, payee, amount FROM transactions WHERE id=?", (mort[0],)).fetchone()), None)
for rr in insights.find(dc)["items"]:
    ids = [r[0] for r in dc.execute("SELECT id FROM transactions WHERE account_id=? AND payee=? AND amount=?", (rr["account_id"], rr["name"], rr["history"][-1]["amount"]))]
    if ids and marker(ids[-1])["cadence"] != rr["cadence"]:
        check("marker: agrees with the Recurring page", False, rr["name"])
check("review: and undone", insights.review(dc)["open"] == rv["open"])
expect_error("review: expected needs a real transaction", lambda: insights.expect_transaction(dc, 10 ** 9))
insights.save_review_settings(dc, {"review_large": 200000})
rv3 = insights.review(dc)
check("review: a higher limit leaves only the unusual", ("large", "Hammer & Hue Hardware") in {(i["kind"], i.get("payee")) for i in rv3["items"]}
      and not any(i["kind"] == "large" and not i["unusual"] for i in rv3["items"]))
expect_error("review: a limit must be a number", lambda: insights.save_review_settings(dc, {"review_large": "lots"}))

start = f"{today.year}-01-01"
rep = insights.period_report(dc, start, today.isoformat())
check("report: left over = in − spending outside buckets − set aside − saved",
      rep["left"] == rep["money_in"] - (rep["spent"] - rep["from_buckets"]) - rep["into_buckets"] - rep["saved"])
check("report: the demo's buckets are listed", {b["name"] for b in rep["buckets"]} >= {"Travel", "Kids"}, rep["buckets"])
check("report: spent from buckets adds up", rep["from_buckets"] == sum(b["out"] for b in rep["buckets"])
      == sum(r["from_bucket"] for r in rep["spending"]))
last_m = store._month_add(today.strftime("%Y-%m"), -1)
rep_m = insights.period_report(dc, last_m + "-01", store._month_end(last_m))
ti = store.to_invest(dc, last_m)
check("report: a whole month's left over is To invest", rep_m["left"] == ti["amount"], (rep_m["left"], ti["amount"]))
check("report: a whole month sets aside each bucket's monthly amount", rep_m["into_buckets"] == ti["into_buckets"],
      (rep_m["into_buckets"], ti["into_buckets"]))
# One-off amounts put into (or taken out of) a bucket, on top of its monthly amount
travel = next(c for c in store.categories(dc) if c["name"] == "Travel" and c["fund"])
def bucket_now(m):
    tr = store.Tree(dc, m)
    return {"end": store.fund_status(dc, tr, travel["id"], m)["end"], "this_end": store.fund_status(dc, store.Tree(dc, this_m), travel["id"], this_m)["end"],
            "counted": next(r["counted"] for r in store.budget(dc, m)["rows"] if r["category_id"] == travel["id"]),
            "invest": store.to_invest(dc, m)["amount"], "trend": store.trends(dc, 3)["into_buckets"][1],
            "report": insights.period_report(dc, m + "-01", store._month_end(m))["into_buckets"]}
this_m = today.strftime("%Y-%m")
b0 = bucket_now(last_m)
ex = store.add_fund_extra(dc, {"category_id": travel["id"], "amount": 50000, "date": last_m + "-10", "note": "Bonus"})
b1 = bucket_now(last_m)
check("bucket extra: counts as set aside that month", b1["counted"] - b0["counted"] == 50000 and b1["trend"] - b0["trend"] == 50000
      and b1["report"] - b0["report"] == 50000, (b0, b1))
check("bucket extra: To invest goes down by it", b0["invest"] - b1["invest"] == 50000, (b0, b1))
check("bucket extra: the balance goes up from then on", b0["end"] is None or (b1["end"] - b0["end"] == 50000 and b1["this_end"] - b0["this_end"] == 50000), (b0, b1))
fs = store.fund_status(dc, store.Tree(dc, last_m), travel["id"], last_m)
check("bucket extra: listed in its month", [x["note"] for x in fs["extras"]] == ["Bonus"] and fs["extra"] == 50000, fs)
out = store.add_fund_extra(dc, {"category_id": travel["id"], "amount": -20000, "date": last_m + "-12"})
check("bucket extra: taking some out counts the other way", bucket_now(last_m)["counted"] - b0["counted"] == 30000)
store.delete_fund_extra(dc, ex["id"]); store.delete_fund_extra(dc, out["id"])
check("bucket extra: removing it puts everything back", bucket_now(last_m) == b0, (b0, bucket_now(last_m)))
expect_error("bucket extra: only a savings bucket", lambda: store.add_fund_extra(dc, {"category_id": next(c["id"] for c in store.categories(dc) if not c["fund"]), "amount": 100}))
expect_error("bucket extra: needs an amount", lambda: store.add_fund_extra(dc, {"category_id": travel["id"], "amount": 0}))
half = insights.period_report(dc, last_m + "-01", last_m + "-15")
days = int(store._month_end(last_m)[-2:])
check("report: part of a month sets aside its share of days",
      abs(half["into_buckets"] - rep_m["into_buckets"] * 15 / days) <= len(rep_m["buckets"]), (half["into_buckets"], rep_m["into_buckets"]))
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
doctor = store.transactions(dc, {"tag": "Kids doctor"})["totals"]["count"]
check("rule tag: given to past matches, all of them categorized already", tagged["added"] == doctor > 0 and not tagged["had"], tagged)
check("rule tag: a second time says they had it", store.tag_rule_matches(dc, rid) == {"tag": "Kids doctor", "added": 0, "had": doctor, "lost": 0})
rid3 = store.save_rule(dc, {"match_text": "LAKESIDE", "tag": "Lake"})
check("rule tag: counts the ones another rule wins", store.tag_rule_matches(dc, rid3)["lost"] == doctor)
import app  # noqa: E402
res = app.update_rule(dc, {}, {"match_text": "LAKESIDE PEDIATRICS", "category_id": health, "tag": "Doctor", "apply": "uncategorized"}, rid)
check("rule tag: editing a rule tags past matches and says so", res["tags"]["added"] == doctor and res["applied"] == 0, res)
res = app.update_rule(dc, {}, {"match_text": "LAKESIDE PEDIATRICS", "category_id": health, "tag": "Later", "apply": ""}, rid)
check("rule tag: new imports only leaves past ones alone", res["tags"] == {} and store.transactions(dc, {"tag": "Later"})["totals"]["count"] == 0, res)
rid2 = store.save_rule(dc, {"match_text": "PINEWOOD BOWLING", "tag": "Fun"})
check("rule: a tag alone is enough", bool(rid2))
dc.close()

# ================================================================ net worth over time
nd = store.connect(str(tmp / "networth.db"))
store.init(str(tmp / "networth.db"))
nd = store.connect(str(tmp / "networth.db"))
na = {n: store.save_account(nd, {"name": n, "type": t}) for n, t in [("Checking", "checking"), ("House", "property"), ("Loan", "mortgage"),
                                                                   ("Card", "credit_card"), ("Old IRA", "retirement"), ("Empty", "savings")]}
for n, d, v in [("Checking", "2025-01-15", 1000), ("Checking", "2025-06-10", 5000), ("House", "2025-02-28", 100000), ("House", "2025-06-30", 220000),
                ("Loan", "2025-02-28", 90000), ("Loan", "2025-03-31", 89000), ("Card", "2025-03-05", 700), ("Card", "2026-03-05", 9), ("House", "2026-03-05", 9),
                ("Old IRA", "2025-01-31", 4000), ("Old IRA", "2025-05-15", 0)]:
    store.set_balance(nd, na[n], d, v)
nd.commit()
nh = insights.networth_history(nd, dt.date(2025, 7, 4))
nv = {a["name"]: a["values"] for a in nh["accounts"]}
check("net worth: month ends, then today", nh["dates"] == ["2025-01-31", "2025-02-28", "2025-03-31", "2025-04-30", "2025-05-31", "2025-06-30", "2025-07-04"], nh["dates"])
check("net worth: accounts without a balance are left out", set(nv) == set(na) - {"Empty"}, set(nv))
check("net worth: not known before the first balance, rather than zero", nv["House"][0] is None and nv["Card"][:2] == [None, None], nv)
check("net worth: cash stands until its next balance", nv["Checking"] == [1000] * 5 + [5000] * 2, nv["Checking"])
check("net worth: a home far between balances goes straight there", nv["House"][1] == 100000 and nv["House"][3] == 100000 + round(120000 * 61 / 122)
      and nv["House"][5:] == [220000, 220000], nv["House"])
check("net worth: debts are below zero, balances close together stand", nv["Loan"][1:4] == [-90000, -89000, -89000], nv["Loan"])
check("net worth: one that closed doesn't fade out", nv["Old IRA"] == [4000] * 4 + [0] * 3, nv["Old IRA"])
check("net worth: a balance dated later isn't used yet", nv["Card"][-1] == -700, nv["Card"])
check("net worth: ends where the dashboard is", sum(v[-1] for v in nv.values()) == (lambda t: t[0] - t[1])(store.NetWorth(nd).at("2025-07-04")))
check("net worth: grouped, cash first, cards last", [a["group"] for a in nh["accounts"]] == ["cash", "retire", "home", "loans", "cards"])
rows_ = insights.networth_csv(nd).strip().splitlines()
check("net worth: the CSV adds up", rows_[0].endswith("net worth") and rows_[1].split(",")[-1] == "50.00" and len(rows_) > 7, rows_[:2])
nf = insights.networth_history(nd, dt.date(2025, 7, 4), fine=True)
fv = {a["name"]: dict(zip(nf["dates"], a["values"])) for a in nf["accounts"]}
check("net worth: weeks and updates are there too", {"2025-01-15", "2025-01-19", "2025-01-31", "2025-06-10", "2025-06-29", "2025-07-04"} <= set(nf["dates"])
      and nf["dates"] == sorted(set(nf["dates"])) and nf["dates"][0] == "2025-01-15" and nf["dates"][-1] == "2025-07-04", nf["dates"])
check("net worth: which accounts had a balance each day", nf["updates"]["2025-02-28"] == [na["House"], na["Loan"]] and len(nf["updates"]) == 8
      and "2026-03-05" not in nf["updates"], nf["updates"])
check("net worth: an update counts from its own day", fv["Checking"]["2025-06-08"] == 1000 and fv["Checking"]["2025-06-10"] == 5000)
check("net worth: month ends are the same either way", all(fv[n][d] == v for n, vals in nv.items() for d, v in zip(nh["dates"], vals)))
wk = [r.split(",")[0] for r in insights.networth_csv(nd, "week", dt.date(2025, 7, 4)).strip().splitlines()[1:]]
up = [r.split(",")[0] for r in insights.networth_csv(nd, "update", dt.date(2025, 7, 4)).strip().splitlines()[1:]]
check("net worth: the CSV by week and by update", wk[0] == "2025-01-19" and wk[-1] == "2025-07-04" and len(wk) == 25 and up == sorted(nf["updates"]) + ["2025-07-04"], (wk, up))
nd.close()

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
check("Chase PDF: the statement's dates, balances and due date",
      st == {"start": "2025-12-05", "end": "2026-01-04", "opening": 120418, "closing": 9566, "due": "2026-02-01"}, st)
disc = importers.parse("Discover-Statement-20250111-9876.pdf", (FIX / "Discover-Statement-20250111-9876.pdf").read_bytes())
st = disc["sections"][0].get("statement")
check("Discover PDF: the statement's balances and due date", st and st["opening"] == 123456 and st["closing"] == 20118
      and st["due"] == "2025-02-05", st)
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

check("statement PDF: its due date is kept", c.execute("SELECT due_date FROM statements WHERE account_id=?", (card,)).fetchone()[0] == "2026-02-01")
cyc = insights.card_cycle(c, card)
check("card dates: guessed from the statement", (cyc["close_day"], cyc["due_day"], cyc["source"], cyc["saved"]) == (4, 1, "statement", False), cyc)

# ================================================================ card statements in the cash flow
check("due date: later the same month", insights._due_after(dt.date(2026, 12, 4), 29) == dt.date(2026, 12, 29))
check("due date: early the next month", insights._due_after(dt.date(2026, 12, 17), 5) == dt.date(2027, 1, 5))
check("closing on the 31st in February", insights._close_on_or_before(dt.date(2027, 3, 5), 31) == dt.date(2027, 2, 28))
check("closing day from a due day", insights.card_cycle(c, checking)["close_day"] is None)

k = store.connect(str(tmp / "cards.db"))
store.init(str(tmp / "cards.db"))
k = store.connect(str(tmp / "cards.db"))
chk = store.save_account(k, {"name": "Checking", "type": "checking"})
cc = store.save_account(k, {"name": "Card", "type": "credit_card"})
store.set_balance(k, chk, "2026-06-01", 500000)
kc = {r["name"]: r["id"] for r in k.execute("SELECT id, name FROM categories")}


def kt(acct, d, payee, cents, category="Shopping"):
    k.execute("""INSERT INTO transactions(account_id, date, original_date, payee, original_description, amount, category_id)
                 VALUES (?,?,?,?,?,?,?)""", (acct, d, d, payee, payee, cents, kc[category]))


kt(cc, "2026-04-20", "Hardware", -30000)                 # April 11 - May 10: $300, paid June 1
kt(chk, "2026-06-01", "CARD AUTOPAY", -30000, "Transfer")
kt(cc, "2026-06-01", "Payment thank you", 30000, "Transfer")
kt(cc, "2026-05-15", "Groceries", -20000)               # May 11 - June 10: $500, not paid yet
kt(cc, "2026-06-09", "Shoes", -30000)
kt(cc, "2026-06-12", "Lunch", -10000)                   # June 11 -: $100 so far
k.commit()
insights.save_card_cycle(k, cc, {"close_day": 10, "due_day": 5, "pay_from": chk})
f = insights.forecast(k, chk, 90, today=dt.date(2026, 6, 20))
cards_ = {x["name"]: x for x in f["cards"]}
ev = [e for e in f["events"] if e.get("card_id") == cc]
check("card: the closed statement is due on its date, worked out from the charges", ev and ev[0]["date"] == "2026-07-05"
      and ev[0]["amount"] == -50000 and ev[0]["guess"], ev[:1])
check("card: the open statement is an estimate", len(ev) >= 2 and ev[1]["date"] == "2026-08-05" and ev[1]["guess"] and ev[1]["so_far"] == 10000, ev[1:2])
check("card: the panel shows the last statement and the open one",
      cards_["Card"]["last"]["amount"] == 50000 and cards_["Card"]["current"]["so_far"] == 10000)
check("card: the earlier statement was paid", insights.card_plans(k, dt.date(2026, 6, 2), dt.date(2026, 6, 30), [])[0]["last"]["settled"])
check("card: the old payment isn't counted twice", not any(e["name"] == "CARD AUTOPAY" for e in f["events"]) and f["daily_other"] == 0, f["daily_other"])
late = insights.forecast(k, chk, 30, today=dt.date(2026, 7, 8))
lev = [e for e in late["events"] if e.get("card_id") == cc]
check("card: due and not paid yet: expected tomorrow", lev and lev[0]["date"] == "2026-07-09" and lev[0]["late"] == "2026-07-05", lev[:1])
kt(cc, "2026-07-03", "Payment thank you", 50000, "Transfer")
k.commit()
check("card: once paid, it's gone", not [e for e in insights.forecast(k, chk, 30, today=dt.date(2026, 7, 8))["events"]
                                         if e.get("card_id") == cc and e["date"] < "2026-08-01"])
other = store.save_account(k, {"name": "Other checking", "type": "checking"})
store.set_balance(k, other, "2026-06-01", 1000)
check("card: paid from another account, it's left out here",
      not [e for e in insights.forecast(k, other, 90, today=dt.date(2026, 6, 20))["events"] if e.get("card_id")])
expect_error("card dates: both days needed", lambda: insights.save_card_cycle(k, cc, {"close_day": 10}))
expect_error("card dates: a day of the month", lambda: insights.save_card_cycle(k, cc, {"close_day": 40, "due_day": 5}))
expect_error("card dates: only for a card", lambda: insights.save_card_cycle(k, chk, {"close_day": 10, "due_day": 5}))
expect_error("card dates: paid from checking or savings", lambda: insights.save_card_cycle(k, cc, {"close_day": 10, "due_day": 5, "pay_from": cc}))
insights.forget_card_cycle(k, cc)
g = insights.card_cycle(k, cc, today=dt.date(2026, 7, 8))
check("card dates: guessed from payments when there's no statement", g["due_day"] in (1, 2, 3) and g["pay_from"] == chk and not g["saved"], g)

# ---- an autopay on the 11th, with extra payments through the month
check("usual payment day: the one that repeats, not the middle", insights._usual_day(
    ["2026-07-11", "2026-07-31", "2026-08-07", "2026-08-14", "2026-08-28", "2026-09-04", "2026-09-11", "2026-09-21", "2026-09-25",
     "2026-10-03", "2026-10-11", "2026-11-01", "2026-11-10", "2026-11-14", "2026-11-27", "2026-12-11", "2026-12-17", "2026-12-23"]) == 11)
check("usual payment day: a weekend doesn't move it", insights._usual_day(["2026-08-21", "2026-09-22", "2026-10-22", "2026-11-23"]) == 22)
xc = store.save_account(k, {"name": "Extra card", "type": "credit_card"})
xk = store.save_account(k, {"name": "Extra checking", "type": "checking"})
kt(xc, "2026-10-20", "Shop", -100000)                    # Oct 17 - Nov 16: $1,000, due Dec 11
kt(xc, "2026-11-20", "Shop", -80000)                     # Nov 17 - Dec 16: $800, due Jan 11
kt(xc, "2026-12-18", "Shop", -5000)                      # Dec 17 -: $50 so far
k.commit()
insights.save_card_cycle(k, xc, {"close_day": 16, "due_day": 11, "pay_from": xk})
day_ = dt.date(2026, 12, 26)
xplan = lambda: next(p for p in insights.card_plans(k, day_, dt.date(2027, 2, 20), []) if p["account_id"] == xc)
xdue = lambda: {e["late"] if e.get("late") else e["date"]: -e["amount"] for e in xplan()["events"]}
store.set_balance(k, xk, "2026-12-05", 500000)
day_ = dt.date(2026, 12, 14)
check("card: due, and the paying account's data stops before it: still expected", "2026-12-11" in xdue(), xdue())
store.set_balance(k, xk, "2026-12-14", 500000)
check("card: due, and the paying account's data is past it: taken as paid", "2026-12-11" not in xdue() and xplan()["last"]["assumed"], xplan()["last"])
day_ = dt.date(2026, 12, 26)
check("card: the next statement is still due", xdue()["2027-01-11"] == 80000, xdue())
store.set_balance(k, xc, "2026-12-26", 65000)            # $200 of extra payments came off the closed statement
check("card: extra payments before the close come off it", xdue()["2027-01-11"] == 60000 and xplan()["current"]["so_far"] == 5000, xplan())
store.set_balance(k, xc, "2026-12-26", 3000)             # everything closed is paid, and $20 of what's open
check("card: paid ahead: only what's still owed is left", "2027-01-11" not in xdue() and xplan()["last"]["settled"]
      and xplan()["current"]["so_far"] == 3000, xplan())
store.set_balance(k, xc, "2026-12-26", 90000)            # more owed than charged (pending charges): the charges stand
check("card: a higher balance doesn't add to a statement", xdue()["2027-01-11"] == 80000, xdue())

# What the bank says is due, typed in
kt(xc, "2026-12-20", "Payment thank you", 20000, "Transfer")
k.commit()
check("amount due: worked out until it's typed", xdue()["2027-01-11"] == 60000 and not xplan()["last"]["exact"], xdue())
insights.save_card_due(k, xc, 68500, today=day_)
lp = xplan()["last"]
check("amount due: as typed, with what was already paid left alone", xdue()["2027-01-11"] == 68500 and lp["exact"] and lp["typed"] == "2026-12-26"
      and lp["amount"] == 88500, (xdue(), lp))
check("amount due: the open statement isn't touched", not xplan()["current"]["typed"])
kt(xc, "2026-12-28", "Payment thank you", 10000, "Transfer")
k.commit()
day_ = dt.date(2026, 12, 29)
check("amount due: a later payment comes off it", xdue()["2027-01-11"] == 58500, xdue())
day_ = dt.date(2027, 1, 20)
check("amount due: not carried to the next statement", xplan()["last"]["close"] == "2027-01-16" and not xplan()["last"]["typed"], xplan()["last"])
day_ = dt.date(2026, 12, 29)
insights.save_card_due(k, xc, 0, today=dt.date(2026, 12, 28))
check("amount due: nothing left", "2027-01-11" not in xdue() and xplan()["last"]["settled"], xdue())
insights.save_card_due(k, xc, None)
check("amount due: back to working it out", xdue()["2027-01-11"] == 50000 and not xplan()["last"]["typed"], xdue())
expect_error("amount due: only for a card", lambda: insights.save_card_due(k, xk, 100))
expect_error("amount due: not below zero", lambda: insights.save_card_due(k, xc, -1))

# ---- one payee, two fixed amounts every month: two bills
store.init(str(tmp / "split.db"))
sp = store.connect(str(tmp / "split.db"))
sa = store.save_account(sp, {"name": "Checking", "type": "checking"})
store.set_balance(sp, sa, "2026-01-01", 900000)
spc = {r["name"]: r["id"] for r in sp.execute("SELECT id, name FROM categories")}


def st(d, payee, cents, category):
    sp.execute("""INSERT INTO transactions(account_id, date, original_date, payee, original_description, amount, category_id)
                  VALUES (?,?,?,?,?,?,?)""", (sa, d, d, payee, payee, cents, spc[category]))


for m in range(1, 12):
    if m in (3, 7):
        st(f"2026-{m:02d}-16", "COLLEGE PLAN CONTRIB", -15500, "Education")   # both at once
    else:
        st(f"2026-{m:02d}-16", "COLLEGE PLAN CONTRIB", -7500, "Education")
        st(f"2026-{m:02d}-18", "COLLEGE PLAN CONTRIB", -8000, "Education")
    st(f"2026-{m:02d}-05", "STREAMING CO", -1000 if m <= 6 else -1200, "Subscriptions")  # a price change: one bill
    st(f"2026-{m:02d}-02", "LESSONS", -1400, "Kids")
    st(f"2026-{m:02d}-05", "LESSONS", -4500, "Kids")
    if m <= 4:
        st(f"2026-{m:02d}-09", "LESSONS", -1200, "Kids")   # stopped in April
sp.commit()
lessons_key = insights.key_of(sa, "LESSONS", -1)
insights.mark(sp, lessons_key, "yes", "month")
day = dt.date(2026, 12, 14)
got = insights.find(sp, day)["items"]
plan = sorted((r for r in got if r["name"] == "COLLEGE PLAN CONTRIB"), key=lambda r: r["usual"])
check("split: two amounts a month are two bills", [(r["usual"], r["next"]) for r in plan] == [(-8000, "2026-12-18"), (-7500, "2026-12-16")],
      [(r["usual"], r["next"]) for r in plan])
check("split: both still match the payee's transactions", len({r["of"] for r in plan}) == 1 and all(r["key"] != r["of"] for r in plan))
check("split: a paid-together month counts for both", all(r["count"] == 11 and not r["varies"] for r in plan), [r["count"] for r in plan])
pk = {t["amount"]: t["recurring"] for t in insights.attach_recurring(
    sp, [dict(t) for t in sp.execute("SELECT * FROM transactions WHERE payee='COLLEGE PLAN CONTRIB'")], day)}
check("split: the marker is each amount's own bill, or the payee when paid together",
      (pk[-7500]["key"], pk[-8000]["key"], pk[-15500]["key"]) == (plan[1]["key"], plan[0]["key"], plan[0]["of"]), pk)
stream = [r for r in got if r["name"] == "STREAMING CO"]
check("split: a price change stays one bill", len(stream) == 1 and stream[0]["key"] == stream[0]["of"], stream)
les = sorted(r["usual"] for r in got if r["name"] == "LESSONS")
check("split: an amount that stopped is left out, even when you said it repeats", les == [-4500, -1400], les)
f = insights.forecast(sp, sa, 30, today=day)
check("split: both come up in the forecast", {e["amount"] for e in f["events"] if e["name"] == "COLLEGE PLAN CONTRIB"} == {-7500, -8000}
      and f["daily_other"] == 0, f["daily_other"])
k80 = plan[0]["key"]
insights.mark(sp, k80, "not")
r2 = insights.find(sp, day)
check("split: Not recurring on one leaves the other", [r["usual"] for r in r2["items"] if r["name"] == "COLLEGE PLAN CONTRIB"] == [-7500]
      and any(x["key"] == k80 for x in r2["ignored"]))
insights.mark(sp, k80, None)

# ---- your share of a shared bill
k75 = plan[1]["key"]
mine = lambda: next(r for r in insights.find(sp, day)["items"] if r["key"] == k75)
check("share: all of it by default", mine()["mine"] == -7500 and mine()["share"] is None)
insights.save_share(sp, k75, pct=50)
check("share: a percentage", mine()["mine"] == -3750 and mine()["share"] == {"pct": 50} and mine()["usual"] == -7500, mine()["mine"])
insights.save_share(sp, k75, cents=2000)
check("share: a fixed amount", mine()["mine"] == -2000 and mine()["share"] == {"cents": 2000})
insights.save_share(sp, k75, cents=99999)
check("share: never more than the bill", mine()["mine"] == -7500)
insights.save_share(sp, k75)
insights.save_amount(sp, k75, 11782)
r_ = mine()
check("amount: what you typed is used, not the past ones", (r_["usual"], r_["mine"], r_["varies"], r_["past"]["usual"]) == (-11782, -11782, False, -7500), r_)
check("amount: the forecast uses it", any(e["amount"] == -11782 for e in insights.forecast(sp, sa, 30, today=day)["events"]))
insights.save_share(sp, k75, pct=50)
check("amount: your share is of the new amount", mine()["mine"] == -5891, mine()["mine"])
def with_later(cad, *later):
    r = {"usual": -5000, "varies": True, "cadence": cad, "history": [{"date": "2026-01-05", "amount": -4000}] +
         [{"date": f"2026-{m:02d}-05", "amount": a} for m, a in enumerate(later, 3)]}
    insights._apply_amount(r, {"cents": 11782, "since": "2026-02-01"})
    return r["usual"]
check("amount: kept while later charges agree or still vary", with_later("month", -11782, -11782, -11782) == with_later("month", -9000, -11000, -12000)
      == with_later("month", -13000, -13000) == -11782)
check("amount: dropped once later charges settle on another", with_later("month", -11782, -13000, -13000, -13000) == -5000 and with_later("year", -13000, -13000) == -5000)
expect_error("amount: above zero", lambda: insights.save_amount(sp, k75, 0))
expect_error("amount: needs a bill", lambda: insights.save_amount(sp, "", 100))
insights.save_amount(sp, k75)
check("amount: back to the past charges", mine()["usual"] == -7500 and mine()["set"] is None)
expect_error("share: 1% to 99%", lambda: insights.save_share(sp, k75, pct=100))
expect_error("share: a positive amount", lambda: insights.save_share(sp, k75, cents=0))
expect_error("share: needs a bill", lambda: insights.save_share(sp, "", pct=50))
insights.save_share(sp, k75)
check("share: back to all of it", mine()["share"] is None and mine()["mine"] == -7500)
check("share: the forecast still has the whole charge", any(e["amount"] == -7500 for e in insights.forecast(sp, sa, 30, today=day)["events"]))

# ---- spending over time (Reports)
hist = insights.spending_history(sp, day)
check("history: every month from the first to this one", [m["month"] for m in hist["months"]] == [f"2026-{m:02d}" for m in range(1, 13)],
      [m["month"] for m in hist["months"]])
check("history: a month's spending", hist["months"][0]["spent"] == 7500 + 8000 + 1000 + 1400 + 4500 + 1200 and hist["months"][-1]["spent"] == 0,
      hist["months"][0])
check("history: this year so far, counted by the months gone by",
      len(hist["years"]) == 1 and hist["years"][0]["so_far"] and abs(hist["years"][0]["months"] - (11 + 14 / 31)) < 0.01, hist["years"])
check("history: one account, nothing missing", hist["complete_from"] is None)
card2 = store.save_account(sp, {"name": "New card", "type": "credit_card"})
sp.execute("INSERT INTO transactions(account_id, date, original_date, payee, original_description, amount, category_id) VALUES (?,?,?,?,?,?,?)",
           (card2, "2026-10-10", "2026-10-10", "SHOP", "SHOP", -500, spc["Shopping"]))
sp.commit()
hist = insights.spending_history(sp, day)
check("history: a new account with little spending doesn't count", insights.spending_history(sp, day)["complete_from"] is None)
sp.execute("INSERT INTO transactions(account_id, date, original_date, payee, original_description, amount, category_id) VALUES (?,?,?,?,?,?,?)",
           (card2, "2026-11-10", "2026-11-10", "SHOP", "SHOP", -900000, spc["Shopping"]))
sp.commit()
hist = insights.spending_history(sp, day)
check("history: months before an account's first transaction are flagged", (hist["complete_from"], hist["late_account"]) == ("2026-11", "New card"),
      (hist["complete_from"], hist["late_account"]))

# ---- slicing spending over time
F = lambda **k: insights.history_filter({k2: (",".join(map(str, v)) if isinstance(v, list) else v) for k2, v in k.items()})
total = {m["month"]: m["spent"] for m in hist["months"]}
shop = {m["month"]: m["spent"] for m in insights.spending_history(sp, day, F(cats=[spc["Shopping"]]))["months"]}
check("slice: one category", shop.get("2026-11") == 900000 and shop.get("2026-10") == 500, shop)
rest = {m["month"]: m["spent"] for m in insights.spending_history(sp, day, F(cats=[spc["Shopping"]], cats_out="1"))["months"]}
check("slice: all but a category", all(rest.get(k, 0) + shop.get(k, 0) == v for k, v in total.items()), (rest, shop))
top = next(r for r in store.categories(sp) if r["id"] == spc["Shopping"])["parent_id"]
if top:
    up = {m["month"]: m["spent"] for m in insights.spending_history(sp, day, F(cats=[top]))["months"]}
    check("slice: a parent brings its sub-categories", up.get("2026-11", 0) >= 900000, up)
inc_all = {m["month"]: m["income"] for m in hist["months"]}
check("slice: spending categories leave money in whole",
      all(inc_all[m["month"]] == m["income"] for m in insights.spending_history(sp, day, F(cats=[spc["Shopping"]]))["months"]))
h2 = insights.spending_history(sp, day, F(accts=[card2]))
check("slice: one account, which starts the chart", {m["month"]: m["spent"] for m in h2["months"]}.get("2026-11") == 900000 and h2["complete_from"] is None,
      (h2["complete_from"], h2["months"][-2:]))
h3 = insights.spending_history(sp, day, F(accts=[card2], accts_out="1"))
check("slice: all but an account, and nothing missing without it",
      {m["month"]: m["spent"] for m in h3["months"]}.get("2026-11", 0) == total["2026-11"] - 900000 and h3["complete_from"] is None, h3["complete_from"])
big = sp.execute("SELECT id FROM transactions WHERE amount = -900000").fetchone()["id"]
store.set_tags(sp, big, ["remodel"])
sp.commit()
tid = sp.execute("SELECT id FROM tags WHERE name = 'remodel'").fetchone()["id"]
ht = {m["month"]: m["spent"] for m in insights.spending_history(sp, day, F(tags=[tid]))["months"]}
check("slice: a tag", ht == {"2026-11": 900000, "2026-12": 0}, ht)
hn = {m["month"]: m["spent"] for m in insights.spending_history(sp, day, F(tags=[tid], tags_out="1"))["months"]}
check("slice: all but a tag", hn.get("2026-11", 0) == total["2026-11"] - 900000, hn)
check("slice: the tag list has ids", all("id" in t for t in store.tag_list(sp)))

# ---- a tag on part of a split transaction counts only that part
pt = sp.execute("""INSERT INTO transactions(account_id, date, original_date, payee, original_description, amount)
                    VALUES (?,?,?,?,?,?)""", (sa, "2026-10-10", "2026-10-10", "PART STORE", "PART STORE", -10000)).lastrowid
other = sp.execute("""INSERT INTO transactions(account_id, date, original_date, payee, original_description, amount, category_id)
                       VALUES (?,?,?,?,?,?,?)""", (sa, "2026-10-11", "2026-10-11", "PHARMACY", "PHARMACY", -500, spc["Groceries"])).lastrowid
store.set_tags(sp, other, ["PartHSA"])
halves = lambda **k: [{"category_id": spc["Groceries"], "amount": -7000}, dict({"category_id": spc["Gifts"], "amount": -3000}, **k)]
got = store.set_splits(sp, pt, halves(tags=["PartHSA", "parthsa", "Other"]))
check("part tag: on its line only", got["tags"] == [] and [s["tags"] for s in got["splits"]] == [[], ["Other", "PartHSA"]], got["splits"])
ptx = store.transactions(sp, {"tag": "parthsa"})
check("part tag: the filter finds it", {t["id"] for t in ptx["transactions"]} == {pt, other})
check("part tag: only that part adds up", ptx["totals"]["outflow"] == -3500 and ptx["totals"]["count"] == 2, ptx["totals"])
ptag = next(t for t in store.tag_list(sp) if t["name"] == "PartHSA")
check("part tag: counted as a transaction with the tag", ptag["count"] == 2, ptag)
prep = insights.period_report(sp, "2026-10-01", "2026-10-31")
check("part tag: Reports counts only that part", next(g for g in prep["tags"] if g["name"] == "PartHSA")["amount"] == -3500, prep["tags"])
check("part tag: and so does For taxes", next(t for t in prep["tax"] if t.get("tag") == "PartHSA")["amount"] == 3500, prep["tax"])
hist = lambda **k: {m["month"]: m["spent"] for m in insights.spending_history(sp, day, F(tags=[ptag["id"]], **k))["months"]}.get("2026-10")
whole = {m["month"]: m["spent"] for m in insights.spending_history(sp, day)["months"]}["2026-10"]
check("part tag: Spending over time, only it and all but it", (hist(), hist(tags_out="1")) == (3500, whole - 3500), (hist(), whole))
check("part tag: search finds it", pt in {t["id"] for t in store.transactions(sp, {"q": "parthsa"})["transactions"]})
check("part tag: with the other part's category, it isn't there",
      pt not in {t["id"] for t in store.transactions(sp, {"tag": "PartHSA", "category_id": str(spc["Groceries"])})["transactions"]}
      and pt in {t["id"] for t in store.transactions(sp, {"tag": "PartHSA", "category_id": str(spc["Gifts"])})["transactions"]})
two = store.transactions(sp, {"tag": "PartHSA,Other"})
check("part tag: two tags on one line", [t["id"] for t in two["transactions"]] == [pt] and two["totals"]["outflow"] == -3000, two["totals"])
rowsx = [r for r in store.export_csv(sp, {"tag": "PartHSA"}).splitlines() if "PART STORE" in r]
check("part tag: the CSV has only that line", len(rowsx) == 1 and "-30.00" in rowsx[0], rowsx)
rowsx = [r for r in store.export_csv(sp, {"q": "PART STORE"}).splitlines() if "PART STORE" in r]
check("part tag: unfiltered, each line shows its own tags", len(rowsx) == 2 and sum("PartHSA" in r for r in rowsx) == 1, rowsx)
store.set_splits(sp, pt, halves(tags=["PartHSA"]), tags=["PartHSA"])
check("part tag: on the whole and a line, it's counted once", store.transactions(sp, {"tag": "PartHSA"})["totals"]["outflow"] == -10500
      and next(g for g in insights.period_report(sp, "2026-10-01", "2026-10-31")["tags"] if g["name"] == "PartHSA")["amount"] == -10500)
store.set_splits(sp, pt, halves(tags=["PartHSA"], hidden=True), tags=[])
check("part tag: a hidden line doesn't count", store.transactions(sp, {"tag": "PartHSA"})["totals"]["outflow"] == -500)
check("part tag: Remove tag takes it off the part too", store.bulk_update(sp, [pt], {"remove_tag": "PartHSA"}) == 1
      and store.get_transaction(sp, pt)["splits"][1]["tags"] == [])
store.set_splits(sp, pt, halves(tags=["Lonely"]))
store.set_splits(sp, pt, [])
check("part tag: gone with the split", not any(t["name"] == "Lonely" for t in store.tag_list(sp))
      and not sp.execute("SELECT COUNT(*) FROM split_tags").fetchone()[0])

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
