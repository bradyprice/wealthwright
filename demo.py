"""A made-up household, so the app can be shown to anyone (or tried out) without real finances in it.

    python app.py --demo                 # builds it fresh and opens it on its own port
    python demo.py C:\\temp\\demo.db      # just builds the database

Two years of data ending today, always the same family and shops. Every name here is invented. Nothing in demo
mode can read Downloads, use Gmail or sync a bank (see DEMO_BLOCKED in app.py).
"""
import datetime as dt
import json
import random
import sys
from pathlib import Path

import store

HOUSEHOLD = "The Parker Family"
MONTHS = 24

ACCOUNTS = [  # key, name, institution, type, last 4
    ("checking", "Everyday Checking", "Summit Credit Union", "checking", "4410"),
    ("savings", "High-Yield Savings", "Harborlight Bank", "savings", "8823"),
    ("visa", "Rewards Visa", "Summit Credit Union", "credit_card", "1907"),
    ("travelcard", "Travel Card", "Bluebird Card", "credit_card", "6632"),
    ("brokerage", "Brokerage", "Evergreen Investments", "brokerage", "5571"),
    ("k401", "Work 401(k)", "Evergreen Investments", "retirement", "5572"),
    ("roth", "Roth IRA", "Evergreen Investments", "retirement", "5573"),
    ("plan529", "529 College Plan", "Cedar State 529", "education", "2046"),
    ("home", "Home", None, "property", None),
    ("mortgage", "Mortgage", "Harborlight Bank", "mortgage", "7718"),
    ("car", "Car Loan", "Summit Credit Union", "loan", "3395"),
]
# Where each balance-style account starts 24 months ago and how it moves each month (cents).
BALANCES = {"checking": (612000, 9000), "savings": (1840000, 62000), "visa": (188000, 1500), "travelcard": (64000, 900),
            "brokerage": (2130000, 71000), "k401": (8420000, 168000), "roth": (2710000, 74000),
            "plan529": (940000, 31000), "home": (41200000, 110000), "mortgage": (28950000, -61000), "car": (1640000, -39500)}
MARKET = {"brokerage", "k401", "roth", "plan529"}

BUDGETS = {"Rent / Mortgage": 198500, "Phone & Internet": 16000, "Groceries": 90000, "Dining Out": 32000,
           "Gas & Fuel": 18000, "Auto Maintenance": 10000, "Insurance": 24500, "Subscriptions": 6500, "Shopping": 30000,
           "Entertainment": 12000, "Personal Care": 8000, "Gifts": 8000, "Health & Medical": 15000, "Education": 12000,
           "Giving": 30000, "Investing": 60000}
BUCKETS = [("Travel", 40000, 265000), ("Home & Garden", 25000, 148000), ("Kids", 20000, 61000)]  # monthly, balance a year ago

# (category, shops, low, high, times a month, card)
HABITS = [
    ("Groceries", ["Green Basket Market", "Maple Street Grocers", "Pantry & Co"], 3800, 16500, 9, "visa"),
    ("Dining Out", ["Luna Taqueria", "The Copper Kettle", "Noodle Parade", "Slice House Pizza", "Morning Bell Coffee"], 650, 6400, 10, "visa"),
    ("Gas & Fuel", ["Corner Fuel", "Highway 9 Gas"], 2900, 5200, 4, "visa"),
    ("Shopping", ["Everything Depot", "Fern & Finch", "Bright Owl Online"], 1400, 9800, 4, "visa"),
    ("Entertainment", ["Starlight Cinema", "Pinewood Bowling", "City Museum"], 1800, 7200, 2, "visa"),
    ("Personal Care", ["Willow Hair Studio", "Daily Drugstore"], 1200, 6200, 1, "visa"),
    ("Health & Medical", ["Lakeside Pediatrics", "Daily Drugstore Pharmacy"], 1500, 12500, 1, "visa"),
    ("Kids", ["Little Acorns Soccer", "Tiny Toes Dance", "Storybook Shoes"], 2500, 14000, 1, "visa"),
    ("Home & Garden", ["Hammer & Hue Hardware", "Rosewood Nursery"], 2200, 26000, 1, "visa"),
    ("Gifts", ["Paper Crane Gifts"], 2000, 9000, 1, "visa"),
]
SUBSCRIPTIONS = [("StreamNest", 1599, 6), ("TuneCrate Family", 1699, 12), ("Cloudshelf Storage", 299, 18), ("Harbor Daily News", 1200, 21)]


def _day(month, day):
    return f"{month}-{min(day, int(store._month_end(month)[8:])):02d}"


def build(path):
    """Write a fresh demo database at `path`, replacing the one that was there."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    for f in (path, Path(str(path) + "-journal")):
        f.unlink(missing_ok=True)
    store.init(str(path))
    c = store.connect(str(path))
    rng = random.Random(1907)
    today = dt.date.today()
    this = today.strftime("%Y-%m")
    months = [store._month_add(this, -k) for k in range(MONTHS, -1, -1)]

    acct = {}
    for key, name, inst, typ, last4 in ACCOUNTS:
        acct[key] = store.save_account(c, {"name": name, "institution": inst, "type": typ, "external_id": last4})
    imports = {k: c.execute("INSERT INTO imports(account_id, filename, format, imported_at) VALUES (?,?,?,?)",
                            (acct[k], f"{k}-activity.qfx", "ofx", f"{today - dt.timedelta(days=1)} 18:05:00")).lastrowid
               for k in ("checking", "savings", "visa", "travelcard")}

    life = c.execute("SELECT id FROM categories WHERE name='Lifestyle'").fetchone()[0]
    store.save_category(c, {"name": "Investing", "kind": "expense"})
    cat = {r["name"]: r["id"] for r in c.execute("SELECT id, name FROM categories")}
    c.execute("UPDATE categories SET savings=1 WHERE id=?", (cat["Investing"],))
    store.save_category(c, {"name": "Hobbies", "parent_id": life})
    cat = {r["name"]: r["id"] for r in c.execute("SELECT id, name FROM categories")}
    for name, amt in BUDGETS.items():
        c.execute("UPDATE categories SET budget=? WHERE id=?", (amt, cat[name]))
    c.execute("UPDATE categories SET seasonal=1, budget=26000 WHERE id=?", (cat["Utilities"],))

    ids = []

    def add(account, date, payee, cents, category, desc=None, notes=None, hidden=0):
        if date > today.isoformat():
            return None
        desc = desc or payee.upper()
        ids.append(c.execute("""INSERT INTO transactions(account_id, date, original_date, payee, original_description, amount,
                                category_id, notes, hidden, dedupe_key, import_id) VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
                             (acct[account], date, date, payee, desc, cents, cat[category] if category else None, notes, hidden,
                              store.dedupe_key(date, cents, desc), imports.get(account))).lastrowid)
        return ids[-1]

    payday = dt.date.fromisoformat(months[0] + "-05")
    while payday <= today:  # every other Friday-ish
        add("checking", payday.isoformat(), "Brightside Design Payroll", 248000 + (7500 if payday.isoformat()[:7] > months[12] else 0), "Paycheck")
        payday += dt.timedelta(days=14)
    for n, m in enumerate(months):
        mon = int(m[5:])
        lift = 1 + n * 0.004  # prices creep up
        add("checking", _day(m, 1), "Harborlight Mortgage", -198500, "Rent / Mortgage")
        add("checking", _day(m, 15), "Cedar Valley Schools Payroll", 171500, "Paycheck")
        add("checking", _day(m, 28), "Cedar Valley Schools Payroll", 171500, "Paycheck")
        season = {12: 31500, 1: 34800, 2: 32200, 3: 25500, 6: 21800, 7: 28600, 8: 29400}.get(mon, 18200)
        add("checking", _day(m, 11), "Valley Power & Water", -round(season * lift * rng.uniform(0.94, 1.06)), "Utilities")
        add("visa", _day(m, 9), "Fiberlane Internet", -7500, "Phone & Internet")
        add("visa", _day(m, 17), "Pebble Mobile", -8200, "Phone & Internet")
        add("checking", _day(m, 3), "Keystone Insurance", -24120, "Insurance")
        add("checking", _day(m, 7), "Cedar Community Food Bank", -15000, "Giving")
        add("checking", _day(m, 21), "Northside Community Church", -15000, "Giving")
        add("checking", _day(m, 10), "Summit Car Loan", -41200, "Transfer")
        add("checking", _day(m, 16), "Evergreen Investments", -60000, "Investing")
        add("checking", _day(m, 2), "Transfer to High-Yield Savings", -85000, "Transfer")
        add("savings", _day(m, 2), "Transfer from Everyday Checking", 85000, "Transfer")
        add("savings", _day(m, 28), "Interest", round(6400 * lift * rng.uniform(0.95, 1.05)), "Interest & Dividends")
        for name, cents, day in SUBSCRIPTIONS:
            add("visa", _day(m, day), name, -cents, "Subscriptions")
        for category, shops, low, high, times, card in HABITS:
            count = max(0, times + rng.choice((-1, 0, 0, 1)))
            if category == "Gifts" and mon == 12:
                count += 4
            for _ in range(count):
                cents = round(rng.triangular(low, high, low + (high - low) * 0.35) * lift)
                add(card, _day(m, rng.randint(1, 28)), rng.choice(shops), -cents, category)
        if n % 5 == 2:
            add("visa", _day(m, 19), "Tune-Up Garage", -rng.randint(8900, 42000), "Auto Maintenance")
        if mon in (8, 1):
            add("checking", _day(m, 14), "Cedar Valley Activity Fees", -rng.randint(9500, 21000), "Education")
        if mon in (3, 7, 12):  # trips come out of the Travel bucket
            for shop, cents in (("Skylark Airlines", rng.randint(62000, 98000)), ("Seaglass Inn", rng.randint(38000, 72000)),
                                ("Coastline Car Rental", rng.randint(14000, 26000))):
                add("travelcard", _day(m, rng.randint(4, 10)), shop, -cents, "Travel")
        card_pay = -round(242000 * lift * rng.uniform(0.9, 1.1))
        add("checking", _day(m, 24), "Rewards Visa Payment", card_pay, "Transfer")
        add("visa", _day(m, 24), "Payment Thank You", -card_pay, "Transfer")

    # Things to do, so each feature has something to show.
    def ago(days):
        return (today - dt.timedelta(days=days)).isoformat()
    add("visa", ago(4), "Bright Owl Online", -4799, None, "BRIGHT OWL 8832 ONLINE")
    add("visa", ago(3), "Juniper Lane", -2650, None, "JUNIPER LANE #14")
    add("visa", ago(2), "PK Meridian", -1800, None, "PK MERIDIAN 0031")
    add("visa", ago(26), "Fern & Finch", -8945, "Shopping")
    add("visa", ago(6), "Fern & Finch", 8945, "Shopping", "FERN & FINCH RETURN")
    add("visa", ago(19), "Everything Depot", -6420, "Shopping")
    add("visa", ago(5), "Everything Depot", 6420, "Shopping", "EVERYTHING DEPOT REFUND")
    add("travelcard", ago(16), "Seaglass Inn", -31240, "Reimbursable", notes="Work conference; waiting on the expense report")
    big = add("visa", ago(8), "Everything Depot", -18640, None, notes="Groceries, plus a birthday present")
    store.set_splits(c, big, [{"category_id": cat["Groceries"], "amount": -11240}, {"category_id": cat["Gifts"], "amount": -7400, "tags": ["Birthday"]}])

    # For the Recurring and Review pages: charges that come once a year, a price rise, a new subscription and a big one-off.
    for payee, cents, days, category in (("Bright Owl Plus membership", -13900, 341, "Subscriptions"),
                                         ("State Vehicle Registration", -18750, 352, "Auto Maintenance"),
                                         ("Wildwood Zoo Family Pass", -16500, 300, "Entertainment"),
                                         ("Cloudshelf Storage annual plan", -9999, 200, "Subscriptions")):
        for k in (2, 1, 0):
            d = today - dt.timedelta(days=days + 365 * k + k % 2)
            if (today - d).days < 760:
                owl = "Owl" in payee and k
                add("checking" if "Vehicle" in payee else "visa", d.isoformat(), payee,
                    round(cents * (0.95 if k == 2 else 0.97)) if owl else cents, category)
    c.execute("UPDATE transactions SET amount=-1799 WHERE payee='StreamNest' AND date >= ?", (months[-3] + "-01",))
    for m in months[-3:]:
        add("visa", _day(m, 8), "PixelPlay Games", -999, "Subscriptions")
    add("visa", ago(12), "Hammer & Hue Hardware", -118450, "Home & Garden")

    def tag(where, name, *params):
        store.add_tags(c, [r[0] for r in c.execute("SELECT id FROM transactions WHERE " + where, params)], [name])
    tag("payee IN ('Cedar Community Food Bank', 'Northside Community Church')", "Tax-deductible")
    tag("payee IN ('Lakeside Pediatrics', 'Daily Drugstore Pharmacy')", "HSA")
    tag("notes LIKE 'Work conference%'", "Work trip")
    tag("payee IN ('Skylark Airlines', 'Seaglass Inn', 'Coastline Car Rental') AND substr(date, 6, 2) = '07' AND category_id = ?",
        "Summer trip", cat["Travel"])
    tag("payee = 'Paper Crane Gifts' AND substr(date, 6, 2) = '12'", "Christmas")
    tag("payee = 'Rosewood Nursery' OR (payee = 'Hammer & Hue Hardware' AND amount = -118450)", "Deck project")

    # The Visa is paid in full: on the 24th, what its statement (closing on the 17th) came to.
    def owed(close):
        opened = (close.replace(day=1) - dt.timedelta(days=1)).replace(day=17) + dt.timedelta(days=1)
        return -c.execute("""SELECT COALESCE(SUM(amount), 0) FROM transactions WHERE account_id=? AND date BETWEEN ? AND ?
                              AND payee != 'Payment Thank You'""", (acct["visa"], opened.isoformat(), close.isoformat())).fetchone()[0]
    for m in months:
        amount = owed(dt.date.fromisoformat(_day(m, 17)))
        c.execute("UPDATE transactions SET amount=? WHERE account_id=? AND payee='Payment Thank You' AND date=?", (amount, acct["visa"], _day(m, 24)))
        c.execute("UPDATE transactions SET amount=? WHERE account_id=? AND payee='Rewards Visa Payment' AND date=?",
                  (-amount, acct["checking"], _day(m, 24)))

    # For statement checks: checking's and savings' last statements agree; the Visa's doesn't, because a week of
    # it never got imported.
    def statement(key, start, end, opening, leave_out=None):
        flow = c.execute("SELECT COALESCE(SUM(amount), 0) FROM transactions WHERE account_id=? AND original_date BETWEEN ? AND ?",
                         (acct[key], start, end)).fetchone()[0]
        if leave_out:
            c.execute("DELETE FROM transactions WHERE account_id=? AND original_date BETWEEN ? AND ?", (acct[key],) + leave_out)
        liability = key in ("visa", "travelcard")
        c.execute("INSERT INTO statements(account_id, start_date, end_date, opening, closing, source) VALUES (?,?,?,?,?,?)",
                  (acct[key], start, end, opening, opening - flow if liability else opening + flow, "typed"))
    close = dt.date.fromisoformat(_day(months[-2], 17))
    opened = (dt.date.fromisoformat(_day(months[-3], 17)) + dt.timedelta(days=1))
    statement("visa", opened.isoformat(), close.isoformat(), owed(opened - dt.timedelta(days=1)),
              ((opened + dt.timedelta(days=12)).isoformat(), (opened + dt.timedelta(days=18)).isoformat()))
    statement("checking", months[-2] + "-01", store._month_end(months[-2]), 734512)
    statement("savings", months[-2] + "-01", store._month_end(months[-2]), 2961077)

    for key, (start, step) in BALANCES.items():
        bal = start
        for m in months[:-1]:
            bal += round(step * rng.uniform(0.4, 1.6) if key not in ("home", "mortgage", "car") else step)
            if key in MARKET:
                bal = round(bal * (1 + rng.uniform(-0.018, 0.026)))
            store.set_balance(c, acct[key], store._month_end(m), bal)
        store.set_balance(c, acct[key], ago(2), bal + round(step * 0.4))
    for name, monthly, balance in BUCKETS:
        as_of = store._month_end(months[-13])
        c.execute("""UPDATE categories SET fund=1, budget=NULL, fund_monthly=?, fund_balance=?, fund_as_of=?, fund_drained=?
                     WHERE id=?""", (monthly, balance, as_of, store._month_end(store._month_add(this, -1)), cat[name]))
        c.execute("INSERT INTO fund_rates VALUES (?,?,?)", (cat[name], "0000-00", monthly))
    store._upgrade_funds(c)

    for text, category in (("GREEN BASKET", "Groceries"), ("LUNA TAQUERIA", "Dining Out"), ("CORNER FUEL", "Gas & Fuel"),
                           ("STREAMNEST, TUNECRATE, CLOUDSHELF", "Subscriptions")):
        c.execute("INSERT INTO rules(match_text, category_id) VALUES (?,?)", (text, cat[category]))
    for text, freq, auto in (("Give 10% of income", "weekly", f"give:{cat['Giving']}:10"), ("Download this week's bank files", "weekly", "downloads"), ("Categorize anything new, and mark repeats as recurring", "weekly", "uncategorized"),
                             ("Review returns", "weekly", "returns"), ("Update every account's balance", "weekly", "balances"),
                             ("Decide what to invest", "monthly", "invest")):
        store.save_checklist_item(c, {"text": text, "freq": freq, "auto": auto, "links": []})
    for kind, period, due, waited, sent in (
            ("month", months[-3], months[-2] + "-05", None, months[-2] + "-05T18:00"),
            ("progress", months[-2] + "-15", months[-2] + "-15", "Travel Card", None),
            ("month", months[-2], months[-1] + "-05", "Travel Card", months[-1] + "-07T18:00")):
        if (sent or due)[:10] <= store.today():
            c.execute("INSERT INTO report_log(kind, period, due, waited, sent_at, sent_to, how) VALUES (?,?,?,?,?,?,'auto')",
                      (kind, period, due, waited, sent, sent and "you@example.com"))
    c.execute("UPDATE imports SET added=(SELECT COUNT(*) FROM transactions t WHERE t.import_id = imports.id)")
    # A fuller dashboard than a new user's, to show what cards can do.
    dash = ["networth", "month", "app-budget-used", "app-buckets-now", "nw_chart", "cashflow", "categories", "recent",
            "app-left-over", "app-top-shops"]
    for k, v in (("household", HOUSEHOLD), ("watch_enabled", "0"), ("setup_done", "1"), ("report_to", ""),
                 ("dashboard_layout", json.dumps([{"id": i, "on": True} for i in dash]))):
        c.execute("INSERT OR REPLACE INTO settings(key, value) VALUES (?,?)", (k, v))
    c.commit()
    c.close()
    return str(path)


if __name__ == "__main__":
    print("Built", build(sys.argv[1]))
