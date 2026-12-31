"""SQLite storage and the money logic. All amounts are integer cents."""
import base64
import bisect
import csv
import datetime as dt
import functools
import io
import json
import re
import sqlite3
from collections import Counter, defaultdict

import importers

ACCOUNT_TYPES = [
    ("checking", "Checking"), ("savings", "Savings"), ("credit_card", "Credit card"),
    ("venmo", "Venmo / PayPal"), ("cash", "Cash"), ("brokerage", "Brokerage"),
    ("retirement", "Retirement (401k, IRA)"), ("education", "529 / education"), ("hsa", "HSA"),
    ("property", "Home / vehicle"), ("loan", "Loan"), ("mortgage", "Mortgage"), ("other", "Other"),
]
LIABILITY_TYPES = {"credit_card", "loan", "mortgage"}
SPENDING_TYPES = {"checking", "savings", "credit_card", "venmo", "cash"}

SCHEMA = """
CREATE TABLE IF NOT EXISTS accounts (
  id INTEGER PRIMARY KEY,
  name TEXT NOT NULL,
  institution TEXT,
  type TEXT NOT NULL DEFAULT 'checking',
  is_liability INTEGER NOT NULL DEFAULT 0,
  track_spending INTEGER NOT NULL DEFAULT 1,
  external_id TEXT,
  download_url TEXT,
  closed INTEGER NOT NULL DEFAULT 0,
  sort_order INTEGER NOT NULL DEFAULT 0,
  created_at TEXT DEFAULT (datetime('now','localtime'))
);
CREATE TABLE IF NOT EXISTS balances (
  id INTEGER PRIMARY KEY,
  account_id INTEGER NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
  date TEXT NOT NULL,
  balance INTEGER NOT NULL,
  source TEXT,
  UNIQUE(account_id, date)
);
-- Two levels: a top-level category (parent_id NULL) and its sub-categories. Transactions can use either.
CREATE TABLE IF NOT EXISTS categories (
  id INTEGER PRIMARY KEY,
  name TEXT NOT NULL COLLATE NOCASE,
  parent_id INTEGER REFERENCES categories(id),
  kind TEXT NOT NULL DEFAULT 'expense',
  budget INTEGER,
  sort_order INTEGER NOT NULL DEFAULT 0,
  seasonal INTEGER NOT NULL DEFAULT 0,  -- budget follows the same month in past years (see seasonal_budget)
  fund INTEGER NOT NULL DEFAULT 0,      -- a savings bucket: money set aside monthly, spent in chunks (see fund_status)
  fund_monthly INTEGER,                 -- set aside each month
  fund_balance INTEGER,                 -- what the bank showed in the bucket at the end of fund_as_of
  fund_as_of TEXT,
  fund_drained TEXT,                    -- the last day you moved money out of the bucket to cover its purchases
  fund_from TEXT,                       -- purchases after this day hadn't been moved out when the balance was typed
  fund_carry INTEGER NOT NULL DEFAULT 0, -- and this much from before it (below zero: moved ahead)
  fund_moved INTEGER NOT NULL DEFAULT 0, -- moved out since the balance was typed
  savings INTEGER NOT NULL DEFAULT 0    -- money saved, not spent: Dashboard, Budget and Trends can leave it out (a parent covers its subs)
);
-- Your own finance checklist: weekly and end-of-month items, ticked off per week or month.
CREATE TABLE IF NOT EXISTS checklist_items (
  id INTEGER PRIMARY KEY,
  text TEXT NOT NULL,
  freq TEXT NOT NULL DEFAULT 'weekly',   -- 'weekly' or 'monthly'
  links TEXT,                            -- JSON list of {"label", "url"}
  auto TEXT,                             -- a live hint from Wealthwright's data (see CHECKLIST_HINTS)
  sort_order INTEGER NOT NULL DEFAULT 0,
  parent_id INTEGER                      -- a sub-item of this item
);
CREATE TABLE IF NOT EXISTS checklist_ticks (
  item_id INTEGER NOT NULL REFERENCES checklist_items(id) ON DELETE CASCADE,
  period TEXT NOT NULL,                  -- '2026-W48' for a weekly item, '2026-11' for a monthly one
  done_at TEXT DEFAULT (datetime('now','localtime')),
  PRIMARY KEY (item_id, period)
);
-- What goes into a savings bucket each month, from a month on (a change applies from then, not to earlier months).
CREATE TABLE IF NOT EXISTS fund_rates (
  category_id INTEGER NOT NULL REFERENCES categories(id) ON DELETE CASCADE,
  from_month TEXT NOT NULL,
  amount INTEGER NOT NULL,
  PRIMARY KEY (category_id, from_month)
);
-- A bucket's earlier typed balances, so past months keep theirs after a newer one is typed.
CREATE TABLE IF NOT EXISTS fund_past (
  category_id INTEGER NOT NULL REFERENCES categories(id) ON DELETE CASCADE,
  as_of TEXT NOT NULL,
  balance INTEGER NOT NULL,
  from_day TEXT NOT NULL,
  carry INTEGER NOT NULL DEFAULT 0,
  PRIMARY KEY (category_id, as_of)
);
-- What really went into a bucket in one month, when it wasn't the usual monthly amount.
CREATE TABLE IF NOT EXISTS fund_months (
  category_id INTEGER NOT NULL REFERENCES categories(id) ON DELETE CASCADE,
  month TEXT NOT NULL,
  amount INTEGER NOT NULL,
  PRIMARY KEY (category_id, month)
);
-- Money put into (or, below zero, taken out of) a savings bucket once, on top of its monthly amount.
CREATE TABLE IF NOT EXISTS fund_extras (
  id INTEGER PRIMARY KEY,
  category_id INTEGER NOT NULL REFERENCES categories(id) ON DELETE CASCADE,
  date TEXT NOT NULL,
  amount INTEGER NOT NULL,
  note TEXT,
  transaction_id INTEGER REFERENCES transactions(id) ON DELETE SET NULL,
  created_at TEXT DEFAULT (datetime('now','localtime'))
);
-- A seasonal category's budget for one month of the year, when you've set it yourself (month_num 1-12).
CREATE TABLE IF NOT EXISTS budget_months (
  category_id INTEGER NOT NULL REFERENCES categories(id) ON DELETE CASCADE,
  month_num INTEGER NOT NULL,
  amount INTEGER NOT NULL,
  PRIMARY KEY (category_id, month_num)
);
CREATE TABLE IF NOT EXISTS imports (
  id INTEGER PRIMARY KEY,
  account_id INTEGER REFERENCES accounts(id) ON DELETE SET NULL,
  filename TEXT,
  format TEXT,
  imported_at TEXT DEFAULT (datetime('now','localtime')),
  added INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS transactions (
  id INTEGER PRIMARY KEY,
  account_id INTEGER NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
  date TEXT NOT NULL,
  original_date TEXT NOT NULL,
  payee TEXT NOT NULL,
  original_description TEXT,
  amount INTEGER NOT NULL,
  category_id INTEGER REFERENCES categories(id) ON DELETE SET NULL,
  notes TEXT,
  hidden INTEGER NOT NULL DEFAULT 0,  -- 1 = left out of spending, income, budgets and trends
  external_id TEXT,
  dedupe_key TEXT,
  import_id INTEGER REFERENCES imports(id) ON DELETE SET NULL,
  created_at TEXT DEFAULT (datetime('now','localtime'))
);
CREATE INDEX IF NOT EXISTS ix_txn_date ON transactions(date);
CREATE INDEX IF NOT EXISTS ix_txn_account ON transactions(account_id, original_date);
CREATE INDEX IF NOT EXISTS ix_txn_ext ON transactions(account_id, external_id);
CREATE TABLE IF NOT EXISTS splits (
  id INTEGER PRIMARY KEY,
  transaction_id INTEGER NOT NULL REFERENCES transactions(id) ON DELETE CASCADE,
  category_id INTEGER REFERENCES categories(id) ON DELETE SET NULL,
  amount INTEGER NOT NULL,
  memo TEXT,
  hidden INTEGER NOT NULL DEFAULT 0  -- this line doesn't count anywhere; the rest of the transaction does
);
CREATE INDEX IF NOT EXISTS ix_split_txn ON splits(transaction_id);
CREATE TABLE IF NOT EXISTS rules (
  id INTEGER PRIMARY KEY,
  match_text TEXT NOT NULL,
  account_id INTEGER REFERENCES accounts(id) ON DELETE CASCADE,
  category_id INTEGER REFERENCES categories(id) ON DELETE CASCADE,
  rename_to TEXT,
  hide INTEGER NOT NULL DEFAULT 0,
  uncategorize INTEGER NOT NULL DEFAULT 0,  -- leave matches uncategorized (ignore the bank's category)
  amount_min INTEGER,  -- optional: only amounts (cents, money in or out) from amount_min to amount_max
  amount_max INTEGER,
  created_at TEXT DEFAULT (datetime('now','localtime'))
);
CREATE TABLE IF NOT EXISTS settings (
  key TEXT PRIMARY KEY,
  value TEXT
);
-- Files seen in the watched Downloads folder, so each is handled once.
CREATE TABLE IF NOT EXISTS inbox_files (
  id INTEGER PRIMARY KEY,
  path TEXT NOT NULL,
  size INTEGER NOT NULL,
  mtime INTEGER NOT NULL,
  filename TEXT,
  status TEXT NOT NULL,          -- imported, review, skipped, error, dismissed
  format TEXT,
  message TEXT,
  added INTEGER NOT NULL DEFAULT 0,
  seen_at TEXT DEFAULT (datetime('now','localtime')),
  UNIQUE(path, size, mtime)
);
-- Purchase/credit pairs marked "not a return" on the Returns page, so they aren't suggested again.
CREATE TABLE IF NOT EXISTS returns_dismissed (
  purchase_id INTEGER NOT NULL REFERENCES transactions(id) ON DELETE CASCADE,
  credit_id INTEGER NOT NULL REFERENCES transactions(id) ON DELETE CASCADE,
  reviewed_at TEXT,
  PRIMARY KEY (purchase_id, credit_id)
);
-- Pairs recorded as a return on the Returns page (both hidden). reviewed_at NULL: found among pairs hidden
-- before this history was kept.
CREATE TABLE IF NOT EXISTS returns_matched (
  purchase_id INTEGER NOT NULL REFERENCES transactions(id) ON DELETE CASCADE,
  credit_id INTEGER NOT NULL REFERENCES transactions(id) ON DELETE CASCADE,
  reviewed_at TEXT,
  PRIMARY KEY (purchase_id, credit_id)
);
CREATE TABLE IF NOT EXISTS import_mappings (
  signature TEXT PRIMARY KEY,
  mapping TEXT,
  last_account_id INTEGER
);
-- Changes an AI suggested, waiting for a yes or no on the Customize page (see assistant.py).
CREATE TABLE IF NOT EXISTS ai_suggestions (
  id INTEGER PRIMARY KEY,
  kind TEXT NOT NULL,
  payload TEXT NOT NULL,
  source TEXT,
  status TEXT NOT NULL DEFAULT 'waiting',  -- waiting, approved, declined
  created_at TEXT DEFAULT (datetime('now','localtime')),
  decided_at TEXT
);
-- Accounts a SimpleFIN connection offers, and which account here each one fills (see simplefin.py).
CREATE TABLE IF NOT EXISTS simplefin_accounts (
  id TEXT PRIMARY KEY,
  name TEXT,
  bank TEXT,
  account_id INTEGER REFERENCES accounts(id) ON DELETE SET NULL,
  guess_id INTEGER,                  -- the account it looks like, until the user says
  skip INTEGER NOT NULL DEFAULT 0,   -- the user doesn't want this one
  last_sync TEXT
);
-- Synced transactions put on the review list as possible duplicates, so later syncs don't bring them up again.
CREATE TABLE IF NOT EXISTS simplefin_held (
  sf_account TEXT NOT NULL,
  txn_id TEXT NOT NULL,
  PRIMARY KEY (sf_account, txn_id)
);
-- Labels that cut across categories (a trip, a project, tax-deductible). A transaction can have several.
CREATE TABLE IF NOT EXISTS tags (
  id INTEGER PRIMARY KEY,
  name TEXT NOT NULL UNIQUE COLLATE NOCASE
);
CREATE TABLE IF NOT EXISTS transaction_tags (
  transaction_id INTEGER NOT NULL REFERENCES transactions(id) ON DELETE CASCADE,
  tag_id INTEGER NOT NULL REFERENCES tags(id) ON DELETE CASCADE,
  PRIMARY KEY (transaction_id, tag_id)
);
CREATE INDEX IF NOT EXISTS ix_txn_tags_tag ON transaction_tags(tag_id);
-- A tag on one line of a split, so only that part of the transaction counts for it.
CREATE TABLE IF NOT EXISTS split_tags (
  split_id INTEGER NOT NULL REFERENCES splits(id) ON DELETE CASCADE,
  tag_id INTEGER NOT NULL REFERENCES tags(id) ON DELETE CASCADE,
  PRIMARY KEY (split_id, tag_id)
);
CREATE INDEX IF NOT EXISTS ix_split_tags_tag ON split_tags(tag_id);
-- What you said about a recurring charge (see insights.py): 'not' = not recurring; 'yes' = keep tracking it,
-- with `cadence` when you said how often it repeats yourself. key = account id : payee words : in/out.
CREATE TABLE IF NOT EXISTS recurring_shares (
  key TEXT PRIMARY KEY,   -- a recurring item's key: your part of a bill you split with someone
  pct INTEGER,            -- as a percentage, or
  cents INTEGER           -- as a fixed amount each time
);
CREATE TABLE IF NOT EXISTS recurring_amounts (
  key TEXT PRIMARY KEY,   -- a recurring item's key: what it is each time from now on, as you typed it
  cents INTEGER NOT NULL, -- always above zero; the item says whether it's in or out
  since TEXT NOT NULL     -- the day you said so
);
CREATE TABLE IF NOT EXISTS recurring_marks (
  key TEXT PRIMARY KEY,
  status TEXT NOT NULL,
  cadence TEXT,
  created_at TEXT DEFAULT (datetime('now','localtime'))
);
-- Items on the Review page you've looked at (L<transaction id>, N<recurring key>, C<recurring key>@<date>).
CREATE TABLE IF NOT EXISTS review_seen (
  item TEXT PRIMARY KEY,
  reviewed_at TEXT DEFAULT (datetime('now','localtime'))
);
-- Payees whose large charges are expected but keep no schedule: not flagged on Review unless far above `amount`.
CREATE TABLE IF NOT EXISTS review_expected (
  key TEXT PRIMARY KEY,   -- the payee's words (insights._norm), in any account
  name TEXT NOT NULL,     -- the payee as it was on the charge you said it about
  amount INTEGER NOT NULL,-- the largest charge you've said that about (positive)
  created_at TEXT DEFAULT (datetime('now','localtime'))
);
-- Each emailed report: when it was due, what it waited for, and when it went (see mailer.history).
CREATE TABLE IF NOT EXISTS report_log (
  kind TEXT NOT NULL,     -- 'month' or 'progress' (the month so far)
  period TEXT NOT NULL,   -- the month (YYYY-MM), or the so-far report's day (YYYY-MM-DD)
  due TEXT,
  waited TEXT,            -- the accounts it was waiting for at the last check that found it not ready
  error TEXT,             -- what went wrong at the last try
  checked_at TEXT,
  sent_at TEXT,
  sent_to TEXT,
  how TEXT,               -- 'auto' or 'you'
  PRIMARY KEY (kind, period)
);
-- Statement balances, typed in or read from a statement PDF, to check the account's transactions against.
-- For a card or loan, the balances are what's owed (positive).
CREATE TABLE IF NOT EXISTS statements (
  id INTEGER PRIMARY KEY,
  account_id INTEGER NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
  start_date TEXT NOT NULL,
  end_date TEXT NOT NULL,
  opening INTEGER NOT NULL,
  closing INTEGER NOT NULL,
  source TEXT NOT NULL DEFAULT 'typed',  -- typed, or the import format it came from
  due_date TEXT,                         -- the payment due date printed on it, when known
  created_at TEXT DEFAULT (datetime('now','localtime')),
  UNIQUE(account_id, end_date)
);
-- A credit card's statement cycle, as the user set it: the day of the month its statement closes, the day its
-- payment is due, and the account that pays it. Without a row, insights.card_cycle() guesses.
CREATE TABLE IF NOT EXISTS card_cycles (
  account_id INTEGER PRIMARY KEY REFERENCES accounts(id) ON DELETE CASCADE,
  close_day INTEGER NOT NULL,
  due_day INTEGER NOT NULL,
  pay_from INTEGER REFERENCES accounts(id) ON DELETE SET NULL
);
-- What a card's bank said was left to pay on its last statement, as the user typed it on a day.
CREATE TABLE IF NOT EXISTS card_due (
  account_id INTEGER PRIMARY KEY REFERENCES accounts(id) ON DELETE CASCADE,
  amount INTEGER NOT NULL,
  as_of TEXT NOT NULL
);
-- How far an account is known to be complete when its transactions can't say so (nothing new on it): 'file', from
-- the last file imported, or 'you', from "Nothing new" on Import. `at` is when that file was downloaded, or the click.
CREATE TABLE IF NOT EXISTS account_checks (
  account_id INTEGER NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
  how TEXT NOT NULL,
  through TEXT NOT NULL,
  at TEXT NOT NULL,
  PRIMARY KEY (account_id, how)
);
-- One row per categorised piece of money that counts in reports: a split line, or the whole
-- transaction when it isn't split. Hidden transactions are left out.
CREATE VIEW IF NOT EXISTS lines AS
  SELECT t.id AS transaction_id, t.account_id, t.date, s.category_id, s.amount, s.id AS split_id
    FROM transactions t JOIN splits s ON s.transaction_id = t.id
   WHERE t.hidden = 0 AND s.hidden = 0
  UNION ALL
  SELECT t.id, t.account_id, t.date, t.category_id, t.amount, NULL
    FROM transactions t
   WHERE t.hidden = 0 AND NOT EXISTS (SELECT 1 FROM splits s WHERE s.transaction_id = t.id);
"""

# (top-level category, kind, [sub-categories])
DEFAULT_CATEGORIES = [
    ("Income", "income", ["Paycheck", "Interest & Dividends", "Other Income"]),
    ("Housing", "expense", ["Rent / Mortgage", "Utilities", "Phone & Internet", "Home & Garden"]),
    ("Food", "expense", ["Groceries", "Dining Out"]),
    ("Transportation", "expense", ["Gas & Fuel", "Auto Maintenance", "Parking & Transit"]),
    ("Bills", "expense", ["Insurance", "Subscriptions"]),
    ("Lifestyle", "expense", ["Shopping", "Entertainment", "Travel", "Personal Care", "Gifts"]),
    ("Health & Medical", "expense", []),
    ("Family", "expense", ["Kids", "Education"]),
    ("Giving", "expense", []),
    ("Fees & Taxes", "expense", ["Fees & Interest", "Taxes"]),
    ("Miscellaneous", "expense", []),
    ("Transfer", "transfer", []),
    ("Reimbursable", "reimburse", []),
]

# Starter rules: "description contains" -> category. Editable on the Rules page.
DEFAULT_RULES = [
    ("PAYMENT THANK YOU", "Transfer"), ("PAYMENT - THANK YOU", "Transfer"), ("AUTOPAY PAYMENT", "Transfer"),
    ("CHASE CREDIT CRD", "Transfer"), ("AMEX EPAYMENT", "Transfer"), ("AMERICAN EXPRESS ACH", "Transfer"),
    ("VENMO", "Transfer"), ("INTERNET TRANSFER", "Transfer"), ("ONLINE TRANSFER", "Transfer"),
    ("FID BKG SVC", "Transfer"), ("PAYROLL", "Paycheck"), ("INTEREST PAID", "Interest & Dividends"),
]

# Bank-supplied category text (Chase, Amex) -> Wealthwright category. First match wins.
BANK_CATEGORY_MAP = [
    # Amex writes "Group-Detail". Online orders are "Merchandise & Supplies-Internet Purchase", which must not
    # fall through to "internet" (Phone & Internet) below.
    (("internet purchase", "mail order"), "Shopping"),
    (("grocer", "supermarket"), "Groceries"),
    (("fuel", "gas station", "gas"), "Gas & Fuel"),
    (("restaurant", "food & drink", "dining", "fast food", "bar & caf"), "Dining Out"),
    (("airline", "lodging", "hotel", "travel", "rental car"), "Travel"),
    (("internet", "cable", "communications", "phone"), "Phone & Internet"),
    (("bills & utilities", "utilities"), "Utilities"),
    (("pharmac", "health", "medical"), "Health & Medical"),
    (("insurance",), "Insurance"),
    (("hardware",), "Home & Garden"),
    (("entertainment",), "Entertainment"),
    (("home",), "Home & Garden"),
    (("automotive", "auto service", "auto repair"), "Auto Maintenance"),
    (("transportation", "parking", "toll", "transit", "rideshare"), "Parking & Transit"),
    (("education",), "Education"),
    (("gifts & donations", "charit", "donation"), "Giving"),
    (("personal",), "Personal Care"),
    (("fees", "interest charge"), "Fees & Interest"),
    (("shopping", "merchandise", "retail"), "Shopping"),
]


def connect(path):
    conn = sqlite3.connect(path, timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


# Columns added after the first release: (table, column, type).
MIGRATIONS = [("accounts", "download_url", "TEXT"), ("rules", "amount_min", "INTEGER"), ("rules", "amount_max", "INTEGER"),
              ("rules", "uncategorize", "INTEGER NOT NULL DEFAULT 0"),
              ("categories", "seasonal", "INTEGER NOT NULL DEFAULT 0"),
              ("categories", "fund", "INTEGER NOT NULL DEFAULT 0"), ("categories", "fund_monthly", "INTEGER"),
              ("categories", "fund_balance", "INTEGER"), ("categories", "fund_as_of", "TEXT"),
              ("categories", "fund_drained", "TEXT"), ("categories", "fund_carry", "INTEGER NOT NULL DEFAULT 0"),
              ("categories", "fund_from", "TEXT"), ("categories", "fund_moved", "INTEGER NOT NULL DEFAULT 0"),
              ("checklist_items", "parent_id", "INTEGER"),
              ("splits", "hidden", "INTEGER NOT NULL DEFAULT 0"), ("returns_dismissed", "reviewed_at", "TEXT"),
              ("rules", "tag", "TEXT"), ("statements", "due_date", "TEXT"),
              ("categories", "savings", "INTEGER NOT NULL DEFAULT 0")]


def _migrate(conn):
    for table, col, typ in MIGRATIONS:
        if col not in {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN {col} {typ}")
    # Views don't update themselves: rebuild `lines` from SCHEMA so it always matches the current definition.
    view = SCHEMA[SCHEMA.index("CREATE VIEW IF NOT EXISTS lines"):]  # the view is the last thing in SCHEMA
    conn.execute("DROP VIEW IF EXISTS lines")
    conn.execute(view.rstrip().rstrip(";"))
    _upgrade_funds(conn)


def _upgrade_funds(conn):
    """Buckets set up before fund_from: fund_balance was what's available, with purchases not moved out yet already
    taken off. Turn it into what the bank showed. Nothing they see changes."""
    for c in conn.execute("SELECT * FROM categories WHERE fund_balance IS NOT NULL AND fund_as_of IS NOT NULL AND fund_from IS NULL").fetchall():
        fam, as_of = _fund_family(conn, c["id"]), c["fund_as_of"]
        drained = c["fund_drained"] or as_of
        if drained <= as_of:
            conn.execute("UPDATE categories SET fund_from=?, fund_moved=0, fund_balance=? WHERE id=?",
                         (drained, c["fund_balance"] + c["fund_carry"] + _spent_between(conn, fam, drained, as_of), c["id"]))
        else:
            conn.execute("UPDATE categories SET fund_from=?, fund_moved=?, fund_carry=0 WHERE id=?",
                         (as_of, _spent_between(conn, fam, as_of, drained) - c["fund_carry"], c["id"]))


def init(path):
    conn = connect(path)
    conn.executescript(SCHEMA)
    _migrate(conn)
    if not conn.execute("SELECT 1 FROM settings WHERE key = 'returns_backfilled'").fetchone():
        # Returns hidden before the Returns page kept a history: record the hidden pairs that match like a return.
        conn.executemany("INSERT OR IGNORE INTO returns_matched(purchase_id, credit_id) VALUES (?,?)",
                         [(p["purchase"]["id"], p["credit"]["id"]) for p in find_returns(conn, hidden=True)])
        conn.execute("INSERT INTO settings(key, value) VALUES ('returns_backfilled', '1')")
    if not conn.execute("SELECT 1 FROM settings WHERE key = 'setup_done'").fetchone() and \
            conn.execute("SELECT 1 FROM transactions LIMIT 1").fetchone():
        conn.execute("INSERT INTO settings(key, value) VALUES ('setup_done', '1')")  # in use before there was a setup guide
    if not conn.execute("SELECT 1 FROM categories LIMIT 1").fetchone():
        # A new user is asked during setup before the app looks in their Downloads folder.
        conn.execute("INSERT OR IGNORE INTO settings(key, value) VALUES ('watch_enabled', '0')")
        order = 0
        for top, kind, subs in DEFAULT_CATEGORIES:
            order += 1
            pid = conn.execute("INSERT INTO categories(name, kind, sort_order) VALUES (?,?,?)",
                               (top, kind, order)).lastrowid
            for name in subs:
                order += 1
                conn.execute("INSERT INTO categories(name, parent_id, kind, sort_order) VALUES (?,?,?,?)",
                             (name, pid, kind, order))
        ids = {r["name"]: r["id"] for r in conn.execute("SELECT id, name FROM categories")}
        for text, cat in DEFAULT_RULES:
            conn.execute("INSERT INTO rules(match_text, category_id) VALUES (?,?)", (text, ids[cat]))
    conn.commit()
    conn.close()


class UserError(Exception):
    pass


def rows(cur):
    return [dict(r) for r in cur.fetchall()]


def today():
    return dt.date.today().isoformat()


def valid_date(s):
    try:
        return dt.date.fromisoformat(s).isoformat()
    except (TypeError, ValueError):
        raise UserError(f"Not a valid date: {s!r}")


def dedupe_key(date, amount, description):
    return f"{date}|{amount}|{importers.norm_desc(description)}"


# ---------------------------------------------------------------- accounts

# The newest date in an account's bank files: its newest transaction, or a balance a file reported.
DATA_THROUGH = """(SELECT MAX(d) FROM (SELECT MAX(t.original_date) AS d FROM transactions t WHERE t.account_id = a.id
                                  UNION ALL SELECT MAX(bl.date) FROM balances bl
                                             WHERE bl.account_id = a.id AND bl.source = 'import'))"""
# The last day an account is known to be complete: that, or later when a file covered a quiet stretch, "Nothing new" was
# clicked, or SimpleFIN synced. This (not when a file was imported) says whether the account is up to date, since an old
# file can be imported today.
COVERED_THROUGH = f"""(SELECT MAX(d) FROM (SELECT {DATA_THROUGH} AS d
                                     UNION ALL SELECT MAX(k.through) FROM account_checks k WHERE k.account_id = a.id
                                     UNION ALL SELECT MAX(substr(f.last_sync, 1, 10)) FROM simplefin_accounts f
                                                WHERE f.account_id = a.id))"""


def accounts(conn):
    return rows(conn.execute(f"""
        SELECT a.*, b.balance, b.date AS balance_date, {DATA_THROUGH} AS data_through,
               {COVERED_THROUGH} AS covered_through,
               (SELECT k.at FROM account_checks k WHERE k.account_id = a.id AND k.how = 'file') AS file_checked,
               (SELECT k.at FROM account_checks k WHERE k.account_id = a.id AND k.how = 'you') AS you_checked,
               (SELECT COUNT(*) FROM transactions t WHERE t.account_id = a.id) AS txn_count,
               (SELECT MAX(i.imported_at) FROM imports i WHERE i.account_id = a.id) AS last_import,
               (SELECT i.format FROM imports i WHERE i.account_id = a.id
                 ORDER BY i.imported_at DESC, i.id DESC LIMIT 1) AS last_format,
               (SELECT MAX(t.original_date) FROM transactions t WHERE t.account_id = a.id) AS last_txn_date
          FROM accounts a
          LEFT JOIN balances b ON b.id = (SELECT id FROM balances WHERE account_id = a.id
                                          ORDER BY date DESC, id DESC LIMIT 1)
         ORDER BY a.closed, a.sort_order, a.name COLLATE NOCASE"""))


def save_account(conn, data, account_id=None):
    name = (data.get("name") or "").strip()
    if not name:
        raise UserError("An account needs a name.")
    typ = data.get("type") or "checking"
    if typ not in dict(ACCOUNT_TYPES):
        raise UserError(f"Unknown account type {typ!r}.")
    track = data.get("track_spending")
    track = (typ in SPENDING_TYPES) if track is None else bool(track)
    vals = (name, (data.get("institution") or "").strip() or None, typ, int(typ in LIABILITY_TYPES), int(track),
            (data.get("external_id") or "").strip() or None, int(bool(data.get("closed"))))
    if account_id:
        was = conn.execute("SELECT closed FROM accounts WHERE id=?", (account_id,)).fetchone()
        if not was:
            raise UserError("Account not found.")
        conn.execute("""UPDATE accounts SET name=?, institution=?, type=?, is_liability=?, track_spending=?,
                        external_id=?, closed=? WHERE id=?""", vals + (account_id,))
        if vals[-1] and not was["closed"]:
            # A closed account stops counting toward net worth from today on.
            set_balance(conn, account_id, today(), 0, "closed")
    else:
        account_id = conn.execute("""INSERT INTO accounts(name, institution, type, is_liability, track_spending,
                        external_id, closed) VALUES (?,?,?,?,?,?,?)""", vals).lastrowid
    if "download_url" in data:
        url = (data.get("download_url") or "").strip()
        if url and not re.match(r"^https?://", url):
            url = "https://" + url
        conn.execute("UPDATE accounts SET download_url=? WHERE id=?", (url or None, account_id))
    if "balance" in data and data["balance"] not in (None, ""):
        set_balance(conn, account_id, data.get("balance_date") or today(), int(data["balance"]), "manual")
    conn.commit()
    return account_id


def delete_account(conn, account_id):
    conn.execute("DELETE FROM accounts WHERE id=?", (account_id,))
    conn.commit()


def _note_check(conn, account_id, how, through, at):
    conn.execute("""INSERT INTO account_checks(account_id, how, through, at) VALUES (?,?,?,?)
                    ON CONFLICT(account_id, how) DO UPDATE SET through=MAX(through, excluded.through), at=MAX(at, excluded.at)""",
                 (account_id, how, through, at))


def nothing_new(conn, account_id):
    """The user looked at the account's site today and there was nothing to download."""
    if not conn.execute("SELECT 1 FROM accounts WHERE id=?", (account_id,)).fetchone():
        raise UserError("That account isn't there any more.")
    _note_check(conn, account_id, "you", today(), dt.datetime.now().isoformat(" ", "seconds"))
    conn.commit()


def undo_nothing_new(conn, account_id):
    conn.execute("DELETE FROM account_checks WHERE account_id=? AND how='you'", (account_id,))
    conn.commit()


def note_file(conn, sec, payload, fmt):
    """Remember what a file says about its account even when nothing in it is new: how far it reaches, and when it was
    downloaded (payload's `downloaded`, seconds since 1970). `sec` is a section of the preview. A file that stops before
    the account's newest imported transaction is an old one and says nothing."""
    account_id = sec["account_id"]
    if not account_id or sec["account_names"] or fmt == "simplefin":
        return
    now = dt.datetime.now()
    try:
        got = min(dt.datetime.fromtimestamp(float(payload["downloaded"])), now)
    except (KeyError, TypeError, ValueError, OverflowError, OSError):
        got = None
    dates = [r["date"] for r in sec["rows"]]
    if sec["balance"] and (dates or not sec.get("covers")):
        dates.append(sec["balance"]["date"])
    if sec.get("covers"):  # a month's file: to the end of that month, or to the day it was downloaded during it
        start, end = sec["covers"]
        day = got.date().isoformat() if got else None
        if day and day >= start:
            dates.append(min(end, day))
        elif not day and end < today():
            dates.append(end)
    if not dates:
        return
    through = min(max(dates), today())
    have = conn.execute("SELECT MAX(original_date) FROM transactions WHERE account_id=? AND import_id IS NOT NULL", (account_id,)).fetchone()[0]
    if through >= (have or ""):
        _note_check(conn, account_id, "file", through, (got or now).isoformat(" ", "seconds"))


def set_balance(conn, account_id, date, cents, source="manual"):
    conn.execute("""INSERT INTO balances(account_id, date, balance, source) VALUES (?,?,?,?)
                    ON CONFLICT(account_id, date) DO UPDATE SET balance=excluded.balance, source=excluded.source""",
                 (account_id, valid_date(date), int(cents), source))


def balances(conn, account_id):
    return rows(conn.execute("SELECT * FROM balances WHERE account_id=? ORDER BY date DESC", (account_id,)))


# ---------------------------------------------------------------- categories & rules

KINDS = ("expense", "income", "transfer", "reimburse")


def categories(conn):
    """Top-level categories in order, each followed by its sub-categories."""
    return rows(conn.execute("""
        SELECT c.*, p.name AS parent_name FROM categories c LEFT JOIN categories p ON p.id = c.parent_id
         ORDER BY COALESCE(p.sort_order, c.sort_order), c.parent_id IS NOT NULL, c.sort_order, c.name COLLATE NOCASE"""))


def savings_ids(conn):
    """Categories marked savings, and the sub-categories of a top-level one that is."""
    return {r[0] for r in conn.execute("""SELECT c.id FROM categories c LEFT JOIN categories p ON p.id = c.parent_id
                                          WHERE c.savings = 1 OR p.savings = 1""")}


def leave_out_savings(conn, leave_out=True):
    """For this connection only, count savings categories as if they weren't there (or, with False, put them
    back). A temp view named `lines` hides main.lines for every query on this connection, and Tree drops the
    categories, so budgets, totals and trends all follow without each knowing about savings."""
    conn.execute("DROP VIEW IF EXISTS temp.lines")
    if leave_out:
        conn.execute("""CREATE TEMP VIEW lines AS
                          SELECT l.* FROM main.lines l
                           WHERE l.category_id IS NULL OR l.category_id NOT IN (
                                 SELECT c.id FROM main.categories c LEFT JOIN main.categories p ON p.id = c.parent_id
                                  WHERE c.savings = 1 OR p.savings = 1)""")


def _savings_left_out(conn):
    return bool(conn.execute("SELECT 1 FROM sqlite_temp_master WHERE type = 'view' AND name = 'lines'").fetchone())


class Tree:
    """Category lookups: the top-level parent of each category and the sub-categories of each parent.

    Given a month, each seasonal category's "budget" is its budget for that month (its fixed budget stays in
    "fixed_budget"), so everything that reads budgets through a Tree sees the right amount for the month.
    When savings are left out (leave_out_savings), savings categories aren't in the tree at all."""

    def __init__(self, conn, month=None):
        drop = savings_ids(conn) if _savings_left_out(conn) else set()
        self.cats = {c["id"]: c for c in categories(conn) if c["id"] not in drop}
        self.children = defaultdict(list)
        for c in self.cats.values():
            c["fixed_budget"] = c["budget"]
            if c["parent_id"]:
                self.children[c["parent_id"]].append(c["id"])
        for c in self.cats.values():
            if c["fund"]:  # a savings bucket's monthly budget is what goes into it (that month's amount, plus any extra)
                c["budget"] = (fund_put(conn, c, month) if month else c["fund_monthly"]) or None
            elif month and c["seasonal"]:
                c["budget"] = seasonal_budget(conn, self, c["id"], month)["amount"]

    def top(self, cid):
        c = self.cats.get(cid)
        return (c["parent_id"] or c["id"]) if c else None

    def family(self, cid):
        return [cid] + self.children.get(cid, [])

    def budget_total(self):
        """A top-level budget covers its sub-categories; without one, the sub-category budgets add up."""
        total = 0
        for c in self.cats.values():
            if c["kind"] == "expense" and not c["parent_id"]:
                total += c["budget"] or sum(self.cats[k]["budget"] or 0 for k in self.children.get(c["id"], []))
        return total


# ---------------------------------------------------------------- seasonal budgets

SEASON_YEARS = 3  # how many past years of the same month to average


def seasonal_budget(conn, tree, category_id, month):
    """A seasonal category's budget for `month`: the amount you set for that month of the year, or else what it
    spent in the same month of past years (averaged over up to 3 years Wealthwright has data for), rounded up to $10.
    With no history for that month it falls back to the fixed budget. Returns {amount, auto, set, years}."""
    n = int(month[5:7])
    row = conn.execute("SELECT amount FROM budget_months WHERE category_id=? AND month_num=?", (category_id, n)).fetchone()
    c = tree.cats[category_id]
    sign = -1 if c["kind"] == "expense" else 1
    fam = {category_id} if c["parent_id"] else set(tree.family(category_id))
    # Only count a past month when Wealthwright has data from the accounts this category is paid from: a year from
    # before you imported that account would otherwise count as $0 and drag the average down.
    ph = ",".join("?" * len(fam))
    accts = [r[0] for r in conn.execute(f"SELECT DISTINCT account_id FROM lines WHERE category_id IN ({ph})", tuple(fam))]
    spent = []
    for y in range(1, SEASON_YEARS + 1) if accts else ():
        m = _month_add(month, -12 * y)
        covered = conn.execute(f"""SELECT 1 FROM transactions WHERE account_id IN ({",".join("?" * len(accts))})
                                   AND date BETWEEN ? AND ? LIMIT 1""", (*accts, m + "-01", _month_end(m))).fetchone()
        if covered:
            lines = _month_lines(conn, m + "-01", _month_end(m))
            spent.append(max(0, sign * sum(r["total"] for r in lines if r["category_id"] in fam)))
    auto = -(-round(sum(spent) / len(spent)) // 1000) * 1000 if spent else None
    amount = row["amount"] if row else auto if auto is not None else c["fixed_budget"]
    return {"amount": amount or None, "auto": auto, "set": row["amount"] if row else None, "years": len(spent)}


# ---------------------------------------------------------------- savings buckets

def _months_between(a, b):
    """Whole months from YYYY-MM a to YYYY-MM b (b later is positive)."""
    return (int(b[:4]) * 12 + int(b[5:7])) - (int(a[:4]) * 12 + int(a[5:7]))


def _spent_between(conn, fam, after, through):
    """Spending in these categories (tracked accounts) on dates after `after` up to and including `through`."""
    ph = ",".join("?" * len(fam))
    total = conn.execute(f"""SELECT COALESCE(SUM(l.amount), 0) FROM lines l
                             JOIN accounts a ON a.id = l.account_id AND a.track_spending = 1
                             WHERE l.category_id IN ({ph}) AND l.date > ? AND l.date <= ?""",
                         (*fam, after, through)).fetchone()[0]
    return -total


def _fund_family(conn, category_id):
    c = conn.execute("SELECT parent_id FROM categories WHERE id=?", (category_id,)).fetchone()
    if c["parent_id"]:
        return [category_id]
    return [category_id] + [r[0] for r in conn.execute("SELECT id FROM categories WHERE parent_id=?", (category_id,))]


def _fund_plan(conn, category_id, fallback):
    """[(from_month, amount)] oldest first; a bucket set up before this history existed uses its one amount."""
    rates = [(r[0], r[1]) for r in conn.execute(
        "SELECT from_month, amount FROM fund_rates WHERE category_id=? ORDER BY from_month", (category_id,))]
    return rates or [("0000-00", fallback or 0)]


def _fund_rates(conn, category_id, fallback):
    """_fund_plan() with the months where something else really went in."""
    plan = _fund_plan(conn, category_id, fallback)
    rates = dict(plan)
    months = conn.execute("SELECT month, amount FROM fund_months WHERE category_id=?", (category_id,)).fetchall()
    for m, _ in months:  # the month after goes back to the plan
        rates.setdefault(_month_add(m, 1), _rate_in(plan, _month_add(m, 1)))
    rates.update((m, a) for m, a in months)
    return sorted(rates.items())


def save_fund_month(conn, data):
    """What really went into buckets in a month: {"month": "2026-12", "amounts": {"28": 25000}, "from_now_on": false}.
    An amount equal to the monthly one goes back to the plan. from_now_on makes them the monthly amounts instead."""
    month = str(data.get("month") or "")
    if not re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])", month):
        raise UserError("Pick a month.")
    keep = bool(data.get("from_now_on"))
    if keep and month != today()[:7]:
        raise UserError("A new monthly amount can only start this month.")
    todo = []
    for cid, amount in (data.get("amounts") or {}).items():
        c = conn.execute("SELECT * FROM categories WHERE id=?", (int(cid),)).fetchone()
        if not c or not c["fund"]:
            raise UserError("That category isn't a savings bucket.")
        try:
            amount = int(amount)
        except (TypeError, ValueError):
            raise UserError(f"Enter an amount for {c['name']} (0 if nothing went in).")
        if not 0 <= amount <= 10 ** 11:
            raise UserError(f"Enter an amount of zero or more for {c['name']}. To take money out, use Put money in once.")
        todo.append((c, amount))
    for c, amount in todo:
        planned = _rate_in(_fund_plan(conn, c["id"], c["fund_monthly"]), month)
        conn.execute("DELETE FROM fund_months WHERE category_id=? AND month=?", (c["id"], month))
        if amount != planned and keep:
            save_fund(conn, c["id"], {"monthly": amount})
        elif amount != planned:
            conn.execute("INSERT INTO fund_months VALUES (?,?,?)", (c["id"], month, amount))
    conn.commit()
    return {"ok": True}


def _rate_in(rates, month):
    return next((a for m, a in reversed(rates) if m <= month), 0)


def fund_extras(conn, category_id, start=None, end=None):
    """One-off amounts put into a bucket (below zero: taken out), oldest first, optionally between two dates."""
    return [dict(r) for r in conn.execute(
        """SELECT id, category_id, date, amount, note, transaction_id FROM fund_extras
            WHERE category_id=? AND date >= ? AND date <= ? ORDER BY date, id""",
        (category_id, start or "0000-00-00", end or "9999-12-31"))]


def fund_put(conn, c, month):
    """What went into a bucket in a month: its monthly amount then, plus anything put in (or taken out) once."""
    extra = conn.execute("SELECT COALESCE(SUM(amount), 0) FROM fund_extras WHERE category_id=? AND date BETWEEN ? AND ?",
                         (c["id"], month + "-01", _month_end(month))).fetchone()[0]
    return (_rate_in(_fund_rates(conn, c["id"], c["fund_monthly"]), month) or 0) + extra


def add_fund_extra(conn, data):
    """Put money into a bucket once (or take it out, with a negative amount).
    {"category_id": 12, "amount": 50000, "date": "2026-12-01", "note": "Bonus", "transaction_id": 345}"""
    try:
        cid, amount = int(data.get("category_id")), int(data.get("amount"))
    except (TypeError, ValueError):
        raise UserError("Pick a bucket and an amount.")
    c = conn.execute("SELECT * FROM categories WHERE id=?", (cid,)).fetchone()
    if not c or not c["fund"]:
        raise UserError("That category isn't a savings bucket.")
    if not amount or abs(amount) > 10 ** 11:
        raise UserError("Enter an amount.")
    day = valid_date(data.get("date") or today())
    note = (str(data.get("note") or "").strip()[:200]) or None
    tid = data.get("transaction_id")
    if tid not in (None, ""):
        tid = int(tid)
        if not conn.execute("SELECT 1 FROM transactions WHERE id=?", (tid,)).fetchone():
            raise UserError("Transaction not found.")
    else:
        tid = None
    cur = conn.execute("INSERT INTO fund_extras(category_id, date, amount, note, transaction_id) VALUES (?,?,?,?,?)",
                       (cid, day, amount, note, tid))
    conn.commit()
    return dict(conn.execute("SELECT * FROM fund_extras WHERE id=?", (cur.lastrowid,)).fetchone())


def delete_fund_extra(conn, extra_id):
    conn.execute("DELETE FROM fund_extras WHERE id=?", (extra_id,))
    conn.commit()
    return {"ok": True}


def fund_status(conn, tree, category_id, month):
    """A savings bucket in `month`: what it had at the start, what went in (the monthly amount, from the month after
    its balance was set), what was spent from it (spending in the category) and what's left. "owed" is what you've
    spent from it since you last moved money out of the bucket to cover purchases, i.e. what to move now.

    Balances are what's really available: purchases come off when they happen, even before you move the money,
    so the bank shows balance + owed. They're None before the balance date, or until you enter one. What hadn't been
    moved out when a balance was typed is worked out now, from the purchases' dates: files often come in later."""
    c = tree.cats[category_id]
    fam = list(tree.family(category_id)) if not c["parent_id"] else [category_id]
    end, prev_end = _month_end(month), _month_end(_month_add(month, -1))
    rates, as_of, bal = _fund_rates(conn, category_id, c["fund_monthly"]), c["fund_as_of"], c["fund_balance"]
    since, carry = c["fund_from"], c["fund_carry"]
    unmoved = lambda day: carry + _spent_between(conn, fam, since, day) - c["fund_moved"] if since else None  # noqa: E731
    extras = fund_extras(conn, category_id)
    ex = lambda after, through: sum(x["amount"] for x in extras if after < x["date"] <= through)  # noqa: E731
    drained = c["fund_drained"] or as_of
    # monthly: the plan; put: what went in instead, if they said so
    put = _rate_in(rates, month)
    out = {"monthly": _rate_in(_fund_plan(conn, category_id, c["fund_monthly"]), month), "put": put,
           "carry": unmoved(drained) if since and drained else 0, "balance_as_of": as_of, "drained": drained,
           "start": None, "end": None, "owed": unmoved(today()),
           "extras": [x for x in extras if prev_end < x["date"] <= end]}
    out["extra"] = sum(x["amount"] for x in out["extras"])
    if as_of and end < as_of:  # a month before the newest balance: use the one typed before it, if there was
        past = conn.execute("SELECT * FROM fund_past WHERE category_id=? AND as_of<=? ORDER BY as_of DESC LIMIT 1", (category_id, end)).fetchone()
        if past:
            as_of, bal, since, carry = past["as_of"], past["balance"], past["from_day"], past["carry"]
    if not as_of or bal is None or end < as_of:
        out.update(added=put + out["extra"], spent=_spent_between(conn, fam, prev_end, end))
        return out
    # The balance on as_of already holds what was put in by then; one-off amounts after it are added like the monthly
    # ones. In its own month, the start is worked back from it.
    bal -= carry + _spent_between(conn, fam, since, as_of)  # what's available: without what's still to be moved out
    anchor_month = as_of[:7]
    out["added"] = put + out["extra"]
    out["spent"] = _spent_between(conn, fam, prev_end, end)
    put_in = sum(_rate_in(rates, _month_add(anchor_month, k)) for k in range(1, _months_between(anchor_month, month) + 1))
    out["end"] = bal + put_in + ex(as_of, end) - _spent_between(conn, fam, as_of, end)
    out["start"] = out["end"] - out["added"] + out["spent"]
    return out


def save_fund(conn, category_id, data):
    """Make a category a savings bucket (or not) and keep its running balance right.

    {"fund": true, "monthly": 25000, "balance": 120000, "as_of": "2026-11-25", "drained": "2026-11-01"}
    - balance: what the bank shows in the bucket on as_of. Purchases since `drained` (or as_of) haven't been moved
      out of it yet. Leaving `drained` as it was keeps count of what's been moved so far.
    - drained: the last day you moved money out of the bucket for its purchases. With "moved": true it records a new
      transfer (what's available stays); without, it corrects the date.
    - amount, with "moved": what was really moved. The difference from what was owed carries over to the next move.
    - monthly: what goes in each month. A change applies from this month on; earlier months keep the old amount.
    A bucket isn't seasonal."""
    cur = conn.execute("SELECT * FROM categories WHERE id=?", (category_id,)).fetchone()
    if not cur:
        raise UserError("Category not found.")
    if cur["kind"] != "expense":
        raise UserError("Only spending categories can be savings buckets.")
    fam = _fund_family(conn, category_id)
    t = today()
    if "fund" in data:
        conn.execute("UPDATE categories SET fund=? WHERE id=?", (int(bool(data["fund"])), category_id))
        if data["fund"]:
            conn.execute("UPDATE categories SET seasonal=0 WHERE id=?", (category_id,))
    if "balance" in data:
        v = data["balance"]
        if v in (None, ""):
            conn.execute("""UPDATE categories SET fund_balance=NULL, fund_as_of=NULL, fund_drained=NULL, fund_from=NULL, fund_carry=0,
                            fund_moved=0 WHERE id=?""", (category_id,))
            conn.execute("DELETE FROM fund_past WHERE category_id=?", (category_id,))
        else:
            as_of = valid_date(data.get("as_of") or t)
            if as_of > t:
                raise UserError("That date hasn't happened yet.")
            drained = min(valid_date(data["drained"]) if data.get("drained") else as_of, as_of)
            if cur["fund_from"] and drained == cur["fund_drained"] and cur["fund_from"] <= as_of:
                since, carry = cur["fund_from"], cur["fund_carry"] - cur["fund_moved"]
            else:
                since, carry = drained, 0
            if cur["fund_from"] and cur["fund_as_of"] and cur["fund_balance"] is not None:
                conn.execute("INSERT OR REPLACE INTO fund_past(category_id, as_of, balance, from_day, carry) VALUES (?,?,?,?,?)",
                             (category_id, cur["fund_as_of"], cur["fund_balance"], cur["fund_from"], cur["fund_carry"]))
            conn.execute("DELETE FROM fund_past WHERE category_id=? AND as_of>=?", (category_id, as_of))
            conn.execute("""UPDATE categories SET fund_balance=?, fund_as_of=?, fund_drained=?, fund_from=?, fund_carry=?,
                            fund_moved=0 WHERE id=?""", (int(v), as_of, drained, since, carry, category_id))
    elif data.get("drained"):
        new = valid_date(data["drained"])
        if new > t:
            raise UserError("That date hasn't happened yet.")
        c = conn.execute("SELECT * FROM categories WHERE id=?", (category_id,)).fetchone()
        since, carry, moved, old = c["fund_from"], c["fund_carry"], c["fund_moved"], c["fund_drained"] or c["fund_as_of"]
        if data.get("moved") and data.get("amount") is not None:
            amount = int(data["amount"])
            if not since:
                raise UserError("Set the bucket's balance first.")
            if new < old:
                raise UserError(f"You've already recorded a move on {old}. Pick that day or a later one.")
            if amount <= 0:
                raise UserError("Enter an amount above zero.")
            moved += amount
        elif not since or not data.get("moved") and new <= (c["fund_as_of"] or new):
            since, carry, moved = new, 0, 0  # everything up to then was covered when the balance was typed
        else:
            moved = carry + _spent_between(conn, fam, since, new)  # everything up to then has been moved out by now
        conn.execute("UPDATE categories SET fund_drained=?, fund_from=?, fund_carry=?, fund_moved=? WHERE id=?",
                     (new, since, carry, moved, category_id))
    if "monthly" in data:
        v = data["monthly"]
        v = None if v in (None, "") else max(0, int(v))
        c = conn.execute("SELECT * FROM categories WHERE id=?", (category_id,)).fetchone()
        has_history = conn.execute("SELECT 1 FROM fund_rates WHERE category_id=?", (category_id,)).fetchone()
        if not has_history and c["fund_monthly"] is not None and c["fund_monthly"] != v:
            conn.execute("INSERT INTO fund_rates VALUES (?,?,?)", (category_id, "0000-00", c["fund_monthly"]))
            has_history = True
        # The first amount covers everything before; a change applies from this month on.
        conn.execute("""INSERT INTO fund_rates(category_id, from_month, amount) VALUES (?,?,?)
                        ON CONFLICT(category_id, from_month) DO UPDATE SET amount=excluded.amount""",
                     (category_id, t[:7] if has_history else "0000-00", v or 0))
        conn.execute("UPDATE categories SET fund_monthly=? WHERE id=?", (v, category_id))
    conn.commit()
    return dict(conn.execute("SELECT * FROM categories WHERE id=?", (category_id,)).fetchone())


# ---------------------------------------------------------------- checklist

CHECKLIST_HINTS = {  # auto value -> what Wealthwright can tell you about it
    "downloads": "Accounts not known to be complete for the last week",
    "balances": "Accounts whose balance is over a week old",
    "uncategorized": "How many transactions still need a category",
    "invest": "Income minus spending (bucket set-asides in, bucket purchases out) for the month",
    "returns": "Purchases and their returns still to review",
}  # plus "bucket:<category id>": what to move out of that savings bucket
#    and "give:<category id>:<percent>": that percent of the income since the last transaction in the category


def _checklist_periods(day):
    """The week (ISO, Monday to Sunday) and the month the end-of-month items are for: last month until the 25th."""
    d = dt.date.fromisoformat(day)
    y, w, _ = d.isocalendar()
    monday = d - dt.timedelta(days=d.weekday())
    month = day[:7] if d.day >= 25 else _month_add(day[:7], -1)
    return ({"key": f"{y}-W{w:02d}", "start": monday.isoformat(), "end": (monday + dt.timedelta(days=6)).isoformat()},
            {"key": month, "month": month})


def _checklist_hint(conn, auto, month):
    """A short live note for an item, or None. ("ok": nothing to do.)"""
    t = dt.date.fromisoformat(today())
    if auto == "downloads":
        old = [a["name"] for a in accounts(conn) if not a["closed"] and a["track_spending"] and a["last_import"]
               and (not a["covered_through"] or (t - dt.date.fromisoformat(a["covered_through"][:10])).days > 7)]
        return {"ok": not old, "text": "Everything's within the last week" if not old else "Over a week old: " + ", ".join(old)}
    if auto == "balances":
        old = [a["name"] for a in accounts(conn) if not a["closed"]
               and (not a["balance_date"] or (t - dt.date.fromisoformat(a["balance_date"][:10])).days > 7)]
        return {"ok": not old, "text": "All updated in the last week" if not old else "Over a week old: " + ", ".join(old)}
    if auto == "uncategorized":
        n = conn.execute("""SELECT COUNT(*) FROM transactions t JOIN accounts a ON a.id = t.account_id AND a.track_spending = 1
                            WHERE t.category_id IS NULL AND t.hidden = 0
                              AND NOT EXISTS (SELECT 1 FROM splits s WHERE s.transaction_id = t.id)""").fetchone()[0]
        return {"ok": not n, "text": "All categorized" if not n else f"{n} uncategorized"}
    if auto == "returns":
        n = len(find_returns(conn))
        return {"ok": not n, "text": "No returns to review" if not n else f"{n} return{'s' * (n != 1)} to review"}
    if auto == "invest":
        return {"ok": None, **to_invest(conn, month)}
    if auto and auto.startswith("bucket:"):
        cid = int(auto.split(":")[1])
        tree = Tree(conn, today()[:7])
        if cid not in tree.cats or not tree.cats[cid]["fund"]:
            return None
        f = fund_status(conn, tree, cid, today()[:7])
        if f["owed"] is None:
            return {"ok": None, "text": "Set its balance on the Budget page"}
        return {"ok": f["owed"] <= 0, "owed": max(0, f["owed"]), "since": f["drained"], "carry": f["carry"],
                "name": tree.cats[cid]["name"], "text": "Nothing to move" if f["owed"] <= 0 else None}
    if auto and auto.startswith("give:"):
        return _to_give(conn, auto)
    return None


def _give_parts(auto):
    """'give:12:10' -> (12, 10.0), or None if it isn't one."""
    m = re.fullmatch(r"give:(\d+):(\d{1,3}(?:\.\d{1,2})?)", auto or "")
    return (int(m[1]), float(m[2])) if m and 0 < float(m[2]) <= 100 else None


def _to_give(conn, auto):
    """A percent of the income since money last went out in a category, for tithing and other regular giving.
    Income dated the same day as that payment counts toward the next one: it usually lands after the giving's done."""
    cid, pct = _give_parts(auto) or (None, None)
    tree = Tree(conn)
    if cid not in tree.cats:
        return {"ok": None, "text": "Its category is gone. Pick another with Edit list."}
    ids = tree.family(cid)
    ph = ",".join("?" * len(ids))
    counted = "FROM lines l JOIN accounts a ON a.id = l.account_id AND a.track_spending = 1"
    last = conn.execute(f"SELECT MAX(l.date) {counted} WHERE l.amount < 0 AND l.category_id IN ({ph})", ids).fetchone()[0]
    since = last or today()[:7] + "-01"  # nothing given yet: this month's income
    income, n = conn.execute(f"""SELECT COALESCE(SUM(l.amount), 0), COUNT(*) {counted}
                                   JOIN categories c ON c.id = l.category_id AND c.kind = 'income'
                                  WHERE l.date >= ?""", (since,)).fetchone()
    loose = conn.execute(f"SELECT COUNT(*) {counted} WHERE l.category_id IS NULL AND l.amount > 0 AND l.date >= ?",
                         (since,)).fetchone()[0]
    amount = (max(income, 0) * round(pct * 100) + 5000) // 10000
    return {"ok": not amount and not loose, "amount": amount, "income": income, "n": n, "pct": pct, "last": last,
            "since": since, "category": tree.cats[cid]["name"], "uncategorized": loose,
            "income_ids": [c["id"] for c in tree.cats.values() if c["kind"] == "income" and not c["parent_id"]]}


def to_invest(conn, month):
    """What's left to invest for a month: income minus spending, where spending counts what went into the savings
    buckets but not what was spent from them, and hidden transactions, transfers and reimbursements don't count."""
    b = budget(conn, month)
    tops = [r for r in b["rows"] if not r["parent_id"]]
    income = sum(r["counted"] for r in tops if r["kind"] == "income")
    spending = sum(r["counted"] for r in tops if r["kind"] == "expense")
    buckets = sum(r["counted"] for r in b["rows"] if r["fund"])
    return {"month": month, "income": income, "spending": spending, "into_buckets": buckets,
            "amount": income - spending, "uncategorized": b["uncategorized"]["count"]}


def invest_history(conn, months=12):
    """to_invest for the last `months` months, oldest first, ending with this month (not finished yet)."""
    this = today()[:7]
    return [to_invest(conn, _month_add(this, -k)) for k in range(months - 1, -1, -1)]


def checklist(conn, day=None):
    day = day or today()
    week, month = _checklist_periods(day)
    items = rows(conn.execute("SELECT * FROM checklist_items ORDER BY sort_order, id"))
    ticks = {(r["item_id"], r["period"]) for r in conn.execute(
        "SELECT item_id, period FROM checklist_ticks WHERE period IN (?, ?)", (week["key"], month["key"]))}
    for it in items:
        it["links"] = json.loads(it["links"] or "[]")
        it["period"] = week["key"] if it["freq"] == "weekly" else month["key"]
        it["done"] = (it["id"], it["period"]) in ticks
        it["hint"] = _checklist_hint(conn, it["auto"], month["month"])
    return {"week": week, "month": month, "items": items}


def save_checklist_item(conn, data, item_id=None):
    text = (data.get("text") or "").strip()
    if not text:
        raise UserError("A checklist item needs some text.")
    freq = data.get("freq") or "weekly"
    if freq not in ("weekly", "monthly"):
        raise UserError("Pick weekly or end of month.")
    links = []
    for ln in data.get("links") or []:
        url = (ln.get("url") or "").strip()
        if not url:
            continue
        if not re.match(r"^(https?://|#/)", url):
            raise UserError("Links need to start with https:// (or #/ for a page in Wealthwright).")
        links.append({"label": (ln.get("label") or "").strip() or "Open", "url": url})
    vals = (text, freq, json.dumps(links) if links else None)
    auto = data.get("auto") or None
    if auto and auto.startswith("give:"):
        parts = _give_parts(auto)
        if not parts:
            raise UserError("The percent of income has to be more than 0 and no more than 100.")
        if not conn.execute("SELECT 1 FROM categories WHERE id=? AND kind='expense'", (parts[0],)).fetchone():
            raise UserError("Pick the spending category the giving goes in.")
    if item_id:
        if "auto" in data:
            conn.execute("UPDATE checklist_items SET auto=? WHERE id=?", (auto, item_id))
        conn.execute("UPDATE checklist_items SET text=?, freq=?, links=? WHERE id=?", vals + (item_id,))
        conn.execute("UPDATE checklist_items SET freq=? WHERE parent_id=?", (freq, item_id))  # sub-items go along
    else:
        order = conn.execute("SELECT COALESCE(MAX(sort_order), 0) + 1 FROM checklist_items").fetchone()[0]
        item_id = conn.execute("INSERT INTO checklist_items(text, freq, links, auto, sort_order) VALUES (?,?,?,?,?)",
                               vals + (auto, order)).lastrowid
    conn.commit()
    return item_id


def move_checklist_item(conn, item_id, step):
    """Swap an item with its neighbour above (step -1) or below (step 1), among items at the same level."""
    it = conn.execute("SELECT * FROM checklist_items WHERE id=?", (item_id,)).fetchone()
    if not it:
        raise UserError("Checklist item not found.")
    ids = [r[0] for r in conn.execute("SELECT id FROM checklist_items WHERE parent_id IS ? AND freq=? ORDER BY sort_order, id",
                                      (it["parent_id"], it["freq"]))]
    i = ids.index(item_id)
    j = i + (1 if step > 0 else -1)
    if 0 <= j < len(ids):
        # Give every item its own place first (old lists may share numbers), then swap the two.
        for k, x in enumerate(r[0] for r in conn.execute("SELECT id FROM checklist_items ORDER BY sort_order, id")):
            conn.execute("UPDATE checklist_items SET sort_order=? WHERE id=?", (k + 1, x))
        a, b = (conn.execute("SELECT sort_order FROM checklist_items WHERE id=?", (x,)).fetchone()[0] for x in (ids[i], ids[j]))
        conn.execute("UPDATE checklist_items SET sort_order=? WHERE id=?", (b, ids[i]))
        conn.execute("UPDATE checklist_items SET sort_order=? WHERE id=?", (a, ids[j]))
        conn.commit()


def indent_checklist_item(conn, item_id, indent):
    """Make an item a sub-item of the top-level item above it (indent), or a top-level item again."""
    it = conn.execute("SELECT * FROM checklist_items WHERE id=?", (item_id,)).fetchone()
    if not it:
        raise UserError("Checklist item not found.")
    if not indent:
        conn.execute("UPDATE checklist_items SET parent_id=NULL WHERE id=?", (item_id,))
    else:
        if conn.execute("SELECT 1 FROM checklist_items WHERE parent_id=?", (item_id,)).fetchone():
            raise UserError("This item has sub-items of its own, so it has to stay a main item.")
        above = conn.execute("""SELECT id FROM checklist_items WHERE parent_id IS NULL AND freq=? AND id<>?
                                  AND (sort_order < ? OR (sort_order = ? AND id < ?))
                                ORDER BY sort_order DESC, id DESC LIMIT 1""",
                             (it["freq"], item_id, it["sort_order"], it["sort_order"], item_id)).fetchone()
        if not above:
            raise UserError("There's no main item above this one to put it under.")
        conn.execute("UPDATE checklist_items SET parent_id=? WHERE id=?", (above[0], item_id))
    conn.commit()


def tick_checklist(conn, item_id, period, done):
    if done:
        conn.execute("INSERT OR IGNORE INTO checklist_ticks(item_id, period) VALUES (?,?)", (item_id, period))
    else:
        conn.execute("DELETE FROM checklist_ticks WHERE item_id=? AND period=?", (item_id, period))
    conn.commit()


def seasonal_plan(conn, category_id):
    """The next 12 months of a category's seasonal budget, starting with this month."""
    tree = Tree(conn)
    if category_id not in tree.cats:
        raise UserError("Category not found.")
    start = dt.date.today().strftime("%Y-%m")
    out = []
    for k in range(12):
        m = _month_add(start, k)
        out.append({"month": m, "month_num": int(m[5:7])} | seasonal_budget(conn, tree, category_id, m))
    c = tree.cats[category_id]
    return {"category_id": category_id, "name": c["name"], "seasonal": bool(c["seasonal"]),
            "fixed_budget": c["fixed_budget"], "months": out}


def save_seasonal(conn, category_id, data):
    """Turn seasonal on or off, and set or clear months of the year: {"seasonal": true, "months": {"7": 24000, "1": null}}."""
    if not conn.execute("SELECT 1 FROM categories WHERE id=?", (category_id,)).fetchone():
        raise UserError("Category not found.")
    if "seasonal" in data:
        conn.execute("UPDATE categories SET seasonal=? WHERE id=?", (int(bool(data["seasonal"])), category_id))
        if data["seasonal"]:
            conn.execute("UPDATE categories SET fund=0 WHERE id=?", (category_id,))
    for k, v in (data.get("months") or {}).items():
        n = int(k)
        if not 1 <= n <= 12:
            raise UserError("Months go from 1 to 12.")
        if v in (None, ""):
            conn.execute("DELETE FROM budget_months WHERE category_id=? AND month_num=?", (category_id, n))
        else:
            conn.execute("""INSERT INTO budget_months(category_id, month_num, amount) VALUES (?,?,?)
                            ON CONFLICT(category_id, month_num) DO UPDATE SET amount=excluded.amount""",
                         (category_id, n, max(0, int(v))))
    conn.commit()
    return seasonal_plan(conn, category_id)


def save_category(conn, data, category_id=None):
    cur = None
    if category_id:
        cur = conn.execute("SELECT * FROM categories WHERE id=?", (category_id,)).fetchone()
        if not cur:
            raise UserError("Category not found.")
    name = (data.get("name") or (cur["name"] if cur else "")).strip()
    if not name:
        raise UserError("A category needs a name.")
    parent_id = data["parent_id"] if "parent_id" in data else (cur["parent_id"] if cur else None)
    parent_id = int(parent_id) if parent_id not in (None, "", 0) else None
    if parent_id:
        parent = conn.execute("SELECT * FROM categories WHERE id=?", (parent_id,)).fetchone()
        if not parent or parent["parent_id"]:
            raise UserError("Sub-categories can only go under a top-level category.")
        if parent_id == category_id:
            raise UserError("A category can't go inside itself.")
        if category_id and conn.execute("SELECT 1 FROM categories WHERE parent_id=?", (category_id,)).fetchone():
            raise UserError(f"{name} has sub-categories of its own, so it has to stay top-level.")
        kind = parent["kind"]  # sub-categories share their parent's type
    else:
        kind = data.get("kind") or (cur["kind"] if cur else "expense")
    if kind not in KINDS:
        raise UserError("Unknown category type.")
    if conn.execute("SELECT 1 FROM categories WHERE name = ? COLLATE NOCASE AND parent_id IS ? AND id IS NOT ?",
                    (name, parent_id, category_id)).fetchone():
        raise UserError(f"There is already a category called {name} there.")
    budget = data["budget"] if "budget" in data else (cur["budget"] if cur else None)
    budget = None if budget in (None, "") else int(budget)
    if cur:
        conn.execute("UPDATE categories SET name=?, parent_id=?, kind=?, budget=? WHERE id=?",
                     (name, parent_id, kind, budget, category_id))
        if "savings" in data:
            conn.execute("UPDATE categories SET savings=? WHERE id=?", (int(bool(data["savings"])), category_id))
        conn.execute("UPDATE categories SET kind=? WHERE parent_id=?", (kind, category_id))
    else:
        order = conn.execute("SELECT COALESCE(MAX(sort_order),0)+1 FROM categories").fetchone()[0]
        category_id = conn.execute("""INSERT INTO categories(name, parent_id, kind, budget, sort_order)
                                      VALUES (?,?,?,?,?)""", (name, parent_id, kind, budget, order)).lastrowid
    conn.commit()
    return category_id


def delete_category(conn, category_id, move_to=None):
    if conn.execute("SELECT 1 FROM categories WHERE parent_id=?", (category_id,)).fetchone():
        raise UserError("Move or delete its sub-categories first.")
    if move_to:
        conn.execute("UPDATE transactions SET category_id=? WHERE category_id=?", (move_to, category_id))
        conn.execute("UPDATE splits SET category_id=? WHERE category_id=?", (move_to, category_id))
        conn.execute("UPDATE rules SET category_id=? WHERE category_id=?", (move_to, category_id))
        for r in conn.execute("SELECT id, auto FROM checklist_items WHERE auto LIKE ?", (f"give:{int(category_id)}:%",)).fetchall():
            conn.execute("UPDATE checklist_items SET auto=? WHERE id=?", (f"give:{int(move_to)}:{r['auto'].split(':')[2]}", r["id"]))
    conn.execute("DELETE FROM categories WHERE id=?", (category_id,))
    conn.commit()


def rules(conn):
    return rows(conn.execute("""SELECT r.*, c.name AS category_name, a.name AS account_name FROM rules r
                                LEFT JOIN categories c ON c.id = r.category_id
                                LEFT JOIN accounts a ON a.id = r.account_id
                                ORDER BY r.match_text COLLATE NOCASE"""))


def save_rule(conn, data, rule_id=None):
    text = ", ".join(_terms(data.get("match_text")))
    if not text:
        raise UserError("A rule needs text to match.")
    lo, hi = _rule_amount(data.get("amount_min")), _rule_amount(data.get("amount_max"))
    if lo is not None and hi is not None and lo > hi:
        lo, hi = hi, lo
    uncat = int(bool(data.get("uncategorize")))
    tag = _tag_name(data.get("tag"))
    vals = (text, data.get("account_id") or None, None if uncat else data.get("category_id") or None,
            (data.get("rename_to") or "").strip() or None, int(bool(data.get("hide"))), lo, hi, uncat, tag)
    if not vals[2] and not vals[3] and not vals[4] and not uncat and not tag:
        raise UserError("A rule needs to set a category, rename the payee, add a tag, or hide the transaction.")
    if rule_id:
        conn.execute("UPDATE rules SET match_text=?, account_id=?, category_id=?, rename_to=?, hide=?, "
                     "amount_min=?, amount_max=?, uncategorize=?, tag=? WHERE id=?", vals + (rule_id,))
    else:
        rule_id = conn.execute("INSERT INTO rules(match_text, account_id, category_id, rename_to, hide, amount_min, amount_max, "
                               "uncategorize, tag) VALUES (?,?,?,?,?,?,?,?,?)", vals).lastrowid
    conn.commit()
    return rule_id


def _rule_amount(v):
    """A rule's amount limit in cents, or None. The sign is ignored: a rule's amount matches money in or out."""
    if v is None or v == "":
        return None
    try:
        return abs(int(v))
    except (TypeError, ValueError):
        raise UserError("A rule's amount must be a number.")


def _amount_fits(rule, amount):
    lo, hi = rule.get("amount_min"), rule.get("amount_max")
    if lo is None and hi is None:
        return True
    if amount is None:
        return False
    a = abs(amount)
    return (lo is None or a >= lo) and (hi is None or a <= hi)


def _split_terms(match_text):
    """'walmart, wal-mart, "riverton, oh"' -> the alternatives. A comma inside double quotes is part of the term."""
    return [t.strip() for t in re.findall(r'(?:"[^"\n]*"|[^,\n"])+|"[^"\n]*$', match_text or "") if t.strip()]


def _too_short(term):
    """Under three characters (without quotes): 'OH' or 'US' would match thousands of descriptions."""
    return len(term.strip('"').strip()) < 3


def _terms(match_text):
    """'walmart, wal-mart, wm supercenter' -> three alternatives. Terms too short to mean anything are dropped."""
    return [t for t in _split_terms(match_text) if not _too_short(t)]


@functools.lru_cache(maxsize=2048)  # one description is compared with every rule
def _squash(s):
    return re.sub(r"[^a-z0-9]", "", s.lower())


def _match_len(terms, text):
    """Length of the longest term found in text (0 = no match). Case is ignored, and for terms of five or more
    letters so is punctuation and spacing, so 'walmart' also matches 'WAL-MART #1234'. A term in double quotes
    matches only as typed (case still ignored): '"walmart #3208"' doesn't match 'WAL-MART #3208'."""
    low, squashed, best = (text or "").lower(), None, 0
    for term in terms:
        t = term.lower()
        exact = len(t) > 2 and t[0] == t[-1] == '"'
        if exact:
            t = t[1:-1]
        if t and t in low:
            best = max(best, len(t))
            continue
        if exact:
            continue
        sq = _squash(t)
        if len(sq) >= 5:
            squashed = squashed if squashed is not None else _squash(low)
            if sq in squashed:
                best = max(best, len(sq))
    return best


class Categorizer:
    def __init__(self, conn):
        self.rules = rules(conn)
        for r in self.rules:
            r["terms"] = _terms(r["match_text"])
        self.by_name = {}
        for c in categories(conn):
            self.by_name.setdefault(c["name"].lower(), c["id"])

    def named(self, name):
        """A starter category by name, still found after you rename it ("Shopping" -> "Shopping/Clothing")."""
        n = name.lower()
        if n in self.by_name:
            return self.by_name[n]
        return next((cid for cname, cid in self.by_name.items() if n in cname), None)

    def rule_for(self, text, account_id, amount=None):
        """The most specific matching rule: longest matching text wins, then a rule with an amount, then an
        account-specific rule. A rule with an amount only matches transactions within it."""
        return next(iter(self.matches(text, account_id, amount)), None)

    def matches(self, text, account_id, amount=None):
        """Every rule that matches, the one that's used first."""
        found = []
        for r in self.rules:
            if r["account_id"] and r["account_id"] != account_id:
                continue
            if not _amount_fits(r, amount):
                continue
            n = _match_len(r["terms"], text)
            has_amount = r["amount_min"] is not None or r["amount_max"] is not None
            key = (n, 1 if has_amount else 0, 1 if r["account_id"] else 0)
            if n:
                found.append((key, r))
        return [r for _, r in sorted(found, key=lambda x: x[0], reverse=True)]

    def bank_category(self, text):
        t = (text or "").lower()
        if not t:
            return None
        for words, name in BANK_CATEGORY_MAP:
            if any(w in t for w in words):
                return self.named(name)
        return None

    def categorize(self, row, account_id):
        """Return (category_id, payee, hide). Order: the bank marking a payment/transfer, your rules, the bank's category."""
        rule = self.rule_for(row["description"] + " " + row.get("payee", ""), account_id, row.get("amount"))
        payee = (rule and rule["rename_to"]) or row.get("payee") or row["description"]
        hide = bool(rule and rule["hide"])
        if row.get("hint") == "transfer":
            return self.named("transfer"), payee, hide
        if rule and rule["uncategorize"]:
            return None, payee, hide  # you sort these yourself: don't use the bank's category
        if rule and rule["category_id"]:
            return rule["category_id"], payee, hide
        if row.get("hint") == "interest":
            return self.named("interest & dividends"), payee, hide
        return self.bank_category(row.get("bank_category")), payee, hide


def apply_rules(conn, rule_id=None, overwrite=False, dry_run=False):
    """Run rules over past transactions that aren't split.

    Default: every rule, uncategorised transactions only. With overwrite: also transactions that already
    have a category, but only where this rule (rule_id) is the one that wins. dry_run counts without changing."""
    cz = Categorizer(conn)
    where = "NOT EXISTS (SELECT 1 FROM splits s WHERE s.transaction_id = t.id)"
    if not overwrite:
        where += " AND t.category_id IS NULL"
    changed = 0
    # One rule: only what it matches needs comparing with the others.
    mine = next((r["terms"] for r in cz.rules if r["id"] == rule_id), None)
    for t in conn.execute(f"SELECT * FROM transactions t WHERE {where}").fetchall():
        text = (t["original_description"] or "") + " " + t["payee"]
        if mine is not None and not _match_len(mine, text):
            continue
        rule = cz.rule_for(text, t["account_id"], t["amount"])
        if not rule or (rule_id and rule["id"] != rule_id):
            continue
        cat = None if rule["uncategorize"] else rule["category_id"] or t["category_id"]
        new = (cat, rule["rename_to"] or t["payee"], 1 if rule["hide"] else t["hidden"])
        if new != (t["category_id"], t["payee"], t["hidden"]) and not dry_run:
            conn.execute("UPDATE transactions SET category_id=?, payee=?, hidden=? WHERE id=?", new + (t["id"],))
        if new != (t["category_id"], t["payee"], t["hidden"]):
            changed += 1
    conn.commit()
    return changed


def transaction_rules(conn, txn_id):
    """The rules that match a transaction, the one that's used first."""
    t = conn.execute("SELECT original_description, payee, account_id, amount FROM transactions WHERE id=?", (txn_id,)).fetchone()
    if not t:
        raise UserError("Transaction not found.")
    found = Categorizer(conn).matches((t["original_description"] or "") + " " + t["payee"], t["account_id"], t["amount"])
    return [{k: v for k, v in r.items() if k != "terms"} for r in found]


def tag_rule_matches(conn, rule_id):
    """Give a rule's tag to every past transaction the rule matches (where it's the rule that wins). Returns {tag,
    added, had (already tagged), lost (it matches, but another rule wins)}, or {} for a rule without a tag."""
    r = conn.execute("SELECT tag FROM rules WHERE id=?", (rule_id,)).fetchone()
    if not r or not r["tag"]:
        return {}
    cz = Categorizer(conn)
    mine = next(x["terms"] for x in cz.rules if x["id"] == rule_id)
    ids, lost = [], 0
    for t in conn.execute("SELECT id, original_description, payee, account_id, amount FROM transactions").fetchall():
        text = (t["original_description"] or "") + " " + t["payee"]
        if not _match_len(mine, text):
            continue
        found = [m["id"] for m in cz.matches(text, t["account_id"], t["amount"])]
        if rule_id in found:
            if found[0] == rule_id:
                ids.append(t["id"])
            else:
                lost += 1
    added = add_tags(conn, ids, [r["tag"]])
    return {"tag": r["tag"], "added": added, "had": len(ids) - added, "lost": lost}


def rule_preview(conn, text, account_id=None, amount_min=None, amount_max=None):
    """What a rule would match among past transactions, shown while you type it."""
    terms = _terms(text)
    limits = {"amount_min": _rule_amount(amount_min), "amount_max": _rule_amount(amount_max)}
    hits = []
    if terms:
        for t in conn.execute("""SELECT t.payee, t.original_description, t.account_id, t.category_id, t.amount,
                                        c.name AS category
                                   FROM transactions t LEFT JOIN categories c ON c.id = t.category_id
                                  ORDER BY t.date DESC"""):
            if account_id and t["account_id"] != int(account_id):
                continue
            if not _amount_fits(limits, t["amount"]):
                continue
            if _match_len(terms, (t["original_description"] or "") + " " + t["payee"]):
                hits.append(t)
    examples = list(dict.fromkeys(h["original_description"] or h["payee"] for h in hits))[:5]
    cats = Counter(h["category"] or "Uncategorized" for h in hits).most_common(4)
    return {"count": len(hits), "uncategorized": sum(1 for h in hits if not h["category_id"]),
            "examples": examples, "categories": [{"name": n, "count": c} for n, c in cats],
            "ignored": [t for t in _split_terms(text) if _too_short(t)]}


# ---------------------------------------------------------------- tags

def _tag_name(name):
    """'  deck   project ' -> 'deck project'; '' -> None. Commas would split a tag in a CSV, so they become spaces."""
    name = re.sub(r"\s+", " ", (name or "").replace(",", " ")).strip()[:40]
    return name or None


def _tag_id(conn, name):
    row = conn.execute("SELECT id FROM tags WHERE name = ? COLLATE NOCASE", (name,)).fetchone()
    return row["id"] if row else conn.execute("INSERT INTO tags(name) VALUES (?)", (name,)).lastrowid


def _tidy_tags(conn):
    conn.execute("""DELETE FROM tags WHERE NOT EXISTS (SELECT 1 FROM transaction_tags tt WHERE tt.tag_id = tags.id)
                                    AND NOT EXISTS (SELECT 1 FROM split_tags st WHERE st.tag_id = tags.id)""")


def line_tags(txn, split):
    """SQL for the tag ids on one line: the whole transaction's, and its own when it's part of a split. Everything that
    adds up a tag goes through this, so a tag on part of a transaction counts only that part (and never twice)."""
    return (f"(SELECT tt.tag_id FROM transaction_tags tt WHERE tt.transaction_id = {txn} "
            f"UNION SELECT st.tag_id FROM split_tags st WHERE st.split_id = {split})")


def tag_list(conn):
    """Every tag in use, most used first. count: transactions with it, on all or part."""
    return rows(conn.execute("""SELECT g.id, g.name, COUNT(*) AS count FROM tags g
                                 JOIN (SELECT transaction_id, tag_id FROM transaction_tags UNION
                                       SELECT s.transaction_id, st.tag_id FROM split_tags st JOIN splits s ON s.id = st.split_id) tt
                                   ON tt.tag_id = g.id
                                GROUP BY g.id ORDER BY COUNT(*) DESC, g.name COLLATE NOCASE"""))


def set_tags(conn, txn_id, names):
    """Replace a transaction's tags."""
    conn.execute("DELETE FROM transaction_tags WHERE transaction_id=?", (txn_id,))
    for name in dict.fromkeys(filter(None, map(_tag_name, names or []))):
        conn.execute("INSERT OR IGNORE INTO transaction_tags(transaction_id, tag_id) VALUES (?,?)", (txn_id, _tag_id(conn, name)))
    _tidy_tags(conn)


def add_tags(conn, ids, names, remove=False):
    """Add (or remove) tags on many transactions. Returns how many transactions changed."""
    changed = set()
    for name in filter(None, map(_tag_name, names or [])):
        tid = _tag_id(conn, name)
        for i in ids:
            if remove:
                n = conn.execute("DELETE FROM transaction_tags WHERE transaction_id=? AND tag_id=?", (int(i), tid)).rowcount
                n += conn.execute("""DELETE FROM split_tags WHERE tag_id=?
                                      AND split_id IN (SELECT id FROM splits WHERE transaction_id=?)""", (tid, int(i))).rowcount
            else:
                n = conn.execute("INSERT OR IGNORE INTO transaction_tags(transaction_id, tag_id) VALUES (?,?)", (int(i), tid)).rowcount
            if n:
                changed.add(int(i))
    _tidy_tags(conn)
    conn.commit()
    return len(changed)


# ---------------------------------------------------------------- transactions

def _id_list(value):
    """'3,5,none' -> ['3', '5', 'none']."""
    return [v.strip() for v in str(value or "").split(",") if v.strip()]


def _txn_filters(conn, q):
    where, params, line_where, line_params = [], [], [], []
    if q.get("month"):
        where.append("substr(t.date,1,7) = ?"); params.append(q["month"])
    if q.get("start"):
        where.append("t.date >= ?"); params.append(q["start"])
    if q.get("end"):
        where.append("t.date <= ?"); params.append(q["end"])
    # account_id / category_id: show only these; account_not / category_not: show everything but these.
    # Each takes one id or several, comma-separated; categories also take "none" (uncategorized).
    for key, op in (("account_id", "IN"), ("account_not", "NOT IN")):
        ids = [int(v) for v in _id_list(q.get(key)) if v.isdigit()]
        if ids:
            where.append(f"t.account_id {op} ({','.join('?' * len(ids))})"); params += ids
    if q.get("import_id"):  # what one import added
        where.append("t.import_id = ?"); params.append(int(q["import_id"]))
    if q.get("hidden") in ("0", "1"):
        where.append("t.hidden = ?"); params.append(int(q["hidden"]))
    tags = _id_list(q.get("tag"))
    if tags:  # several: all of them, on the whole transaction or on one line of its split
        def tagged(txn, split):
            return " AND ".join([f"(SELECT id FROM tags WHERE name = ? COLLATE NOCASE) IN {line_tags(txn, split)}"] * len(tags))
        where.append(f"""(({tagged('t.id', 'NULL')})
                         OR EXISTS (SELECT 1 FROM splits s WHERE s.transaction_id = t.id AND {tagged('t.id', 's.id')}))""")
        params += tags * 2
        line_where.append(tagged("l.transaction_id", "l.split_id")); line_params += tags
    tree = None
    for key, keep in (("category_id", True), ("category_not", False)):
        picked = _id_list(q.get(key))
        if not picked:
            continue
        tree = tree or Tree(conn)
        # A top-level category brings its sub-categories along.
        ids = sorted({i for v in picked if v.isdigit() for i in tree.family(int(v))})
        none = "none" in picked

        def match(col):
            """SQL for 'this category is one of the picked ones', and its parameters."""
            # COALESCE: an uncategorized line is "not one of them", so leaving categories out keeps it.
            parts = ([f"COALESCE({col} IN ({','.join('?' * len(ids))}), 0)"] if ids else []) + \
                    ([f"{col} IS NULL"] if none else [])
            return "(" + (" OR ".join(parts) or "0") + ")", list(ids)

        if keep:
            m_t, p_t = match("t.category_id")
            m_s, p_s = match("s.category_id")
        else:  # a split transaction stays as long as one of its lines isn't left out
            m, p = match("t.category_id")
            m_t, p_t = f"NOT {m}", p
            m, p = match("s.category_id")
            m_s, p_s = f"NOT {m}", p
        where.append(f"""((NOT EXISTS (SELECT 1 FROM splits s WHERE s.transaction_id=t.id) AND {m_t})
                         OR EXISTS (SELECT 1 FROM splits s WHERE s.transaction_id=t.id AND s.hidden = 0 AND {m_s}))""")
        params += p_t + p_s
        m_l, p_l = match("l.category_id")
        line_where.append(m_l if keep else f"NOT {m_l}"); line_params += p_l
    if tags and len(line_where) > 1:  # the tag and the category have to be on the same part
        where.append(f"(t.hidden = 1 OR EXISTS (SELECT 1 FROM lines l WHERE l.transaction_id = t.id AND {' AND '.join(line_where)}))")
        params += line_params
    text = (q.get("q") or "").strip()
    if text:
        cents = importers.parse_amount(text)
        clause = """(t.payee LIKE ? OR t.original_description LIKE ? OR t.notes LIKE ?
                    OR EXISTS (SELECT 1 FROM transaction_tags tt JOIN tags g ON g.id = tt.tag_id
                               WHERE tt.transaction_id = t.id AND g.name LIKE ?)
                    OR EXISTS (SELECT 1 FROM splits s JOIN split_tags st ON st.split_id = s.id JOIN tags g ON g.id = st.tag_id
                               WHERE s.transaction_id = t.id AND g.name LIKE ?)"""
        params += [f"%{text}%"] * 5
        if cents is not None and re.fullmatch(r"[-$\d.,\s]+", text):
            clause += " OR abs(t.amount) = ?"; params.append(abs(cents))
        where.append(clause + ")")
    return where, params, line_where, line_params


def _attach(conn, txns):
    if not txns:
        return txns
    ids = [t["id"] for t in txns]
    part = defaultdict(list)
    for g in conn.execute(f"""SELECT st.split_id, g.name FROM split_tags st JOIN tags g ON g.id = st.tag_id JOIN splits s ON s.id = st.split_id
                               WHERE s.transaction_id IN ({','.join('?' * len(ids))}) ORDER BY g.name COLLATE NOCASE""", ids):
        part[g["split_id"]].append(g["name"])
    splits = defaultdict(list)
    for s in conn.execute(f"SELECT * FROM splits WHERE transaction_id IN ({','.join('?' * len(ids))}) ORDER BY id", ids):
        splits[s["transaction_id"]].append(dict(s, tags=part.get(s["id"], [])))
    tags = defaultdict(list)
    for g in conn.execute(f"""SELECT tt.transaction_id, g.name FROM transaction_tags tt JOIN tags g ON g.id = tt.tag_id
                               WHERE tt.transaction_id IN ({','.join('?' * len(ids))}) ORDER BY g.name COLLATE NOCASE""", ids):
        tags[g["transaction_id"]].append(g["name"])
    for t in txns:
        t["splits"] = splits.get(t["id"], [])
        t["tags"] = tags.get(t["id"], [])
    return txns


TXN_SELECT = """SELECT t.*, a.name AS account_name, c.name AS category_name, c.kind AS category_kind
                  FROM transactions t JOIN accounts a ON a.id = t.account_id
                  LEFT JOIN categories c ON c.id = t.category_id"""


def transactions(conn, q):
    where, params, lwhere, lparams = _txn_filters(conn, q)
    w = (" WHERE " + " AND ".join(where)) if where else ""
    limit = min(int(q.get("limit") or 500), 5000)
    offset = int(q.get("offset") or 0)
    txns = rows(conn.execute(f"{TXN_SELECT}{w} ORDER BY t.date DESC, t.id DESC LIMIT ? OFFSET ?",
                             params + [limit + 1, offset]))
    has_more = len(txns) > limit
    txns = _attach(conn, txns[:limit])
    lw = " AND ".join(["t.id IN (SELECT t.id FROM transactions t" + w + ")"] + lwhere)
    tot = dict(conn.execute(f"""SELECT COALESCE(SUM(CASE WHEN l.amount > 0 THEN l.amount END),0) AS inflow,
                                       COALESCE(SUM(CASE WHEN l.amount < 0 THEN l.amount END),0) AS outflow,
                                       COUNT(DISTINCT l.transaction_id) AS count
                                  FROM lines l JOIN transactions t ON t.id = l.transaction_id WHERE {lw}""",
                            params + lparams).fetchone())
    tot["hidden"] = conn.execute(f"SELECT COUNT(*) FROM transactions t{w}{' AND' if w else ' WHERE'} t.hidden = 1",
                                 params).fetchone()[0]
    return {"transactions": txns, "totals": tot, "has_more": has_more}


def get_transaction(conn, txn_id):
    t = conn.execute(TXN_SELECT + " WHERE t.id=?", (txn_id,)).fetchone()
    if not t:
        raise UserError("Transaction not found.")
    return _attach(conn, [dict(t)])[0]


def create_transaction(conn, data):
    account_id = int(data.get("account_id") or 0)
    if not conn.execute("SELECT 1 FROM accounts WHERE id=?", (account_id,)).fetchone():
        raise UserError("Choose an account.")
    date = valid_date(data.get("date"))
    payee = (data.get("payee") or "").strip()
    if not payee:
        raise UserError("Enter a payee or description.")
    amount = int(data.get("amount") or 0)
    tid = conn.execute("""INSERT INTO transactions(account_id, date, original_date, payee, original_description,
                          amount, category_id, notes, hidden, dedupe_key) VALUES (?,?,?,?,?,?,?,?,?,?)""",
                       (account_id, date, date, payee, payee, amount, data.get("category_id") or None,
                        data.get("notes") or None, int(bool(data.get("hidden"))),
                        dedupe_key(date, amount, payee))).lastrowid
    if data.get("tags"):
        set_tags(conn, tid, data["tags"])
    conn.commit()
    return get_transaction(conn, tid)


def update_transaction(conn, txn_id, data):
    t = get_transaction(conn, txn_id)
    sets, params = [], []
    if "date" in data:
        sets.append("date=?"); params.append(valid_date(data["date"]))
    if "payee" in data:
        payee = (data["payee"] or "").strip()
        if not payee:
            raise UserError("The payee can't be blank.")
        sets.append("payee=?"); params.append(payee)
    if "notes" in data:
        sets.append("notes=?"); params.append((data["notes"] or "").strip() or None)
    if "hidden" in data:
        sets.append("hidden=?"); params.append(int(bool(data["hidden"])))
    if "category_id" in data and (data["category_id"] or None) != t["category_id"]:
        if t["splits"]:
            raise UserError("This transaction is split. Edit the split instead.")
        sets.append("category_id=?"); params.append(data["category_id"] or None)
    if "amount" in data and int(data["amount"]) != t["amount"]:
        if t["splits"]:
            raise UserError("Remove the split before changing the amount.")
        sets.append("amount=?"); params.append(int(data["amount"]))
    if sets:
        conn.execute(f"UPDATE transactions SET {', '.join(sets)} WHERE id=?", params + [txn_id])
    if "tags" in data:
        set_tags(conn, txn_id, data["tags"] or [])
    conn.commit()
    return get_transaction(conn, txn_id)


def set_splits(conn, txn_id, splits, tags=None):
    """Replace a transaction's split. Each line can have its own `tags`; `tags` here replaces the whole transaction's."""
    t = get_transaction(conn, txn_id)
    conn.execute("DELETE FROM splits WHERE transaction_id=?", (txn_id,))
    if splits:
        if len(splits) < 2:
            raise UserError("A split needs at least two lines.")
        total = sum(int(s["amount"]) for s in splits)
        if total != t["amount"]:
            raise UserError(f"The lines add up to {total / 100:,.2f} but the transaction is {t['amount'] / 100:,.2f}.")
        for s in splits:
            sid = conn.execute("INSERT INTO splits(transaction_id, category_id, amount, memo, hidden) VALUES (?,?,?,?,?)",
                               (txn_id, s.get("category_id") or None, int(s["amount"]), (s.get("memo") or "").strip() or None,
                                int(bool(s.get("hidden"))))).lastrowid
            for name in filter(None, map(_tag_name, s.get("tags") or [])):
                conn.execute("INSERT OR IGNORE INTO split_tags(split_id, tag_id) VALUES (?,?)", (sid, _tag_id(conn, name)))
        conn.execute("UPDATE transactions SET category_id=NULL WHERE id=?", (txn_id,))
    if tags is not None:
        set_tags(conn, txn_id, tags)
    _tidy_tags(conn)
    conn.commit()
    return get_transaction(conn, txn_id)


def bulk_update(conn, ids, data):
    """Set the category (skipping split transactions) and/or hidden flag on many transactions."""
    ids = [int(i) for i in ids]
    if not ids:
        return 0
    ph = ",".join("?" * len(ids))
    n = 0
    if "category_id" in data:
        n = conn.execute(f"""UPDATE transactions SET category_id=? WHERE id IN ({ph})
                             AND NOT EXISTS (SELECT 1 FROM splits s WHERE s.transaction_id = transactions.id)""",
                         [data["category_id"] or None] + ids).rowcount
    if "hidden" in data:
        n = conn.execute(f"UPDATE transactions SET hidden=? WHERE id IN ({ph})",
                         [int(bool(data["hidden"]))] + ids).rowcount
    if data.get("add_tag"):
        n = add_tags(conn, ids, [data["add_tag"]])
    if data.get("remove_tag"):
        n = add_tags(conn, ids, [data["remove_tag"]], remove=True)
    conn.commit()
    return n


# ---------------------------------------------------------------- returns

RETURN_WINDOW = 120  # days a return can come after the purchase
# Words that say nothing about the merchant.
_RETURN_NOISE = set("""
return returns returned refund refunds refunded credit credits purchase purchases pos debit card cards ach
web online payment pmt the inc llc ltd corp com www http https mktp marketplace store stores usa
tst paypal ppd ccd des indn trn visa mastercard recurring adjustment adj
pay instant service services bank ally chase discover american express amex
""".split())
_RETURN_ALIASES = {"amzn": "amazon", "wal": "walmart", "wm": "walmart", "tgt": "target"}
_REFUND_WORDS = re.compile(r"\b(return|returned|refund|refunded|credit|reversal|adj)\b", re.I)


def _merchant_words(*texts):
    out = set()
    for text in texts:
        for w in re.findall(r"[a-z]+", (text or "").lower()):
            w = _RETURN_ALIASES.get(w, w)
            if len(w) >= 3 and w not in _RETURN_NOISE:
                out.add(w)
    return out


def _merchant_similarity(a, b):
    """0-1: how much two descriptions name the same merchant."""
    if not a or not b:
        return 0.0
    # "WALMART.COM" vs "WALMART SUPERCENTER": the same first five letters counts too.
    prefix = any(len(x) >= 5 and len(y) >= 5 and x[:5] == y[:5] for x in a for y in b)
    return max(len(a & b) / min(len(a), len(b)), 0.75 if prefix else 0.0)


def find_returns(conn, window=RETURN_WINDOW, hidden=False):
    """Purchases paired with a later credit of the same amount in the same account: "likely" when the merchant
    matches, "possible" when it barely does. Each transaction is used once, best matches first. Hidden
    transactions, transfer, income and reimbursable categories, Venmo accounts (payments back there are almost
    never returns) and pairs already reviewed are left out. What's listed is still to review.
    hidden=True looks only at hidden transactions instead (to find returns hidden before reviews were recorded)."""
    rows = [dict(r) for r in conn.execute("""
        SELECT t.id, t.account_id, a.name AS account, t.date, t.payee, t.original_description, t.amount,
               t.category_id, c.name AS category
          FROM transactions t JOIN accounts a ON a.id = t.account_id
          LEFT JOIN categories c ON c.id = t.category_id
          LEFT JOIN categories p ON p.id = c.parent_id
         WHERE t.hidden = ? AND a.track_spending = 1 AND t.amount <> 0
           AND COALESCE(p.kind, c.kind, 'expense') NOT IN ('transfer', 'income', 'reimburse')
           -- Venmo: by type, by name, or by its imports (one may be typed checking)
           AND a.type <> 'venmo' AND a.name NOT LIKE '%venmo%'
           AND NOT EXISTS (SELECT 1 FROM imports i WHERE i.account_id = a.id AND i.format = 'venmo')
         ORDER BY t.date, t.id""", (int(hidden),))]
    reviewed = {tuple(r) for r in conn.execute("""SELECT purchase_id, credit_id FROM returns_dismissed
                                                  UNION SELECT purchase_id, credit_id FROM returns_matched""")}
    buys = defaultdict(list)  # (account, amount) -> purchases in date order
    for r in rows:
        r["day"] = dt.date.fromisoformat(r["date"]).toordinal()
        r["words"] = _merchant_words(r["payee"], r["original_description"])
        if r["amount"] < 0:
            buys[(r["account_id"], -r["amount"])].append(r)
    cands = []
    for c in (r for r in rows if r["amount"] > 0):
        refund_word = bool(_REFUND_WORDS.search(f"{c['payee']} {c['original_description'] or ''}"))
        for b in buys.get((c["account_id"], c["amount"]), []):
            days = c["day"] - b["day"]
            if days < 0:
                break
            if days > window or (b["id"], c["id"]) in reviewed:
                continue
            sim = _merchant_similarity(b["words"], c["words"])
            if sim >= 0.5 or (sim > 0 and refund_word):
                tier = "likely"
            elif sim > 0 or (refund_word and days <= 60):
                tier = "possible"
            else:
                continue
            why = [("same merchant" if sim >= 0.5 else "similar name" if sim > 0 else ""),
                   ("the credit says return or refund" if refund_word else ""),
                   f"{days} day{'s' * (days != 1)} later"]
            cands.append((3 * sim + refund_word + (1 - days / window), b, c, tier, ", ".join(w for w in why if w)))
    cands.sort(key=lambda x: (-x[0], x[2]["date"], x[1]["date"]))
    used, pairs = set(), []
    keep = ("id", "account_id", "account", "date", "payee", "original_description", "amount", "category_id", "category")
    for _, b, c, tier, why in cands:
        if b["id"] in used or c["id"] in used:
            continue
        used |= {b["id"], c["id"]}
        pairs.append({"tier": tier, "why": why, "purchase": {k: b[k] for k in keep}, "credit": {k: c[k] for k in keep}})
    pairs.sort(key=lambda p: (p["tier"] != "likely", p["credit"]["date"]))
    return pairs


def _return_pair(conn, purchase_id, credit_id):
    b, c = get_transaction(conn, int(purchase_id)), get_transaction(conn, int(credit_id))
    if b["account_id"] != c["account_id"] or b["amount"] >= 0 or c["amount"] != -b["amount"]:
        raise UserError("Those two transactions aren't a purchase and its return.")
    return b, c


def net_out_return(conn, purchase_id, credit_id, undo=False):
    """Record a return: hide the purchase and the credit, so neither counts. With undo, unhide both and forget it."""
    b, c = _return_pair(conn, purchase_id, credit_id)
    if not undo and (b["hidden"] or c["hidden"]):
        raise UserError("One of these is already hidden.")
    conn.execute("UPDATE transactions SET hidden=? WHERE id IN (?,?)", (0 if undo else 1, b["id"], c["id"]))
    if undo:
        conn.execute("DELETE FROM returns_matched WHERE purchase_id=? AND credit_id=?", (b["id"], c["id"]))
    else:
        conn.execute("""INSERT OR REPLACE INTO returns_matched(purchase_id, credit_id, reviewed_at)
                        VALUES (?,?,datetime('now','localtime'))""", (b["id"], c["id"]))
    conn.commit()
    return {"ok": True}


def dismiss_return(conn, purchase_id, credit_id, undo=False):
    """"Not a return": stop pairing these two (each can still pair with something else)."""
    b, c = _return_pair(conn, purchase_id, credit_id)
    if undo:
        conn.execute("DELETE FROM returns_dismissed WHERE purchase_id=? AND credit_id=?", (b["id"], c["id"]))
    else:
        conn.execute("""INSERT OR REPLACE INTO returns_dismissed(purchase_id, credit_id, reviewed_at)
                        VALUES (?,?,datetime('now','localtime'))""", (b["id"], c["id"]))
    conn.commit()
    return {"ok": True}


def reviewed_returns(conn):
    """What you've decided on the Returns page, newest first: {"returns": [...], "not_returns": [...]}. Each pair
    has reviewed_at (None for returns recorded from earlier hides) and both transactions as they are now."""
    out = {}
    for key, table in (("returns", "returns_matched"), ("not_returns", "returns_dismissed")):
        recs = conn.execute(f"SELECT purchase_id, credit_id, reviewed_at FROM {table}").fetchall()
        txns = {t["id"]: t for t in _attach(conn, rows(conn.execute(
            TXN_SELECT + f" WHERE t.id IN (SELECT purchase_id FROM {table} UNION SELECT credit_id FROM {table})")))}
        side = lambda t: {"id": t["id"], "account_id": t["account_id"], "account": t["account_name"], "date": t["date"],
                          "payee": t["payee"], "amount": t["amount"], "category": t["category_name"], "hidden": t["hidden"]}
        pairs = [{"reviewed_at": r["reviewed_at"], "purchase": side(txns[r["purchase_id"]]), "credit": side(txns[r["credit_id"]])}
                 for r in recs if r["purchase_id"] in txns and r["credit_id"] in txns]
        pairs.sort(key=lambda p: (p["reviewed_at"] or "", p["credit"]["date"]), reverse=True)
        out[key] = pairs
    return out


def _window(date, days=5):
    d = dt.date.fromisoformat(date)
    return (d - dt.timedelta(days=days)).isoformat(), (d + dt.timedelta(days=days)).isoformat()


def transfer_match(conn, txn_id):
    """The likely other side of a transfer: the opposite amount in another account within 5 days,
    not split and not already marked as a transfer."""
    t = get_transaction(conn, txn_id)
    if not t["amount"]:
        return None
    lo, hi = _window(t["original_date"])
    m = conn.execute(TXN_SELECT + """
        WHERE t.account_id != ? AND t.amount = ? AND t.original_date BETWEEN ? AND ?
          AND NOT EXISTS (SELECT 1 FROM splits s WHERE s.transaction_id = t.id)
          AND (c.kind IS NULL OR c.kind != 'transfer')
        ORDER BY abs(julianday(t.original_date) - julianday(?)) LIMIT 1""",
                     (t["account_id"], -t["amount"], lo, hi, t["original_date"])).fetchone()
    return dict(m) if m else None


def _transfer_partner(conn, account_id, date, amount):
    """Category of an existing transfer that mirrors this row from another account, if any."""
    if not amount:
        return None
    lo, hi = _window(date)
    r = conn.execute("""SELECT t.category_id FROM transactions t JOIN categories c ON c.id = t.category_id
                         WHERE c.kind = 'transfer' AND t.account_id != ? AND t.amount = ?
                           AND t.original_date BETWEEN ? AND ? LIMIT 1""",
                     (account_id or -1, -amount, lo, hi)).fetchone()
    return r["category_id"] if r else None


# ---------------------------------------------------------------- import

# File layouts that only one bank produces: (words in the account's bank or name, is it a card account).
# A file in one of these with no account number goes to that bank's account when there's only one.
BANK_FILE_FORMATS = {"ally": (("ally",), False), "chase_bank": (("chase",), False),
                     "chase_card": (("chase",), True), "chase_statement": (("chase",), True),
                     "discover_statement": (("discover",), True),
                     "amex": (("american express", "amex"), True)}


def _suggest_account(conn, section, parsed, accts):
    """Guess the account a file section belongs to. Returns (account_id, how): how is 'id' when an account
    number in the file matched, 'only' when only one account can fit, 'last' for the account used last time
    with this layout (a guess), or None."""
    open_accts = [a for a in accts if not a["closed"]]
    ref = (section.get("account_ref") or "").strip()
    if ref:
        for a in accts:
            ext = (a["external_id"] or "").strip()
            # Account numbers match on their last 4 digits; anything else (a Venmo @username) must match exactly.
            if ext and (ext.lower() == ref.lower() or (len(ext) >= 4 and ref[-4:].isdigit() and ext[-4:] == ref[-4:])):
                return a["id"], "id"
    if parsed.get("format") == "venmo":
        # The only Venmo account, unless it already belongs to a different @username (say, your partner's statement).
        v = [a for a in open_accts if a["type"] == "venmo"]
        if len(v) == 1 and not (ref and (v[0]["external_id"] or "").strip()):
            return v[0]["id"], "only"
    bank = BANK_FILE_FORMATS.get(parsed.get("format"))
    if not bank and parsed.get("bank"):  # a layout the user added says which bank and kind of account it's for
        bank = ((parsed["bank"].lower(),), parsed.get("account_type") == "credit_card")
    if bank and not ref:  # a bank's own layout with no account number in it (Ally's CSV never has one)
        words, card = bank
        fits = [a for a in open_accts if (a["type"] == "credit_card") == card
                and any(w in f"{a['institution'] or ''} {a['name']}".lower() for w in words)]
        if len(fits) == 1:
            return fits[0]["id"], "only"
    sig = parsed.get("signature") or parsed.get("format")
    m = conn.execute("SELECT last_account_id FROM import_mappings WHERE signature=?", (sig,)).fetchone()
    if m and m["last_account_id"] and any(a["id"] == m["last_account_id"] for a in accts):
        if parsed.get("format") not in ("ofx", "fidelity_positions"):
            return m["last_account_id"], "last"
    return None, None


def _guess_account_type(name):
    n = name.lower()
    for words, typ in ((("venmo", "paypal"), "venmo"), (("529",), "education"),
                       (("401", "ira", "roth", "403b", "457", "pension"), "retirement"),
                       (("hsa",), "hsa"), (("mortgage",), "mortgage"), (("loan",), "loan"),
                       (("card", "visa", "mastercard", "amex", "express", "credit", "sapphire", "freedom"), "credit_card"),
                       (("saving",), "savings"), (("brokerage", "individual", "joint"), "brokerage")):
        if any(w in n for w in words):
            return typ
    return "checking"


def _guess_category_kind(name):
    n = name.lower()
    if any(w in n for w in ("transfer", "credit card payment", "card payment")):
        return "transfer"
    if any(w in n for w in ("paycheck", "salary", "income", "interest", "dividend", "deposit")):
        return "income"
    return "expense"


# Other apps' category names -> the starter category they most likely mean. First match wins, so specific
# phrases sit above the words inside them ("interest charge" before "interest", "gas & electric" before "gas").
APP_CATEGORY_GUESSES = [
    (("credit card payment", "transfer"), "Transfer"),
    (("paycheck", "salary", "payroll", "wages"), "Paycheck"),
    (("interest charge", "finance charge", "bank fee", "service fee", "atm fee", "fees"), "Fees & Interest"),
    (("interest", "dividend"), "Interest & Dividends"),
    (("mortgage", "rent"), "Rent / Mortgage"),
    (("gas & electric", "electric", "water", "utilit", "trash"), "Utilities"),
    (("internet", "phone", "cable", "mobile"), "Phone & Internet"),
    (("grocer",), "Groceries"),
    (("restaurant", "dining", "coffee", "fast food", "food & drink"), "Dining Out"),
    (("gas", "fuel"), "Gas & Fuel"),
    (("auto maintenance", "auto service", "service & parts", "car maintenance", "auto repair"), "Auto Maintenance"),
    (("parking", "taxi", "ride share", "rideshare", "public transit", "tolls"), "Parking & Transit"),
    (("insurance",), "Insurance"),
    (("subscription", "streaming"), "Subscriptions"),
    (("home improvement", "furnishings", "home & garden", "lawn"), "Home & Garden"),
    (("clothing", "shopping", "electronics"), "Shopping"),
    (("entertainment", "recreation", "movies", "music"), "Entertainment"),
    (("travel", "vacation", "hotel", "air travel", "airfare"), "Travel"),
    (("personal care", "hair", "spa"), "Personal Care"),
    (("gift",), "Gifts"),
    (("medical", "doctor", "pharmac", "health", "dentist", "dental"), "Health & Medical"),
    (("child care", "childcare", "kids", "baby"), "Kids"),
    (("education", "tuition", "school"), "Education"),
    (("charit", "donation", "giving"), "Giving"),
    (("tax",), "Taxes"),
]


def _guess_app_category(cz, name):
    n = name.lower()
    for words, target in APP_CATEGORY_GUESSES:
        if any(w in n for w in words):
            return cz.named(target)
    return None


def _account_by_digits(name, accts):
    """'Checking (…1234)' or 'Visa ...1234' from another app -> the one account here ending in those digits."""
    m = re.search(r"(\d{4})\D*$", name)
    if not m:
        return None
    fits = [a["id"] for a in accts if (a["external_id"] or "").strip()[-4:] == m.group(1) or m.group(1) in a["name"]]
    return fits[0] if len(fits) == 1 else None


def _parse_payload(conn, payload):
    try:
        raw = base64.b64decode(payload.get("content") or "")
    except Exception:
        raise UserError("Couldn't read the uploaded file.")
    saved = {r["signature"]: json.loads(r["mapping"]) for r in
             conn.execute("SELECT * FROM import_mappings WHERE mapping IS NOT NULL")}
    import addons  # it builds on this module
    parsed = importers.parse(payload.get("filename") or "", raw, payload.get("mapping"), saved, addons.bank_layouts(conn))
    if payload.get("flip"):
        for s in parsed["sections"]:
            for r in s["rows"]:
                r["amount"] = -r["amount"]
    return parsed


# File formats that hold the same transactions in different words: a statement PDF and the bank's downloads
# (a Chase card's CSV; Ally's QFX or CSV).
TWIN_FORMATS = {"chase_statement": ("chase_card",), "chase_card": ("chase_statement",),
                "ally_statement": ("ofx", "ally"), "ofx": ("ally_statement",), "ally": ("ally_statement",)}


def _classify(conn, account_id, rows, fmt=None):
    """Mark each row new / duplicate / possible duplicate against what's already in the account.

    "Possible" means the same amount within 3 days under a different description. That's how one purchase looks
    when it arrives in two kinds of file (a CSV and a QFX) or was typed in by hand, so lookalikes that came from
    the same kind of file don't count: a bank describes a transaction the same way every time, and two $5.99
    charges a day apart are just two charges."""
    if not rows:
        return
    dates = [r["date"] for r in rows]
    lo = (dt.date.fromisoformat(min(dates)) - dt.timedelta(days=4)).isoformat()
    hi = (dt.date.fromisoformat(max(dates)) + dt.timedelta(days=4)).isoformat()
    existing = conn.execute("""SELECT t.external_id, t.dedupe_key, t.original_date, t.amount, i.format FROM transactions t
                               LEFT JOIN imports i ON i.id = t.import_id
                               WHERE t.account_id=? AND t.original_date BETWEEN ? AND ?""", (account_id, lo, hi)).fetchall()
    ext_ids = {e["external_id"] for e in existing if e["external_id"]}
    key_counts = Counter(e["dedupe_key"] for e in existing)
    seen, pending = Counter(), []
    for r in rows:
        key = dedupe_key(r["date"], r["amount"], r["description"])
        r["dedupe_key"] = key
        if r.get("external_id") and r["external_id"] in ext_ids:
            r["status"] = "duplicate"
            continue
        seen[key] += 1
        if seen[key] <= key_counts[key]:
            r["status"] = "duplicate"
        else:
            pending.append(r)

    # A bank's statement and its CSV list the same charges, described differently. Pair each charge with one
    # twin of the same amount, closest dates first, so a charge just outside the CSV's range isn't taken
    # for its neighbour. Paired charges are already imported.
    # SimpleFIN words things its own way too, so it's a twin of every kind of file.
    # So do other budgeting apps' exports, which are often the same history you're also importing from the bank.
    twins, used = TWIN_FORMATS.get(fmt, ()) + ("simplefin",) + importers.APP_FORMATS, set()
    if fmt:
        pairs = []
        for n, r in enumerate(pending):
            d = dt.date.fromisoformat(r["date"])
            for j, e in enumerate(existing):
                other = e["format"] and e["format"] != fmt and (fmt == "simplefin" or fmt in importers.APP_FORMATS
                                                                or e["format"] in twins)
                if other and e["amount"] == r["amount"]:
                    gap = abs((dt.date.fromisoformat(e["original_date"]) - d).days)
                    if gap <= 3:
                        pairs.append((gap, n, j))
        paired = set()
        for _, n, j in sorted(pairs):
            if n not in paired and j not in used:
                paired.add(n)
                used.add(j)
                pending[n].update(status="duplicate", twin=True)

    by_amount = defaultdict(list)
    for j, e in enumerate(existing):
        if j not in used and (not fmt or e["format"] != fmt):
            by_amount[e["amount"]].append(dt.date.fromisoformat(e["original_date"]))
    for r in pending:
        if r.get("twin"):
            continue
        if any(abs((dt.date.fromisoformat(r["date"]) - d).days) <= 3 for d in by_amount.get(r["amount"], [])):
            r["status"] = "possible"
        else:
            r["status"] = "new"


def import_preview(conn, payload):
    parsed = _parse_payload(conn, payload)
    accts = accounts(conn)
    acct_ids = {a["id"] for a in accts}
    cz = Categorizer(conn)
    cat_names = {c["id"]: c["name"] for c in categories(conn)}
    chosen = {int(k): int(v) for k, v in (payload.get("accounts") or {}).items() if v}
    account_map = payload.get("account_map") or {}
    category_map = payload.get("category_map") or {}  # a name in the file -> a category id, or "new"
    from_app = parsed.get("format") in importers.APP_FORMATS
    out_sections = []
    for i, s in enumerate(parsed["sections"]):
        account_id, match = (chosen[i], "chosen") if chosen.get(i) else _suggest_account(conn, s, parsed, accts)
        account_id = account_id if account_id in acct_ids else None
        names = sorted({r["account_name"] for r in s["rows"] if r.get("account_name")})
        amap = {}
        if names:
            lower = {a["name"].lower(): a["id"] for a in accts}
            for n in names:
                v = account_map.get(n)
                v = int(v) if str(v or "").isdigit() and int(v) in acct_ids else lower.get(n.lower()) or _account_by_digits(n, accts)
                amap[n] = v or "new"
        by_account = defaultdict(list)
        cmap = {}  # each category name in the file -> {id, how}: same (a category here has the name), guess, chosen, new
        for n in sorted({r["category_name"] for r in s["rows"] if r.get("category_name")}, key=str.lower):
            v = category_map.get(n)
            if v == "new":
                cmap[n] = {"id": None, "how": "new"}
            elif str(v or "").isdigit() and int(v) in cat_names:
                cmap[n] = {"id": int(v), "how": "chosen"}
            elif cz.by_name.get(n.lower()):
                cmap[n] = {"id": cz.by_name[n.lower()], "how": "same"}
            elif from_app and _guess_app_category(cz, n):
                cmap[n] = {"id": _guess_app_category(cz, n), "how": "guess"}
            else:
                cmap[n] = {"id": None, "how": "new"}
        for idx, r in enumerate(s["rows"]):
            r["i"] = idx
            target = amap.get(r.get("account_name")) if names else account_id
            r["target_account_id"] = target if isinstance(target, int) else None
            by_account[r["target_account_id"]].append(r)
            if r.get("category_name"):
                cid = cmap[r["category_name"]]["id"]
                r["category_id"], r["new_category"] = cid, None if cid else r["category_name"]
                rule = cz.rule_for(r["description"] + " " + r.get("payee", ""), target, r.get("amount"))
                r["payee"] = (rule and rule["rename_to"]) or r["payee"]
                r["hidden"] = bool(rule and rule["hide"]) or bool(r.get("excluded"))
                if from_app and rule and rule["category_id"] and not rule["uncategorize"]:
                    r["category_id"], r["new_category"] = rule["category_id"], None  # your rules come first
            else:
                r["category_id"], r["payee"], r["hidden"] = cz.categorize(r, target)
                if not r["category_id"]:
                    # The other side of a transfer you already have (a card payment seen from the bank, say).
                    r["category_id"] = _transfer_partner(conn, r["target_account_id"], r["date"], r["amount"])
                    r["paired"] = bool(r["category_id"])
            r["category"] = cat_names.get(r["category_id"]) or r.get("new_category")
        for target, rs in by_account.items():
            if target:
                _classify(conn, target, rs, parsed.get("format"))
            else:
                for r in rs:
                    r["status"] = "new"
                    r["dedupe_key"] = dedupe_key(r["date"], r["amount"], r["description"])
        counts = Counter(r["status"] for r in s["rows"])
        out_sections.append({
            "index": i, "label": s["label"], "kind": s["kind"], "account_ref": s.get("account_ref"),
            "account_id": account_id, "account_match": match if account_id else None,
            "balance": s.get("balance"), "account_names": amap, "statement": s.get("statement"),
            "covers": s.get("covers"),
            "new_categories": sorted({r["new_category"] for r in s["rows"] if r.get("new_category")}),
            "category_names": {n: dict(v, count=sum(1 for r in s["rows"] if r.get("category_name") == n))
                               for n, v in cmap.items()} if from_app else {},
            "counts": dict(counts),
            "rows": [{k: r.get(k) for k in ("i", "date", "payee", "description", "amount", "category_id", "category",
                                             "status", "account_name", "notes", "hidden", "paired", "twin", "tags")}
                     for r in s["rows"]],
        })
    return {k: parsed.get(k) for k in ("format", "format_label", "needs_mapping", "headers", "sample", "mapping",
                                       "signature", "warnings", "saved", "unknown", "unsure")} | {"sections": out_sections}


def import_commit(conn, payload):
    preview = import_preview(conn, payload)
    idx = int(payload.get("section") or 0)
    if idx >= len(preview["sections"]):
        raise UserError("Nothing to import.")
    sec = preview["sections"][idx]
    parsed_rows = _parse_payload(conn, payload)["sections"][idx]["rows"]
    selected = set(int(i) for i in payload.get("selected") or [])
    multi = bool(sec["account_names"])
    if not multi and not sec["account_id"]:
        raise UserError("Choose which account this file belongs to.")

    # Accounts and categories that the file names but Wealthwright doesn't have yet.
    created_accounts, created_categories = [], []
    amap = dict(sec["account_names"])
    for name, target in amap.items():
        if target == "new":
            typ = _guess_account_type(name)
            # Other apps write the last 4 digits after the name, "Visa (...1234)": keep them as the account number.
            m = re.match(r"^(.*?)\s*\((?:\.\.\.|…|x+|\*+)?\s*(\d{4})\)\s*$", name)
            amap[name] = save_account(conn, {"name": m.group(1) if m and m.group(1) else name, "type": typ,
                                             "external_id": m.group(2) if m else None})
            created_accounts.append(name)
    cat_ids = {}
    for c in categories(conn):
        cat_ids.setdefault(c["name"].lower(), c["id"])
    for name in sec["new_categories"]:
        if name.lower() not in cat_ids:
            cat_ids[name.lower()] = save_category(conn, {"name": name, "kind": _guess_category_kind(name)})
            created_categories.append(name)

    main_account = sec["account_id"] or (next(iter(amap.values())) if amap else None)
    import_id = conn.execute("INSERT INTO imports(account_id, filename, format) VALUES (?,?,?)",
                             (main_account, payload.get("filename"), preview["format"])).lastrowid
    cz = Categorizer(conn)
    added = 0
    for prow in sec["rows"]:
        if prow["i"] not in selected:
            continue
        raw = parsed_rows[prow["i"]]
        account_id = amap.get(raw.get("account_name")) if multi else sec["account_id"]
        cat = prow["category_id"] or (cat_ids.get(prow["category"].lower()) if prow.get("category") else None)
        conn.execute("""INSERT INTO transactions(account_id, date, original_date, payee, original_description, amount,
                        category_id, notes, hidden, external_id, dedupe_key, import_id)
                        VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
                     (account_id, raw["date"], raw["date"], prow["payee"] or raw["description"], raw["description"],
                      raw["amount"], cat, raw.get("notes"), int(bool(prow.get("hidden"))), raw.get("external_id"),
                      dedupe_key(raw["date"], raw["amount"], raw["description"]), import_id))
        tid = conn.execute("SELECT last_insert_rowid()").fetchone()[0]
        rule = cz.rule_for(raw["description"] + " " + raw.get("payee", ""), account_id, raw["amount"])
        tags = list(raw.get("tags") or []) + ([rule["tag"]] if rule and rule["tag"] else [])
        for name in dict.fromkeys(filter(None, map(_tag_name, tags))):
            conn.execute("INSERT OR IGNORE INTO transaction_tags(transaction_id, tag_id) VALUES (?,?)", (tid, _tag_id(conn, name)))
        added += 1
    conn.execute("UPDATE imports SET added=? WHERE id=?", (added, import_id))
    statement = None
    if sec.get("statement") and sec["account_id"]:  # a statement PDF: keep its balances to check the account against
        st = sec["statement"]
        conn.execute("""INSERT INTO statements(account_id, start_date, end_date, opening, closing, source, due_date)
                        VALUES (?,?,?,?,?,?,?)
                        ON CONFLICT(account_id, end_date) DO UPDATE SET start_date=excluded.start_date,
                        opening=excluded.opening, closing=excluded.closing, source=excluded.source,
                        due_date=COALESCE(excluded.due_date, statements.due_date)""",
                     (sec["account_id"], st["start"], st["end"], st["opening"], st["closing"], preview["format"], st.get("due")))
        statement = st

    balance_recorded = None
    if sec["balance"] and sec["account_id"]:
        set_balance(conn, sec["account_id"], sec["balance"]["date"], sec["balance"]["amount"], "import")
        balance_recorded = sec["balance"]
    if sec["account_id"] and sec.get("account_ref"):
        conn.execute("UPDATE accounts SET external_id=? WHERE id=? AND (external_id IS NULL OR external_id='')",
                     (sec["account_ref"], sec["account_id"]))
    note_file(conn, sec, payload, preview["format"])
    sig = preview.get("signature") or preview["format"]
    conn.execute("""INSERT INTO import_mappings(signature, mapping, last_account_id) VALUES (?,?,?)
                    ON CONFLICT(signature) DO UPDATE SET mapping=COALESCE(excluded.mapping, mapping),
                    last_account_id=excluded.last_account_id""",
                 (sig, json.dumps(preview["mapping"]) if preview["format"] == "mapped" else None, sec["account_id"]))
    if not added:  # import history is for undoing transactions; a balance-only file leaves none
        conn.execute("DELETE FROM imports WHERE id=?", (import_id,))
        import_id = None
    conn.commit()
    return {"added": added, "balance": balance_recorded, "created_accounts": created_accounts,
            "created_categories": created_categories, "import_id": import_id, "statement": statement}


def imports(conn):
    return rows(conn.execute("""SELECT i.*, a.name AS account_name,
                                (SELECT COUNT(*) FROM transactions t WHERE t.import_id = i.id) AS remaining
                                FROM imports i LEFT JOIN accounts a ON a.id = i.account_id
                                ORDER BY i.id DESC LIMIT 50"""))


def undo_import(conn, import_id):
    n = conn.execute("DELETE FROM transactions WHERE import_id=?", (import_id,)).rowcount
    # Its account goes back to what's left in it saying how far it reaches.
    conn.execute("DELETE FROM account_checks WHERE how='file' AND account_id=(SELECT account_id FROM imports WHERE id=?)", (import_id,))
    conn.execute("DELETE FROM imports WHERE id=?", (import_id,))
    conn.commit()
    return n


# ---------------------------------------------------------------- reports

def _month_add(month, n):
    y, m = map(int, month.split("-"))
    m += n
    y, m = y + (m - 1) // 12, (m - 1) % 12 + 1
    return f"{y:04d}-{m:02d}"


def _month_end(month):
    nxt = dt.date.fromisoformat(_month_add(month, 1) + "-01")
    return (nxt - dt.timedelta(days=1)).isoformat()


class NetWorth:
    def __init__(self, conn):
        self.accounts = {a["id"]: a for a in conn.execute("SELECT * FROM accounts")}
        self.series = defaultdict(lambda: ([], []))
        for b in conn.execute("SELECT account_id, date, balance FROM balances ORDER BY date"):
            dates, vals = self.series[b["account_id"]]
            dates.append(b["date"]); vals.append(b["balance"])

    def at(self, date):
        assets = liabilities = 0
        for aid, (dates, vals) in self.series.items():
            i = bisect.bisect_right(dates, date) - 1
            if i < 0 or aid not in self.accounts:
                continue
            if self.accounts[aid]["is_liability"]:
                liabilities += vals[i]
            else:
                assets += vals[i]
        return assets, liabilities

    def first_date(self):
        firsts = [d[0] for d, _ in self.series.values() if d]
        return min(firsts) if firsts else None


def _month_lines(conn, start, end):
    """Totals per category of the lines that count (tracked accounts, not hidden) between two dates."""
    return conn.execute("""
        SELECT c.id AS category_id, c.name, c.parent_id, c.kind, SUM(l.amount) AS total, COUNT(*) AS n,
               SUM(CASE WHEN l.amount < 0 THEN l.amount ELSE 0 END) AS outflow,
               SUM(CASE WHEN l.amount > 0 THEN l.amount ELSE 0 END) AS inflow
          FROM lines l JOIN accounts a ON a.id = l.account_id AND a.track_spending = 1
          LEFT JOIN categories c ON c.id = l.category_id
         WHERE l.date BETWEEN ? AND ?
         GROUP BY c.id""", (start, end)).fetchall()


def _summarize(lines):
    income = sum(r["total"] for r in lines if r["kind"] == "income")
    spending = -sum(r["total"] for r in lines if r["kind"] == "expense")
    unc = next((r for r in lines if r["category_id"] is None), None)
    uncategorized = {"count": unc["n"], "outflow": -unc["outflow"], "inflow": unc["inflow"]} if unc else \
        {"count": 0, "outflow": 0, "inflow": 0}
    return income, spending, uncategorized


def dashboard(conn):
    t = dt.date.today()
    month = t.strftime("%Y-%m")
    nw = NetWorth(conn)
    assets, liabilities = nw.at(t.isoformat())
    prev_end = _month_end(_month_add(month, -1))
    pa, pl = nw.at(prev_end)

    series = []
    first = nw.first_date()
    if first:
        m = max(first[:7], _month_add(month, -23))
        while m < month:
            a, l = nw.at(_month_end(m))
            series.append({"date": _month_end(m), "value": a - l})
            m = _month_add(m, 1)
        series.append({"date": t.isoformat(), "value": assets - liabilities})

    tree = Tree(conn, month)
    lines = _month_lines(conn, month + "-01", _month_end(month))
    income, spending, uncategorized = _summarize(lines)
    rolled = defaultdict(int)
    for r in lines:
        if r["kind"] == "expense":
            rolled[tree.top(r["category_id"])] -= r["total"]
    by_category = sorted(({"category_id": k, "name": tree.cats[k]["name"], "amount": v}
                          for k, v in rolled.items() if v > 0), key=lambda x: -x["amount"])

    cashflow = []
    for k in range(11, -1, -1):
        m = _month_add(month, -k)
        inc, sp, _ = _summarize(_month_lines(conn, m + "-01", _month_end(m)))
        cashflow.append({"month": m, "income": inc, "spending": sp})

    owed = -(conn.execute("""SELECT COALESCE(SUM(l.amount),0) FROM lines l JOIN categories c ON c.id=l.category_id
                             WHERE c.kind='reimburse'""").fetchone()[0])
    stale_cutoff = (t - dt.timedelta(days=35)).isoformat()
    stale = [{"id": a["id"], "name": a["name"], "balance_date": a["balance_date"]} for a in accounts(conn)
             if not a["closed"] and (not a["balance_date"] or a["balance_date"] < stale_cutoff)]
    recent = _attach(conn, rows(conn.execute(TXN_SELECT + " ORDER BY t.date DESC, t.id DESC LIMIT 8")))
    return {"month": month, "net_worth": assets - liabilities, "assets": assets, "liabilities": liabilities,
            "nw_change": (assets - liabilities) - (pa - pl) if (pa or pl) else None, "nw_series": series,
            "income": income, "spending": spending, "budget_total": tree.budget_total(),
            "uncategorized": uncategorized, "by_category": by_category, "cashflow": cashflow, "owed": owed,
            "stale": stale, "recent": recent, "returns": len(find_returns(conn))}


def budget(conn, month):
    """One row per income/spending category. A top-level row's actual includes its sub-categories."""
    if not re.fullmatch(r"\d{4}-\d{2}", month or ""):
        month = dt.date.today().strftime("%Y-%m")
    cur = {r["category_id"]: r["total"] for r in _month_lines(conn, month + "-01", _month_end(month))}
    hist = defaultdict(int)
    for k in (1, 2, 3):
        m = _month_add(month, -k)
        for r in _month_lines(conn, m + "-01", _month_end(m)):
            hist[r["category_id"]] += r["total"]
    tree = Tree(conn, month)
    out = []

    def counted(cid):
        """What a category counts toward the month's budget: a savings bucket counts what goes into it."""
        k = tree.cats[cid]
        if k["fund"]:
            return k["budget"] or 0
        return (-1 if k["kind"] == "expense" else 1) * cur.get(cid, 0)

    for c in tree.cats.values():
        if c["kind"] not in ("expense", "income"):
            continue
        sign = -1 if c["kind"] == "expense" else 1
        fam = [c["id"]] if c["parent_id"] else tree.family(c["id"])
        fund = fund_status(conn, tree, c["id"], month) if c["fund"] else None
        out.append({"category_id": c["id"], "name": c["name"], "parent_id": c["parent_id"], "kind": c["kind"],
                    "fund": fund, "counted": counted(c["id"]) if c["fund"] or c["parent_id"] else sum(counted(i) for i in fam),
                    "budget": c["budget"], "has_children": bool(tree.children.get(c["id"])),
                    "seasonal": bool(c["seasonal"]), "fixed_budget": c["fixed_budget"],
                    "actual": sign * sum(cur.get(i, 0) for i in fam), "own_actual": sign * cur.get(c["id"], 0),
                    "avg3": round(sign * sum(hist[i] for i in fam) / 3)})
    _, _, uncategorized = _summarize(_month_lines(conn, month + "-01", _month_end(month)))
    return {"month": month, "rows": out, "uncategorized": uncategorized}


def compare(conn, months):
    """Spending and income per category for each month, side by side, in the order given."""
    months = [m for m in months if re.fullmatch(r"\d{4}-\d{2}", m)][:25]
    if not months:
        raise UserError("Pick at least one month to compare.")
    per = [budget(conn, m) for m in months]
    out = []
    for r in per[0]["rows"]:
        cid = r["category_id"]
        # Budget view, like the Budget page: a savings bucket counts what goes into it each month.
        vals = [next(x["counted"] for x in p["rows"] if x["category_id"] == cid) for p in per]
        out.append({k: r[k] for k in ("category_id", "name", "parent_id", "kind", "budget", "has_children")} | {"values": vals})

    def total(kind):
        return [sum(x["counted"] for x in p["rows"] if x["kind"] == kind and not x["parent_id"]) for p in per]

    return {"months": months, "rows": out, "spending": total("expense"), "income": total("income"),
            "uncategorized": [p["uncategorized"]["count"] for p in per], "budget_total": Tree(conn, months[0]).budget_total()}


def trends(conn, months=12):
    """Spending per category per month: top-level rows (with their sub-categories added in) and sub-category rows.

    Totals use the budget view, like the bottom line should: a savings bucket counts what was set aside in it that
    month (`into_buckets`), not what was spent from it, so bucket categories aren't spending rows. What was pulled
    from each bucket is in `buckets`, for the trend. Savings categories aren't spending either: they're the
    `savings` line (a savings bucket's set-aside goes there too). `spending` = spending rows + into_buckets."""
    month = dt.date.today().strftime("%Y-%m")
    ms = [_month_add(month, -k) for k in range(months - 1, -1, -1)]
    n = len(ms)
    tree = Tree(conn)
    sav = savings_ids(conn)
    funds = [c for c in tree.cats.values() if c["fund"] and c["kind"] == "expense"]
    bucket_of = {k: f["id"] for f in funds for k in ([f["id"]] if f["parent_id"] else tree.family(f["id"]))}
    own = defaultdict(lambda: [0] * n)
    pulled = defaultdict(lambda: [0] * n)
    income, spending, savings, into_buckets = [0] * n, [0] * n, [0] * n, [0] * n
    for j, m in enumerate(ms):
        lines = _month_lines(conn, m + "-01", _month_end(m))
        income[j], _, _ = _summarize(lines)
        for r in lines:
            if r["kind"] != "expense":
                continue
            cid = r["category_id"]
            if cid in bucket_of:
                pulled[bucket_of[cid]][j] -= r["total"]
            elif cid in sav:
                savings[j] -= r["total"]
            else:
                own[cid][j] = -r["total"]
                spending[j] -= r["total"]
        for f in funds:
            put = fund_put(conn, f, m)
            if f["id"] in sav:
                savings[j] += put
            else:
                into_buckets[j] += put
        spending[j] += into_buckets[j]

    def row(cid, name, vals, parent_id, is_parent):
        full = vals[:-1]  # the current month isn't finished; leave it out of the average
        return {"category_id": cid, "name": name, "parent_id": parent_id, "is_parent": is_parent, "values": vals,
                "total": sum(vals), "avg": round(sum(full) / len(full)) if full else 0}

    skip = sav | set(bucket_of)
    out = []
    for c in tree.cats.values():
        if c["kind"] != "expense" or c["parent_id"] or c["id"] in skip:
            continue
        kids = [k for k in tree.children.get(c["id"], []) if any(own[k]) and k not in skip]
        mine = own[c["id"]] if c["id"] in own else [0] * n
        if not kids and not any(mine):
            continue
        total = [sum(own[k][j] for k in kids) + mine[j] for j in range(n)]
        out.append(row(c["id"], c["name"], total, None, True))
        if kids:
            if any(mine):
                out.append(row(c["id"], f"{c['name']} (general)", mine, c["id"], False))
            out += [row(k, tree.cats[k]["name"], own[k], c["id"], False) for k in kids]
    buckets = [row(f["id"], f["name"], pulled[f["id"]], None, False) for f in funds]
    return {"months": ms, "rows": out, "income": income, "spending": spending, "savings": savings,
            "has_savings": bool(sav), "into_buckets": into_buckets, "buckets": buckets}


def export_csv(conn, q=None):
    """Every transaction as CSV, one row per split line; with q, only what the Transactions page's filters pick (with a
    tag, only the lines that have it)."""
    where, params, _, _ = _txn_filters(conn, q or {})
    for tag in _id_list((q or {}).get("tag")):
        where.append(f"(SELECT id FROM tags WHERE name = ? COLLATE NOCASE) IN {line_tags('t.id', 's.id')}"); params.append(tag)
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["date", "bank_date", "account", "payee", "bank_description", "category", "parent_category",
                "amount", "split", "hidden", "notes", "tags"])
    for r in conn.execute(f"""
        SELECT t.date, t.original_date, a.name AS account, t.payee, t.original_description, c.name AS category,
               p.name AS parent, COALESCE(s.amount, t.amount) AS amount,
               CASE WHEN s.id IS NULL THEN '' ELSE 'yes' END AS split, MAX(t.hidden, COALESCE(s.hidden, 0)) AS hidden,
               COALESCE(s.memo, t.notes) AS notes,
               (SELECT group_concat(g.name, ', ') FROM tags g WHERE g.id IN {line_tags('t.id', 's.id')}) AS tags
          FROM transactions t JOIN accounts a ON a.id = t.account_id
          LEFT JOIN splits s ON s.transaction_id = t.id
          LEFT JOIN categories c ON c.id = COALESCE(s.category_id, CASE WHEN s.id IS NULL THEN t.category_id END)
          LEFT JOIN categories p ON p.id = c.parent_id
         {"WHERE " + " AND ".join(where) if where else ""}
         ORDER BY t.date, t.id, s.id""", params):
        w.writerow([r["date"], r["original_date"], r["account"], r["payee"], r["original_description"],
                    r["category"] or "", r["parent"] or "", f"{r['amount'] / 100:.2f}", r["split"],
                    "yes" if r["hidden"] else "", r["notes"] or "", r["tags"] or ""])
    return buf.getvalue()


# ---------------------------------------------------------------- settings

SETTING_KEYS = ("report_to", "watch_enabled", "watch_folder",
                "household",                           # shown at the top of the report and in the sidebar
                "dashboard_layout", "report_layout",   # what's shown, in order (addons.layout)
                "report_voice",                        # "we" (a household) or "i" (one person)
                "ai_access", "setup_done",
                "report_choice",                       # the setup guide's answer: "auto", "self" or "no"
                "simplefin_on", "simplefin_last", "simplefin_note", "simplefin_calls",
                # Set by mailer.py, not by the page directly.
                "report_from", "mail_method", "report_last_sent", "auto_send", "auto_send_day", "auto_send_last_run", "auto_send_claim", "report_wait",
                "report_details",                      # "1": the transactions go with the report (a PDF, and tap-to-open in Gmail)
                "auto_from",
                "progress_days", "progress_last_sent",
                # updates.py
                "update_check", "update_auto", "update_checked", "update_latest", "seen_version",
                # insights.py: the Review page's two limits, and the forecast's account and warning level
                "review_large", "review_times", "forecast_account", "forecast_floor")


def get_settings(conn):
    return {r["key"]: r["value"] for r in conn.execute("SELECT key, value FROM settings")}


def setup_status(conn):
    """How far a new user has got, for the setup guide: worked out from what's in the database, so nothing to keep in step."""
    s = get_settings(conn)

    def n(sql):
        return conn.execute(sql).fetchone()[0]
    txns = n("SELECT COUNT(*) FROM transactions")
    loose = """FROM transactions t JOIN accounts a ON a.id = t.account_id AND a.track_spending = 1
               WHERE t.category_id IS NULL AND t.hidden = 0 AND NOT EXISTS (SELECT 1 FROM splits s WHERE s.transaction_id = t.id)"""
    shops = rows(conn.execute(f"""SELECT t.payee, MAX(t.original_description) AS description, COUNT(*) AS count, SUM(t.amount) AS total
                                  {loose} GROUP BY t.payee ORDER BY COUNT(*) DESC, ABS(SUM(t.amount)) DESC LIMIT 12"""))
    return {"done": s.get("setup_done") == "1", "household": s.get("household") or "", "voice": s.get("report_voice") or "",
            "report_to": s.get("report_to") or "", "report_choice": s.get("report_choice") or "",
            "auto_send": s.get("auto_send") == "1",
            "rules": sum(1 for r in conn.execute("SELECT match_text FROM rules") if r["match_text"] not in {t for t, _ in DEFAULT_RULES}),
            "accounts": n("SELECT COUNT(*) FROM accounts WHERE closed = 0"),
            "spending_accounts": n("SELECT COUNT(*) FROM accounts WHERE closed = 0 AND track_spending = 1"),
            "balances": n("SELECT COUNT(DISTINCT account_id) FROM balances"), "transactions": txns,
            "uncategorized": n(f"SELECT COUNT(*) {loose}"), "shops": shops,
            "budgets": n("SELECT COUNT(*) FROM categories WHERE kind = 'expense' AND (budget IS NOT NULL OR fund = 1 OR seasonal = 1)")}


def save_settings(conn, data):
    for k in SETTING_KEYS:
        if k in data:
            conn.execute("""INSERT INTO settings(key, value) VALUES (?,?)
                            ON CONFLICT(key) DO UPDATE SET value=excluded.value""", (k, (data[k] or "").strip()))
    conn.commit()
    return get_settings(conn)
