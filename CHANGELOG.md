# What's new

## 0.10.19

- **Net worth by week, or at every update.** On Reports → Net worth, **Every update** has a point for each day an account got a new balance, and **Weeks** has one for each week.
- **What moved each time.** A list at the bottom of that page has every point on the chart, newest first, with the change and which accounts caused it.
- **More ranges.** Choose the last 3 or 6 months, or **Since every account has a balance**, which leaves out the early part where some are missing, so small changes are easier to see.
- **Save as CSV** there now matches the chart: a row for each update, week or month.

## 0.10.18

- **Net worth over time.** Reports has a **Net worth** tab, going back to the first balance you have. Pick any accounts or kinds of account, or leave some out; see net worth, assets or debts, as one line or split by type, by month, quarter or year. The table under the chart shows how much each account changed; click one to see only that. You can save it all as a CSV.
- **Fill in past balances.** Until every main account has a balance, that chart's line is dashed, because part of the picture is missing. **Fill in past balances…** there takes what your old statements say, a day at a time. One day a year is enough: homes, investments and loans are drawn as a straight line in between.
- **Delete a rule from a transaction.** The rules listed in a transaction's window now have **Delete rule** next to them.
- **Fixed: adding a tag to a rule you already had didn't tag past transactions.** It does now, and the message says how many were tagged.
- **Record a bucket move from the Checklist.** An item about moving money out of your savings buckets has **Record the move…** for each one.

## 0.10.17

- **A quiet account no longer looks out of date.** On Import, an account showed as due once its newest transaction was over a week old, even if you'd just downloaded its file and nothing had happened. A Venmo statement now counts to the end of its month, or to the day you downloaded it. Importing an old file still doesn't make an account look up to date.
- **Nothing new.** Most other files don't say which days they cover. If you check an account's site and there's nothing to download, click **Nothing new** beside it on Import, and it's up to date for a week.
- **Fixed: a report could keep waiting for a quiet account.** If emailed reports wait for every account's files, a file with nothing new in it now counts, and so does **Nothing new**.

## 0.10.16

- **See the transactions behind the emailed report.** On Reports → Emailed report, tick **Include the transactions behind each category**. The email stays the same length, with a PDF attached: tap a category on its first page to go to its transactions. It's off until you tick it, because everyone the report goes to can then see every purchase, except hidden ones.
- **In Gmail, tap a category right in the email.** Its transactions open underneath. Each person allows your address once in their Gmail settings; the steps are under that same box. A copy sent to your own address stays the ordinary email with the PDF.
- With transactions included, each person gets their own copy of the report instead of one email to everyone.

## 0.10.15

**Savings buckets**

- **Fixed: a bucket's balance could be too high.** Purchases that were imported after you typed a bucket's balance, but dated before it, never came off. They do now. This can't correct a balance that's already off, so compare yours with your bank once: on Budget, click **Match my bank…** or any bucket's balance, and type what your bank shows. Past months keep their numbers.
- **Put in a different amount than planned?** Click the amount under **Put in**, or **Change amounts…**, and type what really went in, for that month or from now on.
- **Moved…** now asks how much you moved. Any difference from what you spent carries over to the next move.

**Emailed reports**

- **They go out sooner.** A report goes out on its day while your PC is on, or within about half an hour of it next being on, instead of waiting for 6pm.
- **See what was sent and what wasn't.** Reports → Emailed report lists each report: when it was due, when it went and to whom, or why it didn't.
- **You choose whether they wait.** Untick **Wait until every account's files are in** to send reports on their day with what's there. The email says which accounts are behind.
- Sending a report by hand no longer changes who the automatic ones go to.

**Cash flow and Recurring**

- **Type what a card says is due.** On Cash flow, **Amount due…** on a card uses the exact figure from the card's website for that statement. Amounts Wealthwright worked out itself now say "about".
- **Better card payments.** The due date is guessed from the day you pay every month, extra payments come off the statement, and a statement counts as paid once its due date has passed.
- **Regular giving is included.** If a Checklist item works out a percent of your income, Cash flow takes it out too: what's to give now, then the day after each paycheck.
- **Set what a bill is from now on** with **Change…** on Recurring, or **Change amount…** on Cash flow.

**Everything else**

- A transaction's window shows which rule matches it, with a link to edit that rule.
- Buttons show a spinner while they're working, and saving a rule is much faster.

## 0.10.14

- **Know how much to give.** A Checklist item can now work out a percent of your income since the last time you gave, for tithing or other regular giving. On the Checklist, click **Edit list**, then under the item set **Work out an amount** to a percent and the category your giving goes in. The note shows the amount, and links to the income it counts. It starts over once your next gift is imported and categorized.

## 0.10.13

- **Tag just part of a transaction.** Split it (✂), then click the tag on the line you want. Only that line's amount counts for the tag, in the list's totals, Reports, For taxes and the CSV. The list shows how much it covers, like **HSA · $30.00**. A tag on the whole transaction still covers every line.
- The split window is wider.

## 0.10.12

- **A roomier transaction window.** The window behind a transaction's three dots is wider, and Delete, Make a rule, Split, Repeats and Put into a bucket each have an icon.
- The note, eye, scissors and dots on each transaction now line up.

## 0.10.11

- **See what's already recurring on Transactions.** Anything you've marked, or that Wealthwright spotted by itself, shows a small marker under the payee, like **↻ Monthly**, so you don't mark it twice. Click it to change how often it comes, or to say it isn't recurring.
- **Stop large charges you expect from coming up on Review.** Each one has an **It's recurring…** button. Pick how often it comes and it joins Recurring and Cash flow. Or pick no set schedule, and Review won't flag that payee again unless a charge is far bigger than usual. Those payees are listed on Review under **Expected, so not flagged**, where you can undo it.
- The count on the Review button at the top of Transactions now updates as soon as you mark something.

## 0.10.10

- **Go straight to each site from Update balances.** Each account there now has an **Open site** link, using the link you saved for it with **Set link** on Import. It opens in a new tab, so what you've typed stays put. To add or change a link, use **Set link** on Import or **Edit** on Accounts.

## 0.10.9

- **Import tells you sooner when an account needs a download.** An account is now due once its newest data is over a week old, however recently you imported it. Before, it could say "done" with data over a month old. It's the same rule the Checklist uses, so the two agree. Accounts where you only keep a balance are due when the balance is over a week old.
- The list on Import is now called **Downloads**, and shows how far each account's data goes.

## 0.10.8

- **Put money into a bucket from the Checklist.** Each savings bucket item on the Checklist now has a **Put money in once…** button next to what to move to checking, for a bonus or gift going into that bucket.

## 0.10.6

- **Savings buckets in the flow chart.** On Reports, what you set aside in your buckets now shows as **Into buckets**, and what you spent from them comes in as **From buckets** beside your income, since that money was set aside before. A big trip paid from a bucket no longer looks like overspending, and **Left over** now matches To invest.
- **Put money into a bucket once.** On Budget, **Put money in once…** (or the **+** next to a bucket) adds a one-off amount on top of the monthly one, like a bonus going into Travel. **Take out** moves money out of a bucket without buying anything. It counts in the month of its date: the bucket's balance goes up, and it counts as set aside everywhere, so To invest goes down by it. From a transaction's details, **Put into a bucket…** fills in the date and amount for you.

## 0.10.5

- **Slice Spending over time however you like.** On Reports, pick categories, accounts or tags (only those, or all except them), switch between what you spent and money in, show months, quarters or years, and start from any year. The headline, the year table and each bar follow what you pick.
- **Review now lives on Transactions**, next to Returns. Both have a button with a count at the top of Transactions, the Transactions badge in the sidebar counts both, and the Dashboard tells you when there are charges to look at.
- **Update balances is easier to reach**: from the balances item on the Checklist, or type "balances" in **Go to…** (Ctrl+K). Balances over a week old come first; ones updated lately are folded away.
- **A new Settings page** holds your data, backups, export, the theme, the setup guide and updates. The emailed report moved to its own tab, **Reports → Emailed report**.
- **Rules & categories** now shows your categories first, with the rules folded underneath.

## 0.10.4

- **Easier to find your way around.** The sidebar is grouped by when you'd use each page: every week, planning, looking back, and setup. **Go to…** at the top (or **Ctrl+K** anywhere) lists every page with what it's for and a suggested weekly and monthly routine. Type to find one, like "bills" or "taxes".
- **Trends is now part of Reports**, as its **Month by month** tab. Old links still work.
- **Spending over time**, new on Reports: every month you have, with a 12-month average line and a row per year, so you can see if spending is creeping up. Click a month to see its report. If one account's history starts later than the others, the earlier months are drawn paler and left out of the comparisons, since they're missing that account.
- **Click into the flow chart** on Reports: each band opens its transactions for those dates.
- The checklist's balances note now lists every account whose balance is over a week old, not just the ones you update by hand.

## 0.10.3

- **Your share of a bill.** Split a bill with someone, like a membership? On **Recurring → Bills & subscriptions**, click **Your share…** and enter your part as a percentage or a fixed amount. The totals then count only what's yours. Cash flow still shows the whole charge, since that's what leaves your account.
- **Two payments to the same place each month** (say, two contributions to one savings plan) now show as two bills, each with its own amount and date, instead of one bill at their average.

## 0.10.2

- **Credit cards in Cash flow.** Each card's payment now shows on its due date, for what was charged during that statement period, so you can see when your checking account pays each card and how much. A statement that has closed is an exact amount; the one that's still open is an estimate from what's been charged so far plus what usually comes before it closes. A new **Credit cards** panel shows each card's last statement (paid or still to pay) and the one that's open now.
- Wealthwright works out each card's closing and due dates from its statement PDFs or from when you've paid it. To check or change them, click **Dates…** on Cash flow, or **Statement and due dates…** in the card's Edit window on Accounts.

## 0.10.1

- **Recurring** now has two tabs. **Bills & subscriptions** lists everything you pay for regularly, on any account or card, most expensive first, with what it all costs a month and a year. **Cash flow** is your checking account on its own: where its balance is heading, and each paycheck, bill, transfer and card payment coming in or going out, with the balance after each.

## 0.10.0

- **Recurring**, a new page: bills, subscriptions, yearly charges (a membership, a registration), paychecks and transfers, found from your transactions with nothing to set up. It shows what's coming up, what recurring bills cost a month and a year, and a chart of where your checking balance is heading over the next 30, 60 or 90 days. Something it missed? Open the transaction's details and choose **Repeats…**.
- **Review**, a new page: large charges, new subscriptions and price changes from the last 60 days, kept until you've looked at them. You choose what counts as large. Nothing is emailed.
- **Tags** on transactions, for things that cut across categories: a trip, a project, tax-deductible, HSA. Add them in a transaction's details, to many at once, or with a rule. Filter Transactions by tag, and save what you see as a CSV.
- **Reports**, a new page: any stretch of dates, with money in, spent, saved and left over, a chart of where the money went, spending by category beside the period before, a list for taxes, and totals by tag. Save it as a CSV or print it.
- **Statement checks** on Accounts: Wealthwright checks each statement's balance against its own transactions, so a missed download shows up, with the days that are probably missing. Statement PDFs fill this in by themselves; for other accounts, type the two balances in.
- **Moving from another app**: on Import, files from Monarch, YNAB, Quicken (QIF), Mint, Copilot and Empower are read as they are, with their accounts, categories, tags and notes. You check how their categories match yours before anything is saved, and charges you already have are skipped.

**Current limits:** Windows only for now, and the installer isn't signed yet, so Windows warns before running it. A Mac version and signing are both planned for later.

## 0.9.4

- After an update, a window shows what's new since the version you had. See it again under **Rules & categories → Updates**.

## 0.9.3

- Wealthwright now keeps itself up to date. Once a day it looks for a new version, downloads it, and installs it when you quit or next open it. Or click **Update now** in the bottom left corner. You can turn this off under **Rules & categories → Updates**.
- Coming from 0.9.2 or earlier, install this version once yourself. After that, updates come by themselves.

**Current limits:** Windows only for now, and the installer isn't signed yet, so Windows warns before running it. A Mac version and signing are both planned for later.

## 0.9.2

- The setup guide asks whether you want the monthly report sent automatically, and sets it up right there: who gets it, connecting Gmail, which day, and a test to yourself. You choose which month to start with.
- The setup guide and the Import page walk you through teaching Wealthwright another bank's files, with a button to start.
- A new step in the setup guide explains rules, with examples to start from.

**Current limits:** Windows only for now, and the installer isn't signed yet, so Windows warns before running it. A Mac version and signing are both planned for later.

## 0.9.1

- A second backup folder, such as your personal OneDrive, Google Drive or another drive. Find it under **Rules & categories → Your data**.
- Backups every day while the app stays open, not only when it starts, and an extra one before a new version opens your data.

## 0.9.0

- First version with the name Wealthwright, a Windows installer, a setup guide, a demo, and dashboards and reports you can customize.
