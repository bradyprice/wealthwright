# Wealthwright

Your money, on your own computer: net worth, spending, budgets, trends, and a monthly report you can email. No account, no subscription, no bank passwords. Your data is one file that stays with you.

![The dashboard, with a made-up family's money](docs/images/dashboard.png)

## Install it

**Windows 10 or 11:** run `Wealthwright-Setup-X.Y.Z.exe` from this project's Releases page. It includes everything it needs and never asks for an administrator. Windows may say "Windows protected your PC", because the installer isn't signed yet: click **More info → Run anyway**. Then open **Wealthwright** from the Start menu. It opens in your browser; click **Quit** in its bottom left corner when you're done.

**Updates come by themselves.** Once a day Wealthwright looks for a new version. When there is one, it downloads it in the background and installs it the next time you quit or open Wealthwright, or right away if you click **Update now** in the bottom left corner. Afterwards, a window shows what's new. Turn either part off under **Settings → Updates**. Version 0.9.2 and earlier don't do this: run the newer installer once yourself. Your data is in `%LOCALAPPDATA%\Wealthwright`, and updating or uninstalling never touches it.

**Want a look first?** Open **Wealthwright demo** from the Start menu.

**From the source code:** with Python 3.10 or newer, double-click **Start Wealthwright.cmd** or run `python app.py`. There's nothing else to install. Data then lives in the `data` folder next to the app. It's made for Windows. It may run on a Mac or Linux, but that's untested, and emailing the report and SimpleFIN need Windows.

### Current limits

- **Windows only.** There's no Mac version yet. One is planned for later.
- **The installer isn't signed.** That's why Windows warns you before running it. Signing is planned for later too. Until then, only run an installer you got from this project's Releases page; each release lists its SHA-256 so you can check the file.

### Where your data lives

To keep the data file somewhere else, such as a personal cloud folder:

```powershell
python app.py --db "D:\Personal\Wealthwright\finance.db"
```

Run Wealthwright on one computer at a time when the file is synced.

### Backups

Wealthwright copies your data every day while it's open, keeps the last 30 days, and makes an extra copy before a new version first opens your data. Those copies are on the same computer, so also pick a second folder under **Settings → Your data**: a personal cloud folder, or another drive. It offers your personal OneDrive, Google Drive or Dropbox if it finds one. The second folder also gets a `finance-latest.db`, refreshed every half hour while you're making changes and when you quit.

**To go back to a backup:** quit Wealthwright, copy the backup you want into the data folder, and rename it to `finance.db`, replacing the one there. On a new computer, install Wealthwright, open it once, quit, and do the same with `finance-latest.db`.

### What leaves your computer

Your data stays put unless you turn something on. There are no analytics, and no servers of ours. These are the only things that use the internet:

| What | When | What it sends |
|---|---|---|
| Chart.js, the code that draws the charts | When the page opens | Nothing about your money. It comes from cdnjs, and your browser refuses it unless it's the exact file expected. |
| The emailed report | If you connect Gmail | The report, from your Gmail to the people you choose, with your transactions for the month if you tick that |
| SimpleFIN | If you pay for it and connect it | Your access key, to fetch your transactions |
| An AI app | If you copy something into one or turn on the connector | What you copy, or what the access level you choose allows |
| Looking for new versions | Once a day while it's open, unless you turn it off | A question to GitHub, where Wealthwright is published, for the newest version number; then the installer, if there's a newer one. GitHub sees your IP address, never anything about your money. |

## First-time setup (about 20 minutes)

The first time you open Wealthwright, a guide walks you through it: your accounts, your transactions (and teaching it a bank it doesn't know), sorting your usual shops, rules, budgets from what you really spend, whether you want the report emailed automatically, and what the dashboard shows. Skip any step and come back later; the dashboard shows what's left until you finish or hide it. Open it again any time from **Settings → Open the setup guide**.

Tip: on an account's **History** you can paste past month-end balances (`2025-10-31, 12500.00`, one per line), so the net worth chart starts with some history.

## Show it to someone

Open **Wealthwright demo** from the Start menu (or **Start demo.cmd**, or `python app.py --demo`). It opens the same app with two years of a made-up family's money, on its own address, and says "Demo: made-up data" in the corner. It's rebuilt every time it starts, so try anything. It can't reach your data, your Downloads folder, your Gmail or your banks.

## Finding your way around

The sidebar is grouped by when you'd use each page: **Every week** (Dashboard, Import, Transactions, Accounts, Checklist), **Planning** (Budget, Recurring), **Looking back** (Reports) and **Setup** (Rules & categories, Customize, Settings). **Go to…** at the top, or **Ctrl+K** from anywhere, lists every page with what it's for and a suggested routine; type to find one ("bills", "taxes") and press Enter. It also does things: type "balances" for **Update balances**.

## Monthly routine (about 10 minutes)

1. Open Wealthwright, go to **Import**, and expand **Downloads**. It lists every account, marks the ones that are due (nothing says they're complete for the last week, however recently you imported a file), and links to each site. A Venmo statement counts to the end of its month, or to the day you downloaded it. Other files count to their newest transaction or balance, so if an account's site has nothing new to download, click **Nothing new** and it's up to date for a week.
2. On each site, download the month's activity: QFX/OFX (Quicken) where offered, the statement CSV for Venmo, and the **Positions** CSV for Fidelity. You don't need to do anything with the files.
3. Switch back to Wealthwright. Files in your Downloads folder import themselves (see below).
4. **Update balances** for accounts without files, such as a 401(k) or a 529: from the checklist item, **Go to…**, Accounts or the Dashboard. Balances over a week old come first; ones updated lately (usually by an import) are folded away. **Open site** beside an account goes to the link you saved for it with **Set link** on Import, or in its **Edit** window on Accounts.
5. Categorize anything left over, marking anything that repeats as recurring (⋯ → **Repeats…**), then check Budget. Ones that are already recurring show **↻ Monthly** (or however often) under the payee, so there's nothing to mark; click it to change how often, or to say it isn't recurring.
6. **Budget → Email report…** to send the month's report (see below).

## Recurring

**Recurring** is worked out from your last two years of transactions each time you open it, with nothing to set up. It has two tabs.

**Bills & subscriptions** is everything you pay for regularly, on any account or card: monthly bills, subscriptions, and charges that come once or twice a year (a membership, a car registration). It's sorted by what each one costs a year, most expensive first, with the totals a month and a year above, so you can decide what's worth keeping.

- Click a row to see its past charges. A price rise shows as **Up $2.00**.
- **Your share…** is for a bill you split with someone: say what part is yours, as a percentage or a fixed amount. The totals then count only your part. Cash flow still shows the whole charge, since that's what leaves the account.
- Two fixed amounts paid to the same place each month (two contributions to one plan, say) show as two bills, each with its own date. A month you paid them together counts for both.
- **Change…** under an amount sets what a bill is from now on, when its past charges varied or the price just changed. Both tabs use it until the charges settle on a different amount. On Cash flow it's **Change amount…**, which works for paychecks too.
- **Not recurring** takes something off both tabs; it's listed at the bottom to put back. Something missing? Open the transaction's details (⋯) and choose **Repeats…**.

**Cash flow** is for keeping your checking account from running low. It shows one account (pick which, if you have more than one) over the next 30, 60 or 90 days: a chart of where its balance is heading, and each paycheck, bill, transfer and card payment coming in or going out, with the balance after each.

- It starts from the account's latest balance. Bills that vary, like power and water, use the same month last year.
- Card charges don't come out of checking one at a time: they arrive as the card payment. So a subscription on a card is in its card's payment.

**Giving a percent of income?** If a checklist item works out an amount (say 10% for tithing), Cash flow takes it out too: what's to give now goes out tomorrow, until that payment shows up in your files, and then the same percent the day after each paycheck. It appears on the account you last gave from, and past giving is left out of the daily average so it isn't counted twice.

**Credit cards** on the Cash flow tab assumes you pay each card in full. Each statement is what was charged while it was open, due on its due date, less anything you've already paid, including extra payments made before it closes (as long as the card's balance is up to date). Once a due date has passed, that statement counts as paid. Wealthwright guesses the due date from the day you pay every month; **Dates…** sets it exactly. The amount is exact when the statement itself is in Wealthwright; otherwise it's worked out from your transactions and says "about". **Amount due…** lets you type what the card's website says is left to pay: it's used for that statement only, and payments after that day come off it. For each card it shows the last statement (paid, or what's still to pay) and the one that's open now: what's been charged so far and about what it will come to, counting the card's bills and its usual spending until it closes.

- Each card needs the day its statement closes, the day its payment is due, and the account that pays it. Wealthwright guesses them from Chase and Discover statement PDFs (they print both) or from when you've paid the card; a guess is marked **Guessed**. Check or set them with **Dates…**, or from the card's **Edit** window on Accounts.
- A payment that's due but not in yet is expected the next day, for up to 10 days, in case the file just hasn't come in.
- Set **Warn me below** to the least you like to keep there; the lowest point and any balance under it turn red.

## Review

**Review**, on Transactions (its button, or the Dashboard notice), keeps charges from the last 60 days worth a second look until you've seen them: large ones (over $500, or 3 times what's usual at that shop; change both at the top), new subscriptions, and recurring charges whose price changed. For a large charge that keeps coming back, **It's recurring…** stops it coming up: pick how often it comes and it joins Recurring and Cash flow, or pick no set schedule and that payee just isn't flagged again unless a charge is far bigger (3 times this one, or whatever you've set at the top). Those payees are listed under **Expected, so not flagged**, where you can undo it. **Looks fine** moves one to Reviewed; **Move back** returns it. The Transactions badge in the sidebar counts these and returns still to review. Nothing is emailed.

## Tags

Tags are labels that cut across categories: a trip, a project, Tax-deductible, HSA. A transaction can have several.

- Add them in a transaction's details (⋯), or select several and use **Add tag** at the bottom.
- To tag only part of a transaction, split it (✂) and click the tag on that line. Only that line's amount counts for the tag, everywhere: the list's totals, Reports, For taxes and the CSV. The list shows how much it covers, like **HSA · $30.00**. A tag on the whole transaction covers every line.
- A rule can add a tag too: "ROSEWOOD NURSERY → Home & Garden, tag Deck project".
- Click a tag, or one of the tag buttons above the list, to see only those. **Save as CSV** saves whatever the filters show, tags and notes included.

## Reports

**Reports** covers any stretch of time: this year, last year, the last 12 months, or your own dates. It shows money in, spent, saved and invested, and left over (each beside the same number of days just before); a chart of where the money went; spending by category with a monthly average and its share; income; a **For taxes** list (your Giving category and tags such as Tax-deductible or HSA); and totals by tag. Every line opens its transactions, and so does each band of the chart. Savings buckets count the way your budget does: what you set aside in them goes out as **Into buckets** (a part month gets its share of days), and what you spent from them comes in as **From buckets** beside your income, since it was set aside before, so **Left over** matches Left to invest. **Save as CSV** or **Print or save as PDF**.

**Spending over time**, also on Reports, is every month you have, with a 12-month average line and a row per year (spent a month, the change from the year before, and spending as a share of money in), so spending that creeps up over the years shows. Slice it however you like: pick categories, accounts or tags (only those, or all except them), switch between **Spent** and **Money in**, show months, quarters or years, and start from any year. Picking only spending categories leaves money in whole, so the share-of-money-in column still means something. Click a bar to see its report. If an account's transactions start later than the others, the months before are drawn paler and left out of the comparisons, since they're missing that account's spending; importing its older history fills them in.

Spending here is what was actually spent, including from savings buckets, and savings categories show as Saved and invested.

**Reports → Net worth** shows every balance you have on record over time. Pick accounts, or kinds of account, to see only those or leave them out; show net worth, assets or debts; one line or split by type; at every update, or by week, month, quarter or year; all time, the last few months or since a year. **What changed** under it lists each account at the start, today, and the difference; click one to see only that. Before every main account has a balance, the line is dashed, because part of the picture is missing: **Fill in past balances…** takes what old statements say, a day at a time (one a year is enough). Homes, investments and loans are drawn as a straight line between balances more than six weeks apart. The last list has every point on the chart, newest first, with which accounts moved it. **Save as CSV** has every account's balance at each update, week or month's end, whichever the chart shows.

## Statement checks

On **Accounts**, **Statement checks** compares each statement with Wealthwright's own transactions for the same days: the starting balance plus every transaction should come to the statement's ending balance. When it doesn't, it says by how much and which days look empty (a download that missed a week, say), with a link to import them.

Chase, Discover and Ally statement PDFs fill this in when you import them. For any other account, click **Check a statement…** and type the dates and the two balances from the statement (for a card, what was owed). The next one starts where the last one ended.

## Moving from another app

On **Import**, open **Moving from another app?** and pick where your history is now for the steps. Files from **Monarch**, **YNAB** (the plan export zip, or its register CSV), **Quicken** (QIF), **Mint**, **Copilot** and **Empower** are read as they are; Simplifi and anything else work as a CSV whose columns you pick once.

- Accounts are matched by name or by their last 4 digits; others become new accounts.
- Each of the file's categories shows what it becomes here: the same name, a best guess to check, or a new category. Change any of them before importing.
- Your rules run first. Tags and notes come along.
- Charges already in from your own bank files are skipped, so overlapping history is fine. Undo the whole import from **Recent imports** if it isn't right.

## Automatic import

Once you turn it on (in the setup guide, or on Import), Wealthwright watches your Downloads folder whenever it's open. It looks when the app starts and again every time you switch back to its tab, so the usual flow is: download in another tab, come back, done. A pop-up says what came in.

- A file imports by itself only when Wealthwright is **sure** which account it belongs to: an account number in the file (QFX/OFX, the Amex CSV, the Fidelity Positions file), the last 4 digits in a Chase file name, the @username at the top of a Venmo statement, or your only account at that bank (Venmo, or Ally when you only have one Ally account). It also has to have nothing that looks like a possible duplicate: the same amount within 3 days as a transaction you typed in by hand or imported from a different kind of file (a CSV after a QFX, say). Lookalikes from the same kind of file are just separate purchases, so two $5.99 charges a day apart don't stop it.
- Anything else waits under **Automatic import** on the Import page with a **Review** button. That's usually the first file from each account, and CSVs with no account number in them, like Ally's. Once you've imported an account's first file, Wealthwright remembers its number, so later files from it import themselves.
- Where a bank offers **QFX**, choose it over CSV: it carries the account number, so it can import on its own.
- Only bank files Wealthwright recognizes are picked up. Anything else in the folder is ignored. Files are never moved, changed or deleted, and each one is handled once. Only files from the last 60 days are considered.
- Change the folder or switch this off in the same panel. Every automatic import shows under **Recent imports** with an **Undo**.
- **"Set link"** in the checklist saves the exact page where each bank lets you download activity, so next time it's one click away.

### Automatic bank sync (optional, paid)

If you'd rather not download files, [SimpleFIN Bridge](https://beta-bridge.simplefin.org) is a separate service (about $15 a year, paid to them) that fetches balances and transactions from most US banks. It can read them but can't move money, and Wealthwright never sees a bank password. On **Import → Automatic bank sync**, paste the setup token from their site, match each account, and click **Save and sync**. After that Wealthwright syncs when you open it, at most every 8 hours, and before an automatic report goes out. Anything that might already be in from a file waits for your look. The first sync goes back about 3 months; for older history, import files. The access key is kept in Windows Credential Manager, not in Wealthwright's data file.

### Teach it a bank it doesn't know

Any CSV works through the column mapper. For another bank's PDF statement, or an odd CSV, use **Teach it another bank's files** in the setup guide or on Import, or click **Teach it this bank** on a file you've dropped in. Wealthwright makes a copy with every digit turned into a 9 and names, shops and other words into X's, all on your computer. Look it over, copy it into Claude, ChatGPT or any other AI, and paste the answer back. Wealthwright tries it on the real file, checks the transactions against the statement's own balances, and shows you what it found before you keep it. If a bank changes its files later, do the same again. If something's wrong, **copy what to tell your AI** has no real numbers or names in it either.

## Customize

![Choosing what the dashboard and report show](docs/images/customize.png)

**Customize** picks what the dashboard and the emailed report show, and in what order. Wealthwright comes with extra cards to switch on, such as your most-used shops, regular charges, what's over budget, savings rate and debts over time.

**Make your own with AI:** say what you'd like to see, copy the instructions into any AI, and paste its answer back. You see the card with your numbers before adding it. The instructions hold your category names and nothing else about you. Cards are small text files that can only read numbers to show them: they can't run programs, change your data or reach the internet. Share yours with **Copy to share**. They're kept in an `addons` folder next to your data file, so updating Wealthwright never touches them.

**Connect your AI app:** an AI app on your computer, such as Claude, can suggest budgets, categories, buckets, rules and cards directly. It's off until you turn it on, you choose how much it sees (names only, totals, or everything), and nothing changes until you approve it at the top of the Customize page. Whatever it sees goes to the company that runs your AI, under your own account with them.

## Categories and budgets

Categories have two levels: a top-level category (Food) and its sub-categories (Groceries, Dining Out). You can put a transaction in either.

- Add, rename, move or delete categories on **Rules & categories**. "+ Sub-category" adds one under a parent. The dropdown in the second column moves a sub-category to another parent or makes it top-level.
- Deleting a category asks where its transactions should go, so the same screen also merges two categories.
- **Budget** a whole group (Food: $800) or its sub-categories (Groceries $600, Dining Out $200). A top-level budget covers everything under it. Leave it blank and the sub-category budgets add up. Top-level rows always show the combined spending.
- Each top-level category has a type. **Spending** and **Income** count in budgets and reports. **Transfer** and **Reimbursable** never do. Sub-categories take their parent's type.

## Checklist

**Checklist** holds your own finance routine: weekly items that start fresh every Monday, and end-of-month items (for last month until the 25th, then this month). Tick items off as you go. **Edit list** lets you add, reword, reorder or delete items, set how often each one comes up, and add links (one per line, `Label | https://…`, or `#/import` for a page in Wealthwright). Some items show a live note from your data: accounts that haven't been imported in over a week, accounts whose balance is over a week old, how many transactions are uncategorized, what to move out of each savings bucket (with **Record the move…** beside it for once you've moved it, and **Put money in once…** for a bonus or gift going into that bucket), a percent of the income since you last gave (for tithing or other regular giving: under **Edit list**, set **Work out an amount** to a percent and the category it goes in), and how much is left to invest. The list and its links are kept in your Wealthwright data file, not in the code.

## To invest

**Reports → Month by month** (what used to be Trends) opens with **To invest**: each month's income minus spending, where spending includes what went into the savings buckets but not what was spent from them, transfers or hidden transactions. It shows last month, this month so far, the average, the total, and a bar for each month (click one to open that month's budget). The end-of-month checklist item shows the same number.

## Budget types

The sliders button next to each budget on **Budget** picks how that budget works: **the same every month** (the default), **seasonal**, or a **savings bucket**.

### Savings buckets

For money you set aside every month and spend in bigger chunks: kids, home projects, travel, emergencies. Make the category a savings bucket, enter how much goes in each month, and enter its balance today (match the bucket at your bank, if it has them).

- The monthly amount is what counts toward your budget, whatever you actually spend from the bucket that month. Spending from a bucket never shows as over budget.
- Wealthwright keeps a running balance: it adds the monthly amount each month and subtracts what you spend in the category. Wealthwright can't see buckets at your bank (only the account total), so "Put in" is the amount you planned, not a deposit Wealthwright saw. When your bank shows something else, click a bucket's balance (or **Match my bank…**) and type what the bank says; it carries on from there, and past months keep their numbers.
- **To move to checking** is what you've spent from a bucket since you last moved money from savings to checking to cover those purchases. Make the transfer at your bank, then click **Moved…** here, or **Record the move…** on the Checklist, and enter what you moved. If it's less, the rest stays to move; if it's more, the extra comes off the next one. The balance doesn't change when you click Moved, because the purchases already came off it. Until you move the money, the bank shows the balance plus the amount to move. When you set a bucket up, put the date you last moved money out in **Last moved money out of it** so older purchases are counted too.
- A new monthly amount applies from the current month on; earlier months keep the amount they had. Change it whenever you shift money between buckets.
- **Put in a different amount one month?** Click the amount under **Put in**, or **Change amounts…** on the buckets card, and type what really went into each bucket. Keep it to that month, or make it the amount from now on. The balances, that month's budget and To invest all follow.
- **Put money in once** (on the buckets card, or **+** next to a bucket) adds a one-off amount on top of the monthly one, like a bonus going into Travel; **Take out** moves money out without buying anything. It counts in the month of its date: the balance and that month's budget go up, and it counts as set aside on Reports, so To invest goes down by it. From a transaction's details, **Put into a bucket…** fills in its date and amount; give that transaction a transfer category so it isn't counted twice. One-off amounts are listed under the table, where **Remove** takes one back.
- The Budget page shows each bucket's start, money in, spending and balance for the month, and so does the emailed report.
- Moving money into savings is a Transfer, not spending; categorize the purchases themselves in the bucket's category.

### Seasonal budgets

Some bills follow the seasons: power in summer, gas heat in winter. Choose **Seasonal** in the budget type window. Each month's budget then becomes what that category cost in the same month last year (averaged over up to 3 years), rounded up to the next $10. The window shows the next 12 months; type an amount for any month to set it yourself (it's used for that month every year), or leave it blank to follow your history. On the Budget page, typing in a seasonal row's budget sets that month of the year. Months with no history yet use the category's regular budget. Only years where Wealthwright has data from the account that pays the bill count, so a year before you started importing doesn't pull the average down. Seasonal budgets flow into totals, the dashboard and the emailed report; *Update budgets from averages* leaves them alone.

## Comparing months

**Budget → Compare months** puts the month you're on next to other months. Pick them with **Compare with**: the month before, the previous 3, 6 or 12 months, the same month last year, or **Pick months…** for any mix of up to 24. You get each month's spending, income and savings, every category and sub-category, the average of the months you picked, and how your month differs from that average in dollars and percent (green is better, red is worse). **Show** narrows it to one category or sub-category, and the chart above shows that line month by month against its budget. Click any amount to see its transactions.

## Finding transactions by date

On **Transactions**, the dates menu has This month, Last month, Pick a month (then use ‹ ›), Last 30 days, Last 90 days, Year to date, Last year, All dates, and **Custom dates** for any range you type in. The totals line above the list always covers exactly what's showing.

## Rules

A rule says: "when the bank's description contains this text, use this category." Rules run on every import.

- **Quickest way:** categorize a transaction, then click **Always do this** in the pop-up. The ⋯ menu on any transaction also has **Make a rule…**, and shows the rule that matches it, with **Edit rule** to change it and **Delete rule** to remove it. If several match, it lists the ones that lost too. Deleting a rule leaves transactions it already changed as they are.
- One rule can list several spellings, separated by commas: `walmart, wm supercenter`. Case, spaces and punctuation are ignored, so `walmart` also catches `WAL-MART #1234`. (Terms shorter than five letters must match exactly, so `at&t` won't catch "MATTRESS". Put a term in double quotes to make it match only as typed: `"walmart #3208"` catches "WALMART #3208" but not "WAL-MART #3208".) Terms shorter than three characters are ignored, so pasting `RIVERTON, OH, US` doesn't turn `OH` and `US` into terms that match everything; the preview tells you what it ignored. To match text that contains a comma, put it in double quotes: `"riverton, oh"`.
- As you type, the rule shows how many past transactions it matches and what they're categorized as now.
- **Apply to** controls past transactions: only uncategorized ones (the default), or all matches, which replaces whatever category they had (for example, Chase calling Walmart "Shopping"). A tag goes on every past match with either one. Editing a rule starts on *New imports only*, and switches to include past ones when you add or change its tag.
- A rule can also rename the payee or **hide** matching transactions.
- **Leave uncategorized (I'll sort each one)** in the category menu makes a rule that keeps matches uncategorized, ignoring the bank's category. Use it for stores like Amazon where every order is different, then sort them from the *Uncategorized* filter on Transactions.
- When you save a rule with **Apply to** set to past uncategorized transactions, Wealthwright tells you how many other matches it left alone because they already had a category.
- **Only when the amount is** limits a rule to an exact amount or a range (money in or out). Two Zelle payments to different people for different things? Make a `zelle` rule for exactly $15.99 → Subscriptions and another for $40 to $60 → Phone & Internet. Zelle payments of other amounts follow your plain `zelle` rule, if you have one.
- When two rules match, the one with the longer matching text wins, so `costco gas` beats `costco`. If that's a tie, the rule with an amount wins.

## Filtering transactions

The **accounts** and **categories** filters on Transactions take several at once: open one and tick what you want. Switch it to **All except these** to see everything but what you ticked (say, all accounts but the 401(k), or all categories but Transfers and Income). Ticking a category with sub-categories includes them. **Reset filters** (next to the search box, or in the empty list) goes back to this month with every account and category. The totals above the list follow the filters, and the filters stay put while you visit other pages.

## Month by month and savings buckets

On **Reports → Month by month**, a savings bucket counts what you set aside in it each month: **Spending before buckets**, plus **Set aside in buckets**, makes **Total spending**, which everything below it uses, not what you spent from it, so the bottom line matches **To invest**. What you pulled from each bucket every month is in its own table, **Pulled from savings buckets**, below; it isn't added to the totals.

## Savings categories

Tick **Savings** next to a category on **Rules & categories** for money you put away rather than spend (a Roth IRA, a 529, an emergency fund). Ticking a top-level category covers its sub-categories. **Reports → Month by month** then shows them as their own **Savings** line under Total spending, and the last line becomes income − spending − savings. **Budget** gets an **Include savings** switch (it remembers your setting): off leaves savings out of the budget's spending, budgets and totals. Left to invest is always income − spending − savings. The emailed report shows spending without savings, with a separate **Into savings** amount and what was **left over**.

## Returns

Wealthwright pairs each purchase with a later credit of the same amount in the same account, within 120 days. While any are waiting, **Transactions** in the sidebar shows how many, and the dashboard says so too. Open them with **Review** on the dashboard or **Returns** on Transactions.

- **Likely**: same merchant. **Possible**: the names barely match; check these.
- **Hide both** records the pair as a return and hides both, so neither counts. **Not a return** stops suggesting the pair. **Show** opens both in Transactions.
- **Recorded returns** and **Not returns** list what you've decided, with the date and time you decided it, newest first, and **Undo** to put a pair back to review (undoing a return unhides both). Returns you hid before Wealthwright kept this history show as "Earlier", with no time.
- Filter by payee or amount, account, or when you reviewed it (today, last 7 or 30 days, this year, or earlier). Click a column heading (Reviewed, Bought, Amount, Credited, Account) to sort by it; click again to reverse. **Reset filters** clears it all.
- Hidden transactions, transfers, income, reimbursable categories and Venmo accounts are never suggested, and neither are smaller credits (partial returns).

## Notes on transactions

Click the speech-bubble icon on any transaction to add a note: what it was for, who it was with, a return deadline. The note shows under the payee (click it to edit), the icon turns green, and the search box on **Transactions** finds it. Notes are kept with the transaction and included in the CSV export. Venmo imports fill them in from each payment's note.

## Hiding transactions

Click the eye icon on a transaction, tick "Hide from spending, budgets and reports" in its details, or select several and click **Hide**. A hidden transaction stays in the list, dimmed and tagged "hidden". It isn't counted anywhere: spending, income, budgets, trends, the dashboard or the report. Use the "Show hidden" filter to see only hidden ones, or to leave them out of the list.

To hide just part of a transaction, split it (✂) and click the eye on that line. The hidden line still balances the split, but only the other lines count; the list shows "Split · 2 categories (1 hidden)".

## Transfers between accounts

A credit card payment shows up twice: money out of checking and a payment into the card. Neither is spending. Put both in the **Transfer** category (or your own Transfer-type category, such as "Credit card payment"):

- Starter rules already catch the usual card-payment descriptions from Chase and Amex.
- When you mark one side as a transfer, Wealthwright looks for the other side (the same amount going the other way, in another account, within 5 days) and offers to mark it too.
- On import, a transaction that mirrors a transfer already in another account is marked as a transfer automatically ("paired transfer").

## Monthly report email

**Budget → Email report…** (or **Reports → Emailed report**) shows a preview, headed with your household's name: spending vs. budget, what went over, each category and its sub-categories, income, savings, and the biggest purchases. Add a note if you like, enter who it goes to, and click **Send now**.

To let someone look behind the numbers, tick **Include the transactions behind each category** on **Reports → Emailed report**. They come in an attached PDF, so the email stays the same length. Its first page lists the categories; tapping one goes to its transactions. Everyone the report goes to can then see every purchase, except transactions you've hidden. It's off to begin with.

In Gmail, the email itself can open: tap a category and its transactions appear under it. Gmail only does this for senders each person has allowed, so everyone who gets the report sets it once, on a computer: **Settings → See all settings → General → Dynamic email**, tick **Enable dynamic email**, then **Developer settings**, add the address the report comes from, and **Save Changes**. A copy you send to yourself stays the ordinary email with the PDF, because Gmail won't open its own sender's mail this way. It lasts 30 days from when the email arrives. After that, in other mail apps, and in forwarded copies, it's the ordinary email with the PDF.

### Connect Gmail (once)

The setup guide's report step asks whether you want it sent automatically and does all of this with you. The same settings are on **Reports → Emailed report**.

**Quickest, about 3 minutes: an app password.** Turn on 2-Step Verification for your Google account, make an [app password](https://myaccount.google.com/apppasswords) named Wealthwright, and paste it in. Google doesn't limit what an app password can do, so don't share it; Wealthwright only uses it to send. Some accounts don't offer app passwords. Those use Google sign-in:

**Google sign-in** uses your own private Google Cloud app. It only gets permission to *send* mail, not to read your inbox. The setup is free and takes about 15 minutes, once:

1. [Create a Google Cloud project](https://console.cloud.google.com/projectcreate) named "Wealthwright", signed in with your Gmail. No card needed.
2. With that project selected, open the [Gmail API](https://console.cloud.google.com/apis/library/gmail.googleapis.com) and click **Enable**.
3. Open [Google Auth Platform](https://console.cloud.google.com/auth/overview) → **Get started**. App name: Wealthwright. Support and contact email: your Gmail. Audience: **External**.
4. On [Audience](https://console.cloud.google.com/auth/audience), click **Publish app**. While an app is in "Testing", Google signs it out every 7 days, which would stop the automatic email. Publishing doesn't make anything public: nobody can use it without your Client ID and secret.
5. On [Clients](https://console.cloud.google.com/auth/clients/create), create a client of type **Desktop app** named Wealthwright. Copy the Client ID and Client secret (or download the JSON).
6. In Wealthwright, **Reports → Emailed report**, paste them in and click **Sign in with Google**. Google will warn that it "hasn't verified this app". That's expected for your own private app: click **Advanced → Go to Wealthwright**, tick **Send email on your behalf**, and continue. You land back in Wealthwright, connected.

The sign-in is kept in Windows Credential Manager (as "Wealthwright Google sign-in"), not in Wealthwright's data file or its backups. **Disconnect** removes it and cancels it at Google. You can also remove Wealthwright at [myaccount.google.com/permissions](https://myaccount.google.com/permissions).

### Send it automatically

Tick **Email last month's report automatically** and pick a day (the 5th by default). It goes out that day while this PC is on, or as soon as the PC is on after that (from 6am; it looks every half hour). Wealthwright doesn't need to be open.

**So-far reports:** under the automatic report, list days of the month (for example `15, 25`) to also email how the current month is going: spent so far against the budget, and how many days are left. If one hasn't gone when the next day comes, or the month ends, it's skipped for the newer report.

**Wait until every account's files are in** (on to begin with) holds a month's report until every account you import files for has a file from after the month ended, and a so-far report until each has one from the last week (a file with nothing new in it counts, and so does **Nothing new** on Import), so nobody gets a half-finished month. Untick it to send them on their day with what's there; the email says which accounts are behind. A report with nothing brought in for its month at all still waits.

While it's waiting, the dashboard says which accounts it's waiting on. Each month goes out once; sending it yourself with **Send now** counts too. **Sent and not sent**, on the same page, lists each report with when it was due, when it went and to whom, or why it didn't, plus when it last looked. The check runs as a Windows scheduled task called "Wealthwright monthly report"; unticking the box removes it.

Without Gmail connected, **Download email draft** still saves a `.eml` file with the report inside. Open it and it appears in your mail app ready to send.

## Venmo, splits and changed dates

**Venmo.** Import the Venmo statement CSV. Venmo statements cover one month each, so for history, download each month and drop them in together. Each statement starts with its @username, which Wealthwright saves in the account's "Account number" the first time, so your statements and your partner's go to the right Venmo accounts. Each payment comes in with the other person's name and your note, and the statement's ending balance updates the Venmo account. The matching "VENMO" line on your bank or card is a Transfer by a starter rule, so nothing counts twice.

**Splitting.** Click ✂ on a transaction to split it across categories. The first line rebalances as you type the others. If you paid for friends, put their share in **Reimbursable**. When they pay you back, categorize that payment as Reimbursable too and it nets to zero. The dashboard shows what you're still owed.

**Changing dates.** Edit the date on any transaction. Budgets and reports use your date, so rent paid on the 30th can count toward next month. The bank's original date is kept (shown as "bank date") and is what duplicate detection uses.

## Where to download files

| Site | What to download |
|---|---|
| Chase | **CSV.** Open the card from Accounts (Statements only has PDFs) → download icon above the transactions → pick dates → CSV. Brings Chase's categories. Each card and bank account is a separate file. The CSV only goes back 2 years: for older card history, download the statement PDFs from Statements (7 years back) and import those. They carry the balance on each closing date but no categories. |
| American Express | **CSV**, with "include all additional transaction details" ticked. Statements & Activity → Download. Brings Amex's categories. |
| Ally | **Quicken (QFX).** Account → Download transactions. Ally's CSV doesn't say which account it's from, so with checking and savings only QFX imports by itself. QFX only goes back so far: for older history, download the monthly statement PDFs from Statements & Documents and import those. One statement covers all your Ally accounts and sets each one's balance on the statement date; anything already in from a QFX is recognized and skipped. |
| Discover | **Statement PDFs.** Statements → download each month's PDF. They bring Discover's categories and set the card's balance on each closing date. Put the last 4 digits of your current card in the account's "Account number": Discover puts them in the file name, so statements import on their own. |
| Any other bank or credit union | The Export/Download option on the account history page. QFX/OFX is best; any CSV works through the column mapper, and you can teach Wealthwright a PDF statement (above). |
| Venmo | venmo.com → Statements → pick the month → Download CSV. |
| Fidelity | Positions page → Download (balances). Activity & Orders → Download (transactions, for a cash management account). |
| Retirement, 529, loans | Update balances by hand on the Accounts page. |

**Import → Downloads** shows the file type that last worked for each account ("Download: Quicken (QFX)").

Menu names change from time to time. If a CSV isn't recognized, Wealthwright shows a column mapper and remembers your answer for that layout.

## How the numbers work

- **Net worth** = the latest balance of every open account, with debts subtracted. Balances come from imports or what you type in. Closing an account records a $0 balance so it stops counting.
- **Spending and income** only count accounts with "Count this account's transactions in spending and budgets" ticked (checking, savings, cards, Venmo and cash by default; investment accounts are balance-only).
- **Uncategorized** transactions are left out of spending and income until you categorize them. The dashboard and budget page show how many are waiting.
- Where a category comes from, in order: the bank marking a payment or transfer, your rules, a paired transfer, then the bank's own category (Chase and Amex send one).

## Files

| File | Purpose |
|---|---|
| `app.py` | Local web server (Python standard library only) |
| `store.py` | Database, categories, rules, import, reports |
| `importers.py` | OFX/QFX, QIF, bank CSV and statement PDF parsers, and other apps' exports |
| `insights.py` | Recurring charges, the forecast, Review, Reports and statement checks |
| `report.py` | Monthly report (email-safe HTML and the .eml draft) |
| `inbox.py` | Automatic import from the watched folder |
| `mailer.py` | Sending the report through Gmail, and the monthly automatic send |
| `demo.py` | The made-up household |
| `addons.py`, `cards/` | Dashboard and report cards, and the sandbox they run in |
| `layouts.py`, `masking.py` | Reading a bank from a taught layout, and hiding what's private in a file |
| `assistant.py`, `mcp_server.py` | Suggestions from an AI, and the connector for AI apps |
| `simplefin.py` | Optional bank sync |
| `docs/AI_GUIDE.md` | What an AI is told when you ask it for a card or a bank layout |
| `static/` | The web page |
| `backups.py` | Daily copies, copies before updates, and the second folder |
| `updates.py` | Looking for new versions, and installing them |
| `about.py` | Name, version, and where the data goes |
| `packaging/` | The Windows installer |
| `data/finance.db` | Your data, when run from source (created on first run; ignored by git) |

Export everything any time from **Settings → Export all transactions (CSV)**. You can also open `finance.db` in any SQLite tool. The `lines` view has one row per amount that counts in reports, with split transactions broken out and hidden ones left out.

## License

[Functional Source License 1.1, MIT Future License](LICENSE.md). In short: use it, change it and share it for anything except a product or service that competes with it. Each version becomes plain MIT two years after its release.

The license covers the code, not the name. If you share a changed version, call it something other than Wealthwright.

Wealthwright helps you see your own numbers. It isn't financial, tax or investment advice.
