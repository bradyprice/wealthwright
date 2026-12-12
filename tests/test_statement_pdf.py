"""Statement PDFs (Chase and Discover credit cards, Ally Bank): parsing, importing, pairing with the bank's CSV or QFX
downloads, and auto-import.

Run from anywhere: python tests/test_statement_pdf.py   (fixtures made by tests/pdfmaker.py, all made up)
"""
import base64
import os
import shutil
import sys
import tempfile
import time
from pathlib import Path

APP = Path(__file__).resolve().parent.parent
FIX = Path(__file__).parent / "fixtures"
PDF = "20260104-statements-4321-.pdf"
ALLY = "0f1e2d3c-4b5a-6978-8a9b-0c1d2e3f4a5b.pdf"
DISCOVER = "Discover-Statement-20250111-9876.pdf"
sys.path.insert(0, str(APP))
import importers  # noqa: E402
import inbox  # noqa: E402
import pdftext  # noqa: E402
import store  # noqa: E402

fails = []


def check(label, cond, detail=""):
    print(("PASS " if cond else "FAIL ") + label + (f"  [{detail}]" if detail and not cond else ""))
    if not cond:
        fails.append(label)


raw = (FIX / PDF).read_bytes()

# ---- parsing
r = importers.parse(PDF, raw)
s = r["sections"][0]
rows = s["rows"]
check("detected as a Chase statement", r["format"] == "chase_statement" and not r["warnings"], r["warnings"])
check("card's last 4 only", s["account_ref"] == "4321", s["account_ref"])
check("9 transactions across pages, incl. page 4 after an inline image", len(rows) == 9
      and any(x["description"].startswith("STREAMFLIX") for x in rows), len(rows))
check("December dates get the previous year", rows[0]["date"] == "2025-12-18" and rows[3]["date"] == "2025-12-06", rows[:4])
check("January dates get the closing year", rows[2]["date"] == "2026-01-02" and rows[-1]["date"] == "2026-01-04", rows)
check("purchases are money out", rows[3]["amount"] == -1240 and rows[6]["amount"] == -4120, rows)
check("payments and credits are money in", rows[0]["amount"] == 100000 and rows[1]["amount"] == 2499, rows)
check("card payments flagged as transfers, a merchant credit not",
      [x.get("hint") for x in rows[:3]] == ["transfer", None, "transfer"], rows[:3])
check("interest charge imported as a charge", rows[-1]["description"] == "PURCHASE INTEREST CHARGE"
      and rows[-1]["amount"] == -321, rows[-1])
check("sentence on page 2 isn't a transaction", all("written" not in x["description"] for x in rows))
check("closing balance (owed, positive)", s["balance"] == {"date": "2026-01-04", "amount": 9566}, s["balance"])
other = importers.parse("statement.pdf", b"%PDF-1.4\n1 0 obj << /Type /Catalog /Pages 2 0 R >> endobj\n"
                        b"2 0 obj << /Type /Page /Contents 3 0 R >> endobj\n"
                        b"3 0 obj << /Length 31 >>\nstream\nBT /F1 9 Tf (Hello there) Tj ET\nendstream endobj")
check("other PDFs: no sections, a warning", other["sections"] == [] and other["warnings"], other)

# ---- importing
tmp = Path(tempfile.mkdtemp())
db = str(tmp / "t.db")
store.init(db)
c = store.connect(db)
card = store.save_account(c, {"name": "Chase Freedom", "type": "credit_card", "institution": "Chase",
                              "external_id": "4321"})


def payload(name, content, **kw):
    return {"filename": name, "content": base64.b64encode(content).decode(), **kw}


HEAD = b"Transaction Date,Post Date,Description,Category,Type,Amount,Memo\n"
# A Chase CSV that starts partway through the statement: it has some of the same charges, in its own words.
csv = (HEAD + b"12/29/2025,12/30/2025,Amazon.com*AB12C3DE4,Shopping,Sale,-56.78,\n"
       b"12/06/2025,12/07/2025,TACO PALACE,Food & Drink,Sale,-12.40,\n"
       b"01/06/2026,01/06/2026,STREAMFLIX.COM,Entertainment,Sale,-15.49,\n")
p = payload("Chase4321_Activity20260101.CSV", csv)
store.import_commit(c, dict(p, section=0, selected=[0, 1, 2]))

pv = store.import_preview(c, payload(PDF, raw))
sec = pv["sections"][0]
status = {x["description"]: x["status"] for x in sec["rows"]}
check("matched to the card by its last 4", sec["account_id"] == card and sec["account_match"] == "id", sec)
check("charge already in from the CSV: already imported, no review",
      status["Amazon.com*AB12C3DE4 Amzn.com/bill WA"] == "duplicate" and sec["counts"].get("possible") is None, sec["counts"])
check("pairs a charge whose CSV date is 2 days off", status["STREAMFLIX.COM 800-555-0199 CA"] == "duplicate", status)
check("same-day twins: one pairs with the CSV's one, the other is new",
      [x["status"] for x in sec["rows"] if x["description"].startswith("TACO")] == ["duplicate", "new"])
check("paired rows say so", all(x["twin"] for x in sec["rows"] if x["status"] == "duplicate"))
sel = [x["i"] for x in sec["rows"] if x["status"] == "new"]
res = store.import_commit(c, payload(PDF, raw, section=0, selected=sel))
check("6 imported", res["added"] == 6, res)
mine = store.transactions(c, {"import_id": str(res["import_id"])})["transactions"]
check("transactions can be listed by the import that added them", len(mine) == 6
      and all(t["account_id"] == card for t in mine), len(mine))
check("balance recorded on the closing date",
      c.execute("SELECT balance FROM balances WHERE account_id=? AND date='2026-01-04'", (card,)).fetchone()[0] == 9566)
pay = c.execute("""SELECT k.kind FROM transactions t JOIN categories k ON k.id = t.category_id
                   WHERE t.original_description='Payment Thank You-Mobile'""").fetchone()
check("card payment categorized as a transfer", pay and pay[0] == "transfer", pay and tuple(pay))
again = store.import_preview(c, payload(PDF, raw))["sections"][0]["counts"]
check("importing it again: all already imported", again == {"duplicate": 9}, again)
later = (HEAD + b"01/03/2026,01/04/2026,SHELL OIL 57444,Gas,Sale,-41.20,\n"
         b"01/05/2026,01/06/2026,COSTCO WHSE #0123,Groceries,Sale,-100.00,\n")
st = {x["description"]: x["status"] for x in
      store.import_preview(c, payload("Chase4321_Activity20260110.CSV", later))["sections"][0]["rows"]}
check("a CSV after the statement pairs too", st == {"SHELL OIL 57444": "duplicate", "COSTCO WHSE #0123": "new"}, st)

# Closest dates pair first: a charge the day before the CSV starts doesn't take its neighbour's twin.
card2 = store.save_account(c, {"name": "Chase Sapphire", "type": "credit_card", "external_id": "9999"})
p = payload("Chase9999_Activity20260210.CSV", HEAD + b"02/04/2026,02/05/2026,COFFEE,Food & Drink,Sale,-5.00,\n")
store.import_commit(c, dict(p, section=0, selected=[0]))
rs = [{"date": "2026-02-02", "amount": -500, "description": "COFFEE SHOP SALEM OH"},
      {"date": "2026-02-04", "amount": -500, "description": "COFFEE SHOP SALEM OH"}]
store._classify(c, card2, rs, "chase_statement")
check("nearest date pairs, the earlier charge stays new", [r["status"] for r in rs] == ["new", "duplicate"], rs)

# ---- Ally statements
araw = (FIX / ALLY).read_bytes()
r = importers.parse(ALLY, araw)
check("detected as an Ally statement, though it mentions Chase", r["format"] == "ally_statement"
      and not r["warnings"], (r["format"], r["warnings"]))
spend, save = r["sections"] if len(r["sections"]) == 2 else ({"rows": []}, {"rows": []})
check("one section per account, matched by last 4", [x.get("account_ref") for x in r["sections"]] == ["5678", "8765"])
check("all of Spending's activity, across the page break", len(spend["rows"]) == 8, len(spend["rows"]))
d = {x["description"]: x for x in spend["rows"]}
check("Ally's repeated last detail line is dropped", "CHASE CREDIT CRD AUTOPAY" in d and "ACME CORP PAYROLL" in d
      and "MORTGAGE CO. ONLINE PMT~ Future Amount: 1234.56 ~ Tran: ACHDW" in d, list(d))
check("multi-line details joined", "Zelle payment from JANE Q EXAMPLE (Ally Spending Account XXXXXX5678) to JOHN DOE" in d
      and "SQ *BEAN COFFEE #0042 555 W 1234 S RIVERTON, OH, US" in d, list(d))
check("credits in, debits out", d.get("ACME CORP PAYROLL", {}).get("amount") == 250000
      and d.get("CHASE CREDIT CRD AUTOPAY", {}).get("amount") == -45000
      and d.get("MORTGAGE CO. ONLINE PMT~ Future Amount: 1234.56 ~ Tran: ACHDW", {}).get("amount") == -123456)
check("rows with no details use the type", d.get("eCheck Deposit", {}).get("amount") == 7500
      and d.get("Interest Paid", {}).get("hint") == "interest")
check("transfers between Ally accounts flagged", [x.get("hint") for x in save["rows"]] == ["transfer", "interest"]
      and d["Requested transfer to ALLY BANK Savings account XXXXXX8765"]["hint"] == "transfer")
check("beginning and ending balance rows aren't transactions",
      not any("Balance" in x["description"] for x in spend["rows"] + save["rows"]))
check("ending balances on the statement date", spend.get("balance") == {"date": "2025-01-31", "amount": 132741}
      and save.get("balance") == {"date": "2025-01-31", "amount": 1053510}, (spend.get("balance"), save.get("balance")))

chk = store.save_account(c, {"name": "Ally Spending", "type": "checking", "institution": "Ally Bank",
                             "external_id": "1234565678"})
sav = store.save_account(c, {"name": "Ally Savings", "type": "savings", "institution": "Ally Bank",
                             "external_id": "1234568765"})


def qfx(*txns):
    body = "".join(f"<STMTTRN><TRNTYPE>{t}<DTPOSTED>{d}<TRNAMT>{a}<FITID>{f}<NAME>{n}</STMTTRN>\n"
                   for t, d, a, f, n in txns)
    return ("OFXHEADER:100\n<OFX><BANKMSGSRSV1><STMTTRNRS><STMTRS><BANKACCTFROM><ACCTID>1234565678"
            "<ACCTTYPE>CHECKING</BANKACCTFROM><BANKTRANLIST>\n" + body +
            "</BANKTRANLIST></STMTRS></STMTTRNRS></BANKMSGSRSV1></OFX>\n").encode()


# Your QFX history starts partway through the statement, in its own words and dates.
q = qfx(("DEBIT", "20250104", "-450.00", "F1", "CHASE CREDIT CRD AUTOPAY"),
        ("DEBIT", "20250111", "-40.00", "F2", "Zelle payment to JOHN DOE"),
        ("INT", "20250131", "0.42", "F3", "Interest Paid"))
pq = payload("ally.qfx", q)
store.import_commit(c, dict(pq, section=0, selected=[0, 1, 2]))
pv = store.import_preview(c, payload(ALLY, araw))
s1, s2 = pv["sections"]
check("each section goes to its account by number", (s1["account_id"], s1["account_match"], s2["account_id"],
                                                     s2["account_match"]) == (chk, "id", sav, "id"))
st = {x["description"]: x["status"] for x in s1["rows"]}
check("statement rows already in from the QFX pair up, the rest are new",
      st == {**{k: "new" for k in d}, "CHASE CREDIT CRD AUTOPAY": "duplicate", "Interest Paid": "duplicate",
             "Zelle payment from JANE Q EXAMPLE (Ally Spending Account XXXXXX5678) to JOHN DOE": "duplicate"}, st)
check("no possible duplicates to review", s1["counts"].get("possible") is None, s1["counts"])
for sec in (s1, s2):
    store.import_commit(c, payload(ALLY, araw, section=sec["index"],
                                   selected=[x["i"] for x in sec["rows"] if x["status"] == "new"]))
n = c.execute("SELECT COUNT(*) FROM transactions WHERE account_id=?", (chk,)).fetchone()[0]
check("Spending holds the statement's 8, once each", n == 8, n)
kinds = {r[0]: r[1] for r in c.execute("""SELECT t.original_description, k.kind FROM transactions t
                                          JOIN categories k ON k.id = t.category_id WHERE t.account_id IN (?, ?)""",
                                       (chk, sav))}
check("transfers between Spending and Savings are transfers on both sides",
      kinds.get("Requested transfer to ALLY BANK Savings account XXXXXX8765") == "transfer"
      and kinds.get("Requested transfer from ALLY BANK Spending account XXXXXX5678") == "transfer", kinds)
check("savings balance recorded", c.execute("SELECT balance FROM balances WHERE account_id=? AND date='2025-01-31'",
                                            (sav,)).fetchone()[0] == 1053510)
again = [x["counts"] for x in store.import_preview(c, payload(ALLY, araw))["sections"]]
check("importing it again: all already imported", again == [{"duplicate": 8}, {"duplicate": 2}], again)
later = qfx(("DEBIT", "20250117", "-1234.56", "F4", "MORTGAGE CO. ONLINE PMT"),
            ("DEBIT", "20250203", "-12.00", "F5", "SOMETHING NEW"))
st = {x["description"]: x["status"] for x in store.import_preview(c, payload("ally2.qfx", later))["sections"][0]["rows"]}
check("a QFX after the statement pairs too (a charge that posted days later)",
      st == {"MORTGAGE CO. ONLINE PMT": "duplicate", "SOMETHING NEW": "new"}, st)

# ---- Discover statements
draw = (FIX / DISCOVER).read_bytes()
r = importers.parse(DISCOVER, draw)
s = r["sections"][0] if r["sections"] else {"rows": []}
rows = {x["description"]: x for x in s["rows"]}
check("detected as a Discover statement, no warnings", r["format"] == "discover_statement" and not r["warnings"],
      (r["format"], r["warnings"]))
check("card's last 4", s.get("account_ref") == "9876", s.get("account_ref"))
refs = [importers.parse(n, draw)["sections"][0]["account_ref"] for n in ("Discover-Statement-20250111-5555.pdf", "x.pdf")]
check("the file name's last 4 (today's card) beat an old statement's number; the statement's when renamed",
      refs == ["5555", "9876"], refs)
check("7 transactions; detail lines and the rewards panel aren't transactions", len(rows) == 7, list(rows))
check("December dates get the previous year, January the closing year",
      rows["SHELL OIL 57444 SALEM OH"]["date"] == "2024-12-14" and rows["STREAMFLIX.COM 800-555-0199 CA"]["date"] == "2025-01-08")
check("purchases out, payments and credits in", rows["SHELL OIL 57444 SALEM OH"]["amount"] == -4120
      and rows["INTERNET PAYMENT - THANK YOU"]["amount"] == 123456
      and rows["CASHBACK BONUS REDEMPTION PYMT/STMT CRDT"]["amount"] == 1234)
check("merchant category kept apart from the description",
      [rows[k].get("bank_category") for k in ("SMITHS FOOD #4321 DAYTON OH", "STREAMFLIX.COM 800-555-0199 CA",
                                             "INTERNET PAYMENT - THANK YOU")] == ["Supermarkets", "Travel/Entertainment", None])
check("the payment is a transfer, the cashback credit isn't",
      rows["INTERNET PAYMENT - THANK YOU"].get("hint") == "transfer"
      and rows["CASHBACK BONUS REDEMPTION PYMT/STMT CRDT"].get("hint") is None)
check("New Balance on the closing date", s.get("balance") == {"date": "2025-01-11", "amount": 20118}, s.get("balance"))
_, dpages = pdftext.extract(draw)
dlines = [pdftext.render(x) for p in dpages for x in p if "TACO" not in pdftext.render(x)]
short = importers._parse_discover_statement(dlines, DISCOVER)
check("a statement whose rows don't add up says so", any("don't add up" in w for w in short["warnings"]), short["warnings"])

disc = store.save_account(c, {"name": "Discover it", "type": "credit_card", "institution": "Discover",
                              "external_id": "9876"})
sec = store.import_preview(c, payload(DISCOVER, draw))["sections"][0]
check("matched to the card by its last 4, all new", (sec["account_id"], sec["account_match"], sec["counts"])
      == (disc, "id", {"new": 7}), sec)
store.import_commit(c, payload(DISCOVER, draw, section=0, selected=[x["i"] for x in sec["rows"]]))
kinds = {d: (n, k) for d, n, k in c.execute("""SELECT t.original_description, g.name, g.kind FROM transactions t
                                              JOIN categories g ON g.id = t.category_id WHERE t.account_id=?""", (disc,))}
check("Discover's categories map to Wealthwright's", kinds.get("SHELL OIL 57444 SALEM OH", ("",))[0] == "Gas & Fuel"
      and kinds.get("SMITHS FOOD #4321 DAYTON OH", ("",))[0] == "Groceries"
      and kinds.get("TACO PALACE RIVERTON OH", ("",))[0] == "Dining Out", kinds)
check("card payment categorized as a transfer", kinds.get("INTERNET PAYMENT - THANK YOU", (0, 0))[1] == "transfer", kinds)
again = store.import_preview(c, payload(DISCOVER, draw))["sections"][0]["counts"]
check("importing it again: all already imported", again == {"duplicate": 7}, again)

# ---- auto-import from the watched folder
downloads = tmp / "Downloads"
downloads.mkdir()
store.save_settings(c, {"watch_enabled": "1", "watch_folder": str(downloads)})
c.execute("DELETE FROM transactions")
c.execute("DELETE FROM balances")
c.commit()
for name in ("20251204-statements-4321-.pdf", "boarding-pass.pdf"):
    shutil.copy(FIX / PDF, downloads / name)
    old = time.time() - 30
    os.utime(downloads / name, (old, old))
by = {n["filename"]: n for n in inbox.scan(c)["new"]}
got = by.get("20251204-statements-4321-.pdf", {})
check("statement PDF auto-imports", got.get("status") == "imported" and got.get("added") == 9, by)
shutil.copy(FIX / PDF, downloads / "20251204-statements-4321- (1).pdf")  # the same statement again
os.utime(downloads / "20251204-statements-4321- (1).pdf", (old, old))
by = {n["filename"]: n for n in inbox.scan(c)["new"]}
msg = by.get("20251204-statements-4321- (1).pdf", {}).get("message", "")
check("auto-import says when everything was already in", "nothing new (all 9 already in Wealthwright)" in msg, msg)
check("PDFs not named like a statement are never opened",
      not c.execute("SELECT 1 FROM inbox_files WHERE filename='boarding-pass.pdf'").fetchone())
shutil.copy(FIX / ALLY, downloads / ALLY)
os.utime(downloads / ALLY, (old, old))
by = {n["filename"]: n for n in inbox.scan(c)["new"]}
got = by.get(ALLY, {})
check("Ally statement (named with a random ID) auto-imports both accounts", got.get("status") == "imported"
      and got.get("added") == 10, by)
check("ID-named PDFs are wanted, other names aren't", inbox._wanted(Path(ALLY))
      and inbox._wanted(Path(ALLY.replace(".pdf", " (1).pdf"))) and not inbox._wanted(Path("0f1e2d3c.pdf")))
shutil.copy(FIX / DISCOVER, downloads / DISCOVER)
os.utime(downloads / DISCOVER, (old, old))
got = {n["filename"]: n for n in inbox.scan(c)["new"]}.get(DISCOVER, {})
check("Discover statement auto-imports", got.get("status") == "imported" and got.get("added") == 7, got)

print(f"\n{len(fails)} failure(s)")
sys.exit(1 if fails else 0)
