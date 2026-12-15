"""Build the Windows package: the app plus Python's own small Windows build, so nobody has to install Python.

    python packaging/build.py                      # downloads Python (checked against its published checksum)
    python packaging/build.py --python-zip FILE    # uses one you already have
    python packaging/build.py --python-dir FOLDER  # uses a ready-made runtime folder (for trying things out)

Makes dist/Wealthwright (the program folder) and, if Inno Setup 6 is installed, dist/Wealthwright-Setup-X.Y.Z.exe.
"""
import argparse
import hashlib
import math
import os
import shutil
import struct
import subprocess
import sys
import urllib.request
import zipfile
import zlib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import about  # noqa: E402

DIST = ROOT / "dist"
OUT = DIST / about.NAME
# From https://www.python.org/ftp/python/index-windows.json. Change both together to move to a newer Python.
PYTHON_URL = "https://www.python.org/ftp/python/3.14.11/python-3.14.11-embeddable-amd64.zip"
PYTHON_SHA256 = "516a66eb4ac3e0ae7d3ec16ae637f7857b4e7e50bfd7655a66a3c483cfbc8c47"


def png(size):
    """The W mark as PNG bytes, drawn from its outline so there's no image file to keep in step."""
    pts = [(7, 10.5), (11.5, 22), (16, 12.5), (20.5, 22), (25, 10.5)]

    def dist(x, y):
        best = 99
        for (ax, ay), (bx, by) in zip(pts, pts[1:]):
            t = max(0, min(1, ((x - ax) * (bx - ax) + (y - ay) * (by - ay)) / ((bx - ax) ** 2 + (by - ay) ** 2)))
            best = min(best, math.hypot(x - ax - t * (bx - ax), y - ay - t * (by - ay)))
        return best

    unit = 32 / size
    rows = bytearray()
    for j in range(size):
        rows.append(0)
        for i in range(size):
            x, y = (i + .5) * unit, (j + .5) * unit
            cx, cy = min(max(x, 8), 24), min(max(y, 8), 24)  # rounded corners, radius 8
            box = max(0, min(1, (8 - math.hypot(x - cx, y - cy)) / unit + .5))
            ink = max(0, min(1, (max(1.4, unit * .75) - dist(x, y)) / unit + .5))
            rows += bytes(round(a + (255 - a) * ink) for a in (0x1f, 0x6f, 0x5c)) + bytes([round(255 * box)])

    def part(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
    return b"\x89PNG\r\n\x1a\n" + part(b"IHDR", struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0)) + \
        part(b"IDAT", zlib.compress(bytes(rows), 9)) + part(b"IEND", b"")


def icon(path):
    images = [(n, png(n)) for n in (16, 24, 32, 48, 64, 256)]
    head, at = struct.pack("<HHH", 0, 1, len(images)), 6 + 16 * len(images)
    for n, data in images:
        head += struct.pack("<4B2H2I", n % 256, n % 256, 0, 0, 1, 32, len(data), at)
        at += len(data)
    path.write_bytes(head + b"".join(d for _, d in images))


def runtime(args):
    target = OUT / "python"
    if args.python_dir:
        shutil.copytree(args.python_dir, target)
    else:
        z = Path(args.python_zip) if args.python_zip else DIST / PYTHON_URL.rsplit("/", 1)[1]
        if not z.exists():
            print("Downloading", PYTHON_URL)
            with urllib.request.urlopen(PYTHON_URL, timeout=120) as r:
                z.write_bytes(r.read())
        if hashlib.sha256(z.read_bytes()).hexdigest() != PYTHON_SHA256:
            sys.exit(f"{z} isn't the Python build this expects (its checksum is different). Nothing was built.")
        with zipfile.ZipFile(z) as f:
            f.extractall(target)
    # This Python only looks where its ._pth file says. Add the app's own folder, one level up.
    pth = next(target.glob("python*._pth"))
    lines = [x for x in pth.read_text(encoding="utf-8").splitlines() if x.strip() and not x.startswith("#") and x != ".."]
    pth.write_text("\n".join([*lines, ".."]) + "\n", encoding="utf-8")


def main():
    p = argparse.ArgumentParser(description=f"Build {about.NAME} for Windows")
    p.add_argument("--python-zip")
    p.add_argument("--python-dir")
    args = p.parse_args()
    if OUT.exists():
        shutil.rmtree(OUT)
    OUT.mkdir(parents=True)
    for f in ROOT.glob("*.py"):
        shutil.copy2(f, OUT)
    for folder in ("static", "cards", "docs"):
        shutil.copytree(ROOT / folder, OUT / folder)
    for f in ("README.md", "LICENSE.md", "CHANGELOG.md"):  # CHANGELOG feeds the What's new window
        if (ROOT / f).exists():
            shutil.copy2(ROOT / f, OUT)
    (OUT / "installed.txt").write_text("This copy was installed. Its data is in %LOCALAPPDATA%\\Wealthwright, not here.\n", encoding="utf-8")
    icon(OUT / "wealthwright.ico")
    runtime(args)
    r = subprocess.run([str(OUT / "python" / "python.exe"), str(OUT / "app.py"), "--version"], capture_output=True, text=True)
    if r.returncode or about.VERSION not in r.stdout:
        sys.exit(f"The packaged app doesn't start:\n{r.stdout}{r.stderr}")
    shutil.rmtree(OUT / "__pycache__", ignore_errors=True)
    print(f"Built {OUT} ({sum(f.stat().st_size for f in OUT.rglob('*') if f.is_file()) / 1e6:.0f} MB): {r.stdout.strip()} starts")

    iscc = shutil.which("iscc") or next((str(c) for v in ("ProgramFiles(x86)", "ProgramFiles", "LOCALAPPDATA") if os.environ.get(v)
                                         for c in (Path(os.environ[v]) / "Inno Setup 6" / "ISCC.exe", Path(os.environ[v]) / "Programs" / "Inno Setup 6" / "ISCC.exe")
                                         if c.exists()), None)
    if not iscc:
        print("Inno Setup 6 isn't installed, so no installer was made (https://jrsoftware.org/isinfo.php).")
        return
    subprocess.run([iscc, "/Qp", f"/DVersion={about.VERSION}", str(ROOT / "packaging" / "wealthwright.iss")], check=True)
    setup = DIST / f"{about.NAME}-Setup-{about.VERSION}.exe"
    print(f"Built {setup}\nSHA-256 {hashlib.sha256(setup.read_bytes()).hexdigest()}")


if __name__ == "__main__":
    main()
