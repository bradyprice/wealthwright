"""Changes an AI suggests. They wait on the Customize page, and nothing changes until the user approves one there.

The wording the user approves is written here from the change itself, not by the AI, so it always says what will
really happen. mcp_server.py is how an AI gets to make suggestions.
"""
import json

import addons
import store
from store import UserError

ACCESS = {  # the ai_access setting -> what an AI app may see
    "off": "Nothing. The connection is off.",
    "setup": "Category names and card titles only: no amounts, shops or accounts.",
    "totals": "Also budgets, totals and balances, but no shops, single transactions or account names.",
    "full": "Everything, including single transactions with their shops and account names.",
}
MAX_WAITING = 25


def access(conn):
    a = store.get_settings(conn).get("ai_access") or "off"
    return a if a in ACCESS else "off"


def set_access(conn, level):
    if level not in ACCESS:
        raise UserError("Pick one of the choices.")
    store.save_settings(conn, {"ai_access": level})


def _usd(cents):
    return f"${cents / 100:,.0f}" if cents % 100 == 0 else f"${cents / 100:,.2f}"


def _cents(v, what):
    try:
        c = round(float(v) * 100)
    except (TypeError, ValueError, OverflowError):
        raise UserError(f"{what} has to be an amount in dollars.")
    if not 0 <= c <= 1_000_000_00:
        raise UserError(f"{what} has to be between $0 and $1,000,000.")
    return c


def _text(v, what, limit=80):
    if not isinstance(v, str) or not v.strip() or len(v) > limit:
        raise UserError(f"{what} has to be text, up to {limit} characters.")
    return " ".join(v.split())


def find_category(conn, name, need=True):
    """A category by its name, or "Parent > Name" when two share one."""
    name = _text(name, "The category", 120)
    parent, _, leaf = (p.strip().lower() for p in name.rpartition(">"))
    hits = [c for c in store.categories(conn)
            if c["name"].lower() == leaf and (not parent or (c["parent_name"] or "").lower() == parent)]
    if len(hits) == 1:
        return hits[0]
    if hits:
        raise UserError(f'There\'s more than one "{leaf}". Say which, like "{hits[-1]["parent_name"] or "Parent"} > {hits[-1]["name"]}".')
    if need:
        raise UserError(f'There\'s no category called "{name}".')
    return None


# Each kind: a function that checks the change and returns (what it does in words, a function that does it).

def _budget(conn, p):
    c = find_category(conn, p.get("category"))
    amount = _cents(p.get("amount"), "The budget")
    if c["kind"] not in ("expense", "income"):
        raise UserError(f"{c['name']} is a {c['kind']} category, so it doesn't have a budget.")
    if c["fund"] or c["seasonal"]:
        raise UserError(f"{c['name']} is a {'savings bucket' if c['fund'] else 'seasonal budget'}; it's changed on the Budget page.")
    now = f" (now {_usd(c['budget'])})" if c["budget"] else " (it has none now)"
    return (f"Set the {c['name']} budget to {_usd(amount)} a month{now}" if amount else f"Remove the {c['name']} budget{now}",
            lambda: store.save_category(conn, {"budget": amount or ""}, c["id"]))


def _category(conn, p):
    name = _text(p.get("name"), "The name", 60)
    parent = find_category(conn, p["parent"]) if p.get("parent") else None
    if parent and parent["parent_id"]:
        raise UserError("Sub-categories can only go under a top-level category.")
    kind = parent["kind"] if parent else p.get("kind") or "expense"
    if kind not in store.KINDS:
        raise UserError(f"The kind has to be one of: {', '.join(store.KINDS)}.")
    if any(c["name"].lower() == name.lower() and c["parent_id"] == (parent["id"] if parent else None) for c in store.categories(conn)):
        raise UserError(f"There is already a category called {name} there.")
    budget = _cents(p["budget"], "The budget") if p.get("budget") else None
    where = f" under {parent['name']}" if parent else f" ({'spending' if kind == 'expense' else kind})"
    return (f"Add the category {name}{where}" + (f", with a budget of {_usd(budget)} a month" if budget else ""),
            lambda: store.save_category(conn, {"name": name, "parent_id": parent["id"] if parent else None, "kind": kind,
                                               "budget": budget or ""}))


def _bucket(conn, p):
    monthly = _cents(p.get("monthly"), "The monthly amount")
    c = find_category(conn, p.get("name"), need=False)
    if c:
        if c["kind"] != "expense":
            raise UserError("Only spending categories can be savings buckets.")
        if c["fund"]:
            words = f"Change the {c['name']} bucket to {_usd(monthly)} a month, from this month on"
        else:
            old = " in place of its seasonal budget" if c["seasonal"] else f" in place of its {_usd(c['budget'])} budget" if c["budget"] else ""
            words = f"Make {c['name']} a savings bucket that sets aside {_usd(monthly)} a month{old}"
        return words, lambda: store.save_fund(conn, c["id"], {"fund": True, "monthly": monthly})
    words, make = _category(conn, {"name": p.get("name"), "parent": p.get("parent")})
    return (words + f" and make it a savings bucket that sets aside {_usd(monthly)} a month",
            lambda: store.save_fund(conn, make(), {"fund": True, "monthly": monthly}))


def _rule(conn, p):
    text = _text(p.get("contains"), "What the rule looks for", 120)
    c = find_category(conn, p.get("category"))
    rename = _text(p["rename_to"], "The new name", 80) if p.get("rename_to") else None
    n = store.rule_preview(conn, text)["count"]

    def do():
        store.apply_rules(conn, store.save_rule(conn, {"match_text": text, "category_id": c["id"], "rename_to": rename}))
    return (f"Add a rule: descriptions containing “{text}” go to {c['name']}" + (f" and are renamed “{rename}”" if rename else "")
            + f". It matches {n} past transaction{'s' if n != 1 else ''}, and only uncategorized ones change", do)


def _card(conn, p):
    addon = addons.validate(p.get("card"))
    if addon["type"] != "card":
        raise UserError("That isn't a card.")
    return f"Add the card “{addon['title']}” to the {' and '.join(addon['where'])}", lambda: addons.save(conn, addon)


def _layout(conn, p):
    where = p.get("place")
    items = addons.layout(conn, where)
    ids = {i["id"]: i for i in items}
    show, hide, order = (p.get(k) or [] for k in ("show", "hide", "order"))
    for x in [*show, *hide, *order]:
        if x not in ids:
            raise UserError(f'There\'s no part called "{x}". The parts are: {", ".join(ids)}.')

    def on(i):
        return i["id"] in show or (i["on"] and i["id"] not in hide)
    said = []
    turn_on, turn_off = [x for x in show if not ids[x]["on"]], [x for x in hide if ids[x]["on"]]
    if turn_on:
        said.append("show " + ", ".join(ids[x]["title"] for x in turn_on))
    if turn_off:
        said.append("hide " + ", ".join(ids[x]["title"] for x in turn_off))
    new = [dict(ids[x], on=on(ids[x])) for x in dict.fromkeys(order)] + [dict(i, on=on(i)) for i in items if i["id"] not in order]
    if [i["id"] for i in new] != [i["id"] for i in items]:
        said.append("put things in this order: " + ", ".join(i["title"] for i in new if i["on"]))
    if not said:
        raise UserError("That's how it already is.")
    return f"On the {where}, " + "; ".join(said), lambda: addons.save_layout(conn, where, new)


KINDS = {"budget": _budget, "category": _category, "bucket": _bucket, "rule": _rule, "card": _card, "layout": _layout}


def suggest(conn, kind, payload, source="AI"):
    """Check a change and leave it for the user to approve. Returns what it would do, in words."""
    words, _ = KINDS[kind](conn, payload)
    if conn.execute("SELECT COUNT(*) FROM ai_suggestions WHERE status='waiting'").fetchone()[0] >= MAX_WAITING:
        raise UserError("There are already a lot of suggestions waiting. Ask the user to go through them first.")
    body = json.dumps(payload)
    if not conn.execute("SELECT 1 FROM ai_suggestions WHERE status='waiting' AND kind=? AND payload=?", (kind, body)).fetchone():
        conn.execute("INSERT INTO ai_suggestions(kind, payload, source) VALUES (?,?,?)", (kind, body, (source or "AI")[:60]))
        conn.commit()
    return words


def waiting(conn):
    """Suggestions to review, oldest first, each described as it would work out today."""
    out = []
    for r in store.rows(conn.execute("SELECT * FROM ai_suggestions WHERE status='waiting' ORDER BY id")):
        item = {"id": r["id"], "kind": r["kind"], "source": r["source"], "at": r["created_at"]}
        payload = json.loads(r["payload"])
        try:
            item["words"], _ = KINDS[r["kind"]](conn, payload)
            if r["kind"] == "card":
                box = addons.Sandbox(conn)
                try:
                    item["result"] = box.run(addons.validate(payload["card"]))
                finally:
                    box.close()
        except UserError as e:
            item["problem"] = str(e)
        out.append(item)
    return out


def count(conn):
    return conn.execute("SELECT COUNT(*) FROM ai_suggestions WHERE status='waiting'").fetchone()[0]


def decide(conn, sid, approve):
    r = conn.execute("SELECT * FROM ai_suggestions WHERE id=? AND status='waiting'", (sid,)).fetchone()
    if not r:
        raise UserError("That suggestion isn't waiting any more.")
    if approve:
        _, do = KINDS[r["kind"]](conn, json.loads(r["payload"]))
        do()
    conn.execute("UPDATE ai_suggestions SET status=?, decided_at=datetime('now','localtime') WHERE id=?",
                 ("approved" if approve else "declined", sid))
    conn.commit()
