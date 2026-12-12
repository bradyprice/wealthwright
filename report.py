"""The monthly spending report: data, an email-safe HTML rendering, and an .eml draft to send it.

Email clients ignore stylesheets and scripts, so the HTML uses tables and inline styles only.
"""
import datetime as dt
import html
from email.message import EmailMessage
from email.utils import formataddr, getaddresses

import addons
import store

VOICES = {"we": {"We": "We", "we": "we", "our": "our", "Our": "Our", "have": "we've", "are": "We're"},
          "i": {"We": "I", "we": "I", "our": "my", "Our": "My", "have": "I've", "are": "I'm"}}

MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October",
          "November", "December"]
INK, MUTED, LINE, BG, GREEN, RED, AMBER = "#1c2321", "#66706c", "#e3e7e3", "#f4f5f2", "#1f6f5c", "#b4362c", "#c8763a"
FONT = "Segoe UI, -apple-system, Helvetica, Arial, sans-serif"


def month_label(month):
    y, m = month.split("-")
    return f"{MONTHS[int(m) - 1]} {y}"


def money(cents, whole=True):
    v = abs(cents) / 100
    s = f"${v:,.0f}" if whole else f"${v:,.2f}"
    return "-" + s if cents < 0 else s


def default_month():
    """Last month, until the 25th of this month; after that, this month."""
    t = dt.date.today()
    return t.strftime("%Y-%m") if t.day >= 25 else store._month_add(t.strftime("%Y-%m"), -1)


def data(conn, month=None, through=None):
    """The report for `month`. With `through` (a date in that month), it's a progress report: the month so far."""
    month = month or default_month()
    # Savings categories are shown on their own: "Into savings" is what went to them (a savings bucket counts what
    # was set aside), and everything else in the report leaves them out. Buckets are listed whether or not they're
    # savings.
    full = store.budget(conn, month)
    sav = store.savings_ids(conn)
    into_savings = sum(r["counted"] for r in full["rows"] if r["kind"] == "expense" and r["category_id"] in sav
                       and (not r["parent_id"] or r["parent_id"] not in sav))
    funds = [{"name": r["name"], **r["fund"]} for r in full["rows"] if r["fund"]]
    s = store.get_settings(conn)
    extra = {"household": s.get("household") or "", "voice": s.get("report_voice") or "we",
             "parts": [p["id"] for p in addons.layout(conn, "report") if p["on"]],
             "cards": addons.run_cards(conn, "report", full["month"], through or min(store._month_end(full["month"]), store.today()))}
    if not sav:
        return {**_data(conn, month, through, full, funds, 0), **extra}
    store.leave_out_savings(conn)
    try:
        return {**_data(conn, month, through, store.budget(conn, month), funds, into_savings), **extra}
    finally:
        store.leave_out_savings(conn, False)


def _data(conn, month, through, b, funds, into_savings):
    month = b["month"]
    prev = store.budget(conn, store._month_add(month, -1))
    prev_actual = {r["category_id"]: r["actual"] for r in prev["rows"]}
    tree = store.Tree(conn, month)
    by_id = {r["category_id"]: r for r in b["rows"]}

    # Savings buckets count what goes into them; what's spent from them is shown in their own section.
    cats, over = [], []
    for r in b["rows"]:
        if r["kind"] != "expense" or r["parent_id"]:
            continue
        kids = [by_id[k] for k in tree.children.get(r["category_id"], []) if k in by_id]
        budget = r["budget"] or sum(k["budget"] or 0 for k in kids) or None
        if not r["counted"] and not budget:
            continue
        subs = [{"name": k["name"] + (" (set aside)" if k["fund"] else ""), "budget": k["budget"], "actual": k["counted"],
                 "prev": prev_actual.get(k["category_id"], 0)}
                for k in kids if k["counted"] or k["budget"]]
        cats.append({"name": r["name"] + (" (set aside)" if r["fund"] else ""), "budget": budget, "actual": r["counted"],
                     "prev": prev_actual.get(r["category_id"], 0), "subs": subs})
        # Over budget is judged at the level the budget was set.
        if r["budget"]:
            if r["counted"] > r["budget"] and not r["fund"]:
                over.append({"name": r["name"], "over": r["counted"] - r["budget"], "budget": r["budget"]})
        else:
            over += [{"name": k["name"], "over": k["counted"] - k["budget"], "budget": k["budget"]}
                     for k in kids if k["budget"] and k["counted"] > k["budget"] and not k["fund"]]
    cats.sort(key=lambda c: -c["actual"])
    over.sort(key=lambda o: -o["over"])

    def total(rows, kind):
        return sum(r["counted"] for r in rows if r["kind"] == kind and not r["parent_id"])

    income, spending = total(b["rows"], "income"), total(b["rows"], "expense")
    top = store.rows(conn.execute("""
        SELECT t.date, t.payee, -l.amount AS amount, c.name AS category
          FROM lines l JOIN transactions t ON t.id = l.transaction_id
          JOIN accounts a ON a.id = l.account_id AND a.track_spending = 1
          JOIN categories c ON c.id = l.category_id
         WHERE c.kind = 'expense' AND l.amount < 0 AND l.date BETWEEN ? AND ?
         ORDER BY l.amount LIMIT 5""", (month + "-01", store._month_end(month))))
    return {"month": month, "label": month_label(month), "income": income, "spending": spending,
            "budget": tree.budget_total(), "into_savings": into_savings, "saved": income - spending - into_savings,
            "prev_spending": total(prev["rows"], "expense"),
            "prev_label": month_label(prev["month"]), "categories": cats, "over": over, "top": top,
            "uncategorized": b["uncategorized"], "funds": funds,
            "set_aside": sum(f["added"] for f in funds), "from_funds": sum(f["spent"] for f in funds),
            "through": through, "days_left": (dt.date.fromisoformat(store._month_end(month)) - dt.date.fromisoformat(through)).days
            if through else None}


# ---------------------------------------------------------------- HTML

def _bar(actual, budget, height=8):
    if not budget:
        return ""
    pct = max(0.0, min(1.0, actual / budget)) if budget else 0
    color = RED if actual > budget else (AMBER if pct >= 0.9 else GREEN)
    w = round(pct * 100)
    filled = f'<td width="{w}%" style="background:{color};height:{height}px;font-size:0;line-height:0;border-radius:4px">&nbsp;</td>' if w > 0 else ""
    rest = f'<td width="{100 - w}%" style="font-size:0;line-height:0">&nbsp;</td>' if w < 100 else ""
    return (f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0" '
            f'style="background:{LINE};border-radius:4px;height:{height}px"><tr>{filled}{rest}</tr></table>')


def _tile(label, value, sub="", color=INK, width=33):
    return (f'<td width="{width}%" valign="top" style="padding:14px 12px;background:{BG};border-radius:10px">'
            f'<div style="font-size:12px;color:{MUTED}">{label}</div>'
            f'<div style="font-size:24px;font-weight:700;color:{color};margin-top:2px">{value}</div>'
            f'<div style="font-size:12px;color:{MUTED};margin-top:2px">{sub}</div></td>')


def card_value(v, fmt):
    """A card's cell as text."""
    if v is None:
        return "—"
    if isinstance(v, (int, float)):
        if fmt in ("money", "cents"):
            return money(round(v), fmt == "money")
        return f"{v:,.0f}%" if fmt == "percent" else f"{v:,.0f}" if float(v).is_integer() else f"{v:,.2f}"
    try:
        if fmt == "month":
            return month_label(v)
        if fmt == "date":
            return _day(v)
    except (ValueError, IndexError):
        pass
    return str(v)


def _card_html(c):
    """An add-on card for email. Mail apps can't draw charts, so line and column charts become tables."""
    e = html.escape
    head = f'<div style="font-size:16px;font-weight:700;margin-bottom:6px">{e(c["title"])}</div>'
    if c.get("error"):
        return ""
    cols, rows = c["columns"], c["rows"]
    cell = lambda r, i: e(card_value(r[i], cols[i]["format"]))
    if not rows or c["show"] in ("number", "progress") and rows[0][0] is None:
        body = f'<div style="font-size:14px;color:{MUTED}">{e(c["empty"])}</div>'
    elif c["show"] == "number":
        body = f'<div style="font-size:28px;font-weight:700">{cell(rows[0], 0)}</div>'
    elif c["show"] == "progress":
        of = f' <span style="font-size:13px;font-weight:400;color:{MUTED}">of {cell(rows[0], 1)}</span>' if rows[0][1] else ""
        body = f'<div style="font-size:18px;font-weight:700;margin-bottom:6px">{cell(rows[0], 0)}{of}</div>' + _bar(rows[0][0], rows[0][1], 12)
    else:
        num = [any(isinstance(r[i], (int, float)) for r in rows) for i in range(len(cols))]
        at = lambda i: ' align="right"' if num[i] and i else ""
        top = "".join(f'<td{at(i)} style="font-size:11px;color:{MUTED};padding:0 0 4px {10 if i else 0}px">{e(k["label"]) if i else ""}</td>'
                      for i, k in enumerate(cols))
        lines = "".join("<tr>" + "".join(
            f'<td{at(i)} style="padding:5px 0 5px {10 if i else 0}px;font-size:14px;border-top:1px solid {LINE}{";white-space:nowrap" if num[i] else ""}">'
            f'{cell(r, i)}</td>' for i in range(len(cols))) + "</tr>" for r in rows[:40])
        body = f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0"><tr>{top}</tr>{lines}</table>'
    note = f'<div style="font-size:12px;color:{MUTED};margin-top:6px">{e(c["note"])}</div>' if c.get("note") else ""
    return f'<tr><td style="padding:18px 28px 0">\n{head}{body}{note}</td></tr>'


def _ordered(parts, d):
    """The report's parts in the order chosen on the Customize page: {id: html} plus the add-on cards."""
    cards = {cid: _card_html(c) for cid, c in (d.get("cards") or {}).items()}
    return "".join({**parts, **cards}.get(p, "") for p in d["parts"])


def render_html(d, note=""):
    e = html.escape
    w = VOICES.get(d["voice"], VOICES["we"])
    budget, spent = d["budget"], d["spending"]
    left = budget - spent if budget else None
    if d.get("through"):
        so_far = f"So far this month (through {_day(d['through'])}), {w['have']} spent <b>{money(spent)}</b>"
        days = f"{d['days_left']} day{'s' if d['days_left'] != 1 else ''} to go"
        if budget:
            headline = (so_far + f" of {w['our']} <b>{money(budget)}</b> budget. "
                        + (f"That leaves <b style='color:{GREEN}'>{money(left)}</b> for the rest of the month, with {days}."
                           if left >= 0 else f"{w['are']} already <b style='color:{RED}'>{money(-left)} over</b>, with {days}."))
        else:
            headline = so_far + f", with {days}."
    elif budget:
        headline = (f"{w['We']} spent <b>{money(spent)}</b> of {w['our']} <b>{money(budget)}</b> budget "
                    + (f"and came in <b style='color:{GREEN}'>{money(left)} under</b>." if left >= 0
                       else f"and went <b style='color:{RED}'>{money(-left)} over</b>."))
    else:
        headline = f"{w['We']} spent <b>{money(spent)}</b>."
    diff = spent - d["prev_spending"]
    if d["prev_spending"] and not d.get("through"):
        headline += f" That's {money(abs(diff))} {'more' if diff > 0 else 'less'} than {e(d['prev_label'].split()[0])}."
    if d.get("funds") and d["set_aside"]:
        headline += f" That includes the <b>{money(d['set_aside'])}</b> {w['we']} put into {w['our']} savings buckets."

    parts = [f"""<!doctype html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width">
<title>{e(d['label'])} spending</title></head>
<body style="margin:0;padding:0;background:{BG}">
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="background:{BG}"><tr><td align="center" style="padding:24px 12px">
<table role="presentation" width="600" cellpadding="0" cellspacing="0" style="width:100%;max-width:600px;background:#ffffff;border-radius:14px;font-family:{FONT};color:{INK}">
<tr><td style="padding:28px 28px 8px">
  <div style="font-size:12px;letter-spacing:.08em;text-transform:uppercase;color:{GREEN};font-weight:700">{e(d['household']) + ' · ' if d['household'] else ''}Monthly report</div>
  <div style="font-size:28px;font-weight:700;margin-top:4px">{e(d['label'])}{' so far' if d.get('through') else ''}</div>
  <div style="font-size:15px;line-height:1.5;margin-top:10px">{headline}</div>"""]
    if note.strip():
        parts.append(f'<div style="font-size:15px;line-height:1.5;margin-top:12px;padding:12px 14px;background:{BG};'
                     f'border-left:3px solid {GREEN};border-radius:6px">{e(note.strip()).replace(chr(10), "<br>")}</div>')
    parts.append("</td></tr>")

    # Tiles + overall bar
    used = f"{round(spent / budget * 100)}% of budget" if budget else "no budget set"
    sav = d.get("into_savings") or 0
    wide = 25 if sav else 33
    left_label = ("Left over" if sav else "Saved") if d["saved"] >= 0 else "Overspent"
    tiles = (_tile("Spent", money(spent), used + (" · not counting savings" if sav else ""), width=wide)
             + _tile("Income", money(d["income"]), width=wide)
             + (_tile("Into savings", money(sav), "savings categories", GREEN, width=wide) if sav else "")
             + _tile(left_label, money(abs(d["saved"])), "income minus spending and savings" if sav else "income minus spending",
                     GREEN if d["saved"] >= 0 else RED, width=wide))
    parts.append(f"""<tr><td style="padding:12px 22px 4px"><table role="presentation" width="100%" cellpadding="0" cellspacing="6"><tr>
{tiles}
</tr></table></td></tr>""")
    if budget:
        parts.append(f'<tr><td style="padding:6px 28px 8px">{_bar(spent, budget, 12)}</td></tr>')

    sections = {}
    if d["over"]:
        items = "".join(f'<tr><td style="padding:4px 0;font-size:14px">{e(o["name"])}</td>'
                        f'<td align="right" style="padding:4px 0;font-size:14px;color:{RED};font-weight:600">+{money(o["over"])}</td>'
                        f'<td align="right" style="padding:4px 0 4px 10px;font-size:12px;color:{MUTED}">of {money(o["budget"])}</td></tr>'
                        for o in d["over"])
        sections["over"] = f"""<tr><td style="padding:14px 28px 0">
<div style="font-size:16px;font-weight:700;margin-bottom:6px">Over budget</div>
<table role="presentation" width="100%" cellpadding="0" cellspacing="0">{items}</table></td></tr>"""

    # Category table
    rows = []
    for c in d["categories"]:
        color = RED if c["budget"] and c["actual"] > c["budget"] else INK
        rows.append(f"""<tr><td style="padding:10px 0 2px;font-size:14px;font-weight:600;border-top:1px solid {LINE}">{e(c['name'])}</td>
<td align="right" style="padding:10px 0 2px;font-size:14px;font-weight:600;color:{color};border-top:1px solid {LINE};white-space:nowrap">{money(c['actual'])}</td>
<td align="right" style="padding:10px 0 2px 10px;font-size:13px;color:{MUTED};border-top:1px solid {LINE};white-space:nowrap">{money(c['budget']) if c['budget'] else '—'}</td></tr>
<tr><td colspan="3" style="padding:2px 0 6px">{_bar(c['actual'], c['budget'])}</td></tr>""")
        for s in c["subs"]:
            sc = RED if s["budget"] and s["actual"] > s["budget"] else MUTED
            rows.append(f"""<tr><td style="padding:1px 0 1px 14px;font-size:13px;color:{MUTED}">{e(s['name'])}</td>
<td align="right" style="padding:1px 0;font-size:13px;color:{sc};white-space:nowrap">{money(s['actual'])}</td>
<td align="right" style="padding:1px 0 1px 10px;font-size:12px;color:{MUTED};white-space:nowrap">{money(s['budget']) if s['budget'] else ''}</td></tr>""")
    if rows:
        sections["categories"] = f"""<tr><td style="padding:18px 28px 0">
<div style="font-size:16px;font-weight:700;margin-bottom:4px">By category</div>
<table role="presentation" width="100%" cellpadding="0" cellspacing="0">
<tr><td style="font-size:11px;color:{MUTED};padding-bottom:4px"></td><td align="right" style="font-size:11px;color:{MUTED};padding-bottom:4px">Spent</td><td align="right" style="font-size:11px;color:{MUTED};padding:0 0 4px 10px">Budget</td></tr>
{''.join(rows)}</table></td></tr>"""

    if d.get("funds"):
        def cell(v, sign="", color=INK, bold=False):
            txt = "—" if v is None else (sign + money(v)) if v else money(0)
            return (f'<td align="right" style="padding:6px 0 6px 10px;font-size:14px;color:{color};white-space:nowrap;'
                    f'{"font-weight:700;" if bold else ""}border-top:1px solid {LINE}">{txt}</td>')
        items = "".join(f'<tr><td style="padding:6px 0;font-size:14px;border-top:1px solid {LINE}">{e(f["name"])}</td>'
                        + cell(f["start"], color=MUTED) + cell(f["added"], "+", GREEN) + cell(f["spent"], "−", RED if f["spent"] else MUTED)
                        + cell(f["end"], bold=True) + "</tr>" for f in d["funds"])
        head = "".join(f'<td align="right" style="font-size:11px;color:{MUTED};padding:0 0 4px 10px">{h}</td>'
                       for h in ("Start", "Put in", "Spent", "Balance"))
        note_ = (f'<div style="font-size:12px;color:{MUTED};margin-top:6px">{w["We"]} spent {money(d["from_funds"])} from the buckets this month; '
                 f'that comes out of money already set aside, so it isn\'t counted above.</div>') if d["from_funds"] else ""
        sections["buckets"] = f"""<tr><td style="padding:18px 28px 0">
<div style="font-size:16px;font-weight:700;margin-bottom:4px">Savings buckets</div>
<table role="presentation" width="100%" cellpadding="0" cellspacing="0"><tr><td></td>{head}</tr>{items}</table>{note_}</td></tr>"""

    if d["top"]:
        items = "".join(f'<tr><td style="padding:5px 0;font-size:14px">{e(t["payee"])}'
                        f'<div style="font-size:12px;color:{MUTED}">{e(t["category"])} · {int(t["date"][5:7])}/{int(t["date"][8:10])}</div></td>'
                        f'<td align="right" valign="top" style="padding:5px 0;font-size:14px;white-space:nowrap">{money(t["amount"], False)}</td></tr>'
                        for t in d["top"])
        sections["top"] = f"""<tr><td style="padding:18px 28px 0">
<div style="font-size:16px;font-weight:700;margin-bottom:4px">Biggest purchases</div>
<table role="presentation" width="100%" cellpadding="0" cellspacing="0">{items}</table></td></tr>"""
    parts.append(_ordered(sections, d))

    foot = f"Transfers between {w['our']} accounts, reimbursements and hidden transactions aren't counted as spending."
    if d["uncategorized"]["count"]:
        foot += f" {d['uncategorized']['count']} uncategorized transaction(s) ({money(d['uncategorized']['outflow'])}) aren't included."
    parts.append(f"""<tr><td style="padding:22px 28px 26px;font-size:12px;color:{MUTED};line-height:1.5">{foot}</td></tr>
</table></td></tr></table></body></html>""")
    return "".join(parts)


def render_text(d, note=""):
    lines = [f"Spending report: {d['label']}" + (f" so far (through {_day(d['through'])})" if d.get("through") else ""), ""]
    if note.strip():
        lines += [note.strip(), ""]
    lines.append(f"Spent {money(d['spending'])}" + (f" of {money(d['budget'])} budget" if d["budget"] else "")
                 + f" · Income {money(d['income'])}"
                 + (f" · Into savings {money(d['into_savings'])} · Left over {money(d['saved'])}" if d.get("into_savings")
                    else f" · Saved {money(d['saved'])}"))
    parts = {"over": ["", "Over budget:"] + [f"  {o['name']}: +{money(o['over'])}" for o in d["over"]] if d["over"] else []}
    parts["categories"] = ["", "By category:"]
    for c in d["categories"]:
        parts["categories"].append(f"  {c['name']}: {money(c['actual'])}" + (f" of {money(c['budget'])}" if c["budget"] else ""))
        parts["categories"] += [f"      {s['name']}: {money(s['actual'])}" for s in c["subs"]]
    if d.get("funds"):
        parts["buckets"] = ["", "Savings buckets (start, put in, spent, balance):"]
        parts["buckets"] += [f"  {f['name']}: " + ", ".join("—" if v is None else money(v) for v in (f["start"], f["added"], f["spent"], f["end"]))
                             for f in d["funds"]]
    for cid, c in (d.get("cards") or {}).items():
        if not c.get("error"):
            parts[cid] = ["", f"{c['title']}:"] + [
                "  " + ", ".join(card_value(v, k["format"]) for v, k in zip(r, c["columns"])) for r in c["rows"][:40]]
    for p in d["parts"]:
        lines += parts.get(p, [])
    return "\n".join(lines) + "\n"


def _day(iso):
    return f"{MONTHS[int(iso[5:7]) - 1][:3]} {int(iso[8:10])}"


def subject(d):
    if d.get("through"):
        s = f"{d['label'].split()[0]} so far (through {_day(d['through'])}): {money(d['spending'])} spent"
        return s + (f" of {money(d['budget'])}" if d["budget"] else "")
    s = f"{VOICES.get(d['voice'], VOICES['we'])['Our']} spending for {d['label']}: {money(d['spending'])}"
    return s + (f" of {money(d['budget'])} budget" if d["budget"] else "")


def message(d, to, note="", sender=None):
    msg = EmailMessage()
    addrs = [formataddr((n, a)) for n, a in getaddresses([to or ""]) if "@" in a]
    if addrs:
        msg["To"] = ", ".join(addrs)
    if sender:
        msg["From"] = sender
    msg["Subject"] = subject(d)
    msg.set_content(render_text(d, note))
    msg.add_alternative(render_html(d, note), subtype="html")
    return msg


def eml(d, to, note=""):
    """An unsent draft: Outlook and most mail apps open it ready to edit and send."""
    msg = message(d, to, note)
    msg["X-Unsent"] = "1"
    return msg.as_bytes()
