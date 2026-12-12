"""Copies of the data file: one a day, one before a new version first opens it, and a second set in a folder the person
picks, such as their personal cloud folder.

Nothing about backups is written to the data file while it runs: what's there is read from the folders themselves.
"""
import datetime as dt
import json
import os
import re
import shutil
import sqlite3
import string
import threading
import uuid
from pathlib import Path

import about
import store
from store import UserError

KEEP, KEEP_UPDATES = 30, 10
MARK = "about-these-backups.json"
problem = ""  # the last thing that went wrong with the second folder, shown on the dashboard
_lock = threading.Lock()


def folder(db):
    return Path(db).parent / "backups"


def _changed(db):
    """When the data last changed."""
    return max((f.stat().st_mtime for f in (Path(db), Path(f"{db}-wal")) if f.exists()), default=0)


def _snapshot(db, target):
    """A complete copy, even while the app is writing. It only gets its final name once it has been checked."""
    part = target.with_name(target.name + ".part")
    part.unlink(missing_ok=True)
    src = sqlite3.connect(Path(db).resolve().as_uri() + "?mode=ro", uri=True, timeout=30)
    dst = sqlite3.connect(part)
    try:
        src.backup(dst)
        ok = dst.execute("PRAGMA quick_check").fetchone()[0] == "ok"
    finally:
        dst.close()
        src.close()
    if not ok:
        part.unlink(missing_ok=True)
        raise OSError("the copy didn't check out")
    os.replace(part, target)


def _file_copy(source, target):
    part = target.with_name(target.name + ".part")
    shutil.copyfile(source, part)
    os.replace(part, target)


def _prune(where, stem):
    for rx, keep in ((r"\d{4}-\d\d-\d\d", KEEP), (r"\d{4}-\d\d-\d\d-\d{6}-before-update", KEEP_UPDATES)):
        for f in sorted(f for f in where.glob(f"{stem}-*.db") if re.fullmatch(f"{re.escape(stem)}-{rx}", f.stem))[:-keep]:
            f.unlink(missing_ok=True)


def _read(db, key):
    """One setting, read without changing the file (it may belong to an older version)."""
    c = sqlite3.connect(Path(db).resolve().as_uri() + "?mode=ro", uri=True)
    try:
        r = c.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
        return r[0] if r else ""
    except sqlite3.Error:
        return ""
    finally:
        c.close()


def _save(conn, key, value):
    conn.execute("INSERT INTO settings(key, value) VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value = excluded.value", (key, value))
    conn.commit()


def before_update(db, stamp):
    """Copy the data before a different version opens it for the first time. The new version may change how it's stored."""
    if not Path(db).exists() or _read(db, "opened_by") == stamp:
        return None
    folder(db).mkdir(parents=True, exist_ok=True)
    target = folder(db) / f"{Path(db).stem}-{dt.datetime.now():%Y-%m-%d-%H%M%S}-before-update.db"
    _snapshot(db, target)
    _prune(folder(db), Path(db).stem)
    return target


def opened(conn, stamp):
    """Remember which version has opened the data."""
    if store.get_settings(conn).get("opened_by") != stamp:
        _save(conn, "opened_by", stamp)


def run(db, now=False):
    """Make whatever is due: today's copy, and the second folder's. Safe to call often."""
    global problem
    db = Path(db)
    if not db.exists():
        return
    with _lock:
        here = folder(db)
        here.mkdir(parents=True, exist_ok=True)
        today = here / f"{db.stem}-{dt.date.today():%Y-%m-%d}.db"
        if not today.exists():
            _snapshot(db, today)
            _prune(here, db.stem)
        second = _read(db, "backup_folder")
        if not second:
            problem = ""
            return
        try:
            there = Path(second)
            _ours(there, _read(db, "data_id"))
            for f in here.glob(f"{db.stem}-*.db"):  # whatever it's missing, so it catches up after being away
                if not (there / f.name).exists():
                    _file_copy(f, there / f.name)
            latest = there / f"{db.stem}-latest.db"
            if now or not latest.exists() or _changed(db) > latest.stat().st_mtime:
                _snapshot(db, latest)
            _prune(there, db.stem)
            problem = ""
        except UserError as e:
            problem = str(e)
        except (OSError, sqlite3.Error) as e:
            problem = f"The last backup to {second} didn't work ({getattr(e, 'strerror', None) or e})."


def _ours(there, data_id):
    if not there.is_dir():
        raise UserError(f"The backup folder {there} isn't there right now.")
    mark = there / MARK
    if mark.exists():
        try:
            other = json.loads(mark.read_text(encoding="utf-8")).get("id")
        except (OSError, ValueError):
            other = None
        if other != data_id:
            raise UserError(f"{there} already holds backups of a different {about.NAME} data file. Pick another folder.")


def suggestions():
    """Personal cloud folders on this computer. A work or school OneDrive is never offered."""
    home = Path.home()
    found = [("OneDrive", os.environ.get("OneDriveConsumer"))]
    found += [("Google Drive", f"{d}:\\My Drive") for d in string.ascii_uppercase[3:]] if os.name == "nt" else []
    found += [("Google Drive", home / "Google Drive"), ("Dropbox", home / "Dropbox"), ("iCloud Drive", home / "iCloudDrive")]
    out, seen = [], set()
    for name, p in found:
        try:
            if p and name not in seen and Path(p).is_dir():
                seen.add(name)
                out.append({"name": name, "folder": str(Path(p) / f"{about.NAME} backups")})
        except OSError:
            continue
    return out


def set_folder(conn, db, where):
    """Choose the second folder and fill it right away, or turn it off with nothing."""
    global problem
    where = (where or "").strip().strip('"')
    if not where:
        _save(conn, "backup_folder", "")
        problem = ""
        return
    there = Path(where).expanduser()
    if not there.is_absolute():
        raise UserError("Give the whole path, such as D:\\Backups.")
    if there.resolve() in (folder(db).resolve(), Path(db).resolve().parent):
        raise UserError("Pick a folder away from the data itself, so losing one doesn't lose both.")
    if not there.exists() and not there.parent.is_dir():
        raise UserError(f"{there.parent} doesn't exist.")
    data_id = store.get_settings(conn).get("data_id") or uuid.uuid4().hex
    try:
        there.mkdir(exist_ok=True)
        _ours(there, data_id)
        (there / MARK).write_text(json.dumps({
            "app": about.NAME, "id": data_id,
            "to_restore": f"Quit {about.NAME}, then copy the backup you want over finance.db in its data folder."}, indent=2), encoding="utf-8")
    except OSError as e:
        raise UserError(f"Couldn't save to {there} ({e.strerror or e}).")
    before = store.get_settings(conn).get("backup_folder") or ""
    _save(conn, "data_id", data_id)
    _save(conn, "backup_folder", str(there))
    run(db, now=True)
    if problem:
        said = problem
        _save(conn, "backup_folder", before)
        problem = ""
        raise UserError(said)


def status(conn, db):
    def newest(where, pattern):
        try:
            return max((f.stat().st_mtime for f in Path(where).glob(pattern)), default=None)
        except OSError:
            return None

    def when(t):
        return dt.datetime.fromtimestamp(t).isoformat(timespec="minutes") if t else None
    second = store.get_settings(conn).get("backup_folder") or ""
    return {"here": str(folder(db)), "here_last": when(newest(folder(db), "*.db")), "folder": second,
            "folder_last": when(newest(second, "*.db")) if second else None, "problem": problem, "suggestions": suggestions()}


def keep_going(db, stop, every=1800):
    """While the app is open: look every half hour."""
    while not stop.wait(every):
        try:
            run(db)
        except (OSError, sqlite3.Error) as e:
            print(f"Backup failed: {e}")
