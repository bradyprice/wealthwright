"""Parsers for files downloaded from banks: OFX/QFX, and the CSV layouts of the
institutions Wealthwright knows by name. Anything else goes through a column mapping.

Every amount comes back in integer cents, negative = money leaving the account.
"""
import csv
import datetime as dt
import html
import io
import json
import os
import re
import zipfile
from collections import Counter, defaultdict
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

import pdftext


# ---------------------------------------------------------------- helpers

def decode(raw: bytes) -> str:
    for enc in ("utf-8-sig", "cp1252"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            pass
    return raw.decode("latin-1")


def norm_header(h) -> str:
    return re.sub(r"\s+", " ", (h or "").replace("﻿", "").strip().strip('"').lower())


def norm_desc(s) -> str:
    """Key used to recognise the same transaction across imports."""
    return re.sub(r"[^a-z0-9]", "", (s or "").lower())[:48]


def clean_text(s) -> str:
    return re.sub(r"\s{2,}", " ", html.unescape(s or "").strip())


def parse_amount(s):
    """'$1,234.56', '-$25.00', '- $25.00', '(25.00)', '25.00-' -> cents, or None."""
    if s is None:
        return None
    s = str(s).strip().replace("−", "-")
    if not s:
        return None
    neg = False
    if s.startswith("(") and s.endswith(")"):
        neg, s = True, s[1:-1]
    s = re.sub(r"[$,\s]|USD", "", s)
    if s.endswith("-"):
        neg, s = (not neg), s[:-1]
    if s.startswith("+"):
        s = s[1:]
    if s.startswith("-"):
        neg, s = (not neg), s[1:]
    if not s:
        return None
    try:
        d = Decimal(s)
    except InvalidOperation:
        return None
    cents = int((d * 100).quantize(Decimal("1"), rounding=ROUND_HALF_UP))
    return -cents if neg else cents


_DATE_FORMATS = ("%Y-%m-%d", "%m/%d/%Y", "%m/%d/%y", "%Y/%m/%d", "%m-%d-%Y", "%m-%d-%y",
                 "%d-%b-%Y", "%b %d, %Y", "%B %d, %Y", "%Y%m%d", "%d %b %Y")


def parse_date(s):
    """Most date spellings banks use -> 'YYYY-MM-DD', or None."""
    s = (s or "").strip()
    if not s:
        return None
    m = re.match(r"^(\d{4})-(\d{2})-(\d{2})[T ]", s)
    if m:
        s = s[:10]
    s = s.split(" ")[0] if re.match(r"^\d{1,2}/\d{1,2}/\d{2,4} ", s) else s
    for f in _DATE_FORMATS:
        try:
            return dt.datetime.strptime(s, f).date().isoformat()
        except ValueError:
            pass
    return None


def _row(date, description, amount, payee=None, **extra):
    r = {"date": date, "description": clean_text(description), "amount": amount,
         "payee": clean_text(payee or description)}
    r.update({k: v for k, v in extra.items() if v not in (None, "")})
    return r


def _section(rows, label, account_ref=None, balance=None, kind="transactions"):
    return {"rows": rows, "label": label, "account_ref": account_ref, "balance": balance, "kind": kind}


# ---------------------------------------------------------------- entry point

def parse(filename, raw, mapping=None, saved_mappings=None, layouts=()):
    """Return {format, format_label, sections, needs_mapping, headers, sample, mapping, signature, warnings}."""
    if b"%PDF-" in raw[:1024]:
        return parse_pdf(raw, filename, layouts)
    if raw.startswith(b'{"simplefin"'):
        return parse_simplefin(raw)
    if raw[:4] == b"PK\x03\x04":  # a zip: YNAB's plan export holds its register as a CSV inside
        return parse_zip(raw, filename, mapping, saved_mappings, layouts)
    text = decode(raw)
    if re.match(r"\s*!(Type|Account|Option)", text[:200], re.I):
        return parse_qif(text)
    head = text[:2000].upper()
    if "<OFX>" in head or "OFXHEADER" in head or filename.lower().endswith((".ofx", ".qfx", ".qbo")):
        return parse_ofx(text)
    return parse_csv(text, filename, mapping, saved_mappings or {}, layouts)


# ---------------------------------------------------------------- OFX / QFX

def _tag(block, name):
    m = re.search(r"<" + name + r">([^<\r\n]*)", block, re.I)
    return html.unescape(m.group(1).strip()) if m else None


def _ofx_date(s):
    s = (s or "").strip()
    return f"{s[0:4]}-{s[4:6]}-{s[6:8]}" if len(s) >= 8 and s[:8].isdigit() else None


def parse_ofx(text):
    up = text.upper()
    body = text[up.find("<OFX>"):] if "<OFX>" in up else text
    blocks = [(m.group(1).upper(), m.group(2)) for m in
              re.finditer(r"<(STMTRS|CCSTMTRS|INVSTMTRS)>(.*?)</\1>", body, re.S | re.I)]
    if not blocks:  # some banks never close the statement aggregate
        kind = "CCSTMTRS" if "<CCSTMTRS>" in body.upper() else "STMTRS"
        blocks = [(kind, body)]

    sections, warnings = [], []
    for kind, block in blocks:
        acct = _tag(block, "ACCTID") or ""
        last4 = acct[-4:] if acct else ""
        if kind == "INVSTMTRS":
            values = [parse_amount(v) or 0 for v in re.findall(r"<MKTVAL>([^<\r\n]*)", block, re.I)]
            cash = parse_amount(_tag(block, "AVAILCASH")) or 0
            date = _ofx_date(_tag(block, "DTASOF")) or dt.date.today().isoformat()
            sections.append(_section([], f"Investment account …{last4}", acct,
                                     {"date": date, "amount": sum(values) + cash}, kind="balance"))
            continue

        is_cc = kind == "CCSTMTRS"
        txns = re.findall(r"<STMTTRN>(.*?)</STMTTRN>", block, re.S | re.I)
        if not txns and "<STMTTRN>" in block.upper():
            txns = re.split(r"<STMTTRN>", block, flags=re.I)[1:]
        rows = []
        for t in txns:
            date = _ofx_date(_tag(t, "DTPOSTED"))
            amount = parse_amount(_tag(t, "TRNAMT"))
            if not date or amount is None:
                continue
            name, memo = _tag(t, "NAME") or "", _tag(t, "MEMO") or ""
            desc = name if (not memo or memo.lower() in name.lower()) else f"{name} {memo}".strip()
            ttype = (_tag(t, "TRNTYPE") or "").upper()
            hint = None
            if ttype == "XFER" or (is_cc and ttype in ("PAYMENT", "CREDIT") and "PAYMENT" in desc.upper()):
                hint = "transfer"
            elif ttype in ("INT", "DIV"):
                hint = "interest"
            rows.append(_row(date, desc, amount, payee=name or memo,
                             external_id=_tag(t, "FITID"), hint=hint, check=_tag(t, "CHECKNUM")))

        balance = None
        lb = re.search(r"<LEDGERBAL>(.*?)(?:</LEDGERBAL>|<AVAILBAL>|$)", block, re.S | re.I)
        if lb:
            amt = parse_amount(_tag(lb.group(1), "BALAMT"))
            date = _ofx_date(_tag(lb.group(1), "DTASOF"))
            if amt is not None:
                # Card statements report what you owe as a negative number; Wealthwright stores it as owed (positive).
                balance = {"date": date or dt.date.today().isoformat(), "amount": -amt if is_cc else amt}
        atype = "Credit card" if is_cc else (_tag(block, "ACCTTYPE") or "Bank").title()
        sections.append(_section(rows, f"{atype} …{last4}", acct, balance))

    if not sections:
        warnings.append("No statements found in this OFX file.")
    return {"format": "ofx", "format_label": "OFX / QFX (Quicken) file", "sections": sections,
            "needs_mapping": False, "warnings": warnings}


# ---------------------------------------------------------------- SimpleFIN

def parse_simplefin(raw):
    """One account's transactions as simplefin.py writes them: already in cents, signs and dates worked out."""
    d = json.loads(raw)
    rows = [_row(r["date"], r["description"], r["amount"], payee=r.get("payee"), external_id=r["id"], notes=r.get("notes"))
            for r in d["rows"]]
    balance = {"date": d["balance_date"], "amount": d["balance"]} if d.get("balance") is not None else None
    return {"format": "simplefin", "format_label": "SimpleFIN sync", "needs_mapping": False, "warnings": [],
            "sections": [_section(rows, d["name"], None, balance)]}


# ---------------------------------------------------------------- PDF statements

def parse_pdf(raw, filename="", user_layouts=()):
    def nothing(msg):
        return {"format": "pdf", "format_label": "PDF", "sections": [], "needs_mapping": False, "warnings": [msg]}

    try:
        _, pages = pdftext.extract(raw)
    except pdftext.PDFError as e:
        return nothing(f"Couldn't read this PDF: {e}.")
    lines = [pdftext.render(line) for page in pages for line in page]
    text = "\n".join(lines)
    for lay in user_layouts:  # the user's own layouts win, so one can replace a built-in a bank has outgrown
        result = _layouts().try_pdf(lay, lines)
        if result:
            return result
    # Ally first: its statements can mention Chase (a card autopay), but Chase's never carry Ally's footer.
    if re.search(r"Ally Bank\s+Member FDIC", text) and not re.search(r"Opening/Closing Date", text):
        return _parse_ally_statement(lines)
    if re.search(r"Discover Bank,?\s+Member FDIC", text) and re.search(r"ACCOUNT NUMBER ENDING IN", text, re.I):
        return _parse_discover_statement(lines, filename)
    if re.search(r"Opening/Closing Date", text) and re.search(r"chase", text, re.I):
        return _parse_chase_card_statement(lines, filename)
    return {**nothing("Wealthwright doesn't know this kind of PDF yet. It reads Chase and Discover card statements and Ally bank "
                      "statements, and you can teach it others."), "unknown": True}


def _layouts():
    import layouts  # it uses the helpers in this module
    return layouts


def _statement_date(month, day, closing):
    """A card statement's MM/DD in the year that puts it on or before the closing date (a January statement
    holds December's purchases), or None."""
    for year in (closing.year, closing.year - 1):
        try:
            d = dt.date(year, month, day)
        except ValueError:  # not a date, or Feb 29 seen from a non-leap closing year
            continue
        if d <= closing:
            return d
    return None


_CHASE_SECTIONS = {"PAYMENTS AND OTHER CREDITS": "payments", "PURCHASE": "purchases", "PURCHASES": "purchases",
                   "CASH ADVANCE": "cash", "CASH ADVANCES": "cash", "BALANCE TRANSFER": "transfers",
                   "BALANCE TRANSFERS": "transfers", "FEES CHARGED": "fees", "INTEREST CHARGED": "interest"}
_CHASE_TXN = re.compile(r"^\s*(\d{2})/(\d{2})\s+(\S.*?)\s+(-?[\d,]*\.\d{2})\s*$")


def _parse_chase_card_statement(lines, filename):
    """Chase credit card statement: 'MM/DD  description  amount' lines under section headings, after ACCOUNT
    ACTIVITY. Dates have no year: it comes from the Opening/Closing Date line. Purchases print positive and
    payments negative, so signs flip. Only the card number's last 4 digits are kept."""
    text, warnings = "\n".join(lines), []
    m = re.search(r"Opening/Closing Date:?\s*(\d{1,2}/\d{1,2}/\d{2,4})\s*-\s*(\d{1,2}/\d{1,2}/\d{2,4})", text)
    closing = parse_date(m.group(2)) if m else None
    if not closing:
        stamp = re.match(r"(\d{8})-statements", os.path.basename(filename or ""))
        closing = parse_date(stamp.group(1)) if stamp else None
        warnings.append("Couldn't find the statement's closing date" +
                        (", so the year comes from the file name." if closing else "; dates may be in the wrong year."))
    closing = dt.date.fromisoformat(closing) if closing else dt.date.today()

    m = re.search(r"Account Number:\s*([\dXx* ]*\d{4})\b", text, re.I)
    last4 = m.group(1)[-4:] if m else None
    if not last4:
        m = re.search(r"statements-(\d{4})", filename or "")
        last4 = m.group(1) if m else None

    rows, section, started = [], None, False
    for line in lines:
        s = line.strip()
        if re.search(r"\bACCOUNT\b.*\bACTIVITY\b", s):
            started = True
            continue
        if s.upper() in _CHASE_SECTIONS:
            section = _CHASE_SECTIONS[s.upper()]
            continue
        t = _CHASE_TXN.match(line)
        if not started or not t:
            continue
        month, day, desc, amt = int(t.group(1)), int(t.group(2)), t.group(3), parse_amount(t.group(4))
        d = _statement_date(month, day, closing)
        if amt is None or not d:
            continue
        payment = section == "payments" and re.search(r"\bpayment\b", desc, re.I)
        rows.append(_row(d.isoformat(), desc, -amt, hint="transfer" if payment else None))

    balance = None
    m = re.search(r"\bNew Balance:?\s+(-?\$?-?[\d,]+\.\d{2})", text)
    if m and parse_amount(m.group(1)) is not None:
        balance = {"date": closing.isoformat(), "amount": parse_amount(m.group(1))}  # what's owed, positive
    if not rows:
        warnings.append("No transactions found in this statement.")
    sec = _section(rows, f"Credit card …{last4}" if last4 else "Chase card", last4, balance)
    opened = re.search(r"Opening/Closing Date:?\s*(\d{1,2}/\d{1,2}/\d{2,4})", text)
    prev = re.search(r"Previous Balance:?\s+(-?\$?-?[\d,]+\.\d{2})", text)
    if balance and opened and prev and parse_date(opened.group(1)):
        sec["statement"] = {"start": parse_date(opened.group(1)), "end": closing.isoformat(),
                            "opening": parse_amount(prev.group(1)), "closing": balance["amount"], "due": _due_date(text)}
    return {"format": "chase_statement", "format_label": "Chase credit card statement (PDF)",
            "needs_mapping": False, "warnings": warnings, "sections": [sec]}


_MONEY = r"-?\$-?[\d,]+\.\d{2}"
_DISCOVER_TXN = re.compile(r"^\s*(\d{2})/(\d{2})\s+(\S.*?)\s+([-+]?\$[\d,]+\.\d{2})(?:\s{2,}.*)?$")


def _parse_discover_statement(lines, filename):
    """Discover card statement: 'MM/DD  description  [category]  amount' rows under 'DATE  PAYMENTS AND CREDITS'
    and 'DATE  PURCHASES  MERCHANT CATEGORY'. A rewards panel shares the right side of some rows, so anything
    after the amount is ignored, as are the detail lines under a row (an Apple Pay note, a store number). The
    year comes from the statement period; payments print negative, so signs flip."""
    text, warnings = "\n".join(lines), []
    m = re.search(r"(\d{2}/\d{2}/\d{4})\s*-\s*(\d{2}/\d{2}/\d{4})", text)
    closing = parse_date(m.group(2)) if m else None
    if not closing:
        stamp = re.search(r"Statement-(\d{8})", os.path.basename(filename or ""))
        closing = parse_date(stamp.group(1)) if stamp else None
        warnings.append("Couldn't find the statement period" +
                        (", so the year comes from the file name." if closing else "; dates may be in the wrong year."))
    closing = dt.date.fromisoformat(closing) if closing else dt.date.today()
    # The file name's digits first: Discover names downloads after the current card, while an old statement
    # prints the account number of its day, which can differ (a replaced card, a different account number).
    m = re.search(r"Statement-\d{8}-(\d{4})", os.path.basename(filename or "")) or \
        re.search(r"ACCOUNT NUMBER ENDING IN\s*(\d{4})", text, re.I)
    last4 = m.group(1) if m else None

    rows, section = [], None
    for line in lines:
        head = re.search(r"\bDATE\s+(PAYMENTS AND CREDITS|PURCHASES|FEES|INTEREST|CASH ADVANCES|BALANCE TRANSFERS)",
                         line, re.I)
        if head:
            section = head.group(1).lower()
            continue
        t = _DISCOVER_TXN.match(line)
        if not section or not t:
            continue
        d, amt = _statement_date(int(t.group(1)), int(t.group(2)), closing), parse_amount(t.group(4))
        if not d or amt is None:
            continue
        desc, category = t.group(3).strip(), None
        parts = re.split(r"\s{2,}", desc)
        if len(parts) > 1 and re.fullmatch(r"[A-Za-z][A-Za-z/&' -]*", parts[-1]):  # the MERCHANT CATEGORY column
            desc, category = " ".join(parts[:-1]), parts[-1]
        payment = section == "payments and credits" and re.search(r"\bpayment\b", desc, re.I)
        rows.append(_row(d.isoformat(), desc, -amt, bank_category=category, hint="transfer" if payment else None))

    balance = None
    m = re.search(r"New Balance:\s+(-?\$-?[\d,]+\.\d{2})", text)
    if m:
        balance = {"date": closing.isoformat(), "amount": parse_amount(m.group(1))}  # what's owed, positive
    prev = re.search(r"Previous Balance\s+(-?\$-?[\d,]+\.\d{2})", text)
    if rows and balance and prev and parse_amount(prev.group(1)) - sum(r["amount"] for r in rows) != balance["amount"]:
        warnings.append("The transactions found don't add up to the statement's change in balance, so some may "
                        "be missing. Check this statement against Discover's.")
    if not rows:
        warnings.append("No transactions found in this statement.")
    sec = _section(rows, f"Discover card …{last4}" if last4 else "Discover card", last4, balance)
    period = re.search(r"(\d{2}/\d{2}/\d{4})\s*-\s*\d{2}/\d{2}/\d{4}", text)
    if balance and prev and period:
        sec["statement"] = {"start": parse_date(period.group(1)), "end": closing.isoformat(),
                            "opening": parse_amount(prev.group(1)), "closing": balance["amount"], "due": _due_date(text)}
    return {"format": "discover_statement", "format_label": "Discover card statement (PDF)",
            "needs_mapping": False, "warnings": warnings, "sections": [sec]}
def _due_date(text):
    """A card statement's 'Payment Due Date', when it prints one (the date may be on the next line)."""
    m = re.search(r"Payment Due Date:?\s+(\d{1,2}/\d{1,2}/\d{2,4})", text)
    return parse_date(m.group(1)) if m else None


_ALLY_TXN = re.compile(rf"^(\s*)(\d{{2}}/\d{{2}}/\d{{4}})\s*(\S.*?)\s+({_MONEY})\s+({_MONEY})\s+({_MONEY})\s*$")
_ALLY_BAL_ROW = re.compile(rf"^\s*\d{{2}}/\d{{2}}/\d{{4}}\s+(Beginning|Ending) Balance\s+{_MONEY}\s*$", re.I)


def _parse_ally_statement(lines):
    """Ally Bank statement: one section per account, each starting at its 'Account Number: xxxxxx1234' line.
    Activity rows are 'MM/DD/YYYY  type  credit  debit  balance' (credit and debit both printed, one of them
    $0.00), with the details on the indented lines below. Ally repeats the tail of the details on a last line
    of its own; that copy is dropped. Page headers and footers sit outside the details column."""
    sections, warnings, cur, txn = [], [], None, None

    def finish_txn():
        nonlocal txn
        if not txn:
            return
        details = txn["details"]
        if len(details) > 1 and details[-1] in " ".join(details[:-1]):
            details = details[:-1]
        desc = " ".join(details) or txn["type"]
        low = f"{txn['type']} {desc}".lower()
        hint = "transfer" if "transfer" in low else ("interest" if "interest paid" in low else None)
        cur["rows"].append(_row(txn["date"], desc, txn["amount"], hint=hint))
        txn = None

    def finish_section():
        finish_txn()
        if cur:
            if not cur["rows"]:
                warnings.append(f"No transactions in {cur['name']} …{cur['last4']}.")
            sec = _section(cur["rows"], f"Ally {cur['name']} …{cur['last4']}", cur["last4"], cur["balance"])
            if cur["balance"] and cur.get("begin"):
                sec["statement"] = {"start": cur["begin"]["date"], "end": cur["balance"]["date"],
                                    "opening": cur["begin"]["amount"], "closing": cur["balance"]["amount"]}
            sections.append(sec)

    for n, line in enumerate(lines):
        m = re.search(r"Account Number:\s*[xX*•]*\s*(\d{4})\b", line)
        if m:
            finish_section()
            name = "account"
            for back in reversed(lines[max(0, n - 3):n]):  # the heading just above: "Spending Account", "Savings Account"
                head = re.split(r"\s{2,}", back.strip())[0]
                if re.search(r"(Account|Checking|Savings|Money Market|CD)$", head, re.I):
                    name = head
                    break
            cur = {"name": name, "last4": m.group(1), "rows": [], "balance": None}
            continue
        if not cur:
            continue
        b = re.search(rf"Beginning Balance, as of (\d{{2}}/\d{{2}}/\d{{4}})\s+({_MONEY})", line)
        if b and not cur.get("begin"):
            cur["begin"] = {"date": parse_date(b.group(1)), "amount": parse_amount(b.group(2))}
            continue
        b = re.search(rf"Ending Balance, as of (\d{{2}}/\d{{2}}/\d{{4}})\s+({_MONEY})", line)
        if b and not cur["balance"]:
            cur["balance"] = {"date": parse_date(b.group(1)), "amount": parse_amount(b.group(2))}
            continue
        t = _ALLY_TXN.match(line)
        if t:
            finish_txn()
            amount = parse_amount(t.group(4)) + parse_amount(t.group(5))
            if amount:
                txn = {"date": parse_date(t.group(2)), "type": t.group(3).strip(), "amount": amount,
                       "details": [], "col": len(t.group(1))}
            continue
        if _ALLY_BAL_ROW.match(line):
            finish_txn()
            continue
        indent = len(line) - len(line.lstrip())
        if txn and line.strip() and txn["col"] + 4 <= indent < txn["col"] + 45:
            txn["details"].append(line.strip())
    finish_section()
    if not sections:
        warnings.append("No accounts found in this Ally statement.")
    return {"format": "ally_statement", "format_label": "Ally Bank statement (PDF)", "needs_mapping": False,
            "warnings": warnings, "sections": sections}


# ---------------------------------------------------------------- CSV

def _read_rows(text):
    first = "\n".join(text.splitlines()[:8])
    delim = max([",", ";", "\t", "|"], key=first.count)
    rows = list(csv.reader(io.StringIO(text), delimiter=delim))
    return [[(c or "").strip() for c in r] for r in rows]


PRESETS = [
    # Other budgeting apps' exports, for moving to Wealthwright: several accounts, their categories, tags and notes.
    ("monarch", "Monarch export", {"date", "merchant", "category", "account", "amount"}, None),
    ("ynab", "YNAB register", {"account", "date", "payee", "outflow", "inflow"}, None),
    ("mint", "Mint export", {"date", "description", "amount", "transaction type", "category", "account name"}, None),
    ("copilot", "Copilot export", {"date", "name", "amount", "category", "account"},
     {"parent category", "account mask", "excluded", "recurring"}),
    ("empower", "Empower export", {"date", "account", "description", "category", "tags", "amount"}, None),
    ("venmo", "Venmo statement CSV", {"id", "datetime", "amount (total)"}, None),
    ("chase_card", "Chase credit card CSV", {"transaction date", "post date", "description", "amount"}, None),
    ("chase_bank", "Chase bank account CSV", {"details", "posting date", "description", "amount"}, None),
    ("amex", "American Express CSV", {"date", "description", "amount"},
     {"card member", "extended details", "appears on your statement as", "account #", "reference"}),
    ("ally", "Ally Bank CSV", {"date", "time", "amount", "type", "description"}, None),
    ("fidelity_positions", "Fidelity positions CSV (balances)", {"account number", "symbol", "current value"}, None),
    ("fidelity_activity", "Fidelity activity CSV", {"run date", "action", "amount ($)"}, None),
]


def _detect(rows):
    for i, r in enumerate(rows[:25]):
        hs = {norm_header(c) for c in r if c}
        for key, label, need, any_of in PRESETS:
            if need <= hs and (any_of is None or hs & any_of):
                return i, key, label
    return None, None, None


def _guess_header_row(rows):
    for i, r in enumerate(rows[:25]):
        cells = [norm_header(c) for c in r if c.strip()]
        if len(cells) >= 2 and any("date" in c for c in cells) and \
                not any(parse_amount(c) is not None and not re.search(r"[a-z]", c) for c in cells):
            return i
    for i, r in enumerate(rows[:25]):
        if len([c for c in r if c.strip()]) >= 3:
            return i
    return 0


def parse_csv(text, filename, mapping, saved_mappings, user_layouts=()):
    rows = _read_rows(text)
    if not rows:
        return {"format": "unknown", "format_label": "Empty file", "sections": [], "needs_mapping": False,
                "warnings": ["The file is empty."]}
    for lay in () if mapping else user_layouts:
        result = _layouts().try_csv(lay, rows)
        if result:
            return result
    hidx, key, label = _detect(rows)
    if key:
        headers = [norm_header(c) for c in rows[hidx]]
        data = [r for r in rows[hidx + 1:] if any(c.strip() for c in r)]
        fn = globals()["_parse_" + key]
        result = fn(headers, data, filename)
        result.update(format=key, format_label=label, needs_mapping=False)
        result.setdefault("warnings", [])
        last4 = re.search(r"chase(\d{4})", filename or "", re.I)  # Chase names files Chase1234_Activity...
        if last4 and key.startswith("chase"):
            for s in result["sections"]:
                s["account_ref"] = last4.group(1)
        if key == "venmo":  # the first line is "Account Statement - (@username)": that tells two Venmo accounts apart
            handle = next((m.group(0).lower() for r in rows[:hidx] for c in r for m in [re.search(r"@[\w-]+", c)] if m), None)
            for s in result["sections"]:
                s["account_ref"] = handle
        return result

    # Unknown layout: the user maps columns once; the mapping is remembered by header signature.
    hidx = _guess_header_row(rows)
    raw_headers = rows[hidx]
    headers = [norm_header(c) for c in raw_headers]
    signature = "|".join(h for h in headers if h)
    data = [r for r in rows[hidx + 1:] if any(c.strip() for c in r)]
    used = mapping or saved_mappings.get(signature) or _guess_mapping(headers)
    out = {"format": "mapped", "format_label": "CSV (your column mapping)", "signature": signature,
           "headers": [{"key": h, "label": raw_headers[i] or f"Column {i + 1}"} for i, h in enumerate(headers)],
           "sample": data[:5], "mapping": used, "warnings": [],
           "saved": bool(not mapping and saved_mappings.get(signature))}
    problem = _mapping_problem(headers, used)
    if problem:
        out.update(needs_mapping=True, sections=[], warnings=[problem])
        return out
    section, skipped = _apply_mapping(headers, data, used)
    if skipped:
        out["warnings"].append(f"{skipped} row(s) had no readable date or amount and were left out.")
    out.update(needs_mapping=False, sections=[section])
    return out


def _guess_mapping(headers):
    def find(*words, exclude=()):
        for w in words:
            for h in headers:
                if w in h and not any(x in h for x in exclude):
                    return h
        return None
    m = {
        "date": find("transaction date", "posted date", "posting date", "date"),
        "description": find("description", "payee", "merchant", "name", "memo", "details"),
        "amount": find("amount", exclude=("balance",)),
        "debit": None if find("amount") else find("debit", "withdrawal"),
        "credit": None if find("amount") else find("credit", "deposit"),
        "category": find("category"),
        "account": find("account name", "account", exclude=("number", "#")),
        "notes": find("note", "memo") if find("note", "memo") != find("description", "payee", "merchant", "name", "memo", "details") else None,
    }
    return {k: v for k, v in m.items() if v}


def _mapping_problem(headers, m):
    if not m.get("date") or m["date"] not in headers:
        return "Choose which column holds the date."
    if not m.get("description") or m["description"] not in headers:
        return "Choose which column holds the description."
    if not (m.get("amount") in headers or m.get("debit") in headers or m.get("credit") in headers):
        return "Choose the amount column (or the debit and credit columns)."
    return None


def _apply_mapping(headers, data, m):
    idx = {h: i for i, h in enumerate(headers) if h}

    def get(r, k):
        i = idx.get(m.get(k)) if m.get(k) else None
        return r[i] if i is not None and i < len(r) else ""

    rows, skipped = [], 0
    for r in data:
        date = parse_date(get(r, "date"))
        if m.get("amount") in idx:
            amount = parse_amount(get(r, "amount"))
        else:
            debit, credit = parse_amount(get(r, "debit")), parse_amount(get(r, "credit"))
            amount = None if debit is None and credit is None else abs(credit or 0) - abs(debit or 0)
        if not date or amount is None:
            skipped += 1
            continue
        rows.append(_row(date, get(r, "description"), amount, notes=get(r, "notes"),
                         account_name=get(r, "account"), category_name=get(r, "category")))
    return _section(rows, "Transactions"), skipped


def _cols(headers):
    idx = {h: i for i, h in enumerate(headers) if h}
    return lambda r, k: (r[idx[k]] if k in idx and idx[k] < len(r) else "")


def _parse_chase_card(headers, data, filename):
    get, rows = _cols(headers), []
    for r in data:
        date, amount = parse_date(get(r, "transaction date")), parse_amount(get(r, "amount"))
        if not date or amount is None:
            continue
        typ = get(r, "type").lower()
        rows.append(_row(date, get(r, "description"), amount, bank_category=get(r, "category"),
                         hint="transfer" if typ == "payment" else None, notes=get(r, "memo")))
    return {"sections": [_section(rows, "Chase card")]}


def _parse_chase_bank(headers, data, filename):
    get, rows, balance = _cols(headers), [], None
    for r in data:  # Chase lists newest first
        date, amount = parse_date(get(r, "posting date")), parse_amount(get(r, "amount"))
        if not date or amount is None:
            continue
        typ = get(r, "type").upper()
        rows.append(_row(date, get(r, "description"), amount,
                         hint="transfer" if typ in ("ACCT_XFER", "LOAN_PMT") else None))
        bal = parse_amount(get(r, "balance"))
        if bal is not None and (balance is None or date > balance["date"]):
            balance = {"date": date, "amount": bal}
    return {"sections": [_section(rows, "Chase account", balance=balance)]}


def _parse_amex(headers, data, filename):
    get, rows = _cols(headers), []
    for r in data:
        date, amount = parse_date(get(r, "date")), parse_amount(get(r, "amount"))
        if not date or amount is None:
            continue
        desc = get(r, "description")
        up = desc.upper()
        hint = "transfer" if amount < 0 and "PAYMENT" in up and "THANK" in up else None
        rows.append(_row(date, desc, -amount,  # Amex shows charges as positive numbers
                         external_id=get(r, "reference").strip("'\" ") or None,
                         bank_category=get(r, "category"), hint=hint))
    # "Account #" holds the card's last digits (e.g. -41007); it lets later files match the card on their own.
    ref = next((re.sub(r"\D", "", get(r, "account #")) for r in data if re.sub(r"\D", "", get(r, "account #"))), None)
    return {"sections": [_section(rows, "American Express", account_ref=ref)]}


def _parse_ally(headers, data, filename):
    get, rows = _cols(headers), []
    for r in data:
        date, amount = parse_date(get(r, "date")), parse_amount(get(r, "amount"))
        if not date or amount is None:
            continue
        desc = get(r, "description")
        hint = "transfer" if "transfer" in desc.lower() else ("interest" if "interest paid" in desc.lower() else None)
        rows.append(_row(date, desc, amount, hint=hint))
    return {"sections": [_section(rows, "Ally")]}


_MONTHS = ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec")


def _venmo_month(filename):
    """The first and last day of the month a Venmo statement is for, from its name (VenmoStatement_December_2026.csv);
    nothing inside the file says so. None for any other name."""
    m = re.search(r"venmo.*?[_\s-]([a-z]{3,9})[_\s-]?(20\d\d)(?!\d)", filename or "", re.I)
    if not m or m.group(1).lower()[:3] not in _MONTHS:
        return None
    first = dt.date(int(m.group(2)), _MONTHS.index(m.group(1).lower()[:3]) + 1, 1)
    return first.isoformat(), ((first + dt.timedelta(days=31)).replace(day=1) - dt.timedelta(days=1)).isoformat()


def _parse_venmo(headers, data, filename):
    get, covers = _cols(headers), _venmo_month(filename)
    # The account owner is the name that appears most often in From/To.
    names = Counter()
    for r in data:
        if get(r, "id"):
            names.update(n for n in (get(r, "from"), get(r, "to")) if n)
    me = names.most_common(1)[0][0] if names else None

    rows, ending, last_date = [], None, None
    for r in data:
        eb = parse_amount(get(r, "ending balance"))
        if eb is not None:
            ending = eb
        vid, date = get(r, "id"), parse_date(get(r, "datetime"))
        if not vid or not date:
            continue
        status = get(r, "status").lower()
        if status and status not in ("complete", "completed", "issued"):
            continue
        amount = parse_amount(get(r, "amount (total)"))
        if amount is None:
            continue
        last_date = max(last_date or date, date)
        typ, note = get(r, "type"), get(r, "note")
        frm, to = get(r, "from"), get(r, "to")
        if "transfer" in typ.lower():
            payee = f"Venmo {typ.lower()}"
            rows.append(_row(date, f"{payee} {get(r, 'destination') or get(r, 'funding source')}", amount,
                             payee=payee, external_id=vid, hint="transfer"))
            continue
        other = to if frm == me else frm if to == me else (to if amount < 0 else frm)
        funding = get(r, "funding source")
        extra = f" (paid from {funding})" if amount < 0 and funding and "venmo" not in funding.lower() else ""
        rows.append(_row(date, f"{other} {note}", amount, payee=other or typ,
                         external_id=vid, notes=(note + extra).strip()))
    today = dt.date.today().isoformat()
    balance = {"date": last_date or min(covers[1] if covers else today, today), "amount": ending} if ending is not None else None
    return {"sections": [dict(_section(rows, "Venmo", balance=balance), covers=covers)]}


# ---------------------------------------------------------------- other apps

APP_FORMATS = ("monarch", "ynab", "mint", "copilot", "empower", "qif")
_APP_TRANSFER = re.compile(r"\b(transfer|credit card payment|card payment)\b", re.I)


def _tags(s):
    return [t.strip() for t in re.split(r"[,;|]", s or "") if t.strip()]


def _app_row(date, desc, amount, account, category, notes="", tags=(), original=""):
    """A row from another app: the payee it settled on, and the bank's own words when it kept them."""
    return _row(date, original or desc, amount, payee=desc or original, account_name=account or "Account",
                category_name=category or None, notes=notes, tags=list(tags) or None,
                hint="transfer" if category and _APP_TRANSFER.search(category) else None)


def _app_result(rows, label):
    return {"sections": [_section(rows, label)]}


def _parse_monarch(headers, data, filename):
    get, rows = _cols(headers), []
    for r in data:
        date, amount = parse_date(get(r, "date")), parse_amount(get(r, "amount"))
        if date and amount is not None:
            rows.append(_app_row(date, get(r, "merchant"), amount, get(r, "account"), get(r, "category"),
                                 get(r, "notes"), _tags(get(r, "tags")), get(r, "original statement")))
    return _app_result(rows, "Monarch")


def _parse_ynab(headers, data, filename):
    get, rows = _cols(headers), []
    for r in data:
        date = parse_date(get(r, "date"))
        out, inn = parse_amount(get(r, "outflow")) or 0, parse_amount(get(r, "inflow")) or 0
        if not date or not (out or inn):
            continue
        payee, cat = get(r, "payee"), get(r, "category") or get(r, "category group/category")
        if payee.lower().startswith("transfer :"):
            cat = "Transfer"
        elif cat.lower().startswith("inflow") or cat.lower().startswith("ready to assign"):
            cat = "Income"
        flag = get(r, "flag")
        rows.append(_app_row(date, payee, abs(inn) - abs(out), get(r, "account"), cat, get(r, "memo"),
                             [f"{flag} flag"] if flag else ()))
    return _app_result(rows, "YNAB")


def _parse_mint(headers, data, filename):
    get, rows = _cols(headers), []
    for r in data:
        date, amount = parse_date(get(r, "date")), parse_amount(get(r, "amount"))
        if not date or amount is None:
            continue
        amount = -abs(amount) if get(r, "transaction type").lower() == "debit" else abs(amount)
        rows.append(_app_row(date, get(r, "description"), amount, get(r, "account name"), get(r, "category"),
                             get(r, "notes"), _tags(get(r, "labels")), get(r, "original description")))
    return _app_result(rows, "Mint")


def _majority_flip(rows):
    """Apps differ on whether spending is negative. Most rows are spending, so if most are positive, flip them."""
    plain = [r for r in rows if not r.get("hint")]
    if plain and sum(r["amount"] > 0 for r in plain) > len(plain) / 2:
        for r in rows:
            r["amount"] = -r["amount"]
        return True
    return False


def _parse_copilot(headers, data, filename):
    get, rows = _cols(headers), []
    for r in data:
        date, amount = parse_date(get(r, "date")), parse_amount(get(r, "amount"))
        if not date or amount is None or get(r, "status").lower() == "pending":
            continue
        typ = get(r, "type").lower()
        mask = re.sub(r"\D", "", get(r, "account mask"))
        account = get(r, "account") + (f" (…{mask[-4:]})" if mask else "")
        cat = "Transfer" if "transfer" in typ else get(r, "category")
        row = _app_row(date, get(r, "name"), amount, account, cat, get(r, "note"), _tags(get(r, "tags")))
        if get(r, "excluded").lower() in ("true", "yes", "1"):
            row["excluded"] = True  # left out of Copilot's totals: hidden here
        row["income"] = typ == "income"
        rows.append(row)
    flipped = _majority_flip(rows)
    for row in rows:  # income is money in, whichever way the file signs it
        if row.pop("income") and row["amount"] < 0:
            row["amount"] = -row["amount"]
    out = _app_result(rows, "Copilot")
    if flipped:
        out["warnings"] = ["Copilot lists spending as positive numbers, so the signs were turned around. If purchases "
                           "show as money in below, tick Flip signs."]
    return out


def _parse_empower(headers, data, filename):
    get, rows = _cols(headers), []
    for r in data:
        date, amount = parse_date(get(r, "date")), parse_amount(get(r, "amount"))
        if date and amount is not None:
            rows.append(_app_row(date, get(r, "description"), amount, get(r, "account"), get(r, "category"),
                                 "", _tags(get(r, "tags"))))
    out = _app_result(rows, "Empower")
    if _majority_flip(rows):
        out["warnings"] = ["Most amounts in this file were positive, so they were read as spending. If purchases "
                           "show as money in below, tick Flip signs."]
    return out


def parse_qif(text):
    """Quicken's QIF: '!Account' blocks name each account; '!Type:...' starts its transactions, one per '^'.
    D date, T or U amount, P payee, M memo, L category ('[Account]' means a transfer), N number."""
    rows, account, cur, in_accounts, skipped = [], "Quicken", {}, False, 0
    for raw_line in text.splitlines():
        line = raw_line.rstrip()
        if not line:
            continue
        if line.startswith("!"):
            low = line.lower()
            in_accounts = low.startswith("!account")
            if low.startswith("!type:") and any(w in low for w in ("invst", "memorized", "cat", "class")):
                in_accounts = True  # not bank transactions: skip until the next block
            cur = {}
            continue
        code, val = line[0], line[1:].strip()
        if in_accounts:
            if code == "N":
                account = val
            continue
        if code == "^":
            date = _qif_date(cur.get("D"))
            amount = parse_amount(cur.get("T") or cur.get("U"))
            if date and amount is not None:
                cat = cur.get("L", "")
                transfer = cat.startswith("[")
                rows.append(_app_row(date, cur.get("P") or cur.get("M") or "Transaction", amount, account,
                                     "Transfer" if transfer else cat.split(":")[-1] if cat else "", cur.get("M", "")))
            elif cur:
                skipped += 1
            cur = {}
        elif code in "DTUPMLN":
            cur[code] = val
    out = {"format": "qif", "format_label": "Quicken (QIF)", "needs_mapping": False,
           "sections": [_section(rows, "Quicken")], "warnings": []}
    if skipped:
        out["warnings"].append(f"{skipped} entries had no readable date or amount and were left out.")
    if not rows:
        out["warnings"].append("No transactions found in this QIF file.")
    return out


def _qif_date(s):
    """QIF dates: 12/25/2026, 12/25'26, 12/25/26, 2026-12-25, ' 1/ 5'26'."""
    s = re.sub(r"\s+", "", s or "")
    m = re.match(r"^(\d{1,2})[/-](\d{1,2})['/-](\d{2,4})$", s)
    if m:
        y = int(m.group(3))
        y = y + 2000 if y < 100 and "'" in s else (y + (2000 if y < 70 else 1900) if y < 100 else y)
        try:
            return dt.date(y, int(m.group(1)), int(m.group(2))).isoformat()
        except ValueError:
            return None
    return parse_date(s)


def parse_zip(raw, filename, mapping=None, saved_mappings=None, layouts=()):
    """A zip of exports (YNAB saves one): read the transaction register inside it."""
    try:
        z = zipfile.ZipFile(io.BytesIO(raw))
    except zipfile.BadZipFile:
        return {"format": "unknown", "format_label": "Zip file", "sections": [], "needs_mapping": False,
                "warnings": ["This zip file couldn't be opened."]}
    names = [n for n in z.namelist() if n.lower().endswith((".csv", ".tsv", ".txt")) and not n.startswith("__MACOSX")]
    pick = next((n for n in names if "register" in n.lower()), None) or next((n for n in names if "transaction" in n.lower()), None)
    if not pick:
        return {"format": "unknown", "format_label": "Zip file", "sections": [], "needs_mapping": False,
                "warnings": ["There's no transaction file in this zip. Unzip it and drop the transactions file itself."]}
    info = z.getinfo(pick)
    if info.file_size > 200 * 1024 * 1024:
        return {"format": "unknown", "format_label": "Zip file", "sections": [], "needs_mapping": False,
                "warnings": ["The file inside this zip is too large."]}
    return parse_csv(decode(z.read(pick)), pick, mapping, saved_mappings or {}, layouts)


def _positions_date(filename):
    m = re.search(r"([A-Za-z]{3})-(\d{1,2})-(\d{4})", filename or "")
    if m:
        try:
            return dt.datetime.strptime("-".join(m.groups()), "%b-%d-%Y").date().isoformat()
        except ValueError:
            pass
    return dt.date.today().isoformat()


def _parse_fidelity_positions(headers, data, filename):
    get = _cols(headers)
    totals, names = defaultdict(int), {}
    for r in data:
        acct, value = get(r, "account number"), parse_amount(get(r, "current value"))
        if not acct or value is None or len(acct) > 24:
            continue
        totals[acct] += value
        names[acct] = get(r, "account name") or acct
    date = _positions_date(filename)
    sections = [_section([], f"{names[a]} …{a[-4:]}", a, {"date": date, "amount": v}, kind="balance")
                for a, v in totals.items()]
    return {"sections": sections}


def _parse_fidelity_activity(headers, data, filename):
    get, rows = _cols(headers), []
    multi = "account" in headers or "account number" in headers
    for r in data:
        date, amount = parse_date(get(r, "run date")), parse_amount(get(r, "amount ($)"))
        if not date or amount is None:
            continue
        action = get(r, "action")
        up = action.upper()
        hint = "transfer" if ("TRANSFER" in up or "ELECTRONIC FUNDS" in up or "DIRECT DEBIT" in up and "PAYMENT" in up) \
            else ("interest" if "DIVIDEND" in up or "INTEREST" in up else None)
        acct_name = (get(r, "account") + " " + get(r, "account number")).strip() if multi else None
        rows.append(_row(date, action, amount, hint=hint, account_name=acct_name))
    return {"sections": [_section(rows, "Fidelity activity")]}
