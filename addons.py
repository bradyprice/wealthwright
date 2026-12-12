"""Add-ons: small JSON files that add a card to the dashboard or report, or teach the app a bank's file layout.

They live in an `addons` folder next to the database, so updating the app never touches them. The app's own extra
cards (in `cards/`) use the same format. docs/AI_GUIDE.md explains the format to whichever AI writes them.

An add-on only describes what to show; it can't run code. A card's SQL runs in a throwaway in-memory database that
holds copies of six simple tables (see TABLES). It never touches the real database, account numbers aren't in it,
and only SELECT is allowed.
"""
import datetime as dt
import json
import re
import sqlite3
import time
from pathlib import Path

import layouts
import store
from store import UserError

HERE = Path(__file__).resolve().parent
SHIPPED = HERE / "cards"
MAX_ROWS, MAX_SECONDS, MAX_FILE = 200, 3.0, 50_000

SHOWS = ("number", "table", "bars", "line", "columns", "progress")
FORMATS = ("money", "cents", "number", "percent", "date", "month", "text")
SIZES = ("half", "full")
PLACES = ("dashboard", "report")

# The built-in parts of each page, in their usual order.
BUILT_IN = {
    "dashboard": [("networth", "Net worth, assets and debts"), ("month", "This month: income, spending, saved"),
                  ("nw_chart", "Net worth chart"), ("cashflow", "Income vs. spending chart"),
                  ("categories", "Spending by category"), ("recent", "Recent transactions")],
    "report": [("over", "Over budget"), ("categories", "By category"), ("buckets", "Savings buckets"), ("top", "Biggest purchases")],
}


# ---------------------------------------------------------------- files

def folder(conn):
    """The add-ons folder, next to the open database."""
    path = next((r[2] for r in conn.execute("PRAGMA database_list") if r[1] == "main"), "")
    return Path(path).parent / "addons" if path else HERE / "data" / "addons"


def slug(name):
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:60] or "add-on"


def read_text(text):
    """The JSON object in what someone pasted: bare, or inside an AI's reply with ``` fences and chat around it."""
    if len(text or "") > MAX_FILE:
        raise UserError("That's too long to be an add-on.")
    m = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text or "", re.S)
    body = m.group(1) if m else (text or "")[(text or "").find("{"):]
    if not body.strip().startswith("{"):
        raise UserError("There's no add-on in that text. Paste the whole block your AI wrote, starting with {.")
    try:
        obj, _ = json.JSONDecoder().raw_decode(body)
    except ValueError as e:
        raise UserError(f"That isn't valid JSON ({e}). Ask your AI to fix it and paste it again.")
    return obj


def validate(d):
    """A cleaned copy of an add-on, or a UserError that says what to fix (written so an AI can act on it)."""
    if not isinstance(d, dict):
        raise UserError("An add-on is one JSON object.")
    if d.get("type") == "card":
        return _validate_card(d)
    if d.get("type") == "bank":
        return layouts.validate(d)
    raise UserError('"type" has to be "card" or "bank".')


def _validate_card(d):
    out = {"type": "card"}
    for k, need, limit in (("title", True, 80), ("description", False, 300), ("empty", False, 120), ("note", False, 200)):
        v = d.get(k)
        if v is None and not need:
            continue
        if not isinstance(v, str) or not v.strip() or len(v) > limit:
            raise UserError(f'"{k}" has to be text, up to {limit} characters.')
        out[k] = v.strip()
    if d.get("show") not in SHOWS:
        raise UserError(f'"show" has to be one of: {", ".join(SHOWS)}.')
    out["show"] = d["show"]
    out["size"] = d.get("size", "half")
    if out["size"] not in SIZES:
        raise UserError(f'"size" has to be one of: {", ".join(SIZES)}.')
    where = d.get("where", list(PLACES))
    where = [where] if isinstance(where, str) else where
    if not isinstance(where, list) or not where or any(w not in PLACES for w in where):
        raise UserError('"where" has to be a list with "dashboard", "report" or both.')
    out["where"] = where
    sql = d.get("sql")
    if not isinstance(sql, str) or not re.match(r"\s*(select|with)\b", sql, re.I) or len(sql) > 4000:
        raise UserError('"sql" has to be one SELECT statement (it can start with WITH), up to 4,000 characters.')
    out["sql"] = sql.strip().rstrip(";")
    cols = d.get("columns") or {}
    if not isinstance(cols, dict) or any(not isinstance(k, str) or v not in FORMATS for k, v in cols.items()):
        raise UserError(f'"columns" maps column names to one of: {", ".join(FORMATS)}.')
    out["columns"] = cols
    return out


def _load(path, prefix):
    item = {"id": prefix + path.stem, "file": path.name}
    try:
        if path.stat().st_size > MAX_FILE:
            raise UserError("The file is too big.")
        item["addon"] = validate(json.loads(path.read_text(encoding="utf-8-sig")))
    except (OSError, ValueError, UserError) as e:
        item["error"] = str(e)
    return item


def load(conn):
    """Every add-on file: {id, file, addon} or {id, file, error}. The app's own cards first, then the user's."""
    own = folder(conn)
    return [_load(p, "app-") for p in sorted(SHIPPED.glob("*.json"))] + \
        ([_load(p, "my-") for p in sorted(own.glob("*.json"))] if own.is_dir() else [])


def cards(conn, where=None):
    return {i["id"]: i["addon"] for i in load(conn) if i.get("addon", {}).get("type") == "card"
            and (not where or where in i["addon"]["where"])}


def bank_layouts(conn):
    """The user's bank layouts, each with its id."""
    own = folder(conn)
    items = [_load(p, "my-") for p in sorted(own.glob("*.json"))] if own.is_dir() else []
    return [dict(i["addon"], id=i["id"]) for i in items if i.get("addon", {}).get("type") == "bank"]


def save(conn, addon, replace=None):
    """Write an add-on file. `replace` is the id of the one it updates. A new card is switched on where it belongs."""
    addon = validate(addon)
    own = folder(conn)
    own.mkdir(parents=True, exist_ok=True)
    if replace and re.fullmatch(r"my-[a-z0-9-]+", replace) and (own / f"{replace[3:]}.json").exists():
        stem = replace[3:]
    else:
        base = stem = slug(addon.get("title") or addon.get("name"))
        n = 2
        while (own / f"{stem}.json").exists():
            stem, n = f"{base}-{n}", n + 1
    (own / f"{stem}.json").write_text(json.dumps(addon, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    aid = "my-" + stem
    if addon["type"] == "card" and not replace:
        for where in addon["where"]:
            items = layout(conn, where)
            for i in items:
                if i["id"] == aid:
                    i["on"] = True
            save_layout(conn, where, items)
    if addon["type"] == "bank":  # files this layout can read may have been skipped before
        conn.execute("DELETE FROM inbox_files WHERE status = 'skipped'")
        conn.commit()
    return aid


def remove(conn, addon_id):
    f = folder(conn) / f"{addon_id[3:]}.json"
    if not re.fullmatch(r"my-[A-Za-z0-9 _.-]+", addon_id) or f.resolve().parent != folder(conn).resolve() or not f.is_file():
        raise UserError("That add-on isn't in your add-ons folder.")
    f.unlink()


# ---------------------------------------------------------------- what's shown on the dashboard and report

def layout(conn, where):
    """Every part that can show there, in order: [{id, title, on, card}]. Saved choices first, then anything new:
    the app's own parts start on, cards start off."""
    if where not in PLACES:
        raise UserError("Unknown page.")
    parts = {k: {"id": k, "title": t, "card": False} for k, t in BUILT_IN[where]}
    for cid, c in cards(conn, where).items():
        parts[cid] = {"id": cid, "title": c["title"], "description": c.get("description"), "card": True,
                      "mine": cid.startswith("my-"), "size": c["size"]}
    try:
        saved = json.loads(store.get_settings(conn).get(f"{where}_layout") or "[]")
    except ValueError:
        saved = []
    out = [dict(parts.pop(s["id"]), on=bool(s.get("on"))) for s in saved if s.get("id") in parts]
    return out + [dict(p, on=not p["card"]) for p in parts.values()]


def save_layout(conn, where, items):
    if where not in PLACES:
        raise UserError("Unknown page.")
    known = {p["id"] for p in layout(conn, where)}
    keep, seen = [], set()
    for i in items or []:
        if i.get("id") in known and i["id"] not in seen:
            seen.add(i["id"])
            keep.append({"id": i["id"], "on": bool(i.get("on"))})
    store.save_settings(conn, {f"{where}_layout": json.dumps(keep) if keep else ""})
    return layout(conn, where)


# ---------------------------------------------------------------- running a card

TABLES = {
    "entries": "date TEXT, month TEXT, payee TEXT, category TEXT, parent TEXT, kind TEXT, amount INTEGER, account TEXT, "
               "is_bucket INTEGER, is_savings INTEGER",
    "budgets": "month TEXT, category TEXT, parent TEXT, kind TEXT, is_top INTEGER, budget INTEGER, counted INTEGER, "
               "actual INTEGER, is_bucket INTEGER, is_savings INTEGER",
    "months": "month TEXT, income INTEGER, spending INTEGER, left_over INTEGER",
    "buckets": "month TEXT, name TEXT, opening INTEGER, added INTEGER, spent INTEGER, closing INTEGER, to_move INTEGER",
    "networth": "date TEXT, assets INTEGER, debts INTEGER, net INTEGER",
    "accounts": "name TEXT, bank TEXT, type TEXT, balance INTEGER, balance_date TEXT, is_debt INTEGER",
}
_NO_FUNCTIONS = {"load_extension", "zeroblob", "randomblob", "printf", "format", "readfile", "writefile"}
BUDGET_MONTHS = 13


class Sandbox:
    """An in-memory copy of the numbers, for running cards. Each table is filled the first time a card names it."""

    def __init__(self, conn, month=None, through=None, payees=True):
        self.conn, self.payees = conn, payees
        self.today = through or store.today()
        self.month = month or self.today[:7]
        self.db = sqlite3.connect(":memory:")
        self.filled = set()
        self.locked = False  # on while a card's own SQL runs (an authorizer can't be taken off again in Python 3.10)
        self.db.set_authorizer(self._allow)
        self._months_back = None

    def _allow(self, action, arg1, arg2, dbname, source):
        if not self.locked or action in (sqlite3.SQLITE_SELECT, sqlite3.SQLITE_READ, getattr(sqlite3, "SQLITE_RECURSIVE", 33)):
            return sqlite3.SQLITE_OK
        if action == sqlite3.SQLITE_FUNCTION and (arg2 or "").lower() not in _NO_FUNCTIONS:
            return sqlite3.SQLITE_OK
        return sqlite3.SQLITE_DENY

    def params(self):
        return {"today": self.today, "month": self.month, "last_month": store._month_add(self.month, -1),
                "year": self.month[:4], "year_ago": store._month_add(self.month, -12)}

    def _fill(self, name):
        if name in self.filled:
            return
        self.filled.add(name)
        self.db.execute(f"CREATE TABLE {name} ({TABLES[name]})")
        rows = getattr(self, "_" + name)()
        if rows:
            self.db.executemany(f"INSERT INTO {name} VALUES ({','.join('?' * len(rows[0]))})", rows)

    def _entries(self):
        tree = store.Tree(self.conn)
        sav = store.savings_ids(self.conn)
        out = []
        for r in self.conn.execute("""SELECT l.date, t.payee, l.category_id, l.amount, a.name FROM lines l
                                      JOIN transactions t ON t.id = l.transaction_id
                                      JOIN accounts a ON a.id = l.account_id AND a.track_spending = 1"""):
            c = tree.cats.get(r[2])
            top = tree.cats.get(tree.top(r[2])) if c else None
            out.append((r[0], r[0][:7], r[1] if self.payees else "(hidden)", c["name"] if c else None, top["name"] if top else None,
                        c["kind"] if c else None, r[3], r[4] if self.payees else "(hidden)",
                        int(bool(c and (c["fund"] or top["fund"]))), int(r[2] in sav)))
        return out

    def _budget_data(self):
        if self._months_back is None:
            self._months_back = [store.budget(self.conn, store._month_add(self.month, -k)) for k in range(BUDGET_MONTHS - 1, -1, -1)]
        return self._months_back

    def _budgets(self):
        sav = store.savings_ids(self.conn)
        out = []
        for b in self._budget_data():
            names = {r["category_id"]: r["name"] for r in b["rows"]}
            out += [(b["month"], r["name"], names.get(r["parent_id"], r["name"]), r["kind"], int(not r["parent_id"]), r["budget"],
                     r["counted"], r["actual"], int(bool(r["fund"])), int(r["category_id"] in sav)) for r in b["rows"]]
        return out

    def _months(self):
        out = []
        for b in self._budget_data():
            tops = [r for r in b["rows"] if not r["parent_id"]]
            inc = sum(r["counted"] for r in tops if r["kind"] == "income")
            spent = sum(r["counted"] for r in tops if r["kind"] == "expense")
            out.append((b["month"], inc, spent, inc - spent))
        return out

    def _buckets(self):
        return [(b["month"], r["name"], f["start"], f["added"], f["spent"], f["end"], f["owed"])
                for b in self._budget_data() for r in b["rows"] if (f := r["fund"])]

    def _networth(self):
        nw = store.NetWorth(self.conn)
        first = nw.first_date()
        if not first:
            return []
        m, dates = max(first[:7], store._month_add(self.month, -24)), []
        while m < self.month:
            dates.append(store._month_end(m))
            m = store._month_add(m, 1)
        return [(d, a, l, a - l) for d in dates + [self.today] for a, l in [nw.at(d)]]

    def _accounts(self):
        return [(a["name"] if self.payees else "(hidden)", a["institution"] if self.payees else "(hidden)", a["type"], a["balance"],
                 a["balance_date"], a["is_liability"])
                for a in store.accounts(self.conn) if not a["closed"]]

    def query(self, sql):
        """(column names, rows) of one SELECT, with :today, :month, :last_month, :year and :year_ago available."""
        if not re.match(r"\s*(select|with)\b", sql or "", re.I):
            raise UserError("Only a SELECT statement can run here.")
        for name in TABLES:
            if re.search(rf"\b{name}\b", sql, re.I):
                self._fill(name)
        self.db.commit()
        stop = time.monotonic() + MAX_SECONDS
        self.locked = True
        self.db.set_progress_handler(lambda: int(time.monotonic() > stop), 5000)
        try:
            cur = self.db.execute(sql, self.params())
            cols = [d[0] for d in cur.description]
            return cols, [list(r) for r in cur.fetchmany(MAX_ROWS)]
        except sqlite3.Warning:
            raise UserError("Only one SELECT statement can run at a time.")
        except sqlite3.Error as e:
            msg = str(e)
            if "interrupted" in msg:
                msg = f"it took longer than {MAX_SECONDS:.0f} seconds"
            elif "not authorized" in msg or "prohibited" in msg:
                msg = "it can only read the tables in the guide"
            raise UserError(f"The card's SQL didn't work: {msg}. Tables: {', '.join(TABLES)}.")
        finally:
            self.db.set_progress_handler(None, 0)
            self.locked = False

    def run(self, card):
        """A card's result, ready to draw: {title, show, size, columns: [{label, format}], rows}."""
        cols, rows = self.query(card["sql"])
        if any(isinstance(v, bytes) for r in rows for v in r):
            raise UserError("The card's SQL returned raw data the page can't show.")
        need = {"number": 1, "progress": 2, "bars": 2, "line": 2, "columns": 2}.get(card["show"], 1)
        if len(cols) < need:
            raise UserError(f'A "{card["show"]}" card needs at least {need} columns; the SQL returns {len(cols)}.')
        if card["show"] in ("line", "columns") and len(cols) > 4:
            raise UserError(f'A "{card["show"]}" card can show 3 series at most. Use a table, or split it into two cards.')
        if card["show"] in ("bars", "line", "columns") and \
                any(v is not None and not isinstance(v, (int, float)) for r in rows for v in r[1:]):
            raise UserError(f'In a "{card["show"]}" card every column after the first has to be a number.')
        if card["show"] in ("number", "progress"):
            rows = rows[:1]
            if rows and any(v is not None and not isinstance(v, (int, float)) for v in rows[0][:need]):
                raise UserError(f'A "{card["show"]}" card\'s first column{"s have" if need > 1 else " has"} to be a number.')
        return {"title": card["title"], "show": card["show"], "size": card["size"], "note": card.get("note"),
                "empty": card.get("empty") or "Nothing to show yet.",
                "columns": [{"label": c[:1].upper() + c[1:].replace("_", " "), "format": card["columns"].get(c) or "text"} for c in cols], "rows": rows}

    def close(self):
        self.db.close()


def run_cards(conn, where, month=None, through=None):
    """Results for every card switched on there: {id: result or {"title", "error"}}. One bad card never stops the rest."""
    on = [p["id"] for p in layout(conn, where) if p["card"] and p["on"]]
    if not on:
        return {}
    have, box, out = cards(conn, where), Sandbox(conn, month, through), {}
    try:
        for cid in on:
            try:
                out[cid] = box.run(have[cid])
            except UserError as e:
                out[cid] = {"title": have[cid]["title"], "size": have[cid]["size"], "error": str(e)}
    finally:
        box.close()
    return out


def check(conn, text, payees=True):
    """Read and try a pasted add-on without saving it."""
    addon = validate(read_text(text))
    out = {"addon": addon, "kind": addon["type"], "name": addon.get("title") or addon.get("name")}
    if addon["type"] == "card":
        box = Sandbox(conn, payees=payees)
        try:
            out["result"] = box.run(addon)
        finally:
            box.close()
    return out


# ---------------------------------------------------------------- the guide an AI gets

def guide(topic="cards"):
    """The part of docs/AI_GUIDE.md about "cards" or "banks"."""
    text = (HERE / "docs" / "AI_GUIDE.md").read_text(encoding="utf-8")
    parts = dict(re.findall(r"<!-- topic: (\w+) -->\n(.*?)(?=<!-- topic: |\Z)", text, re.S))
    if topic not in parts:
        raise UserError("Pick cards or banks.")
    return parts[topic].strip()


def describe(conn):
    """Category names for an AI's instructions: no amounts, payees or accounts."""
    tree = store.Tree(conn)
    lines = []
    for c in tree.cats.values():
        if c["parent_id"]:
            continue
        kids = ", ".join(tree.cats[k]["name"] for k in tree.children.get(c["id"], []))
        lines.append(f"- {c['name']} ({c['kind']})" + (f": {kids}" if kids else ""))
    return "\n".join(lines)
