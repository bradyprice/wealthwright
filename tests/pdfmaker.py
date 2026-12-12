"""Make small PDFs for the tests, written independently of pdftext.py so the two check each other.

    python tests/pdfmaker.py     # (re)writes the Chase, Ally and Discover statement fixtures

text_pdf() lays out lines of text in Helvetica, flate-compressed and optionally RC4-encrypted the way
Chase's statements are (V 1, R 2, empty open-password). chase_statement() is a made-up Chase credit
card statement in the layout of the real ones; ally_statement() and discover_statement() made-up Ally Bank
and Discover card statements.
"""
import hashlib
import struct
import zlib
from pathlib import Path

PAD = bytes.fromhex("28BF4E5E4E758A4164004E56FFFA01082E2E00B6D0683E802F0CA9FE6453697A")
FIXTURE = Path(__file__).parent / "fixtures" / "20260104-statements-4321-.pdf"
ALLY_FIXTURE = Path(__file__).parent / "fixtures" / "0f1e2d3c-4b5a-6978-8a9b-0c1d2e3f4a5b.pdf"
DISCOVER_FIXTURE = Path(__file__).parent / "fixtures" / "Discover-Statement-20250111-9876.pdf"


def rc4(key, data):
    box = list(range(256))
    j = 0
    for i in range(256):
        j = (j + box[i] + key[i % len(key)]) % 256
        box[i], box[j] = box[j], box[i]
    i = j = 0
    out = bytearray()
    for b in data:
        i = (i + 1) % 256
        j = (j + box[i]) % 256
        box[i], box[j] = box[j], box[i]
        out.append(b ^ box[(box[i] + box[j]) % 256])
    return bytes(out)


def file_key(mode, o, p, id0):
    """PDF 1.7 spec, algorithms 2, 4 and 5, for an empty user password: (V, R, key, U)."""
    v, r, n = {"rc4-40": (1, 2, 5), "rc4-128": (2, 3, 16)}[mode]
    h = hashlib.md5(PAD + o + struct.pack("<i", p) + id0).digest()
    for _ in range(50 if r == 3 else 0):
        h = hashlib.md5(h[:n]).digest()
    key = h[:n]
    if r == 2:
        u = rc4(key, PAD)
    else:
        u = rc4(key, hashlib.md5(PAD + id0).digest())
        for i in range(1, 20):
            u = rc4(bytes(b ^ i for b in key), u)
        u += bytes(16)
    return v, r, key, u


def _esc(text):
    return text.encode("cp1252").replace(b"\\", b"\\\\").replace(b"(", b"\\(").replace(b")", b"\\)")


def text_pdf(pages, encrypt=None):
    """pages: lists of (x, y, text, size, bold, right_aligned) or raw content bytes. Widths are a flat 556/1000 em."""
    objs = {1: b"<< /Type /Catalog /Pages 2 0 R >>",
            3: b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding"
               b" /FirstChar 32 /LastChar 255 /Widths 5 0 R >>",
            4: b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold /Encoding /WinAnsiEncoding"
               b" /FirstChar 32 /LastChar 255 /Widths 5 0 R >>",
            5: b"[" + b" 556" * 224 + b"]"}
    kids, stgreens = [], {}
    for n, items in enumerate(pages):
        page, content = 10 + 2 * n, 11 + 2 * n
        kids.append(b"%d 0 R" % page)
        ops = []
        for item in items:
            if isinstance(item, bytes):  # raw content, such as an inline image
                ops.append(item)
                continue
            x, y, text, size, bold, right = item
            if right:
                x -= len(text) * size * 0.556
            ops.append(b"BT /%s %g Tf 1 0 0 1 %.2f %.2f Tm (%s) Tj ET"
                       % (b"F2" if bold else b"F1", size, x, y, _esc(text)))
        objs[page] = (b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents %d 0 R"
                      b" /Resources << /Font << /F1 3 0 R /F2 4 0 R >> >> >>" % content)
        stgreens[content] = zlib.compress(b"\n".join(ops))
    objs[2] = b"<< /Type /Pages /Kids [%s] /Count %d >>" % (b" ".join(kids), len(kids))

    key, trailer = None, b""
    if encrypt:
        o, p, id0 = hashlib.md5(b"owner").digest() * 2, -3904, hashlib.md5(b"made-up statement").digest()
        v, r, key, u = file_key(encrypt, o, p, id0)
        objs[6] = (b"<< /Filter /Standard /V %d /R %d /Length %d /P %d /O <%s> /U <%s> >>"
                   % (v, r, len(key) * 8, p, o.hex().encode(), u.hex().encode()))
        trailer = b" /Encrypt 6 0 R /ID [<%s> <%s>]" % (id0.hex().encode(), id0.hex().encode())
    out = b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n"
    for num in sorted(set(objs) | set(stgreens)):
        if num in stgreens:
            data = stgreens[num]
            if key:
                data = rc4(hashlib.md5(key + num.to_bytes(3, "little") + b"\0\0").digest()[:min(len(key) + 5, 16)], data)
            body = b"<< /Length %d /Filter /FlateDecode >>\nstream\n" % len(data) + data + b"\nendstream"
        else:
            body = objs[num]
        out += b"%d 0 obj\n" % num + body + b"\nendobj\n"
    return out + b"trailer\n<< /Root 1 0 R /Size %d%s >>\n%%%%EOF\n" % (max(objs) + 1, trailer)


def chase_statement():
    """Made-up Chase card statement, 12/05/25 - 01/04/26, card ending 4321. Everything in it is invented."""
    def at(x, y, text, size=8, bold=False, right=False):
        return (x, y, text, size, bold, right)

    def txn(y, date, desc, amount):
        return [at(36, y, date), at(110, y, desc), at(440, y, amount, right=True)]

    header = [at(170, 760, "Manage your account online:   Customer Service:   Mobile: Download the Chase Mobile app"),
              at(170, 750, "www.chase.com/cardhelp          1-800-555-0100")]
    page1 = header + [
        at(150, 720, "New Balance", 10, True), at(150, 706, "$95.66", 14, True),
        at(150, 690, "Minimum Payment Due"), at(150, 680, "$40.00"),
        at(150, 666, "Payment Due Date"), at(150, 656, "02/01/26"),
        at(30, 600, "ACCOUNT SUMMARY", 9, True),
        at(30, 588, "Account Number:  4000 1234 5678 4321"),
        at(30, 578, "Previous Balance"), at(250, 578, "$1,204.18", right=True),
        at(30, 568, "Payment, Credits"), at(250, 568, "-$1,250.00", right=True),
        at(30, 558, "Purchases"), at(250, 558, "+$138.27", right=True),
        at(30, 548, "Interest Charged"), at(250, 548, "$3.21", right=True),
        at(30, 538, "New Balance"), at(250, 538, "$95.66", right=True),
        at(30, 528, "Opening/Closing Date"), at(250, 528, "12/05/25 - 01/04/26", right=True),
        at(30, 518, "Credit Limit"), at(250, 518, "$12,000", right=True),
        at(30, 200, "Account number: 4000 1234 5678 4321"), at(300, 200, "New Balance:"), at(500, 200, "$95.66", right=True),
    ]
    page2 = [at(40, 700, "Information About Your Account"),
             at(40, 690, "Send Inquiries to: P.O. Box 15298, Wilmington, DE 19850-5298"),
             at(40, 680, "12/31 is not a transaction line, and neither is 1,000.00 written in a sentence.")]
    page3 = header + [
        at(36, 690, "ACCOUNT ACTIVITY", 9, True),
        at(40, 676, "Date of"), at(36, 668, "Transaction"), at(160, 668, "Merchant Name or Transaction Description"),
        at(400, 668, "$ Amount"),
        at(36, 654, "PAYMENTS AND OTHER CREDITS", 8, True),
        *txn(642, "12/18", "Payment Thank You-Mobile", "-1,000.00"),
        *txn(630, "12/22", "TARGET 00012345 DAYTON OH", "-24.99"),
        *txn(618, "01/02", "AUTOMATIC PAYMENT - THANK YOU", "-225.01"),
        at(36, 604, "PURCHASE", 8, True),
        *txn(592, "12/06", "TACO PALACE RIVERTON OH", "12.40"),
        *txn(580, "12/06", "TACO PALACE RIVERTON OH", "12.40"),
        *txn(568, "12/29", "Amazon.com*AB12C3DE4 Amzn.com/bill WA", "56.78"),
        *txn(556, "01/03", "SHELL OIL 57444 SALEM OH", "41.20"),
        at(36, 60, "JANE Q EXAMPLE"), at(250, 60, "Page 3 of 4"), at(420, 60, "Statement Date:  01/04/26"),
    ]
    # Chase's page 4 starts with an inline image, and its data runs straight into EI with no space.
    image = (b"q 260 0 0 60 36 440 cm BI /W 40 /H 10 /BPC 8 /CS /G /F /Fl ID "
             + zlib.compress(bytes(range(200)) * 2) + b"EI Q")
    page4 = header + [
        image,
        at(36, 690, "ACCOUNT ACTIVITY (CONTINUED)", 9, True),
        *txn(676, "01/04", "STREAMFLIX.COM 800-555-0199 CA", "15.49"),
        at(36, 662, "FEES CHARGED", 8, True),
        at(110, 650, "TOTAL FEES FOR THIS PERIOD"), at(440, 650, "$0.00", right=True),
        at(36, 636, "INTEREST CHARGED", 8, True),
        *txn(624, "01/04", "PURCHASE INTEREST CHARGE", "3.21"),
        at(110, 612, "TOTAL INTEREST FOR THIS PERIOD"), at(440, 612, "$3.21", right=True),
        at(36, 590, "2026 Totals Year-to-Date", 8, True),
        at(36, 578, "Total fees charged in 2026"), at(300, 578, "$0.00", right=True),
        at(36, 566, "Total interest charged in 2026"), at(300, 566, "$3.21", right=True),
        at(36, 540, "INTEREST CHARGES", 8, True),
        at(36, 528, "Purchases"), at(250, 528, "21.49%(v)(d)"), at(300, 528, "$180.12"), at(400, 528, "$3.21"),
        at(36, 516, "31 Days in Billing Period"),
    ]
    return text_pdf([page1, page2, page3, page4], encrypt="rc4-40")


def ally_statement():
    """Made-up Ally Bank statement for January 2025: Spending ...5678 and Savings ...8765. All invented."""
    def at(x, y, text, size=8, bold=False, right=False):
        return (x, y, text, size, bold, right)

    def header(page):
        return [at(500, 760, "Statement Date"), at(520, 750, "01/31/2025"), at(530, 740, f"Page {page}"),
                at(445, 730, "Customer Care Information"), at(440, 720, "Call 24/7 1-877-555-ALLY (2559)"),
                at(36, 40, "Ally Bank Member FDIC"), at(470, 40, "ESTMT123 01/2025")]

    def txn(y, date, kind, credit, debit, balance, *details):
        out = [at(45, y, date), at(108, y, kind), at(300, y, credit, right=True), at(360, y, debit, right=True),
               at(430, y, balance, right=True)]
        for k, d in enumerate(details):  # Ally's last detail line, one step further in, repeats the tail
            out.append(at(112 if d.startswith(" ") else 108, y - 10 * (k + 1), d.strip()))
        return out

    def summary(y, name, last4, begin, end):
        return [at(36, y, name, 10, True), at(500, y, "www.ally.com"),
                at(36, y - 12, "Statement For:  JANE Q EXAMPLE"),
                at(45, y - 24, f"Account Number:    xxxxxx{last4}"), at(250, y - 24, "Open Date:  03/14/2019"),
                at(45, y - 36, f"Product:  {name}"),
                at(45, y - 48, "Beginning Balance, as of 01/01/2025"), at(250, y - 48, begin, right=True),
                at(45, y - 58, "Interest Paid This Period"), at(250, y - 58, "$1.00", right=True),
                at(300, y - 58, "Average Daily Balance This Period"), at(480, y - 58, "$2,000.00", right=True),
                at(45, y - 68, "Ending Balance, as of 01/31/2025"), at(250, y - 68, end, right=True),
                at(45, y - 84, "Activity", 10, True),
                at(45, y - 96, "Date"), at(108, y - 96, "Description"), at(250, y - 96, "Credits"),
                at(310, y - 96, "Debits"), at(380, y - 96, "Balance")]

    page1 = header(1) + [
        at(70, 700, "Ally Bank"), at(70, 690, "JANE Q EXAMPLE"), at(70, 680, "123 MADE UP LN"),
        at(50, 600, "Spending Account"), at(220, 600, "xxxxxx5678"), at(380, 600, "$1,000.00", right=True),
        at(460, 600, "$1,327.41", right=True),
        at(50, 590, "Savings Account"), at(220, 590, "xxxxxx8765"), at(380, 590, "$10,000.00", right=True),
        at(460, 590, "$10,535.10", right=True),
        at(50, 580, "Total Account Balances:"), at(380, 580, "$11,000.00", right=True),
        at(460, 580, "$11,862.51", right=True),
        at(50, 560, "Deposits received by 01/31/2025 of $5,000.00 or less are available the next day."),
    ]
    page2 = header(2) + summary(700, "Spending Account", "5678", "$1,000.00", "$1,327.41") + [
        *txn(590, "01/01/2025", "Beginning Balance", "", "", "$1,000.00"),
        *txn(578, "01/02/2025", "Direct Deposit", "$2,500.00", "-$0.00", "$3,500.00", "ACME CORP PAYROLL",
             " PAYROLL"),
        *txn(548, "01/03/2025", "ACH Withdrawal", "$0.00", "-$450.00", "$3,050.00", "CHASE CREDIT CRD AUTOPAY",
             " AUTOPAY"),
        *txn(518, "01/05/2025", "Check Card Purchase", "$0.00", "-$23.45", "$3,026.55",
             "SQ *BEAN COFFEE #0042 555 W 1234 S", "RIVERTON, OH, US"),
        *txn(488, "01/06/2025", "WEB Funds Transfer", "$0.00", "-$500.00", "$2,526.55",
             "Requested transfer to ALLY BANK Savings", "account XXXXXX8765"),
    ]
    page3 = header(3) + [
        at(45, 700, "Activity", 10, True),
        at(45, 688, "Date"), at(108, 688, "Description"), at(250, 688, "Credits"), at(310, 688, "Debits"),
        at(380, 688, "Balance"),
        *txn(676, "01/10/2025", "Zelle Withdrawal", "$0.00", "-$40.00", "$2,486.55",
             "Zelle payment from JANE Q EXAMPLE (Ally", "Spending Account", "XXXXXX5678) to JOHN DOE"),
        *txn(636, "01/15/2025", "ACH Withdrawal", "$0.00", "-$1,234.56", "$1,251.99", "MORTGAGE CO. ONLINE PMT~",
             "Future Amount: 1234.56 ~ Tran:", "ACHDW", " ONLINE PMT"),
        *txn(586, "01/20/2025", "eCheck Deposit", "$75.00", "-$0.00", "$1,326.99"),
        *txn(574, "01/31/2025", "Interest Paid", "$0.42", "-$0.00", "$1,327.41"),
        *txn(562, "01/31/2025", "Ending Balance", "", "", "$1,327.41"),
    ]
    page4 = header(4) + summary(700, "Savings Account", "8765", "$10,000.00", "$10,535.10") + [
        *txn(590, "01/01/2025", "Beginning Balance", "", "", "$10,000.00"),
        *txn(578, "01/06/2025", "WEB Funds Transfer", "$500.00", "-$0.00", "$10,500.00",
             "Requested transfer from ALLY BANK", "Spending account", "XXXXXX5678"),
        *txn(538, "01/31/2025", "Interest Paid", "$35.10", "-$0.00", "$10,535.10"),
        *txn(526, "01/31/2025", "Ending Balance", "", "", "$10,535.10"),
    ]
    return text_pdf([page1, page2, page3, page4])


def discover_statement():
    """Made-up Discover it card statement, 12/12/2024 - 01/11/2025, card ending 9876. All invented."""
    def at(x, y, text, size=8, bold=False, right=False):
        return (x, y, text, size, bold, right)

    def txn(y, date, desc, amount, category=None, side=None):
        out = [at(40, y, date), at(85, y, desc), at(415, y, amount, right=True)]
        if category:
            out.append(at(270, y, category))
        if side:  # the rewards panel on the right shares some transaction lines
            out.append(at(430, y, side))
        return out

    header = [at(30, 770, "DISCOVER IT  CARD ENDING IN 9876"), at(500, 770, "Page 3 of 4"),
              at(330, 760, "OPEN TO CLOSE DATE: 12/12/2024 - 01/11/2025")]
    page1 = [
        at(150, 760, "DISCOVER IT  CARD ENDING IN 9876"), at(150, 750, "JANE Q EXAMPLE"),
        at(40, 730, "Account Summary", 9, True), at(180, 730, "12/12/2024 - 01/11/2025"),
        at(330, 730, "Payment Information", 9, True),
        at(40, 718, "Previous Balance"), at(250, 718, "$1,234.56", right=True),
        at(330, 718, "New Balance"), at(420, 718, "Minimum Payment"), at(500, 718, "Payment Due Date"),
        at(40, 708, "Payments and Credits"), at(250, 708, "-$1,246.90", right=True),
        at(330, 702, "$201.18"), at(420, 702, "$35.00"), at(500, 702, "02/05/2025"),
        at(40, 696, "Purchases"), at(250, 696, "+$213.52", right=True),
        at(40, 686, "Fees Charged"), at(250, 686, "+$0.00", right=True),
        at(40, 676, "Interest Charged"), at(250, 676, "+$0.00", right=True),
        at(40, 660, "New Balance:"), at(250, 660, "$201.18", right=True),
        at(40, 640, "Credit Line"), at(250, 640, "$5,000", right=True),
        at(330, 600, "ACCOUNT NUMBER ENDING IN 9876"),
        at(330, 590, "New Balance"), at(500, 590, "$201.18", right=True),
        at(330, 580, "Payment Due Date"), at(500, 580, "02/05/2025", right=True),
    ]
    page2 = [at(40, 700, "Payments. You may pay all or part of your Account balance at any time."),
             at(40, 690, "On 01/05 we may report 12/31 to credit bureaus; this is not a transaction."),
             at(300, 100, "The Discover card is issued by Discover Bank, Member FDIC.")]
    page3 = header + [
        at(40, 720, "Transactions", 10, True), at(430, 720, "Cashback Bonus Rewards", 9, True),
        at(40, 708, "TRANS."), at(430, 708, "PREVIOUS BALANCE"), at(560, 708, "$5.00", right=True),
        at(40, 698, "DATE"), at(85, 698, "PAYMENTS AND CREDITS"), at(395, 698, "AMOUNT"),
        *txn(686, "12/20", "INTERNET PAYMENT - THANK YOU", "-$1,234.56", side="EARNED THIS PERIOD"),
        at(440, 676, "1% Cashback Bonus"), at(560, 676, "+$2.14", right=True),
        *txn(666, "12/28", "CASHBACK BONUS REDEMPTION PYMT/STMT CRDT", "-$12.34"),
        at(430, 656, "REDEEMED THIS PERIOD"), at(560, 656, "-$5.00", right=True),
        at(40, 640, "TRANS."),
        at(40, 630, "DATE"), at(85, 630, "PURCHASES"), at(270, 630, "MERCHANT CATEGORY"), at(395, 630, "AMOUNT"),
        at(430, 630, "OCT-DEC"),
        *txn(618, "12/14", "SHELL OIL 57444 SALEM OH", "$41.20", "Gasoline", "Activate at discover.com/5"),
        *txn(606, "12/30", "SMITHS FOOD #4321 DAYTON OH", "$87.65", "Supermarkets"),
        at(85, 596, "APPLE PAY ENDING IN 1234"),
        *txn(584, "01/02", "TACO PALACE RIVERTON OH", "$12.40", "Restaurants", "Earn 5% cash back."),
        *txn(572, "01/05", "AMAZON MKTPLACE PMTS AMZN.COM/BILL WA", "$56.78", "Merchandise"),
        at(85, 562, "123456X"),
        *txn(550, "01/08", "STREAMFLIX.COM 800-555-0199 CA", "$15.49", "Travel/Entertainment"),
        at(480, 530, "Continued on next page"),
    ]
    page4 = header + [
        at(40, 720, "Fees and Interest Charged", 9, True),
        at(40, 708, "TOTAL FEES FOR THIS PERIOD"), at(330, 708, "$0.00", right=True),
        at(40, 698, "TOTAL INTEREST FOR THIS PERIOD"), at(330, 698, "$0.00", right=True),
        at(40, 680, "Purchases"), at(150, 680, "23.99% V"), at(330, 680, "$0.00", right=True),
    ]
    return text_pdf([page1, page2, page3, page4])


if __name__ == "__main__":
    FIXTURE.write_bytes(chase_statement())
    ALLY_FIXTURE.write_bytes(ally_statement())
    DISCOVER_FIXTURE.write_bytes(discover_statement())
    print(f"Wrote {FIXTURE}, {ALLY_FIXTURE.name} and {DISCOVER_FIXTURE.name}")
