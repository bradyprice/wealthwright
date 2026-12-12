"""Backups: daily, before a new version, and the second folder. All in temporary folders.

Run from anywhere: python tests/test_backups.py
"""
import datetime as dt
import os
import sqlite3
import sys
import tempfile
import threading
import time
from pathlib import Path

APP = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(APP))
import backups  # noqa: E402
import store  # noqa: E402

tmp = Path(tempfile.mkdtemp())
db = str(tmp / "data" / "finance.db")
here, cloud = tmp / "data" / "backups", tmp / "cloud" / "Wealthwright backups"
(tmp / "data").mkdir()
cloud.parent.mkdir()
fails = []


def check(label, cond, detail=""):
    print(("PASS " if cond else "FAIL ") + label + (f"  [{detail}]" if detail and not cond else ""))
    if not cond:
        fails.append(label)


def refused(fn, *a):
    try:
        fn(*a)
    except store.UserError as e:
        return str(e)
    return ""


def accounts(path):
    c = sqlite3.connect(path)
    try:
        return [r[0] for r in c.execute("SELECT name FROM accounts ORDER BY id")]
    finally:
        c.close()


today = f"finance-{dt.date.today():%Y-%m-%d}.db"
check("nothing to back up before there's any data", backups.before_update(db, "v1") is None and not here.exists())
store.init(db)
c = store.connect(db)
store.save_account(c, {"name": "First", "type": "checking"})

# before a new version
f = backups.before_update(db, "v1")
check("a version that hasn't opened the data copies it first", f and accounts(f) == ["First"], f)
backups.opened(c, "v1")
check("the same version doesn't copy it again", backups.before_update(db, "v1") is None)
check("the next version does", backups.before_update(db, "v2") is not None)
backups.opened(c, "v2")

# daily
backups.run(db)
check("today's copy is made", accounts(here / today) == ["First"])
store.save_account(c, {"name": "Second", "type": "savings"})
backups.run(db)
check("today's copy stays as it was", accounts(here / today) == ["First"])
for i in range(1, 41):
    (here / f"finance-{dt.date.today() - dt.timedelta(days=i):%Y-%m-%d}.db").write_bytes(b"old")
(here / "finance-2020-01-01-000000-before-update.db").write_bytes(b"old")
(here / "my own notes.db").write_bytes(b"mine")
(here / today).unlink()
backups.run(db)
names = sorted(x.name for x in here.glob("*.db"))
check("30 days are kept, and nothing else is touched", sum(len(n) == len(today) for n in names) == 30 and today in names
      and "my own notes.db" in names and any("before-update" in n for n in names), len(names))

# a copy taken in the middle of a change holds only what was finished
c.execute("INSERT INTO accounts(name, type) VALUES ('Half done', 'cash')")
(here / today).unlink()
t = threading.Thread(target=backups.run, args=(db,))
t.start()
t.join(20)
check("a copy during a change is whole, without the unfinished part", (here / today).exists() and accounts(here / today) == ["First", "Second"])
c.rollback()

# the second folder
check("a relative folder is refused", "whole path" in refused(backups.set_folder, c, db, "cloud"))
check("the data's own folders are refused", "away from the data" in refused(backups.set_folder, c, db, str(here))
      and "away from the data" in refused(backups.set_folder, c, db, str(tmp / "data")))
check("a folder in a place that isn't there is refused", "doesn't exist" in refused(backups.set_folder, c, db, str(tmp / "no" / "such")))
backups.set_folder(c, db, f'"{cloud}"')
latest = cloud / "finance-latest.db"
check("choosing a folder fills it right away", accounts(latest) == ["First", "Second"] and (cloud / today).exists()
      and any("before-update" in x.name for x in cloud.iterdir()))
was = latest.stat().st_mtime
backups.run(db)
check("it's left alone when nothing changed", latest.stat().st_mtime == was)
time.sleep(0.1)
store.save_account(c, {"name": "Third", "type": "cash"})
backups.run(db)
check("it's refreshed when something did", accounts(latest) == ["First", "Second", "Third"])
check("no half-written files are left", not list(tmp.rglob("*.part")))
st = backups.status(c, db)
check("the page can say where and when", st["folder"] == str(cloud) and st["folder_last"] and st["here_last"] and not st["problem"], st)

# another data file can't mix with it
other = str(tmp / "other" / "finance.db")
Path(other).parent.mkdir()
store.init(other)
c2 = store.connect(other)
check("a different data file can't use the same folder", "different Wealthwright data file" in refused(backups.set_folder, c2, other, str(cloud))
      and accounts(latest) == ["First", "Second", "Third"] and not store.get_settings(c2).get("backup_folder"))

# the folder goes away (a drive unplugged), then comes back
cloud.rename(tmp / "away")
backups.run(db)
check("a missing folder is reported, and the copy here still works", "isn't there" in backups.problem, backups.problem)
(tmp / "away").rename(cloud)
store.save_account(c, {"name": "Fourth", "type": "cash"})
backups.run(db)
check("it catches up when the folder is back", not backups.problem and accounts(latest)[-1] == "Fourth", backups.problem)

# restoring
c.close()
Path(db).write_bytes(latest.read_bytes())
store.init(db)
c = store.connect(db)
check("a backup works as the data file", [a["name"] for a in store.accounts(c)] == ["First", "Second", "Third", "Fourth"]
      or sorted(a["name"] for a in store.accounts(c)) == ["First", "Fourth", "Second", "Third"])
backups.set_folder(c, db, "")
check("turning it off keeps the copies there", latest.exists() and not store.get_settings(c).get("backup_folder"))

# only personal folders are offered
work, mine = tmp / "OneDrive - Work", tmp / "OneDrive"
work.mkdir()
mine.mkdir()
old = {k: os.environ.get(k) for k in ("OneDrive", "OneDriveCommercial", "OneDriveConsumer")}
os.environ.update(OneDrive=str(work), OneDriveCommercial=str(work), OneDriveConsumer=str(mine))
check("a personal OneDrive is offered", any(s["folder"].startswith(str(mine) + os.sep) for s in backups.suggestions()))
os.environ.pop("OneDriveConsumer")
check("a work OneDrive never is", not any("OneDrive - Work" in s["folder"] for s in backups.suggestions()))
for k, v in old.items():
    os.environ.pop(k, None) if v is None else os.environ.__setitem__(k, v)

print(f"\n{len(fails)} failure(s)")
sys.exit(1 if fails else 0)
