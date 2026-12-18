"""New versions: once a day, ask GitHub for the newest release. An installed copy on Windows also downloads it and
installs it when the person quits or next opens Wealthwright, or right away with Update now.

The question to GitHub carries nothing about anyone's money: GitHub sees the computer's IP address and that it runs
Wealthwright. Nothing in GitHub's answer is trusted beyond the version number, which must look like 1.2.3 and be newer
than this one: the download address is built here, always this project's own release, and the file only runs if its
size and SHA-256 match what GitHub lists for it.
"""
import hashlib
import json
import os
import re
import shutil
import ssl
import subprocess
import tempfile
import time
import urllib.request
from pathlib import Path

import about
import store

API = f"https://api.github.com/repos/{about.REPO}/releases/latest"
PAGE = f"https://github.com/{about.REPO}/releases/latest"
DOWNLOAD = f"https://github.com/{about.REPO}/releases/download/v{{version}}/{about.NAME}-Setup-{{version}}.exe"
DAY = 24 * 3600
MAX_SIZE = 200 * 1024 * 1024
STARTING = 180  # seconds a "being installed" mark holds back a second start

state = {"problem": "", "on_exit": None}  # this run only; on_exit: (installer, how) to run once the server has closed


def folder():
    return Path(tempfile.gettempdir()) / f"{about.NAME}-update"


def parse(v):
    m = re.fullmatch(r"v?(\d{1,4})\.(\d{1,4})\.(\d{1,4})", (v or "").strip())
    return tuple(map(int, m.groups())) if m else None


def newer(v):
    return (parse(v) or (0,)) > parse(about.VERSION)


def can_install():
    """Only a copy put there by the Windows installer can replace itself. Others get a link."""
    return about.INSTALLED and os.name == "nt"


def settings(conn):
    s = store.get_settings(conn)
    try:
        latest = json.loads(s.get("update_latest") or "null")
    except ValueError:
        latest = None
    return {"check": s.get("update_check", "1") == "1", "auto": s.get("update_auto", "1") == "1",
            "checked": float(s.get("update_checked") or 0), "latest": latest if isinstance(latest, dict) else None}


def save(conn, data):
    if "check" in data:
        store.save_settings(conn, {"update_check": "1" if data["check"] else "0"})
    if "auto" in data:
        store.save_settings(conn, {"update_auto": "1" if data["auto"] else "0"})
    return status(conn)


def _get(url, timeout=20, limit=1_000_000):
    """The body of an https GET. Replaced in tests."""
    req = urllib.request.Request(url, headers={"User-Agent": f"{about.NAME}/{about.VERSION}", "Accept": "application/vnd.github+json"})
    with urllib.request.urlopen(req, timeout=timeout, context=ssl.create_default_context()) as r:
        data = r.read(limit + 1)
    if len(data) > limit:
        raise OSError("the answer was bigger than expected")
    return data


def look(conn, force=False):
    """Ask GitHub, at most once a day unless forced. Remembers the answer; returns status()."""
    s = settings(conn)
    if not s["check"] and not force:
        return status(conn)
    if not force and time.time() - s["checked"] < DAY:
        return status(conn)
    try:
        release = json.loads(_get(API))
    except (OSError, ValueError) as e:
        state["problem"] = f"Couldn't reach GitHub to look for a new version ({type(getattr(e, 'reason', None) or e).__name__})."
        return status(conn)
    version = str(release.get("tag_name") or "").lstrip("v")
    latest = None
    if parse(version):
        name = f"{about.NAME}-Setup-{version}.exe"
        asset = next((a for a in release.get("assets") or [] if isinstance(a, dict) and a.get("name") == name), None)
        digest = str((asset or {}).get("digest") or "")
        size = (asset or {}).get("size")
        latest = {"version": version}
        if digest.startswith("sha256:") and re.fullmatch(r"[0-9a-f]{64}", digest[7:]) and isinstance(size, int) and 0 < size <= MAX_SIZE:
            latest.update(sha256=digest[7:], size=size)
    state["problem"] = ""
    store.save_settings(conn, {"update_checked": str(time.time()), "update_latest": json.dumps(latest) if latest else ""})
    return status(conn)


def _installer(latest):
    return folder() / f"{about.NAME}-Setup-{latest['version']}.exe"


_known = {}  # (path, size, modified) -> SHA-256, so the page asking often doesn't read the file each time


def _good(path, latest):
    try:
        st = path.stat()
        if st.st_size != latest["size"]:
            return False
        key = (str(path), st.st_size, st.st_mtime_ns)
        if key in _known:
            return _known[key] == latest["sha256"]
        h = hashlib.sha256()
        with open(path, "rb") as f:
            for block in iter(lambda: f.read(1 << 20), b""):
                h.update(block)
        _known[key] = h.hexdigest()
        return _known[key] == latest["sha256"]
    except OSError:
        return False


def ready(conn):
    """The downloaded installer of a newer version, checked, or None."""
    latest = settings(conn)["latest"]
    if not (can_install() and latest and newer(latest["version"]) and latest.get("sha256")):
        return None
    path = _installer(latest)
    return path if _good(path, latest) else None


def download(conn):
    """Fetch the newer version's installer if it isn't here yet. Returns its path, or None."""
    latest = settings(conn)["latest"]
    if not (can_install() and latest and newer(latest["version"]) and latest.get("sha256")):
        return None
    if path := ready(conn):
        return path
    path = _installer(latest)
    part = path.with_suffix(".part")
    try:
        folder().mkdir(exist_ok=True)
        part.write_bytes(_get(DOWNLOAD.format(version=latest["version"]), timeout=300, limit=latest["size"]))
        if not _good(part, latest):
            part.unlink(missing_ok=True)
            state["problem"] = f"The download of version {latest['version']} didn't match what GitHub lists for it, so it was thrown away."
            return None
        os.replace(part, path)
        for k in [k for k in _known if k[0] == str(path)]:  # a new file can share the old one's size and time: check it afresh
            del _known[k]
    except OSError as e:
        part.unlink(missing_ok=True)
        state["problem"] = f"Couldn't download version {latest['version']} ({type(getattr(e, 'reason', None) or e).__name__})."
        return None
    state["problem"] = ""
    return path


def keep_going(db, stop, every=1800, first=20):
    """While the app is open: look once a day (checked every half hour), and fetch a new version when there is one."""
    wait = first
    while not stop.wait(wait):
        wait = every
        conn = store.connect(db)
        try:
            s = look(conn)
            if s["auto"] and s["version"]:
                download(conn)
        except Exception as e:  # noqa: BLE001  (never let this take the app down)
            print(f"Looking for a new version failed: {e}")
        finally:
            conn.close()


def status(conn):
    s = settings(conn)
    v = s["latest"]["version"] if s["latest"] and newer(s["latest"]["version"]) else None
    path = v and ready(conn)
    problem = state["problem"]
    if path and Path(f"{path}.tried").exists() and not installing():
        problem = f"Version {v} didn't install. Try Update now again, or download it from the release page."
    return {"check": s["check"], "auto": s["auto"], "checked": s["checked"] or None, "version": v, "current": about.VERSION,
            "ready": bool(path), "can_install": can_install(), "page": PAGE, "problem": problem}


# ---------------------------------------------------------------- installing

def run_installer(path, how):
    """Start the installer on its own, so it carries on after this program closes. `how` is passed on as /UPDATE:
    "1" opens Wealthwright again without a new tab (the page that asked reloads itself), "2" opens it with one, and
    "0" leaves it closed. Its first step closes any copy that's still running."""
    flags = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP if os.name == "nt" else 0
    subprocess.Popen([str(path), "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART", f"/UPDATE={how}"], cwd=str(folder()),
                     creationflags=flags, close_fds=True, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    (folder() / "installing").write_text(str(time.time()), encoding="utf-8")
    Path(f"{path}.tried").touch()


def installing():
    """True for a few minutes after an installer was started, so a second click on the icon waits instead."""
    try:
        return time.time() - float((folder() / "installing").read_text(encoding="utf-8")) < STARTING
    except (OSError, ValueError):
        return False


def at_start(db, no_browser):
    """Opening Wealthwright with a newer version waiting installs it first. True means this start is done."""
    if not (can_install() and Path(db).exists()):
        return False
    conn = store.connect(db)
    try:
        path = settings(conn)["auto"] and ready(conn)
    except Exception:  # noqa: BLE001  (an older or damaged data file: just start)
        path = None
    finally:
        conn.close()
    if not path or Path(f"{path}.tried").exists():  # it was tried and this is still the old version: don't keep trying
        return False
    run_installer(path, "1" if no_browser else "2")
    return True


# ---------------------------------------------------------------- what's new

def changes(text=None):
    """CHANGELOG.md, newest first: [{"version": "1.2.3", "lines": [{"item": bool, "text": str}]}]. Shipped with the app."""
    if text is None:
        try:
            text = (about.HERE / "CHANGELOG.md").read_text(encoding="utf-8")
        except OSError:
            return []
    out = []
    for line in text.splitlines():
        line = line.strip()
        if line.startswith("## "):
            out.append({"version": line[3:].strip(), "lines": []}) if parse(line[3:]) else out.append(None)
        elif line and out and out[-1] is not None:
            item = line.startswith("- ")
            out[-1]["lines"].append({"item": item, "text": line[2:] if item else line})
    return [s for s in out if s and s["lines"]]


def note_version(conn):
    """A brand-new data file has nothing to catch up on: it starts at this version."""
    s = store.get_settings(conn)
    if not s.get("seen_version") and s.get("setup_done") != "1":
        store.save_settings(conn, {"seen_version": about.VERSION})


def whats_new(conn, everything=False, text=None):
    """What changed since the version this data was last opened with, up to this one: at most five versions. With no
    record of that (it was last opened before this was kept), just this version. `everything`: this version's, always."""
    s = store.get_settings(conn)
    now = parse(about.VERSION)
    seen = parse(s.get("seen_version") or "")
    if everything:
        seen = None
    elif seen and seen >= now:
        return []
    return [c for c in changes(text) if (seen or now[:2] + (now[2] - 1,)) < parse(c["version"]) <= now][:5]


def tidy():
    """Once this version runs, installers for it and older ones aren't needed."""
    try:
        for f in folder().iterdir():
            m = re.search(r"-Setup-(\d+\.\d+\.\d+)\.(exe|part|exe\.tried)$", f.name)
            if (m and not newer(m.group(1))) or f.name == "installing":
                f.unlink(missing_ok=True)
        if not any(folder().iterdir()):
            shutil.rmtree(folder(), ignore_errors=True)
    except OSError:
        pass
