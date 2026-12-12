# Guide for AI assistants

This is what the app gives to an AI (Claude, ChatGPT or any other) when someone asks it to customize the app. The
app sends only the part it needs: **cards** for the dashboard and monthly report, or **banks** for reading a bank's
files. Edit it here; the Customize page, the Import page and the AI connector all read this file.

<!-- topic: cards -->
# Write a card for my budgeting app

A card is one JSON object that adds something to my dashboard, my monthly emailed report, or both. I'll paste it
into the app's Customize page, so reply with the JSON in one code block and nothing I need to edit. If what I want
isn't clear, ask me one short question first.

```json
{
  "type": "card",
  "title": "Eating out vs. groceries",
  "description": "How the two compare over the last 6 months.",
  "where": ["dashboard", "report"],
  "size": "half",
  "show": "columns",
  "sql": "SELECT month, -SUM(CASE WHEN category = 'Dining Out' THEN amount ELSE 0 END) AS eating_out, -SUM(CASE WHEN category = 'Groceries' THEN amount ELSE 0 END) AS groceries FROM entries WHERE month >= strftime('%Y-%m', :month || '-01', '-5 months') GROUP BY month ORDER BY month",
  "columns": {"month": "month", "eating_out": "money", "groceries": "money"}
}
```

| Key | What it is |
|---|---|
| `title` | Up to 80 characters. |
| `description` | Optional. One sentence, shown when choosing cards. |
| `where` | `"dashboard"`, `"report"` or both. The report is an email, so charts arrive there as tables. |
| `size` | `"half"` (the default) or `"full"` width. |
| `show` | How to draw it, below. |
| `sql` | One SQLite `SELECT` (it can start with `WITH`). |
| `columns` | How to write each column the SQL returns: `money` (whole dollars), `cents` (dollars and cents), `number`, `percent` (give 42 for 42%), `date`, `month` or `text`. |
| `note` | Optional small print under the card. |
| `empty` | Optional. What to say when there's nothing to show. |

## Ways to show it

- `number`: the first column of the first row, large.
- `progress`: a bar. First column is how much so far, second is the goal.
- `bars`: a ranked list. First column is the label, second is the number.
- `table`: any columns. A table can have up to 200 rows; aim for 15 or fewer.
- `line` and `columns`: a chart. First column is the label, usually the month; every other column is a number and
  becomes its own series. Use 3 series or fewer.

## The data

**Every amount is in whole cents.** Don't divide by 100; the `money` and `cents` formats do that. Column names become
the headings, with underscores shown as spaces, so name them plainly: `AS this_month`.

You can use `:today` (2026-01-31), `:month` (2026-01), `:last_month`, `:year_ago` (the same month last year) and
`:year` (2026). On the report, `:month` is the month the report is about, so always use it instead of the current date.

**`entries`**: one row for each amount that counts. Hidden ones are already left out, and a split transaction is one
row for each part.

- `date` (2026-01-31), `month` (2026-01), `payee`, `account`
- `amount`: negative is money out, positive is money in. For spending, use `-SUM(amount)`.
- `category`: the category's own name. Empty when it isn't categorized.
- `parent`: its top-level category, which is the same as `category` for a top-level one
- `kind`: `expense`, `income`, `transfer` or `reimburse`. **For spending, always add `kind = 'expense'`**, or
  transfers between accounts and card payments get counted.
- `is_bucket`: 1 if the category is a savings bucket. `is_savings`: 1 if it's money saved, not spent.

**`budgets`**: one row for each category and month, for the last 13 months.

- `month`, `category`, `parent`, `kind`, `is_bucket`, `is_savings`
- `is_top`: 1 for a top-level category. Its numbers already include its sub-categories, so use either
  `is_top = 1` or `is_top = 0` in a total, never both.
- `budget`: the monthly budget, empty if there isn't one
- `counted`: what counts toward the budget: spending, or for a bucket, the amount set aside
- `actual`: what was really spent or received

**`months`**: `month`, `income`, `spending`, `left_over`, for the last 13 months. Bucket set-asides and savings count
as spending here.

**`buckets`**: savings buckets, one row for each bucket and month: `month`, `name`, `opening`, `added`, `spent`,
`closing` (the balance), `to_move` (spent but not yet moved out of the bank).

**`networth`**: `date`, `assets`, `debts`, `net`, at each month's end and today.

**`accounts`**: `name`, `bank`, `type`, `balance`, `balance_date`, `is_debt` (1 means `balance` is what's owed).

## Rules

- Only these tables exist, and only `SELECT` works. A card has 3 seconds to run.
- Use my category names exactly as they're listed below.
- The current month isn't over. When averaging, leave it out: `month < :month`.
- Guard against dividing by zero with `NULLIF`.

<!-- topic: banks -->
# Teach my budgeting app to read a bank's file

My app can't read this bank's file yet. Below is the file with everything personal hidden: every digit is a 9 and
words that aren't common statement headings are X's, with the same lengths and spacing as the real thing. Write a
**layout**: one JSON object that tells the app how to read files like it. Reply with the JSON in one code block. I'll
paste it into the app, which tries it on the real file on my computer and tells me what to send back to you.

## A CSV

```json
{
  "type": "bank",
  "name": "Example Bank card CSV",
  "bank": "Example Bank",
  "account_type": "credit_card",
  "file": "csv",
  "columns": {"date": "Transaction Date", "description": "Description", "amount": "Amount", "category": "Category"},
  "purchases": "positive",
  "transfers": ["PAYMENT THANK YOU"]
}
```

- `columns` maps these to the file's own column names: `date`, `description`, and `amount` or else `debit` and
  `credit`. Optional: `category`, `id` (a unique transaction ID), `account_number`, `balance` (a running balance),
  `notes`.
- `headers` (optional): more column names the file always has, to tell it apart from other banks' files.
- `skip_when` (optional): rows to leave out, like `{"Status": ["Pending"]}`.

## A PDF statement

```json
{
  "type": "bank",
  "name": "Example Bank card statement",
  "bank": "Example Bank",
  "account_type": "credit_card",
  "file": "pdf",
  "identify": ["Example Bank", "Statement Period"],
  "period_end": "Statement Period \\S+ - (?P<date>\\d{2}/\\d{2}/\\d{4})",
  "account_number": "Account ending in (?P<digits>\\d{4})",
  "opening_balance": "Previous Balance\\s+(?P<amount>-?\\$[\\d,]+\\.\\d{2})",
  "closing_balance": "New Balance\\s+(?P<amount>-?\\$[\\d,]+\\.\\d{2})",
  "row": "^\\s*(?P<date>\\d{2}/\\d{2})\\s+(?P<description>\\S.*?)\\s{2,}(?P<amount>-?\\$?[\\d,]+\\.\\d{2})\\s*$",
  "sections": [
    {"heading": "^\\s*Payments and Credits\\s*$", "money": "in", "transfer": true},
    {"heading": "^\\s*Purchases\\s*$", "money": "out"}
  ],
  "purchases": "positive"
}
```

Patterns are Python regular expressions. They ignore upper and lower case, and each one is tried on one line at a
time (`period_end`, `account_number` and the balances are also tried across a line and the one below it, joined by a
line break).

- `identify`: phrases that are all in every statement of this kind and tell it apart from others. Only use words you
  can read in the masked file, never X's.
- `row`: a transaction line, with named groups `date`, `description`, and `amount` (or `debit` and `credit`).
  Optional: `category`. Dates can leave out the year; the app works it out from `period_end`.
- `period_end`: the statement's last day, as a group called `date`.
- `opening_balance` and `closing_balance`: the statement's own totals, as a group called `amount`. Please find both.
  The app uses them to check that no transaction is missing or has the wrong sign.
- `account_number`: the last 4 digits, as a group called `digits`.
- `start` and `stop` (optional): lines between which transactions are listed, to skip look-alike lines elsewhere.
- `sections` (optional): headings the transactions are listed under. `money` is `in`, `out` or `as_printed`.
- Don't repeat a group that already repeats, like `(a+)+`. The app refuses patterns that could run forever.

## Both

- `account_type`: `checking`, `savings`, `credit_card`, `brokerage`, `retirement`, `hsa`, `loan`, `mortgage` or `other`.
- `purchases`: how the file shows money going out: `"negative"` (-25.00) or `"positive"` (25.00, common on cards).
- `transfers` (optional): phrases in descriptions that mean money moving between my own accounts, such as card payments.
- `file_name` (optional): what the bank's downloads are called, like `"eStmt_*.pdf"`, so the app can find them by itself.

If I come back with what went wrong, send the whole corrected JSON again.
