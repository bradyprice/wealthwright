"""The app's name, version, and where an installed copy keeps its data."""
import hashlib
import os
from pathlib import Path

NAME = "Wealthwright"
VERSION = "0.10.18"
REPO = "bradyprice/wealthwright"  # where new versions come from
HERE = Path(__file__).resolve().parent
INSTALLED = (HERE / "installed.txt").exists()  # put there by the Windows installer


def data_dir():
    """Installed copies keep data apart from the program, so updating or uninstalling never touches it."""
    if INSTALLED and os.environ.get("LOCALAPPDATA"):
        return Path(os.environ["LOCALAPPDATA"]) / NAME
    return HERE / "data"


def stamp():
    """Changes whenever the program does, so a newly started copy can tell that the running one is older."""
    h = hashlib.sha256()
    for f in sorted([*HERE.glob("*.py"), *(HERE / "static").glob("*"), *(HERE / "cards").glob("*.json")]):
        h.update(f.name.encode() + b"\0" + f.read_bytes())
    return h.hexdigest()[:16]
