"""Hide everything personal in a bank file while keeping its layout, so an AI can be shown what the file looks like.

Every digit becomes 9 and every word that isn't a common statement heading becomes X's and x's of the same length,
so columns, date formats, amount formats and headings survive while names, addresses, shops, account numbers and
amounts don't. Used by the Import page's "Teach it this bank" and by tools/mask_statement.py.
"""
import csv
import io
import re

import importers
import pdftext

# Words that appear in statement headings and transaction types. Nothing personal: no names,
# places or merchants. Everything else is masked.
KEEP = set("""
a an and the of for to from in on at by with this that your you are is or as per not no all any
account accounts activity summary detail details statement statements period page pages
date dates posted post posting trans transaction transactions description merchant name amount
amounts balance balances beginning ending opening closing previous new prior current
payment payments credit credits debit debits purchase purchases cash advance advances fee fees
interest charge charges charged deposits deposit additions withdrawals withdrawal electronic
check checks paid atm card cards online transfer transfers zelle recurring ach pin pos
minimum due cycle days day billing available limit apr annual percentage rate rates type ytd
year years month months daily average other adjustments adjustment returns return refund
rewards points earned redeemed bonus chase checking savings service overdraft total totals
subtotal continued important information customer number ref reference id web ppd ccd direct
dep payroll autopay automatic sav chk beg bal amt desc pmt pur adj int chg cr dr
visa mastercard sapphire freedom unlimited flex preferred reserve premier plus
ally bank yield apy internet requested mobile echeck bill pay wire nsf money market cd spending bucket buckets
rebate reimbursement dividend dividends fdic member service
discover cashback it miles match redeem redemption merchandise restaurants gasoline groceries travel
services supermarkets department stores entertainment
jan feb mar apr may jun jul aug sep sept oct nov dec january february march april june july
august september october november december mon tue wed thu fri sat sun
posted effective running memo category categories status sale sales pending cleared
withdrawn deposited applied starting minimum old last next first
member members share shares line variable fixed prime introductory promotional expires
authorized user users cardmember cardholder processing exchange foreign currency country
""".split())

# Bank names, kept only as whole phrases: a layout needs them to recognize the bank's files.
BANKS = """american express|bank of america|capital one|wells fargo|charles schwab|navy federal|u\\.?s\\.? bank|
td bank|fifth third|goldman sachs|pnc|usaa|citibank|citi|barclays|synchrony|truist|fidelity|venmo|paypal|sofi|
regions bank|citizens bank|huntington|keybank|m&t bank|bmo|alliant|penfed|marcus|robinhood|empower""".replace("\n", "")
_BANK = re.compile(rf"\b(?:{BANKS})\b", re.I)
_WORD = re.compile(r"[^\W\d_]+")


def mask(text):
    text = re.sub(r"\d", "9", text)
    safe = [m.span() for m in _BANK.finditer(text)]

    def one(m):
        if m.group().lower() in KEEP or any(a <= m.start() and m.end() <= b for a, b in safe):
            return m.group()
        return "".join("X" if ch.isupper() else "x" for ch in m.group())
    return _WORD.sub(one, text)


def _pdf(raw, limit):
    _, pages = pdftext.extract(raw)
    out = []
    for i, page in enumerate(pages, 1):
        out.append(f"--- page {i} ---")
        out += [mask(pdftext.render(line)).rstrip() for line in page] or ["(no text on this page)"]
    return out[:limit]


def _is_data(cell):
    return importers.parse_date(cell) is not None or importers.parse_amount(cell) is not None


def _csv(text, rows_shown):
    rows = importers._read_rows(text)
    h = importers._guess_header_row(rows) if rows else 0
    out = []
    for i, r in enumerate(rows[:h + 1 + rows_shown]):
        # Column names are shown as they are, but only if that row really is column names: a file without any
        # would have a transaction there.
        names = i == h and not any(_is_data(c) or re.search(r"\d{3}", c) for c in r)
        buf = io.StringIO()
        csv.writer(buf, lineterminator="").writerow(r if names else [mask(c) for c in r])
        out.append(buf.getvalue())
    return out


def mask_file(filename, raw, rows_shown=15, lines_shown=260):
    """{kind: "pdf" or "csv", text}: the file's layout with everything personal masked."""
    if b"%PDF-" in raw[:1024]:
        return {"kind": "pdf", "text": "\n".join(_pdf(raw, lines_shown))}
    return {"kind": "csv", "text": "\n".join(_csv(importers.decode(raw), rows_shown))}


def mask_name(filename):
    """A file name's shape: statement_20260131_1234.pdf -> statement_99999999_9999.pdf."""
    stem, dot, ext = (filename or "").rpartition(".")
    return mask(stem or ext) + dot + (ext if stem else "")
