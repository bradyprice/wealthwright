"""Auto-import: pick up bank files from a watched folder (Downloads by default).

A file imports on its own only when Wealthwright is sure which account it belongs to (an account number in the
file or its name, or the only Venmo account) and nothing in it looks like a possible duplicate. Anything
else waits on the Import page for one click. Files that aren't recognized bank exports are ignored.
Files are never moved, changed or deleted.
"""
import base64
import re
import time
from pathlib import Path

import addons
import layouts
import store
from store import UserError

EXTENSIONS = {".csv", ".qfx", ".ofx", ".qbo", ".pdf"}  # PDFs only when named like a statement (_wanted)
MAX_AGE_DAYS = 60
MAX_BYTES = 20 * 1024 * 1024
SURE = ("id", "only")  # how _suggest_account matched: an account number, or the only account that fits


def default_folder():
    return str(Path.home() / "Downloads")


def settings(conn):
    s = store.get_settings(conn)
    return {"enabled": s.get("watch_enabled", "1") == "1", "folder": s.get("watch_folder") or default_folder()}


def save_settings(conn, data):
    if "folder" in data:
        folder = (data["folder"] or "").strip() or default_folder()
        if not Path(folder).expanduser().is_dir():
            raise UserError(f"Couldn't find the folder {folder}.")
        store.save_settings(conn, {"watch_folder": folder})
    if "enabled" in data:
        store.save_settings(conn, {"watch_enabled": "1" if data["enabled"] else "0"})
    return settings(conn)


def _payload(path):
    return {"filename": path.name, "content": base64.b64encode(path.read_bytes()).decode(), "downloaded": path.stat().st_mtime}


def handle(conn, path):
    """Import one file if Wealthwright is sure where it goes. Returns (status, format, message, added)."""
    payload = _payload(path)
    try:
        pv = store.import_preview(conn, payload)
    except Exception as e:  # a malformed file shouldn't stop the rest of the scan
        return "error", None, f"Couldn't read it ({e}).", 0
    if pv["needs_mapping"] or not pv["sections"] or (pv["format"] == "mapped" and not pv.get("saved")):
        return "skipped", pv["format"], "Not a bank file Wealthwright recognizes.", 0

    names = {a["id"]: a["name"] for a in store.accounts(conn)}
    reasons = ["its numbers don't add up, so check them"] if pv.get("unsure") else []
    for s in pv["sections"]:
        if s["account_names"]:
            reasons.append("it holds several accounts")
        elif not s["account_id"]:
            reasons.append(f"pick the account for {s['label']}")
        elif s["account_match"] not in SURE:
            reasons.append(f"confirm it belongs to {names.get(s['account_id'])}")
        elif s["counts"].get("possible"):
            n = s["counts"]["possible"]
            reasons.append(f"{n} possible duplicate{'s' if n > 1 else ''} to check")
    if reasons:
        return "review", pv["format"], "Needs a look: " + "; ".join(dict.fromkeys(reasons)) + ".", 0

    added, parts = 0, []
    for s in pv["sections"]:
        selected = [r["i"] for r in s["rows"] if r["status"] == "new"]
        if not selected and not s["balance"]:
            store.note_file(conn, s, payload, pv["format"])  # nothing new, but the account was looked at
            conn.commit()
            parts.append(f"{names.get(s['account_id'])}: already imported")
            continue
        r = store.import_commit(conn, dict(payload, section=s["index"], selected=selected))
        added += r["added"]
        had = s["counts"].get("duplicate", 0)
        bits = ([f"{r['added']} new transaction{'s' if r['added'] != 1 else ''}"] if r["added"] else
                [f"nothing new (all {had} already in Wealthwright)"] if had else []) + \
               ([f"{had} already in Wealthwright"] if r["added"] and had else []) + \
               (["balance updated"] if r["balance"] else [])
        parts.append(f"{names.get(s['account_id'])}: " + (", ".join(bits) or "nothing new"))
    return "imported", pv["format"], "; ".join(parts) + ".", added


# Ally names its statement downloads with a random ID: 1a2b3c4d-5e6f-7a8b-9c0d-1e2f3a4b5c6d.pdf, maybe with " (1)".
_ID_NAME = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}( \(\d+\))?$", re.I)


def _wanted(p, bank_layouts=()):
    """A bank file worth reading. Reading a PDF is slow, so only ones named like a statement (Chase's are
    20241104-statements-1234-.pdf, Ally's a random ID) or the way one of the user's bank layouts says; other PDFs
    in Downloads are never opened."""
    ext = p.suffix.lower()
    return ext in EXTENSIONS and (ext != ".pdf" or "statement" in p.name.lower() or bool(_ID_NAME.match(p.stem))
                                  or any(layouts.wants(b, p.name) for b in bank_layouts))


_retried = False


def scan(conn):
    """Handle every new bank file in the watched folder, oldest first. Returns what was done this time."""
    global _retried
    if not _retried:
        # Files this Wealthwright didn't recognize get another look from a freshly started one: it may be a newer
        # version that reads them now (a statement downloaded before Wealthwright learned that bank's layout).
        conn.execute("DELETE FROM inbox_files WHERE status = 'skipped'")
        conn.commit()
        _retried = True
    cfg = settings(conn)
    if not cfg["enabled"]:
        return {**cfg, "new": []}
    folder = Path(cfg["folder"]).expanduser()
    if not folder.is_dir():
        return {**cfg, "error": f"Couldn't find the folder {folder}.", "new": []}
    now, files, mine = time.time(), [], addons.bank_layouts(conn)
    for p in folder.iterdir():
        try:
            if _wanted(p, mine) and p.is_file():
                st = p.stat()
                # Skip old files, huge files, and files still being written.
                if st.st_mtime >= now - MAX_AGE_DAYS * 86400 and st.st_size <= MAX_BYTES and now - st.st_mtime >= 2:
                    files.append((st.st_mtime, p, st))
        except OSError:
            continue
    new = []
    for _, p, st in sorted(files, key=lambda f: f[0]):
        key = (str(p), st.st_size, int(st.st_mtime))
        if conn.execute("SELECT 1 FROM inbox_files WHERE path=? AND size=? AND mtime=?", key).fetchone():
            continue
        try:
            status, fmt, msg, added = handle(conn, p)
        except OSError as e:
            status, fmt, msg, added = "error", None, f"Couldn't open it ({e}).", 0
        iid = conn.execute("""INSERT INTO inbox_files(path, size, mtime, filename, status, format, message, added)
                              VALUES (?,?,?,?,?,?,?,?)""", key + (p.name, status, fmt, msg, added)).lastrowid
        conn.commit()
        if status != "skipped":
            new.append({"id": iid, "filename": p.name, "status": status, "message": msg, "added": added})
    return {**cfg, "new": new}


def items(conn, limit=30):
    return store.rows(conn.execute("""SELECT id, filename, status, format, message, added, seen_at FROM inbox_files
                                      WHERE status != 'skipped' ORDER BY id DESC LIMIT ?""", (limit,)))


def file_payload(conn, item_id):
    row = conn.execute("SELECT path FROM inbox_files WHERE id=?", (item_id,)).fetchone()
    if not row:
        raise UserError("That file isn't in the list any more.")
    path = Path(row["path"])
    if not path.is_file():
        raise UserError(f"{path.name} is no longer in the folder.")
    return _payload(path)


def set_status(conn, item_id, status):
    if status not in ("imported", "dismissed"):
        raise UserError("Unknown status.")
    msg = "Imported from the review screen." if status == "imported" else "Dismissed."
    conn.execute("UPDATE inbox_files SET status=?, message=? WHERE id=?", (status, msg, item_id))
    conn.commit()
