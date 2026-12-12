"""Add-ons: cards and their sandbox, what's shown on the dashboard and report, masking, and bank layouts.

Run from anywhere: python tests/test_addons.py
"""
import base64
import datetime as dt
import json
import os
import re
import sys
import tempfile
import time
from pathlib import Path

APP = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(APP), str(APP / "tests")]
import addons  # noqa: E402
import demo  # noqa: E402
import inbox  # noqa: E402
import layouts  # noqa: E402
import masking  # noqa: E402
import pdfmaker  # noqa: E402
import report  # noqa: E402
import store  # noqa: E402

tmp = Path(tempfile.mkdtemp())
c = store.connect(demo.build(tmp / "finance.db"))
fails = []


def check(label, cond, detail=""):
    print(("PASS " if cond else "FAIL ") + label + (f"  [{detail}]" if detail and not cond else ""))
    if not cond:
        fails.append(label)


def refused(fn, *a, **k):
    try:
        fn(*a, **k)
    except store.UserError as e:
        return str(e)
    return ""


month = store.today()[:7]
last = store._month_add(month, -1)

# ---------------------------------------------------------------- the app's own cards, and the numbers behind them
items = addons.load(c)
check("every card that comes with the app is valid", len(items) >= 8 and not [i for i in items if "error" in i], [i for i in items if "error" in i])
box = addons.Sandbox(c)
for i in items:
    ran = box.run(i["addon"])
    check(f"card runs: {i['id']}", bool(ran["rows"]) or i["id"] == "app-over-budget", i["id"])
spent = box.query("SELECT -SUM(amount) FROM entries WHERE kind = 'expense' AND month = :last_month")[1][0][0]
check("entries add up to the app's own spending", spent == store._summarize(store._month_lines(c, last + "-01", store._month_end(last)))[1], spent)
b = store.to_invest(c, last)
check("months match the app's left over", box.query("SELECT income, spending, left_over FROM months WHERE month = :last_month")[1]
      == [[b["income"], b["spending"], b["amount"]]])
nw = store.dashboard(c)["net_worth"]
check("networth ends at today's net worth", box.query("SELECT net FROM networth ORDER BY date DESC LIMIT 1")[1] == [[nw]])
check("account numbers aren't in the sandbox", "4410" not in json.dumps(box.query("SELECT * FROM accounts")))

# ---------------------------------------------------------------- what a card can't do
for label, sql in (("change anything", "WITH a AS (SELECT 1) DELETE FROM entries"), ("read settings", "SELECT * FROM settings"),
                   ("run two statements", "SELECT 1; DROP TABLE entries"), ("use PRAGMA", "PRAGMA database_list"),
                   ("load code", "SELECT load_extension('x') FROM entries"), ("open files", "ATTACH 'x.db' AS y"),
                   ("fill the memory", "SELECT zeroblob(1000000000)")):
    check(f"a card can't {label}", bool(refused(box.query, sql)))
t0 = time.monotonic()
check("a card that never ends is stopped", "longer" in refused(
    box.query, "WITH RECURSIVE x(a) AS (SELECT 1 UNION ALL SELECT a + 1 FROM x) SELECT COUNT(*) FROM x") and time.monotonic() - t0 < 10)
check("the sandbox still works after refusing", box.query("SELECT COUNT(*) FROM entries")[1][0][0] > 500)
hidden = addons.Sandbox(c, payees=False)
check("shops and account names can be held back", hidden.query("SELECT DISTINCT payee, account FROM entries")[1] == [["(hidden)", "(hidden)"]]
      and hidden.query("SELECT DISTINCT name, bank FROM accounts")[1] == [["(hidden)", "(hidden)"]])

# ---------------------------------------------------------------- reading what people paste
CARD = {"type": "card", "title": "Coffee", "show": "number", "sql": "SELECT -SUM(amount) AS spent FROM entries WHERE payee LIKE '%Coffee%'",
        "columns": {"spent": "money"}}
check("a bare card reads", addons.read_text(json.dumps(CARD)) == CARD)
check("a chatty AI reply reads", addons.read_text(f"Sure! Here's your card:\n```json\n{json.dumps(CARD, indent=2)}\n```\nEnjoy {{it}}.") == CARD)
check("text with no card says so", "no add-on" in refused(addons.read_text, "Sorry, I can't"))
check("broken JSON says so", "valid JSON" in refused(addons.read_text, '{"type": "card",, }'))
for label, change, words in (("a title", {"title": ""}, "title"), ("a known show", {"show": "pie"}, "show"), ("a SELECT", {"sql": "DELETE FROM x"}, "SELECT"),
                             ("known formats", {"columns": {"spent": "euros"}}, "columns"), ("a known place", {"where": ["tv"]}, "where")):
    check(f"a card needs {label}", words in refused(addons.validate, {**CARD, **change}))
check("bars need a number", "number" in refused(box.run, addons.validate({**CARD, "show": "bars", "sql": "SELECT payee, date FROM entries LIMIT 3"})))
guide = addons.guide("cards")
check("the guide's example card works", bool(addons.check(c, guide)["result"]["rows"]))
check("every table in the guide exists, and the other way round", set(re.findall(r"^\*\*`(\w+)`\*\*", guide, re.M)) == set(addons.TABLES))
check("what an AI is told has no amounts or shops", "Groceries" in addons.describe(c) and not re.search(r"\d{2}|Luna", addons.describe(c)))

# ---------------------------------------------------------------- what's shown, and in what order
store.save_settings(c, {"dashboard_layout": ""})  # as a new user has it
check("to start with, the built-in parts are on and cards are off",
      [p["id"] for p in addons.layout(c, "dashboard") if p["on"]] == [k for k, _ in addons.BUILT_IN["dashboard"]])
before = report.render_html(report.data(c, last))
check("a fresh report has its usual parts in order", [before.index(x) for x in ("By category", "Savings buckets", "Biggest purchases")]
      == sorted(before.index(x) for x in ("By category", "Savings buckets", "Biggest purchases")))
check("the report is headed with the household's name", "The Parker Family · Monthly report" in before)
aid = addons.save(c, CARD)
check("a saved card is switched on", next(p for p in addons.layout(c, "dashboard") if p["id"] == aid)["on"])
check("a saved card runs on the dashboard", addons.run_cards(c, "dashboard")[aid]["rows"][0][0] > 0)
second = addons.save(c, CARD)
check("a second card with the same title gets its own file", second != aid and second.startswith(aid))
addons.save(c, {**CARD, "title": "Coffee runs"}, replace=second)
check("replacing a card keeps its place", next(p for p in addons.layout(c, "dashboard") if p["id"] == second)["title"] == "Coffee runs")
parts = addons.layout(c, "report")
addons.save_layout(c, "report", [{"id": aid, "on": True}, {"id": "top", "on": True}, {"id": "categories", "on": True}, {"id": "buckets", "on": False}])
html = report.render_html(report.data(c, last))
check("the report follows the chosen order", html.index("Coffee") < html.index("Biggest purchases") < html.index("By category"))
check("a hidden part is left out", "Savings buckets" not in html)
check("the plain-text report follows it too", "Coffee:" in report.render_text(report.data(c, last)) and "Savings buckets (start" not in report.render_text(report.data(c, last)))
store.save_settings(c, {"report_voice": "i"})
html = report.render_html(report.data(c, last))
check("a report for one person says I, not we", "I spent" in html and " our " not in html and report.subject(report.data(c, last)).startswith("My spending"))
store.save_settings(c, {"report_voice": ""})
addons.save_layout(c, "report", [dict(p, on=True) for p in parts])
d = report.data(c, last)
check("every card can go in the email", all(x["title"].replace("'", "&#x27;") in report.render_html(d) for x in d["cards"].values()))
check("last month's report uses last month's numbers", next(x for k, x in d["cards"].items() if k == "app-budget-used")["rows"][0][0]
      == store.to_invest(c, last)["spending"])
(addons.folder(c) / "broken.json").write_text("{nope", encoding="utf-8")
check("a broken file is reported and the rest still work", [i["id"] for i in addons.load(c) if "error" in i] == ["my-broken"] and addons.run_cards(c, "dashboard"))
addons.remove(c, aid)
check("a removed card is gone", aid not in [p["id"] for p in addons.layout(c, "dashboard")])
check("only add-on files can be removed", bool(refused(addons.remove, c, "my-../finance")) and bool(refused(addons.remove, c, "app-top-shops")))

# ---------------------------------------------------------------- masking
CSV = ("Posted,Payee Name,Card No.,Out,In,Kind\n01/05/2026,JUNIPER LANE 0031,9977,25.10,,Shopping\n01/06/2026,\"Smith, Robin\",9977,,40.00,Payment\n"
       "01/09/2026,CORNER FUEL,9977,31.00,,Gas\n")
m = masking.mask_file("activity.csv", CSV.encode())["text"]
check("masking keeps a CSV's column names", m.splitlines()[0] == "Posted,Payee Name,Card No.,Out,In,Kind", m.splitlines()[0])
check("masking hides shops, people, numbers", not re.search(r"JUNIPER|Robin|Smith|FUEL|[0-8]", "\n".join(m.splitlines()[1:])), m)
no_head = masking.mask_file("x.csv", b"01/05/2026,ROBIN SMITH,25.10\n01/06/2026,JUNIPER,9.00\n")["text"]
check("a CSV without column names hides every row", not re.search(r"ROBIN|JUNIPER|[0-8]", no_head), no_head)
check("bank names are kept as whole phrases only", masking.mask("Capital One 1234, Robin Capital") == "Capital One 9999, Xxxxx Xxxxxxx", masking.mask("Capital One 1234, Robin Capital"))
check("file names are masked too", masking.mask_name("Robin_Smith_2026-01.pdf") == "Xxxxx_Xxxxx_9999-99.pdf", masking.mask_name("Robin_Smith_2026-01.pdf"))

# ---------------------------------------------------------------- bank layouts: CSV
for text in re.findall(r"```json\n(.*?)```", addons.guide("banks"), re.S):
    check("the guide's example layout is valid", addons.validate(json.loads(text))["type"] == "bank")
LAY = {"type": "bank", "name": "Meadow card CSV", "bank": "Meadow Bank", "account_type": "credit_card", "file": "csv",
       "columns": {"date": "Posted", "description": "Payee Name", "debit": "Out", "credit": "In", "category": "Kind", "account_number": "Card No."},
       "transfers": ["Smith"]}
r = layouts.test(addons.validate(LAY), "activity.csv", CSV.encode())
check("a CSV layout reads the file", r["ok"] and [x["amount"] for x in r["rows"]] == [-2510, 4000, -3100] and r["rows"][1]["hint"] == "transfer", r)
wrong = layouts.test(addons.validate({**LAY, "columns": {"date": "When", "description": "Payee Name", "amount": "Out"}}), "a.csv", CSV.encode())
check("a layout for other columns says which are missing", not wrong["ok"] and "when" in wrong["feedback"])


def upload(name, raw, **kw):
    return {"filename": name, "content": base64.b64encode(raw).decode(), **kw}


lid = addons.save(c, LAY)
pv = store.import_preview(c, upload("activity.csv", CSV.encode()))
check("importing uses the new layout", pv["format"] == "layout:" + lid and pv["sections"][0]["account_ref"] == "9977", pv["format"])
card = store.save_account(c, {"name": "Meadow Card", "institution": "Meadow Bank", "type": "credit_card", "external_id": "9977"})
pv = store.import_preview(c, upload("activity.csv", CSV.encode()))
check("the card number finds the account", pv["sections"][0]["account_id"] == card and pv["sections"][0]["account_match"] == "id")

watch = tmp / "downloads"
watch.mkdir()
store.save_settings(c, {"watch_enabled": "1", "watch_folder": str(watch)})


def drop(name, raw):
    (watch / name).write_bytes(raw)
    os.utime(watch / name, (time.time() - 60,) * 2)


drop("activity.csv", CSV.encode())
got = inbox.scan(c)["new"]
check("files like it import by themselves from then on", [(g["status"], g["added"]) for g in got] == [("imported", 3)], got)

# ---------------------------------------------------------------- bank layouts: PDF


def statement(closing="$138.10", extra=()):
    def at(x, y, t, right=False):
        return (x, y, t, 8, False, right)

    def row(y, d, t, a):
        return [at(40, y, d), at(90, y, t), at(420, y, a, True)]
    return pdfmaker.text_pdf([[at(40, 760, "Meadow Bank"), at(40, 745, "Statement Period 12/09/2025 - 01/08/2026"), at(40, 730, "Account ending in 9977"),
                               at(40, 715, "Previous Balance"), at(250, 715, "$100.00", True), at(40, 705, "New Balance"), at(250, 705, closing, True),
                               at(40, 690, "Payments and Credits"), *row(680, "12/20", "PAYMENT RECEIVED", "$100.00"),
                               at(40, 660, "Purchases"), *row(650, "12/28", "JUNIPER LANE 0031", "$88.10"), *row(640, "01/03", "CORNER FUEL", "$50.00"),
                               *[x for e in extra for x in row(*e)]]])


PDF = {"type": "bank", "name": "Meadow card statement", "bank": "Meadow Bank", "account_type": "credit_card", "file": "pdf",
       "identify": ["Meadow Bank", "Statement Period"], "period_end": r"Statement Period \S+ - (?P<date>\d{2}/\d{2}/\d{4})",
       "account_number": r"Account ending in (?P<digits>\d{4})", "opening_balance": r"Previous Balance\s+(?P<amount>-?\$[\d,]+\.\d{2})",
       "closing_balance": r"New Balance\s+(?P<amount>-?\$[\d,]+\.\d{2})",
       "row": r"^\s*(?P<date>\d{2}/\d{2})\s+(?P<description>\S.*?)\s{2,}(?P<amount>-?\$?[\d,]+\.\d{2})\s*$",
       "sections": [{"heading": r"^\s*Payments and Credits\s*$", "money": "in", "transfer": True}, {"heading": r"^\s*Purchases\s*$", "money": "out"}],
       "purchases": "positive", "file_name": "meadow_*.pdf"}
masked = masking.mask_file("s.pdf", statement())["text"]
check("a masked PDF keeps its headings and hides the rest", "Statement Period 99/99/9999" in masked and not re.search(r"JUNIPER|CORNER|Meadow|[0-8]",
                                                                                                                   masked.split("\n", 1)[1]), masked)
r = layouts.test(addons.validate(PDF), "s.pdf", statement())
check("a PDF layout reads the statement", [(x["date"], x["amount"]) for x in r["rows"]]
      == [("2025-12-20", 10000), ("2025-12-28", -8810), ("2026-01-03", -5000)], r["rows"])
check("it adds up to the statement's balances", r["ok"] and r["checked"] and r["balance"] == {"date": "2026-01-08", "amount": 13810}, r)
bad = layouts.test(addons.validate({**PDF, "sections": []}), "s.pdf", statement())
check("wrong signs are caught", not bad["ok"] and "do NOT add up" in bad["feedback"])
tight = {**PDF, "row": PDF["row"].replace(r"(?P<amount>-?\$?[\d,]+\.\d{2})", r"(?P<amount>\$\d{3}\.\d{2})")}
bad = layouts.test(addons.validate(tight), "s.pdf", statement())
check("missed lines go back to the AI masked", "99/99" in bad["feedback"] and not re.search(r"JUNIPER|88\.10", bad["feedback"]), bad["feedback"])
for pattern in (r"(?P<date>(\d+)+)(?P<description>.)(?P<amount>.)", r"(?P<date>\d)(?P<description>(?:\w|\s+)*)(?P<amount>.)"):
    check("a pattern that could run forever is refused", "forever" in refused(addons.validate, {**PDF, "row": pattern}))
check("a pattern without its groups is refused", "named groups" in refused(addons.validate, {**PDF, "row": r"\d+"}))

addons.save(c, PDF)
drop("meadow_jan.pdf", statement())
drop("recipe.pdf", statement())
got = inbox.scan(c)["new"]
check("PDFs named the layout's way are picked up, others aren't opened", [g["filename"] for g in got] == ["meadow_jan.pdf"], got)
check("a statement that adds up imports by itself", got[0]["status"] == "imported", got)
drop("meadow_feb.pdf", statement(closing="$999.00", extra=[(630, "01/04", "PK MERIDIAN", "$7.00")]))
got = inbox.scan(c)["new"]
check("one that doesn't add up waits for a look", got[0]["status"] == "review" and "add up" in got[0]["message"], got)
check("Chase, Ally and Discover files still read as before", store.import_preview(c, upload(
    "20260104-statements-4321-.pdf", pdfmaker.chase_statement()))["format"] == "chase_statement")
check("an unknown PDF is marked as one to teach", store.import_preview(c, upload("x.pdf", pdfmaker.text_pdf([[(40, 700, "Hello", 8, False, False)]])))["unknown"])

print(f"\n{len(fails)} failure(s)")
sys.exit(1 if fails else 0)
