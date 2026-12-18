"""The AI connector (a real one, over its pipe), suggestions and approvals, SimpleFIN with a fake server, demo mode,
and the setup guide's numbers.

Run from anywhere: python tests/test_connections.py
"""
import base64
import datetime as dt
import json
import subprocess
import sys
import tempfile
import threading
import urllib.error
import urllib.request
from pathlib import Path

APP = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(APP))
import addons  # noqa: E402
import app  # noqa: E402
import assistant  # noqa: E402
import demo  # noqa: E402
import inbox  # noqa: E402
import mailer  # noqa: E402
import simplefin  # noqa: E402
import store  # noqa: E402

tmp = Path(tempfile.mkdtemp())
db = demo.build(tmp / "finance.db")
c = store.connect(db)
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


def cat(name):
    return next(x for x in store.categories(c) if x["name"] == name)


# ---------------------------------------------------------------- the AI connector
proc = subprocess.Popen([sys.executable, str(APP / "mcp_server.py"), "--db", db], stdin=subprocess.PIPE, stdout=subprocess.PIPE)
n = 0


def rpc(method, params=None):
    global n
    n += 1
    proc.stdin.write(json.dumps({"jsonrpc": "2.0", "id": n, "method": method, "params": params or {}}).encode() + b"\n")
    proc.stdin.flush()
    r = json.loads(proc.stdout.readline())
    assert r["id"] == n
    return r


def tool(tool_name, **args):
    r = rpc("tools/call", {"name": tool_name, "arguments": args})["result"]
    return r["content"][0]["text"], r["isError"]


hello = rpc("initialize", {"protocolVersion": "2025-06-18", "clientInfo": {"name": "test"}})["result"]
check("the connector answers hello", hello["protocolVersion"] == "2025-06-18" and "tools" in hello["capabilities"])
check("an unknown version gets one it knows", rpc("initialize", {"protocolVersion": "1999-01-01"})["result"]["protocolVersion"] == "2025-11-25")
proc.stdin.write(b'{"jsonrpc":"2.0","method":"notifications/initialized"}\nnot json\n')
proc.stdin.flush()
check("notifications get no reply, and bad input gets an error", json.loads(proc.stdout.readline())["error"]["code"] == -32700)
check("it lists its tools", {t["name"] for t in rpc("tools/list")["result"]["tools"]} >= {"get_guide", "overview", "try_card", "suggest_card"})
check("an unknown method is refused", rpc("resources/list")["error"]["code"] == -32601)

CARD = {"type": "card", "title": "Top shop", "show": "bars", "sql": "SELECT payee, -SUM(amount) AS spent FROM entries WHERE kind = 'expense' GROUP BY payee ORDER BY 2 DESC LIMIT 1",
        "columns": {"spent": "money"}}
check("it's off until the user turns it on", tool("overview")[1] and "turned off" in tool("overview")[0])
check("and it can't be turned on from there", not any("access" in t["name"] for t in rpc("tools/list")["result"]["tools"]))
assistant.set_access(c, "setup")
text, bad = tool("overview")
check("setup access shows category names", not bad and "Groceries" in text)
check("setup access shows no amounts", "90000" not in text and "budget, counted" not in text)
check("setup access can't query", tool("query", sql="SELECT 1")[1])
r = json.loads(tool("try_card", card=CARD)[0])
check("setup access tries cards on made-up data", r["data"] == "made up" and len(r["rows"]) == 1)
check("setup access doesn't hear amounts back", "900" not in tool("suggest_budget", category="Groceries", amount=800)[0])
assistant.set_access(c, "totals")
check("totals access sees budgets", "90000" in tool("overview")[0])
check("totals access can't see shops", json.loads(tool("query", sql="SELECT DISTINCT payee FROM entries")[0])["rows"] == [["(hidden)"]])
assistant.set_access(c, "full")
check("full access can see shops", len(json.loads(tool("query", sql="SELECT DISTINCT payee FROM entries")[0])["rows"]) > 10)
check("it can't write, whatever the access", tool("query", sql="DELETE FROM transactions")[1])
check("wrong arguments are explained", "Needed: category, amount" in tool("suggest_budget", amount=5)[0])
check("a suggestion changes nothing by itself", cat("Groceries")["budget"] == 90000)
for name, args in (("suggest_bucket", {"name": "Holidays", "monthly": 75, "parent": "Lifestyle"}), ("suggest_bucket", {"name": "Gifts", "monthly": 60}),
                   ("suggest_category", {"name": "Pets", "budget": 45.5}), ("suggest_rule", {"contains": "PK MERIDIAN", "category": "Shopping"}),
                   ("suggest_card", {"card": CARD}), ("suggest_layout", {"place": "dashboard", "hide": ["recent"], "order": ["categories"]})):
    text, bad = tool(name, **args)
    check(f"{name} is taken", not bad, text)
check("the same suggestion twice is kept once", not tool("suggest_category", name="Pets", budget=45.5)[1] and assistant.count(c) == 7, assistant.count(c))
check("nonsense is refused", tool("suggest_budget", category="Nope", amount=5)[1] and tool("suggest_budget", category="Groceries", amount=-5)[1]
      and tool("suggest_card", card={"type": "card"})[1] and tool("suggest_budget", category="Travel", amount=5)[1])
proc.stdin.close()
proc.wait(10)

wait = assistant.waiting(c)
words = [w["words"] for w in wait]
check("each one says what it will do", words[0] == "Set the Groceries budget to $800 a month (now $900)" and "Gifts a savings bucket" in words[2]
      and "in place of its $80 budget" in words[2] and "1 past transaction," in words[4], words)
for w in wait[:-1]:
    assistant.decide(c, w["id"], True)
assistant.decide(c, wait[-1]["id"], False)
check("approving makes the changes", cat("Groceries")["budget"] == 80000 and cat("Holidays")["fund_monthly"] == 7500 and cat("Holidays")["parent_name"] == "Lifestyle"
      and cat("Gifts")["fund"] == 1 and cat("Pets")["budget"] == 4550 and any(p["title"] == "Top shop" and p["on"] for p in addons.layout(c, "dashboard")))
check("an approved rule runs on uncategorized ones", c.execute("""SELECT c.name FROM transactions t JOIN categories c ON c.id = t.category_id
                                                                  WHERE t.original_description LIKE 'PK MERIDIAN%'""").fetchone()[0] == "Shopping")
check("declining doesn't", next(p for p in addons.layout(c, "dashboard") if p["id"] == "recent")["on"])
check("nothing is left waiting, and none can be used twice", not assistant.waiting(c) and refused(assistant.decide, c, wait[0]["id"], True))

# ---------------------------------------------------------------- SimpleFIN, with a made-up server
store.init(str(tmp / "sf.db"))
s = store.connect(str(tmp / "sf.db"))
saved, calls = {}, []
simplefin._save_access = lambda url: saved.update(url=url)
simplefin._load_access = lambda: saved.get("url")
simplefin._delete_access = saved.clear
today = dt.date.today()


def epoch(days_ago):
    d = today - dt.timedelta(days=days_ago)
    return int(dt.datetime(d.year, d.month, d.day, 12, tzinfo=dt.timezone.utc).timestamp())


def txn(i, days_ago, amount, text, **kw):
    return {"id": i, "posted": epoch(days_ago), "amount": amount, "description": text, **kw}


BANK = {"errlist": [], "connections": [{"conn_id": "c1", "name": "Meadow Bank"}], "accounts": [
    {"id": "A1", "name": "Meadow Checking (4410)", "conn_id": "c1", "currency": "USD", "balance": "1200.50", "balance-date": epoch(0), "transactions": [
        txn("t1", 12, "2400.00", "ACME PAYROLL"), txn("t2", 6, "-85.10", "POS GREEN BASKET 22"), txn("t3", 0, "-9.00", "PENDING THING", pending=True)]},
    {"id": "A2", "name": "Meadow Visa 9977", "conn_id": "c1", "currency": "USD", "balance": "-310.25", "balance-date": epoch(0), "transactions": [
        txn("v1", 4, "-40.00", "JUNIPER LANE"), txn("v2", 4, "-40.00", "JUNIPER LANE")]},
    {"id": "A3", "name": "Old Savings", "conn_id": "c1", "currency": "USD", "balance": "5.00", "balance-date": epoch(0), "transactions": []}]}
reply = {"status": 200}


def fake(method, url, headers=None):
    calls.append((method, url, headers or {}))
    if method == "POST":
        return (200, "https://user:p%40ss@bridge.example/simplefin\n") if url.endswith("/good") else (403, "")
    return reply["status"], json.dumps(BANK)


simplefin._http = fake


def token(url):
    return base64.b64encode(url.encode()).decode()


check("a wrong token is refused before anything is sent", refused(simplefin.connect, s, "hello") and refused(simplefin.connect, s, token("http://x.example/claim/good"))
      and not calls)
check("a used token says so", "already used" in refused(simplefin.connect, s, token("https://bridge.example/claim/bad")) and not simplefin.connected(s))
mine = store.save_account(s, {"name": "My Checking", "type": "checking", "external_id": "4410", "balance": 100})
st = simplefin.connect(s, token("https://bridge.example/claim/good"))
check("connecting lists the accounts and guesses the one it knows", [(a["id"], a["guess_id"]) for a in sorted(st["accounts"], key=lambda a: a["id"])]
      == [("A1", mine), ("A2", None), ("A3", None)], st)
check("the sign-in goes in a header, not the address", calls[-1][1].startswith("https://bridge.example/simplefin/accounts?version=2")
      and calls[-1][2]["Authorization"] == "Basic " + base64.b64encode(b"user:p@ss").decode())
check("the access address isn't in the database", "bridge.example" not in " ".join(str(v) for v in store.get_settings(s).values()))
check("nothing syncs until accounts are matched", not simplefin.sync(s, True)["ran"])
store.create_transaction(s, {"account_id": mine, "date": (today - dt.timedelta(days=7)).isoformat(), "payee": "Groceries, typed in", "amount": -8510})
simplefin.match(s, [{"id": "A1", "to": mine}, {"id": "A2", "to": "new"}, {"id": "A3", "to": "skip"}])
check("a new account gets a sensible type", s.execute("SELECT type FROM accounts WHERE name LIKE 'Meadow Visa%'").fetchone()[0] == "credit_card")
r = simplefin.sync(s, True)
check("a sync brings in new transactions, without pending ones", r["added"] == 3 and r["held"] == 1, r)
check("a card's balance is kept as an amount owed", next(a for a in store.accounts(s) if a["name"].startswith("Meadow Visa"))["balance"] == 31025)
check("possible duplicates wait for a look", [i["status"] for i in inbox.items(s)] == ["review"])
item = inbox.items(s)[0]
pv = store.import_preview(s, {**inbox.file_payload(s, item["id"]), "accounts": {"0": mine}})
check("and open in the usual review", [(x["description"], x["status"]) for x in pv["sections"][0]["rows"]] == [("POS GREEN BASKET 22", "possible")])
r = simplefin.sync(s, True)
check("the next sync adds nothing twice and asks nothing twice", (r["added"], r["held"], len(inbox.items(s))) == (0, 0, 1), r)
check("it waits a few hours before the next one by itself", not simplefin.due(s) and simplefin.due(s, dt.datetime.now() + dt.timedelta(hours=9)))
QFX = f"""<OFX><STMTRS><BANKACCTFROM><ACCTID>4410</BANKACCTFROM><STMTTRN><TRNTYPE>DEBIT<DTPOSTED>{(today - dt.timedelta(days=12)):%Y%m%d}<TRNAMT>2400.00<FITID>zz1<NAME>Acme Direct Dep</STMTTRN></STMTRS></OFX>"""
pv = store.import_preview(s, {"filename": "x.qfx", "content": base64.b64encode(QFX.encode()).decode()})
check("a bank file for the same days pairs up with what was synced", pv["sections"][0]["rows"][0]["status"] == "duplicate", pv["sections"][0]["rows"])
check("a synced account doesn't hold up the report", mailer.stale_accounts(s, today.isoformat()) == [] and not mailer.waiting_on(s, store._month_add(today.isoformat()[:7], -1)))
BANK["errlist"] = [{"code": "con.auth", "msg": "Meadow Bank needs you to\nsign in again", "conn_id": "c1"}]
s.execute("UPDATE simplefin_accounts SET last_sync='2020-01-01 00:00:00'")
r = simplefin.sync(s, True)
check("a bank that needs attention is passed on, and isn't counted as up to date", r["messages"] == ["Meadow Bank needs you to sign in again"]
      and s.execute("SELECT MAX(last_sync) FROM simplefin_accounts").fetchone()[0].startswith("2020"), r)
for code, word in ((403, "turned down"), (402, "paying"), (500, "problem")):
    reply["status"] = code
    check(f"a {code} reply is explained", word in refused(simplefin.sync, s, True))
store.save_settings(s, {"simplefin_calls": f"{store.today()}:20"})
check("it stops before SimpleFIN's daily limit", "for today" in refused(simplefin.sync, s, True))
simplefin.disconnect(s)
check("disconnecting forgets the sign-in but keeps the transactions", not saved and not simplefin.connected(s)
      and s.execute("SELECT COUNT(*) FROM transactions").fetchone()[0] == 4)
a = "https://bridge.sf.example/simplefin/accounts?version=2"
check("the sign-in only follows a redirect on the same site", simplefin._moved(a, "https://beta-bridge.sf.example/x") == "https://beta-bridge.sf.example/x"
      and not any(simplefin._moved(a, x) for x in ("https://evil.example.com/x", "http://beta-bridge.sf.example/x", "", None))
      and simplefin._NoRedirect().redirect_request(None, None, 302, "", {}, "https://evil.example") is None)

# ---------------------------------------------------------------- the setup guide
store.init(str(tmp / "new.db"))
f = store.connect(str(tmp / "new.db"))
st = store.setup_status(f)
check("a new user starts at the beginning", not st["done"] and not (st["accounts"] or st["transactions"] or st["budgets"]))
acct = store.save_account(f, {"name": "Checking", "type": "checking", "balance": 5000})
for k in range(3):
    store.create_transaction(f, {"account_id": acct, "date": store.today(), "payee": "Juniper Lane", "amount": -1000 - k})
st = store.setup_status(f)
check("it follows along", (st["accounts"], st["balances"], st["transactions"], st["uncategorized"]) == (1, 1, 3, 3)
      and [(x["payee"], x["count"]) for x in st["shops"]] == [("Juniper Lane", 3)], st)
check("the rules it came with don't count as theirs", st["rules"] == 0)
store.save_rule(f, {"match_text": "juniper lane", "category_id": f.execute("SELECT id FROM categories WHERE name = 'Shopping'").fetchone()[0]})
check("their own do", store.setup_status(f)["rules"] == 1)
check("the report question starts unanswered", (st["report_choice"], st["auto_send"]) == ("", False))
store.save_settings(f, {"report_choice": "no"})
check("and no is an answer", store.setup_status(f)["report_choice"] == "no")
f.execute("DELETE FROM settings")
f.commit()
store.init(str(tmp / "new.db"))
check("someone already using the app never sees it", store.setup_status(f)["done"])

# ---------------------------------------------------------------- demo mode and the page's routes, over HTTP
app.CONFIG.update(db=db, port=0, demo=True)
server = app.Server(("127.0.0.1", 0), app.Handler)
threading.Thread(target=server.serve_forever, daemon=True).start()
base = f"http://127.0.0.1:{server.server_address[1]}"


def http(method, path, body=None):
    req = urllib.request.Request(base + path, None if body is None else json.dumps(body).encode(), {"Content-Type": "application/json"}, method=method)
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read())


for method, path in (("POST", "/api/inbox/scan"), ("PUT", "/api/inbox/settings"), ("POST", "/api/report/send"), ("PUT", "/api/report/auto"),
                     ("PUT", "/api/report/gmail"), ("DELETE", "/api/report/gmail"), ("POST", "/api/report/google"), ("POST", "/api/simplefin/connect"),
                     ("POST", "/api/simplefin/sync"), ("DELETE", "/api/simplefin")):
    code, r = http(method, path, {})
    check(f"the demo refuses {method} {path}", code == 400 and "demo" in r["error"], r)
blob = json.dumps([http("GET", p)[1] for p in ("/api/bootstrap", "/api/addons", "/api/assistant", "/api/dashboard", "/api/cards", "/api/report/auto", "/api/simplefin")])
check("the demo shows no real paths or names", str(Path.home()).replace("\\", "\\\\") not in blob and Path.home().name.lower() not in blob.lower())
for path in ("/api/guide/cards", "/api/guide/banks", "/api/layout/report", "/api/setup"):
    check(f"GET {path} works", http("GET", path)[0] == 200)
code, r = http("POST", "/api/addons", {"text": json.dumps(dict(CARD, title="From the page"))})
check("a card can be saved and removed from the page", code == 200 and http("DELETE", f"/api/addons/{r['id']}")[0] == 200)
check("a card that doesn't run isn't saved", http("POST", "/api/addons", {"text": json.dumps(dict(CARD, sql="SELECT nope FROM entries"))})[0] == 400)
csv = base64.b64encode(b"Posted,Payee,Amount\n01/05/2026,ROBIN SMITH,-5.00\n").decode()
code, r = http("POST", "/api/bank-layouts/mask", {"filename": "a.csv", "content": csv})
check("the page can mask a file", code == 200 and "ROBIN" not in r["text"] and "Payee" in r["text"], r)
app.mailer.start_google = lambda *a: "https://accounts.example"
for back, page in (("setup", "/#/setup?step=report&amp;gmail="), ("", "/#/reports?tab=email&amp;gmail="), ("https://evil.example", "/#/reports?tab=email&amp;gmail=")):
    app.report_google_start(None, {}, {"back": back})
    out = app.report_google_done(store.connect(db), {"state": "x", "error": "access_denied"}, {})
    out = next(v for v in vars(out).values() if isinstance(v, bytes)).decode()
    check(f"Google sign-in comes back to where it began ({back or 'settings'})", page in out and "evil" not in out, out)
server.shutdown()

print(f"\n{len(fails)} failure(s)")
sys.exit(1 if fails else 0)
