"""Finding returns (purchases and their later credits) and taking them out of spending, with made-up data.

Run from anywhere: python tests/test_returns.py
"""
import sys
import tempfile
from pathlib import Path

APP = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(APP))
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


card = c.execute("INSERT INTO accounts (name, type, is_liability) VALUES ('Card', 'credit_card', 1)").lastrowid
other = c.execute("INSERT INTO accounts (name, type, is_liability) VALUES ('Other card', 'credit_card', 1)").lastrowid
cat = {r["name"]: r["id"] for r in c.execute("SELECT id, name FROM categories")}


def txn(acct, d, payee, cents, category=None, hidden=0):
    return c.execute("""INSERT INTO transactions (account_id, date, original_date, payee, original_description,
                        amount, category_id, hidden) VALUES (?,?,?,?,?,?,?,?)""",
                     (acct, d, d, payee, payee, cents, cat.get(category), hidden)).lastrowid


shoes = txn(card, "2026-03-01", "NORDSTROM #123 SEATTLE", -8999, "Shopping")
shoes_back = txn(card, "2026-03-10", "NORDSTROM RETURN", 8999, "Shopping")
amzn = txn(card, "2026-03-02", "AMZN Mktp US*AB12CD", -2550)
amzn_back = txn(card, "2026-03-20", "Amazon.com refund", 2550)
coat = txn(card, "2026-03-05", "REI 0042", -20000, "Shopping")
coat_part = txn(card, "2026-03-15", "REI 0042 RETURN", 5000, "Shopping")
pay = txn(card, "2026-03-25", "PAYMENT THANK YOU", 2550, "Transfer")             # a card payment, not a return
stranger = txn(card, "2026-03-06", "BOOKSHOP", -1500)
unrelated = txn(card, "2026-03-07", "COFFEE CO", 1500)                           # same amount, nothing else
elsewhere = txn(other, "2026-03-12", "NORDSTROM RETURN", 8999)                   # another account
late_buy = txn(card, "2025-01-01", "TARGET 1234", -4000)
late_back = txn(card, "2026-03-01", "TARGET 1234 RETURN", 4000)                  # 14 months later
gone = txn(card, "2026-03-08", "BEST BUY", -9900, hidden=1)
gone_back = txn(card, "2026-03-09", "BEST BUY RETURN", 9900)                     # its purchase is hidden
# Typed as checking, as some are: what makes it Venmo is its Venmo imports.
venmo = c.execute("INSERT INTO accounts (name, type) VALUES ('Spending app', 'checking')").lastrowid
c.execute("INSERT INTO imports (account_id, filename, format) VALUES (?, 'VenmoStatement.csv', 'venmo')", (venmo,))


def vtxn(d, person, note, cents):
    return c.execute("""INSERT INTO transactions (account_id, date, original_date, payee, original_description, amount)
                        VALUES (?,?,?,?,?,?)""", (venmo, d, d, person, f"{person} {note}", cents)).lastrowid


venmo_ids = {vtxn("2026-04-01", "Alex Doe", "concert tickets", -6000), vtxn("2026-04-05", "Alex Doe", "refund", 6000),
             vtxn("2026-04-01", "Lee Noe", "deposit", -20000), vtxn("2026-04-09", "Lee Noe", "refund of deposit", 5000)}
named = c.execute("INSERT INTO accounts (name, type) VALUES ('My Venmo', 'checking')").lastrowid
venmo_ids |= {txn(named, "2026-04-01", "NORDSTROM", -3000), txn(named, "2026-04-02", "NORDSTROM RETURN", 3000)}
c.commit()


def found(window=store.RETURN_WINDOW):
    return {(p["purchase"]["id"], p["credit"]["id"]): p["tier"] for p in store.find_returns(c, window)}


got = found()
check("same merchant, same amount: likely", got.get((shoes, shoes_back)) == "likely", got)
check("AMZN purchase and Amazon refund pair up", got.get((amzn, amzn_back)) == "likely", got)
check("a smaller credit from the same merchant isn't suggested (no partial returns)", (coat, coat_part) not in got, got)
check("card payments aren't returns", not any(cr == pay for _, cr in got))
check("same amount and nothing else in common isn't flagged", (stranger, unrelated) not in got)
check("each credit is used once", len({cr for _, cr in got}) == len(got))
check("a credit in another account isn't paired", not any(cr == elsewhere for _, cr in got))
check("a credit long after the window isn't paired", (late_buy, late_back) not in got)
check("a longer window finds it", (late_buy, late_back) in found(500))
check("hidden transactions are left out", not any(gone in k or gone_back in k for k in got))
check("Venmo accounts are left out (by imports or by name)", not any(set(k) & venmo_ids for k in got), got)
tiers = [p["tier"] for p in store.find_returns(c)]
check("likely ones are listed first", tiers == sorted(tiers, key=["likely", "possible"].index))


def spent():
    return c.execute("SELECT COALESCE(SUM(amount), 0) FROM lines WHERE account_id = ?", (card,)).fetchone()[0]


# Recording a return: hide both, kept in the history; undo puts it back.
before = spent()
store.net_out_return(c, shoes, shoes_back)
hidden = {i: h for i, h in c.execute("SELECT id, hidden FROM transactions WHERE id IN (?,?)", (shoes, shoes_back))}
check("a return hides both", hidden == {shoes: 1, shoes_back: 1}, hidden)
check("spending is unchanged by hiding a pair that nets to zero", spent() == before)
check("a recorded pair isn't suggested again", (shoes, shoes_back) not in found())
rec = store.reviewed_returns(c)["returns"]
check("it's listed under recorded returns with the date",
      [(p["purchase"]["id"], p["credit"]["id"]) for p in rec] == [(shoes, shoes_back)] and rec[0]["reviewed_at"], rec)
store.update_transaction(c, shoes_back, {"hidden": False})
check("unhiding one by hand doesn't put the pair back to review", (shoes, shoes_back) not in found())
check("the history shows it's unhidden", store.reviewed_returns(c)["returns"][0]["credit"]["hidden"] == 0)
store.update_transaction(c, shoes_back, {"hidden": True})
try:
    store.net_out_return(c, shoes, shoes_back)
    check("recording twice is refused", False)
except store.UserError:
    check("recording twice is refused", True)
store.net_out_return(c, shoes, shoes_back, undo=True)
check("undo unhides both and puts the pair back to review",
      found().get((shoes, shoes_back)) == "likely" and not store.reviewed_returns(c)["returns"])

# Not a return.
store.dismiss_return(c, amzn, amzn_back)
check("a dismissed pair isn't suggested again", (amzn, amzn_back) not in found())
nots = store.reviewed_returns(c)["not_returns"]
check("it's listed under not returns", [(p["purchase"]["id"], p["credit"]["id"]) for p in nots] == [(amzn, amzn_back)])
store.dismiss_return(c, amzn, amzn_back, undo=True)
check("undoing the dismissal brings it back", (amzn, amzn_back) in found())

# Returns hidden before the history was kept are recorded once, when Wealthwright starts.
h1 = txn(card, "2026-05-01", "NORDSTROM", -7000, hidden=1)
h2 = txn(card, "2026-05-05", "NORDSTROM RETURN", 7000, hidden=1)
h3 = txn(card, "2026-05-01", "GYM", -3000, hidden=1)                             # hidden, no matching credit
c.execute("DELETE FROM settings WHERE key = 'returns_backfilled'")
c.commit()
store.init(db)
rec = {(p["purchase"]["id"], p["credit"]["id"]): p["reviewed_at"] for p in store.reviewed_returns(c)["returns"]}
check("hidden pairs that look like returns are recorded, without a date", rec.get((h1, h2), "missing") is None, rec)
check("only pairs", not any(h3 in k for k in rec))
c.execute("DELETE FROM returns_matched")
c.commit()
store.init(db)
check("and only once", not store.reviewed_returns(c)["returns"])

try:
    store.net_out_return(c, shoes, elsewhere)
    check("a purchase and a credit in different accounts are refused", False)
except store.UserError:
    check("a purchase and a credit in different accounts are refused", True)

store.dismiss_return(c, amzn, amzn_back)
c.execute("DELETE FROM transactions WHERE id = ?", (amzn,))
check("deleting a transaction drops its dismissals",
      c.execute("SELECT COUNT(*) FROM returns_dismissed").fetchone()[0] == 0)

print(f"\n{len(fails)} failure(s)")
sys.exit(1 if fails else 0)
