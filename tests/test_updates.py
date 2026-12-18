"""New versions: looking once a day, what's trusted from GitHub, the checked download, and when it installs.
GitHub is faked, and nothing is installed. The real installer is tried by the release workflow (check_installer.ps1).

Run from anywhere: python tests/test_updates.py
"""
import hashlib
import json
import os
import sys
import tempfile
import time
from pathlib import Path

APP = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(APP))
tmp = Path(tempfile.mkdtemp())
tempfile.tempdir = str(tmp)  # updates.folder() lives here
import about  # noqa: E402
import app  # noqa: E402
import store  # noqa: E402
import updates  # noqa: E402

fails = []


def check(label, cond, detail=""):
    print(("PASS " if cond else "FAIL ") + label + (f"  [{detail}]" if detail and not cond else ""))
    if not cond:
        fails.append(label)


db = str(tmp / "finance.db")
store.init(db)
c = store.connect(db)
major, minor, patch = updates.parse(about.VERSION)
NEXT = f"{major}.{minor}.{patch + 1}"
installer = b"MZ pretend installer " * 1000
calls = []
release = {}


def fake_get(url, timeout=20, limit=1_000_000):
    calls.append(url)
    if url == updates.API:
        return json.dumps(release).encode()
    if url == updates.DOWNLOAD.format(version=NEXT):
        return served["bytes"]
    raise OSError("no such page")


served = {"bytes": installer}
updates._get = fake_get


def publish(version, data=installer, digest=None, **extra):
    release.clear()
    release.update(tag_name=f"v{version}", html_url="https://example.com/not-ours", assets=[{
        "name": f"Wealthwright-Setup-{version}.exe", "size": len(data),
        "digest": digest or "sha256:" + hashlib.sha256(data).hexdigest(),
        "browser_download_url": "https://example.com/evil.exe"}], **extra)


# version numbers
check("version numbers compare as numbers", updates.parse("v0.10.0") > updates.parse("0.9.12") and updates.parse("1.2") is None)
check("only a newer one counts", updates.newer(NEXT) and not updates.newer(about.VERSION) and not updates.newer("0.0.1") and not updates.newer("junk"))

# looking
publish(NEXT)
s = updates.look(c)
check("finds a newer version", s["version"] == NEXT and calls == [updates.API], s)
calls.clear()
updates.look(c)
check("looks at most once a day", calls == [])
updates.look(c, force=True)
check("Look now asks again", calls == [updates.API])
store.save_settings(c, {"update_check": "0", "update_checked": "0"})
calls.clear()
updates.look(c)
check("turned off, it never asks", calls == [])
updates.save(c, {"check": True})

for bad in ("v1.2.3-beta", "latest", "v99.0", "v1.2.3; rm -rf"):
    release["tag_name"] = bad
    check(f"ignores a version like {bad!r}", updates.look(c, force=True)["version"] is None)
publish(about.VERSION)
check("its own version isn't news", updates.look(c, force=True)["version"] is None)

# downloading
updates.can_install = lambda: False
publish(NEXT)
updates.look(c, force=True)
check("a copy from the source code gets a link, not a download", updates.download(c) is None and updates.status(c)["page"].endswith("/releases/latest"))
updates.can_install = lambda: True
calls.clear()
path = updates.download(c)
check("an installed copy downloads it", path is not None and path.read_bytes() == installer)
check("from this project's releases only, whatever GitHub's answer says", calls == [f"https://github.com/{about.REPO}/releases/download/v{NEXT}/Wealthwright-Setup-{NEXT}.exe"], calls)
check("and it's ready", updates.status(c)["ready"] and updates.ready(c) == path)
calls.clear()
check("not downloaded twice", updates.download(c) == path and calls == [])

path.unlink()
served["bytes"] = b"MZ something else " * 1000
check("a file that doesn't match GitHub's checksum is thrown away", updates.download(c) is None and not list(updates.folder().glob("*.exe"))
      and "didn't match" in updates.status(c)["problem"])
served["bytes"] = installer
publish(NEXT, digest="md5:abc")
updates.look(c, force=True)
check("no checksum from GitHub, no download", updates.download(c) is None and updates.status(c)["version"] == NEXT)
publish(NEXT)
updates.look(c, force=True)
path = updates.download(c)
path.write_bytes(installer[:-1] + b"!")
check("a file changed after downloading isn't run", updates.ready(c) is None)
bad_time = path.stat().st_mtime_ns
path.unlink()
path = updates.download(c)
os.utime(path, ns=(bad_time, bad_time))  # downloaded in the same clock tick as the bad file: same size, same time
check("a fresh download is checked afresh, not by the bad file's checksum", updates.ready(c) == path)

# installing
started = []
real_run = updates.run_installer
updates.run_installer = lambda p, how: started.append((p, how))
check("opening Wealthwright installs a waiting version", updates.at_start(db, False) and started == [(path, "2")])
started.clear()
updates.at_start(db, True)
check("and opens it again the way it was started", started == [(path, "1")])
updates.save(c, {"auto": False})
started.clear()
check("not when installing by itself is off", not updates.at_start(db, False) and not started)
updates.save(c, {"auto": True})
check("not for a copy from the source code", (setattr(updates, "can_install", lambda: False), updates.at_start(db, False))[1] is False)
updates.can_install = lambda: True

app.CONFIG.update(db=db, demo=False, practice=False)
r = app.quit_app(c, {}, {"page": True})
check("Quit on the page installs it on the way out", r.get("updating") == NEXT and updates.state["on_exit"] == (path, "0"), r)
updates.state["on_exit"] = None
app.quit_app(c, {}, {})
check("another copy or the installer closing it doesn't", updates.state["on_exit"] is None)
r = app.install_update(c, {}, {})
check("Update now installs and opens it again", r["version"] == NEXT and updates.state["on_exit"] == (path, "1"))
updates.state["on_exit"] = None
check("the page hears about it", app.bootstrap(c, {}, {})["update"]["version"] == NEXT)
check("the demo can't update", any(m == "POST" and __import__("re").fullmatch(rx, "/api/updates/install") for m, rx in app.DEMO_BLOCKED))

updates.run_installer = real_run
updates.subprocess.Popen = lambda *a, **k: started.append(a[0])
started.clear()
updates.run_installer(path, "0")
check("the installer runs quietly", started and started[-1][1:] == ["/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/UPDATE=0"], started)
check("and a second start waits instead of installing again", updates.installing())
updates.run_installer = lambda p, how: started.append((p, how))
started.clear()
check("one that was tried and didn't take isn't tried at every start", not updates.at_start(db, False) and not started)
(updates.folder() / "installing").write_text(str(time.time() - updates.STARTING - 1))
check("and says so", "didn't install" in updates.status(c)["problem"])

# what's new
log = f"""# What's new

## {NEXT}

- Not out yet.

## {about.VERSION}

- A **new** thing.
- Another, in `code`.

**Current limits:** a note.

## 0.0.2

- Old news.

## Not a version

- Ignored.
"""
check("the changelog reads as versions, items and notes", [(c["version"], [l["item"] for l in c["lines"]]) for c in updates.changes(log)]
      == [(NEXT, [True]), (about.VERSION, [True, True, False]), ("0.0.2", [True])], updates.changes(log))
check("the real changelog has this version", updates.changes()[0]["version"] == about.VERSION)
new = store.connect(str(tmp / "new.db")) if store.init(str(tmp / "new.db")) is None else None
updates.note_version(new)
check("a new data file has nothing to catch up on", updates.whats_new(new, text=log) == [] and store.get_settings(new)["seen_version"] == about.VERSION)
store.save_settings(c, {"setup_done": "1", "seen_version": ""})
updates.note_version(c)
check("one in use before this was kept sees this version's news", [s["version"] for s in updates.whats_new(c, text=log)] == [about.VERSION])
store.save_settings(c, {"seen_version": "0.0.1"})
check("after an update it sees everything since, newest first", [s["version"] for s in updates.whats_new(c, text=log)] == [about.VERSION, "0.0.2"])
app.whats_new_seen(c, {}, {})
check("then not again", app.whats_new(c, {}, {})["sections"] == [] and store.get_settings(c)["seen_version"] == about.VERSION)
check("but it can be looked at again", [s["version"] for s in app.whats_new(c, {"all": "1"}, {})["sections"]] == [about.VERSION])
app.CONFIG["demo"] = True
store.save_settings(c, {"seen_version": "0.0.1"})
check("never in the demo", app.whats_new(c, {}, {})["sections"] == [])
app.CONFIG["demo"] = False

# tidying
old = updates.folder() / f"Wealthwright-Setup-{about.VERSION}.exe"
old.write_bytes(b"x")
updates.tidy()
check("old installers are cleared away, the newer one stays", not old.exists() and path.exists() and not (updates.folder() / "installing").exists())

print(f"\n{len(fails)} failure(s)")
sys.exit(1 if fails else 0)
