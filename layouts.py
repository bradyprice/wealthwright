"""Bank layouts: small descriptions of a bank's CSV or statement PDF, so the app can read it.

A layout is data, not code: column names for a CSV, or a few regular expressions for a PDF. People make one from the
Import page by giving any AI the masked version of a file (see masking.py and docs/AI_GUIDE.md). Layouts are tried
before the built-in ones, so when a bank changes its files a new layout takes over without an app update.
"""
import datetime as dt
import fnmatch
import re

try:  # the regex parser moved in Python 3.11
    from re import _parser as sre
except ImportError:
    import sre_parse as sre

import importers
import pdftext

TYPES = ("checking", "savings", "credit_card", "venmo", "cash", "brokerage", "retirement", "education", "hsa", "loan",
         "mortgage", "other")
CSV_COLUMNS = ("date", "description", "amount", "debit", "credit", "category", "id", "account_number", "balance", "notes")
MAX_LINE = 600


def _err(msg):
    from store import UserError  # store imports importers, which loads this module
    return UserError(msg)


# ---------------------------------------------------------------- checking a layout

def _risky(tree, inside=False):
    """True if a pattern repeats something that itself repeats without limit, like (a+)+: those can take forever."""
    for op, arg in tree:
        name = str(op)
        if name in ("MAX_REPEAT", "MIN_REPEAT", "POSSESSIVE_REPEAT"):
            lo, hi, sub = arg
            endless = hi == sre.MAXREPEAT or hi > 50
            if (endless and inside) or _risky(sub, inside or endless):
                return True
        elif name == "SUBPATTERN":
            if _risky(arg[-1], inside):
                return True
        elif name == "BRANCH":
            if any(_risky(b, inside) for b in arg[1]):
                return True
        elif name in ("ASSERT", "ASSERT_NOT"):
            if _risky(arg[1], inside):
                return True
        elif name == "GROUPREF_EXISTS":
            if any(b is not None and _risky(b, inside) for b in arg[1:]):
                return True
    return False


def _regex(d, key, groups=(), need=False):
    v = d.get(key)
    if v in (None, ""):
        if need:
            raise _err(f'"{key}" is needed.')
        return None
    if not isinstance(v, str) or len(v) > 400:
        raise _err(f'"{key}" has to be a regular expression up to 400 characters.')
    try:
        rx, tree = re.compile(v, re.I), sre.parse(v)
    except re.error as e:
        raise _err(f'"{key}" isn\'t a valid Python regular expression: {e}.')
    if _risky(tree):
        raise _err(f'"{key}" repeats a group that already repeats, like (a+)+, which can take forever. Write it without that.')
    missing = [g for g in groups if g not in rx.groupindex]
    if missing:
        raise _err(f'"{key}" needs named groups: ' + ", ".join(f"(?P<{g}>...)" for g in missing) + ".")
    return v


def _texts(d, key, need=False, limit=12):
    v = d.get(key) or []
    v = [v] if isinstance(v, str) else v
    if not isinstance(v, list) or any(not isinstance(x, str) or not x.strip() or len(x) > 120 for x in v) or len(v) > limit:
        raise _err(f'"{key}" has to be a list of short phrases.')
    if need and not v:
        raise _err(f'"{key}" is needed.')
    return [x.strip() for x in v]


def validate(d):
    out = {"type": "bank"}
    for k in ("name", "bank"):
        if not isinstance(d.get(k), str) or not d[k].strip() or len(d[k]) > 80:
            raise _err(f'"{k}" has to be text, up to 80 characters.')
        out[k] = d[k].strip()
    if d.get("account_type") not in TYPES:
        raise _err(f'"account_type" has to be one of: {", ".join(TYPES)}.')
    out["account_type"] = d["account_type"]
    if d.get("purchases", "negative") not in ("negative", "positive"):
        raise _err('"purchases" says how the file shows money going out: "negative" or "positive".')
    out["purchases"] = d.get("purchases", "negative")
    out["transfers"] = _texts(d, "transfers")
    if d.get("file_name"):
        if not isinstance(d["file_name"], str) or len(d["file_name"]) > 80 or not re.search(r"[A-Za-z]{3}", d["file_name"]):
            raise _err('"file_name" is a pattern like "eStmt_*.pdf", with at least 3 letters in a row.')
        out["file_name"] = d["file_name"].strip()
    if d.get("file") == "csv":
        out["file"] = "csv"
        cols = d.get("columns")
        if not isinstance(cols, dict) or any(k not in CSV_COLUMNS or not isinstance(v, str) for k, v in cols.items()):
            raise _err(f'"columns" maps {", ".join(CSV_COLUMNS)} to the file\'s own column names.')
        cols = {k: importers.norm_header(v) for k, v in cols.items()}
        if "date" not in cols or "description" not in cols or not ({"amount", "debit", "credit"} & set(cols)):
            raise _err('"columns" needs date, description, and amount (or debit and credit).')
        out["columns"] = cols
        out["headers"] = sorted({importers.norm_header(x) for x in _texts(d, "headers", limit=40)} | set(cols.values()))
        skip = d.get("skip_when") or {}
        if not isinstance(skip, dict) or any(not isinstance(v, list) or any(not isinstance(x, str) for x in v) for v in skip.values()):
            raise _err('"skip_when" maps a column name to a list of values whose rows to leave out, like {"Status": ["Pending"]}.')
        out["skip_when"] = {importers.norm_header(k): [x.strip().lower() for x in v] for k, v in skip.items()}
    elif d.get("file") == "pdf":
        out["file"] = "pdf"
        out["identify"] = _texts(d, "identify", need=True)
        row = _regex(d, "row", ("date", "description"), need=True)
        if not {"amount", "debit", "credit"} & set(re.compile(row).groupindex):
            raise _err('"row" needs an (?P<amount>...) group, or (?P<debit>...) and (?P<credit>...).')
        out["row"] = row
        out["period_end"] = _regex(d, "period_end", ("date",))
        for k in ("opening_balance", "closing_balance"):
            out[k] = _regex(d, k, ("amount",))
        out["account_number"] = _regex(d, "account_number", ("digits",))
        out["start"], out["stop"] = _regex(d, "start"), _regex(d, "stop")
        out["sections"] = []
        for s in d.get("sections") or []:
            if not isinstance(s, dict) or not _regex(s, "heading") or s.get("money") not in ("in", "out", "as_printed"):
                raise _err('Each of "sections" is {"heading": "a regular expression", "money": "in", "out" or "as_printed"}.')
            out["sections"].append({"heading": s["heading"], "money": s["money"], "transfer": bool(s.get("transfer"))})
        if len(out["sections"]) > 20:
            raise _err("That's too many sections.")
    else:
        raise _err('"file" has to be "csv" or "pdf".')
    return {k: v for k, v in out.items() if v not in (None, [], {})}


# ---------------------------------------------------------------- reading a file with one

def wants(layout, filename):
    """Whether a watched-folder file name is one this layout said it reads."""
    return bool(layout.get("file_name")) and fnmatch.fnmatch((filename or "").lower(), layout["file_name"].lower())


def try_csv(layout, rows):
    """The parsed file if these CSV rows have this layout's columns, else None."""
    if layout["file"] != "csv":
        return None
    need = set(layout["headers"])
    h = next((i for i, r in enumerate(rows[:25]) if need <= {importers.norm_header(c) for c in r}), None)
    if h is None:
        return None
    get = importers._cols([importers.norm_header(c) for c in rows[h]])
    col, sign = layout["columns"], -1 if layout["purchases"] == "positive" else 1
    out, unread, accounts, balance = [], [], {}, None
    for r in rows[h + 1:]:
        if not any(c.strip() for c in r):
            continue
        if any(get(r, k).strip().lower() in v for k, v in (layout.get("skip_when") or {}).items()):
            continue
        val = {k: get(r, v) for k, v in col.items()}
        date = importers.parse_date(val["date"])
        if "amount" in col:
            amount = importers.parse_amount(val["amount"])
            amount = None if amount is None else amount * sign
        else:
            debit, credit = (importers.parse_amount(val.get(k)) for k in ("debit", "credit"))
            amount = None if debit is None and credit is None else abs(credit or 0) - abs(debit or 0)
        if not date or amount is None:
            unread.append(",".join(r))
            continue
        low = val["description"].lower()
        ref = re.sub(r"\D", "", val.get("account_number", ""))[-4:] or None
        row = importers._row(date, val["description"], amount, external_id=val.get("id"), bank_category=val.get("category"),
                             notes=val.get("notes"), hint="transfer" if any(t.lower() in low for t in layout.get("transfers", [])) else None)
        out.append(row)
        accounts.setdefault(ref, []).append(row)
        bal = importers.parse_amount(val.get("balance"))
        if bal is not None and (balance is None or date > balance["date"]):
            balance = {"date": date, "amount": bal}
    refs = [a for a in accounts if a]
    if len(refs) > 1:  # one file, several accounts
        sections = [importers._section(rs, f"{layout['bank']} …{a}" if a else layout["bank"], a) for a, rs in accounts.items()]
    else:
        sections = [importers._section(out, layout["name"], refs[0] if refs else None, balance)]
    return _result(layout, sections, unread, None)


def _find(rx, lines):
    """First match of a pattern in the lines, or in a line and the one below (a label over its value)."""
    if not rx:
        return None
    rx = re.compile(rx, re.I)
    for i, line in enumerate(lines):
        m = rx.search(line[:MAX_LINE])
        if m:
            return m
    for a, b in zip(lines, lines[1:]):
        m = rx.search(f"{a[:MAX_LINE]}\n{b[:MAX_LINE]}")
        if m:
            return m
    return None


_MONTHS = {m: i for i, m in enumerate("jan feb mar apr may jun jul aug sep oct nov dec".split(), 1)}


def _row_date(text, closing):
    """A statement row's date: complete, or just a month and day in the year the statement puts it in."""
    text = re.sub(r"\s+", " ", text.strip())
    full = importers.parse_date(text)
    if full:
        return full
    m = re.fullmatch(r"(\d{1,2})[/-](\d{1,2})", text)
    if m:
        month, day = int(m.group(1)), int(m.group(2))
    else:
        m = re.fullmatch(r"([A-Za-z]{3})[a-z]*\.? (\d{1,2})", text)
        n = re.fullmatch(r"(\d{1,2}) ([A-Za-z]{3})[a-z]*\.?", text)
        if not m and not n:
            return None
        name, day = (m.group(1), int(m.group(2))) if m else (n.group(2), int(n.group(1)))
        month = _MONTHS.get(name.lower())
    d = importers._statement_date(month, day, closing) if month else None
    return d.isoformat() if d else None


def matches_pdf(layout, text):
    flat = re.sub(r"\s+", " ", text).lower()
    return layout["file"] == "pdf" and all(re.sub(r"\s+", " ", p).lower() in flat for p in layout["identify"])


def try_pdf(layout, lines):
    """The parsed statement if this PDF's text has all of the layout's phrases, else None."""
    if not matches_pdf(layout, "\n".join(lines)):
        return None
    notes = []
    m = _find(layout.get("period_end"), lines)
    closing = importers.parse_date(re.sub(r"\s+", " ", m.group("date").strip())) if m else None
    if not closing:
        notes.append("Couldn't find the statement's closing date, so dates without a year may be in the wrong one.")
    end = dt.date.fromisoformat(closing) if closing else dt.date.today()
    m = _find(layout.get("account_number"), lines)
    last4 = re.sub(r"\D", "", m.group("digits"))[-4:] if m else None
    money = {}
    for k in ("opening_balance", "closing_balance"):
        m = _find(layout.get(k), lines)
        money[k] = importers.parse_amount(m.group("amount")) if m else None

    row, sign = re.compile(layout["row"], re.I), -1 if layout["purchases"] == "positive" else 1
    start, stop = (re.compile(layout[k], re.I) if layout.get(k) else None for k in ("start", "stop"))
    heads = [(re.compile(s["heading"], re.I), s) for s in layout.get("sections", [])]
    reading, section, out, unread = not start, None, [], []
    for line in lines:
        line = line[:MAX_LINE]
        if stop and reading and stop.search(line):
            reading = False
            continue
        if start and start.search(line):
            reading = True
        m = row.search(line) if reading else None
        if not m:
            head = next((s for rx, s in heads if rx.search(line)), None)
            if head:
                section, reading = head, True
            elif reading and re.search(r"\d[.,]\d{2}\b", line) and re.match(r"\s*(\d{1,2}[/-]\d{1,2}|[A-Za-z]{3,9}\.? \d{1,2}\b)", line):
                unread.append(line)  # looks like a transaction, but the pattern didn't take it
            continue
        g = m.groupdict()
        date = _row_date(g["date"], end)
        if g.get("amount") is not None:
            amount = importers.parse_amount(g["amount"])
            if amount is not None:
                how = section["money"] if section else "as_printed"
                amount = abs(amount) if how == "in" else -abs(amount) if how == "out" else amount * sign
        else:
            debit, credit = (importers.parse_amount(g.get(k)) for k in ("debit", "credit"))
            amount = None if debit is None and credit is None else abs(credit or 0) - abs(debit or 0)
        if not date or amount is None:
            unread.append(line)
            continue
        desc = re.sub(r"\s{2,}", " ", g["description"])
        transfer = (section and section["transfer"]) or any(t.lower() in desc.lower() for t in layout.get("transfers", []))
        out.append(importers._row(date, desc, amount, bank_category=g.get("category"), hint="transfer" if transfer else None))

    owed = layout["account_type"] in ("credit_card", "loan", "mortgage")
    off = None
    if None not in money.values():
        moved = sum(r["amount"] for r in out) * (-1 if owed else 1)
        off = money["opening_balance"] + moved - money["closing_balance"]
    balance = {"date": end.isoformat(), "amount": money["closing_balance"]} if closing and money["closing_balance"] is not None else None
    label = f"{layout['name']} …{last4}" if last4 else layout["name"]
    return _result(layout, [importers._section(out, label, last4, balance)], unread, off, notes)


def _result(layout, sections, unread, off, notes=()):
    n = sum(len(s["rows"]) for s in sections)
    warnings = list(notes)
    if not n:
        warnings.append("No transactions found. The bank may have changed this file's layout: use “Teach it this bank” to fix it.")
    if off:
        warnings.append("The transactions found don't add up to the statement's change in balance, so some may be missing or have "
                        "the wrong sign. Check them against the statement before importing.")
    if unread:
        warnings.append(f"{len(unread)} line{'s' if len(unread) != 1 else ''} that could be transactions couldn't be read.")
    return {"format": "layout:" + layout.get("id", "new"), "format_label": f"{layout['name']} (your layout)", "needs_mapping": False,
            "warnings": warnings, "sections": sections, "bank": layout["bank"], "account_type": layout["account_type"],
            "unread": unread, "off": off, "unsure": bool(off or unread or not n)}


def test(layout, filename, raw):
    """Read a real file with a new layout, here on this computer. `summary` is for the person, with the real numbers;
    `feedback` is for their AI and holds no real data (see masking.py)."""
    import masking
    if b"%PDF-" in raw[:1024]:
        _, pages = pdftext.extract(raw)
        lines = [pdftext.render(line) for page in pages for line in page]
        if layout["file"] != "pdf":
            raise _err("This layout is for a CSV, but the file is a PDF.")
        flat = re.sub(r"\s+", " ", "\n".join(lines)).lower()
        missing = [p for p in layout["identify"] if re.sub(r"\s+", " ", p).lower() not in flat]
        if missing:
            return {"ok": False, "found": 0, "rows": [], "warnings": ["The layout's phrases aren't all in this file."],
                    "feedback": "These \"identify\" phrases aren't in the file: " + "; ".join(missing)}
        r = try_pdf(layout, lines)
    else:
        if layout["file"] != "csv":
            raise _err("This layout is for a PDF, but the file isn't one.")
        rows = importers._read_rows(importers.decode(raw))
        r = try_csv(layout, rows)
        if not r:
            return {"ok": False, "found": 0, "rows": [], "warnings": ["The layout's columns aren't in this file."],
                    "feedback": "No row in the file has all of these column names: " + ", ".join(layout["headers"])}
    found = [x for s in r["sections"] for x in s["rows"]]
    money_in, money_out = sum(x["amount"] > 0 for x in found), sum(x["amount"] < 0 for x in found)
    tell = [f"It found {len(found)} transactions: {money_out} money out, {money_in} money in."]
    if layout["file"] == "pdf":
        s = r["sections"][0]
        tell += [f"Statement closing date: {'found' if s['balance'] or not any('closing date' in w for w in r['warnings']) else 'NOT found'}.",
                 f"Account number: {'found' if s['account_ref'] else 'NOT found'}.",
                 "Opening and closing balance: " + ("not both found, so the total couldn't be checked." if r["off"] is None else
                                                    "found, and the transactions add up to the difference." if not r["off"] else
                                                    "found, but the transactions do NOT add up to the difference. Some are missing, "
                                                    "extra, or have the wrong sign.")]
    if r["unread"]:
        tell += ["Lines that look like transactions but weren't read (masked):"] + [masking.mask(x) for x in r["unread"][:12]]
    return {"ok": bool(found) and not r["unsure"], "checked": r["off"] == 0 and layout["file"] == "pdf", "found": len(found),
            "money_in": money_in, "money_out": money_out, "balance": r["sections"][0]["balance"], "warnings": r["warnings"],
            "rows": [{k: x.get(k) for k in ("date", "description", "amount", "hint")} for x in found[:60]], "feedback": "\n".join(tell)}
