"""Starting, replacing and quitting real copies of the app on a spare port, and where an installed copy keeps its data.

Run from anywhere: python tests/test_running.py
"""
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

APP = Path(__file__).resolve().parent.parent
tmp = Path(tempfile.mkdtemp())
fails, procs = [], []


def check(label, cond, detail=""):
    print(("PASS " if cond else "FAIL ") + label + (f"  [{detail}]" if detail and not cond else ""))
    if not cond:
        fails.append(label)


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def get(path):
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}{path}", timeout=5) as r:
            return r.read().decode("utf-8")
    except OSError:
        return ""


def start(folder, *args, env=None):
    p = subprocess.Popen([sys.executable, str(folder / "app.py"), "--no-browser", "--port", str(port), *args],
                         stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8",
                         env={**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONUNBUFFERED": "1", **(env or {})})
    procs.append(p)
    return p


def wait_up(p):
    for _ in range(80):
        v = get("/api/version")
        if v or p.poll() is not None:
            return json.loads(v or "{}")
        time.sleep(0.25)
    return {}


def copy(name):
    folder = tmp / name
    shutil.copytree(APP, folder, ignore=shutil.ignore_patterns(".git", "data", "__pycache__", "tests", "dist"))
    return folder


try:
    port = free_port()
    old, new = copy("old"), copy("new")
    db = ["--db", str(tmp / "d" / "finance.db")]
    a = start(old, *db)
    v = wait_up(a)
    check("it starts and says which version it is", v.get("app") == "Wealthwright" and v.get("version") and v.get("stamp"), v)
    check("the version doesn't give away where the data is", str(tmp) not in json.dumps(v))

    b = start(old, *db)
    out = b.communicate(timeout=30)[0]
    check("starting the same version again leaves the first one running", b.returncode == 0 and "already running" in out and a.poll() is None, out)

    # An update lands while the old copy is open: its page must stay the one it started with.
    was = get("/app.js")
    for folder in (old, new):
        with open(folder / "static" / "app.js", "a", encoding="utf-8") as f:
            f.write("\n// a newer page\n")
    check("a running copy keeps showing the page it started with", was and get("/app.js") == was)
    c = start(new, *db)
    for _ in range(60):
        if a.poll() is not None and get("/api/version"):
            break
        time.sleep(0.25)
    check("starting a newer version closes the older one and takes over", a.poll() == 0 and c.poll() is None
          and json.loads(get("/api/version") or "{}").get("stamp") not in (None, v["stamp"]) and "a newer page" in get("/app.js"), (a.poll(), c.poll()))

    d = start(old, "--db", str(tmp / "other" / "finance.db"))
    out = d.communicate(timeout=30)[0]
    check("it won't close a copy using a different data file", d.returncode == 1 and "different data file" in out and c.poll() is None, out)
    check("and doesn't create that data file", not (tmp / "other" / "finance.db").exists())

    q = start(new, "--quit")
    q.communicate(timeout=30)
    check("--quit closes it", q.returncode == 0 and c.wait(timeout=15) == 0 and not get("/api/version"), (q.returncode, c.poll()))

    class Stub(BaseHTTPRequestHandler):
        body = b'{"error": "Not found"}'

        def do_GET(self):
            self.send_response(404)
            self.send_header("Content-Length", str(len(self.body)))
            self.end_headers()
            self.wfile.write(self.body)

        def log_message(self, *a):
            pass

    stub = HTTPServer(("127.0.0.1", port), Stub)
    threading.Thread(target=stub.serve_forever, daemon=True).start()
    e = start(new, *db)
    out = e.communicate(timeout=30)[0]
    check("a copy too old to ask is explained, not opened", e.returncode == 1 and "older copy" in out, out)
    Stub.body = b"<h1>Some other program</h1>"
    e = start(new, *db)
    out = e.communicate(timeout=30)[0]
    check("another program on the port is explained", e.returncode == 1 and "Another program" in out, out)
    stub.shutdown()
    stub.server_close()

    # Windows shares sign-ins and scheduled tasks between copies, so nothing practice does may use the real names.
    code = """import sys; sys.path.insert(0, sys.argv[1]); import app, mailer, simplefin
used = []
mailer._schtasks = lambda *a: used.append(a[a.index("/TN") + 1]) or type("R", (), {"returncode": 0})
app.practice_names(); mailer.unschedule(); mailer.schedule("x.db")
print(all(n.endswith("(practice)") for n in used + [mailer.CRED_TARGET, mailer.OAUTH_TARGET, simplefin.TARGET]), len(used))"""
    r = subprocess.run([sys.executable, "-c", code, str(new)], capture_output=True, text=True)
    check("practice never uses the real schedule or sign-in names", r.stdout.split() == ["True", "2"], r.stdout + r.stderr)

    # The practice copy starts empty every time and leaves everything else alone.
    temp = tmp / "temp"
    temp.mkdir()
    here = {"TEMP": str(temp), "TMP": str(temp)}

    def call(method, path, body):
        req = urllib.request.Request(f"http://127.0.0.1:{port}{path}", json.dumps(body).encode(), {"Content-Type": "application/json"}, method=method)
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                return r.status, r.read().decode()
        except urllib.error.HTTPError as err:
            return err.code, err.read().decode()
    for turn in (1, 2):
        n = start(new, "--new-user", *db, env=here)
        wait_up(n)
        boot = json.loads(get("/api/bootstrap") or "{}")
        check(f"practice start {turn} is empty and at the setup guide", boot.get("practice") and not boot.get("accounts") and not boot.get("setup_done"), boot.get("accounts"))
        check("its data is in the temp folder, whatever --db says", str(temp).lower() in boot.get("db_path", "").lower(), boot.get("db_path"))
        call("POST", "/api/accounts", {"name": "Practice", "type": "checking"})
        code, said = call("PUT", "/api/report/auto", {"enabled": True})
        check("it can't change the real email schedule", code == 400 and "practice" in said, said)
        start(new, "--quit").communicate(timeout=30)
        n.wait(timeout=15)

    # Installed by the Windows installer: the data lives apart from the program.
    (new / "installed.txt").write_text("", encoding="utf-8")
    home = tmp / "home"
    if os.name == "nt":  # while an update is going in, a second start waits; the installer opens the new one with --updated
        mark = temp / "Wealthwright-update" / "installing"
        mark.parent.mkdir(parents=True, exist_ok=True)
        mark.write_text(str(time.time()), encoding="utf-8")
        waiting = start(new, env={"LOCALAPPDATA": str(home), **here})
        time.sleep(4)
        check("a start during an update waits", waiting.poll() is None and not get("/api/version"))
        i = start(new, "--updated", env={"LOCALAPPDATA": str(home), **here})
        check("the copy the installer opens starts anyway", wait_up(i).get("app") == "Wealthwright")
        check("and the waiting one then leaves it be", waiting.wait(timeout=20) == 0 and not mark.exists())
    else:
        i = start(new, env={"LOCALAPPDATA": str(home)})
        wait_up(i)
    check("an installed copy keeps its data outside the program folder", (home / "Wealthwright" / "finance.db").exists() and not (new / "data").exists())
    r = start(new, "--remove", env={"LOCALAPPDATA": str(home)})
    out = r.communicate(timeout=60)[0]
    check("uninstalling closes it and leaves the data", r.returncode == 0 and i.wait(timeout=15) == 0 and (home / "Wealthwright" / "finance.db").exists(), out)
finally:
    for p in procs:
        if p.poll() is None:
            p.kill()
    shutil.rmtree(tmp, ignore_errors=True)

print(f"\n{len(fails)} failure(s)")
sys.exit(1 if fails else 0)
