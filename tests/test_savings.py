"""Savings categories: marked on a category, left out of a page's totals with its switch, shown apart in the report.

Run from anywhere: python tests/test_savings.py
"""
import datetime as dt
import re
import sys
import tempfile
from pathlib import Path

APP = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(APP))
import pdftext  # noqa: E402
import report  # noqa: E402
import store  # noqa: E402

tmp = Path(tempfile.mkdtemp())
db = str(tmp / "t.db")
store.init(db)
c = store.connect(db)
fails = []


def check(label, cond, detail=""):
    print(("PASS " if cond else "FAIL ") + label + (f"  [{detail}]" if detail and not cond else ""))
    if not cond:
        fails.append(label)


month = dt.date.today().strftime("%Y-%m")
day = month + "-05"
acct = c.execute("INSERT INTO accounts (name, type) VALUES ('Checking', 'checking')").lastrowid
cat = {r["name"]: r["id"] for r in c.execute("SELECT id, name FROM categories")}
invest = store.save_category(c, {"name": "Investing", "kind": "expense", "budget": 50000})
roth = store.save_category(c, {"name": "Roth IRA", "parent_id": invest})
c.execute("UPDATE categories SET budget = 40000 WHERE id = ?", (cat["Groceries"],))


def txn(payee, cents, category):
    c.execute("""INSERT INTO transactions (account_id, date, original_date, payee, amount, category_id)
                 VALUES (?,?,?,?,?,?)""", (acct, day, day, payee, cents, category))


txn("PAYROLL", 500000, cat["Paycheck"])
txn("GROCER", -30000, cat["Groceries"])
txn("VANGUARD", -50000, roth)
c.commit()


def dash(off=False):
    store.leave_out_savings(c, off)
    try:
        return store.dashboard(c)
    finally:
        store.leave_out_savings(c, False)


check("nothing is savings yet", not store.savings_ids(c))
check("with no savings categories, the switch changes nothing", dash(True)["spending"] == dash()["spending"] == 80000)

store.save_category(c, {"savings": True}, invest)
check("marking a category savings covers its sub-categories", store.savings_ids(c) == {invest, roth})
check("a category edit that doesn't mention savings keeps it",
      store.save_category(c, {"name": "Investing"}, invest) and store.savings_ids(c) == {invest, roth})

d_on, d_off = dash(), dash(True)
check("switch on: savings count as spending", d_on["spending"] == 80000, d_on["spending"])
check("switch off: they don't", d_off["spending"] == 30000, d_off["spending"])
check("switch off: their budget leaves the budget total", d_on["budget_total"] - d_off["budget_total"] == 50000,
      (d_on["budget_total"], d_off["budget_total"]))
check("switch off: not in spending by category", all(r["category_id"] != invest for r in d_off["by_category"]))
check("income is the same either way", d_on["income"] == d_off["income"] == 500000)

store.leave_out_savings(c)
b = store.budget(c, month)
cmp_ = store.compare(c, [month])
store.leave_out_savings(c, False)
check("Budget: savings rows are left out", not any(r["category_id"] in (invest, roth) for r in b["rows"]))
check("Compare: totals leave savings out", cmp_["spending"] == [30000], cmp_["spending"])

# Trends has no switch: savings are always a line of their own, under total spending.
t = store.trends(c, 2)
check("Trends: savings categories aren't spending rows", not any(r["category_id"] in (invest, roth) for r in t["rows"]))
check("Trends: total spending leaves savings out", t["spending"][-1] == 30000, t["spending"])
check("Trends: savings is its own line", t["savings"][-1] == 50000 and t["has_savings"], t["savings"])
inv = store.to_invest(c, month)
check("to invest is income − spending − savings", inv["amount"] == 500000 - 30000 - 50000, inv)

# Savings buckets on Trends: the totals count what was set aside each month, not what was spent from the bucket;
# what was pulled from each bucket is listed on its own.
travel = cat["Travel"]
store.save_fund(c, travel, {"fund": True, "monthly": 20000})
txn("AIRLINE", -70000, travel)
c.commit()
t = store.trends(c, 2)
check("Trends: a bucket isn't a spending row", not any(r["category_id"] == travel for r in t["rows"]))
check("Trends: its monthly set-aside is counted", t["into_buckets"][-1] == 20000 and t["into_buckets"][0] == 20000, t["into_buckets"])
check("Trends: total spending = spending rows + set-aside, not the bucket purchase", t["spending"][-1] == 30000 + 20000, t["spending"])
pull = next((b for b in t["buckets"] if b["category_id"] == travel), None)
check("Trends: what was pulled from the bucket is shown", pull and pull["values"][-1] == 70000, pull)
check("Trends: the bottom line matches to invest",
      t["income"][-1] - t["spending"][-1] - t["savings"][-1] == store.to_invest(c, month)["amount"],
      (t["income"][-1] - t["spending"][-1] - t["savings"][-1], store.to_invest(c, month)["amount"]))
store.save_category(c, {"savings": True}, travel)
t = store.trends(c, 2)
check("Trends: a bucket that's also savings puts its set-aside in the Savings line",
      t["into_buckets"][-1] == 0 and t["savings"][-1] == 50000 + 20000 and t["spending"][-1] == 30000, (t["savings"], t["spending"]))
check("Trends: and is still listed with what was pulled", any(b["category_id"] == travel for b in t["buckets"]))
store.save_category(c, {"savings": False}, travel)
store.save_fund(c, travel, {"fund": False})
c.execute("DELETE FROM transactions WHERE payee = 'AIRLINE'")
c.commit()
check("putting them back restores everything", store.budget(c, month)["rows"] and
      any(r["category_id"] == invest for r in store.budget(c, month)["rows"]))
check("the switch only lasts for this connection", store.connect(db).execute(
    "SELECT COUNT(*) FROM lines").fetchone()[0] == 3)

# A sub-category can be savings on its own.
store.save_category(c, {"savings": False}, invest)
store.save_category(c, {"savings": True}, roth)
check("a savings sub-category alone", store.savings_ids(c) == {roth})
check("switch off leaves out just the sub-category", dash(True)["spending"] == 30000)

# The report shows spending without savings, and what went into savings separately.
r = report.data(c, month)
check("report: spending leaves savings out", r["spending"] == 30000, r["spending"])
check("report: into savings is shown apart", r["into_savings"] == 50000, r["into_savings"])
check("report: left over is income minus both", r["saved"] == 500000 - 30000 - 50000, r["saved"])
html = report.render_html(r)
check("report: an Into savings tile", "Into savings" in html and "Left over" in html)
check("report leaves the connection as it was", any(x["category_id"] == roth for x in store.budget(c, month)["rows"]))

# The attached PDF: each category's transactions add up to the number in the email.
def matches(what):
    d = report.data(c, month, details=True)
    s = {x["title"]: x["groups"] for x in d["details"]}
    check(f"{what}: categories match the email", {g["name"]: g["total"] for g in s["By category"]}
          == {x["name"].replace(" (set aside)", ""): x["actual"] for x in d["categories"] if x["actual"]}, s)
    check(f"{what}: savings match", sum(g["total"] for g in s.get("Into savings", [])) == d["into_savings"], s)
    check(f"{what}: buckets match", sum(g["total"] for g in s.get("Spent from savings buckets", [])) == d["from_funds"], s)
    return d, s


matches("PDF with a savings sub-category")
store.save_fund(c, travel, {"fund": True, "monthly": 10000})
acct_ = c.execute("SELECT id FROM accounts WHERE track_spending = 1").fetchone()[0]
trip = store.create_transaction(c, {"account_id": acct_, "date": month + "-02", "payee": "Кафе (Paris) \\ Café", "amount": -4321, "category_id": travel})
back = store.create_transaction(c, {"account_id": acct_, "date": month + "-03", "payee": "Refund", "amount": 1000, "category_id": travel})
many = [store.create_transaction(c, {"account_id": acct_, "date": month + "-04", "payee": f"Shop number {i} with quite a long name that goes on and on past the edge",
                                     "amount": -100 - i, "category_id": None}) for i in range(60)]
d, s = matches("PDF with a bucket")
check("PDF: what isn't categorized is listed too", len(s["Not categorized yet"][0]["parts"][0]["rows"]) == d["uncategorized"]["count"] == 60)
pdf = report.details_pdf(d)
text = "\n".join("  ".join(k.text for k in line) for page in pdftext.extract(pdf)[1] for line in page)
check("PDF opens and lists the purchases", "Bought from Travel" in text and "(Paris) \\ Café" in text and "$43.21" in text and "-$10.00" in text, text[:900])
check("PDF: a long list goes on to the next page", "Uncategorized (continued)" in text and "Shop number 59" in text)
check("PDF: every link goes to a page that's there", pdf.count(b"/Subtype /Link") > 5
      and all(b"%d 0 obj\n<< /Type /Page " % int(n) in pdf for n in re.findall(rb"/Dest \[(\d+) 0 R", pdf)))
start = int(pdf.split(b"startxref\n")[1].split()[0])
check("PDF's own index is right", all(pdf[int(o):].startswith(b"%d 0 obj" % (i + 1))
      for i, o in enumerate(re.findall(rb"(\d{10}) 00000 n", pdf[start:]))))
check("transactions only go when it's turned on", "details" not in report.data(c, month) and "x-amp-html" not in str(report.message(report.data(c, month), "a@example.com"))
      and not list(report.message(report.data(c, month), "a@example.com").iter_attachments()))
store.save_settings(c, {"report_details": "1"})
d = report.data(c, month)
msg = report.message(d, "a@example.com")
att = list(msg.iter_attachments())
kinds = [p.get_content_type() for p in msg.walk()]
check("Gmail's tap-to-open version comes between the plain and ordinary ones", kinds == ["multipart/mixed", "multipart/alternative",
      "text/plain", "text/x-amp-html", "text/html", "application/pdf"], kinds)
tap = report.render_dynamic(d, "<b>hi</b>")
check("tap-to-open: every transaction in the PDF is in it", all(report.html.escape(r["payee"]) in tap for s_ in d["details"] if s_["title"] in
      ("By category", "Spent from savings buckets") for g in s_["groups"] for p in g["parts"] for r in p["rows"]))
check("tap-to-open: everything starts closed, and the note is escaped", " expanded>" not in tap and "&lt;b&gt;hi" in tap)
check("tap-to-open: each section is a header and one block", tap.count("<section>") == tap.count('<header class="h">') == tap.count('</header><div class="in">'))
check("tap-to-open: none of what Gmail refuses", not any(x in tap for x in ("<title", "viewport", "!important", "onclick", "<iframe")))
was = report.DYNAMIC_MAX
report.DYNAMIC_MAX = 10
check("too long for Gmail: just the ordinary email", report.render_dynamic(d) is None and "text/x-amp-html" not in
      [p.get_content_type() for p in report.message(d, "a@example.com").walk()])
report.DYNAMIC_MAX = was
check("a draft to open in a mail app is the ordinary email", b"x-amp-html" not in report.eml(d, "a@example.com"))
check("turned on, it's attached and the email says so", len(att) == 1 and att[0].get_content_type() == "application/pdf"
      and att[0].get_filename() == report.details_name(d) and att[0].get_content().startswith(b"%PDF")
      and report.details_name(d) in report.render_html(d) and report.details_name(d) in report.render_text(d))
store.save_settings(c, {"report_details": ""})
c.execute("DELETE FROM transactions WHERE payee LIKE 'Shop number%' OR payee = 'Refund' OR payee LIKE '%Paris%'")
store.save_fund(c, travel, {"fund": False})
c.commit()

store.save_category(c, {"savings": False}, roth)
r = report.data(c, month)
check("report without savings categories is unchanged", r["into_savings"] == 0 and r["spending"] == 80000
      and "Into savings" not in report.render_html(r))

print(f"\n{len(fails)} failure(s)")
sys.exit(1 if fails else 0)
