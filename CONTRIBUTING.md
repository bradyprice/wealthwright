# Helping out

The most useful things to share are small files, not code:

- **A bank layout.** Click **Teach it this bank** on a file it can't read, get it working, then **Customize → Copy to share**.
- **A card** for the dashboard or the report. Same button.
- **A bug report.** Say what you did, what you expected and what happened. Use the demo (`python app.py --demo`) to show it if you can.

**Never post a real statement, an export, a screenshot of your own numbers, or your data file.** The masked copy that **Teach it this bank** makes is the most anyone should need. Look it over before you share it.

## Code

- Python's standard library only, and plain JavaScript. No packages and no build step.
- Money is whole cents everywhere: in the database, in Python and in the page. Negative means money out.
- Never put data into `innerHTML`. Use `h()`.
- Cards and bank layouts are data. Nothing a person pastes in may run as code.
- Demo mode must never reach anything real. A new route that touches files, mail or a bank needs an entry in `DEMO_BLOCKED` in `app.py`.
- A change to an existing table needs an entry in `MIGRATIONS` in `store.py`.
- To see what a new person sees, run `python app.py --new-user` (or **Start as new user.cmd**): an empty copy that starts over each time and never touches your own data.
- Test data is made up, in each bank's usual layout.

Each file in `tests/` with "test" in its name runs on its own and ends with `0 failure(s)`:

```powershell
python tests/smoke_test.py
```

By sending a change you agree that it can be used under this project's license, now and in later versions.
