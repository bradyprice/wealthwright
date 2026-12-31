"""Wealthwright — a personal finance tracker that runs on your own computer.

    python app.py              # opens http://127.0.0.1:8765
    python app.py --port 9000 --db "D:/OneDrive/Wealthwright/finance.db" --no-browser
    python app.py --demo       # a made-up household on http://127.0.0.1:8770, to show people or try things out
    python app.py --new-user   # an empty practice copy on http://127.0.0.1:8771, to see what a new person sees

Only Python's standard library is used. Your data lives in one SQLite file.
"""
import argparse
import base64
import binascii
import datetime as dt
import hashlib
import html
import json
import mimetypes
import os
import re
import shutil
import socket
import sqlite3
import sys
import tempfile
import threading
import subprocess
import time
import traceback
import urllib.error
import urllib.request
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, unquote, urlparse

import about
import addons
import assistant
import insights
import backups
import demo
import inbox
import layouts
import mailer
import masking
import pdftext
import report
import simplefin
import store
import updates
from store import UserError

HERE = Path(__file__).resolve().parent


class Raw:
    """A non-JSON response, such as a file download."""

    def __init__(self, data, ctype, filename=None):
        self.data, self.ctype = data, ctype
        self.headers = {"Content-Disposition": f'attachment; filename="{filename}"'} if filename else {}
STATIC = HERE / "static"
CONFIG = {"db": str(about.data_dir() / "finance.db"), "port": 8765, "demo": False, "practice": False}
# The page as it was when this copy started, so it always matches the program behind it, even mid-update.
PAGES = {f.name: f.read_bytes() for f in STATIC.iterdir() if f.is_file()}
STAMP = about.stamp()
SERVER = None
# The page may only load its own files and Chart.js, and may only talk to this program.
PAGE_RULES = ("default-src 'self'; script-src 'self' https://cdnjs.cloudflare.com; style-src 'self' 'unsafe-inline'; "
              "img-src 'self' data:; object-src 'none'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'")

# What demo mode refuses: anything that reaches this computer's real files, Gmail sign-in, scheduled task or banks.
DEMO_BLOCKED = [("POST", r"/api/inbox/scan"), ("PUT", r"/api/inbox/settings"), ("PUT", r"/api/report/(auto|gmail)"),
                ("DELETE", r"/api/report/gmail"), ("POST", r"/api/report/(google|send)"), ("GET", r"/api/oauth/callback"),
                ("POST", r"/api/simplefin.*"), ("PUT", r"/api/simplefin.*"), ("DELETE", r"/api/simplefin.*"),
                ("PUT", r"/api/backups"), ("POST", r"/api/backups"), ("PUT", r"/api/updates"), ("POST", r"/api/updates/.*")]


# ---------------------------------------------------------------- routes

ROUTES = []


def route(method, pattern):
    def deco(fn):
        ROUTES.append((method, re.compile("^" + pattern + "$"), fn))
        return fn
    return deco


@route("GET", r"/api/bootstrap")
def bootstrap(conn, q, body):
    return {"accounts": store.accounts(conn), "categories": store.categories(conn),
            "account_types": store.ACCOUNT_TYPES, "db_path": "Demo data" if CONFIG["demo"] else CONFIG["db"],
            "backup_dir": "None in the demo" if CONFIG["demo"] else str(backups.folder(CONFIG["db"])), "backup_problem": backups.problem,
            "today": store.today(), "returns": len(store.find_returns(conn)), "suggestions": assistant.count(conn),
            "review": insights.review(conn)["open"],
            "household": store.get_settings(conn).get("household") or "", "demo": CONFIG["demo"], "practice": CONFIG["practice"],
            "update": None if CONFIG["demo"] or CONFIG["practice"] else updates.status(conn),
            "setup_done": store.get_settings(conn).get("setup_done") == "1", "version": about.VERSION, "stamp": STAMP}


def _db_key():
    return hashlib.sha256(CONFIG["db"].lower().encode()).hexdigest()[:16]


@route("GET", r"/api/version")
def version(conn, q, body):
    return {"app": about.NAME, "version": about.VERSION, "stamp": STAMP, "db": _db_key()}


@route("GET", r"/api/backups")
def get_backups(conn, q, body):
    if CONFIG["demo"]:
        return {"here": "None in the demo", "here_last": None, "folder": "", "folder_last": None, "problem": "", "suggestions": []}
    return backups.status(conn, CONFIG["db"])


@route("PUT", r"/api/backups")
def put_backups(conn, q, body):
    backups.set_folder(conn, CONFIG["db"], body.get("folder"))
    return backups.status(conn, CONFIG["db"])


@route("POST", r"/api/backups")
def backup_now(conn, q, body):
    backups.run(CONFIG["db"], now=True)
    if backups.problem:
        raise UserError(backups.problem)
    return backups.status(conn, CONFIG["db"])


@route("POST", r"/api/quit")
def quit_app(conn, q, body):
    out = {"ok": True}
    if (body or {}).get("page") and not (CONFIG["demo"] or CONFIG["practice"]):  # Quit on the page, not another copy or the installer
        s = updates.status(conn)
        if s["auto"] and s["ready"] and not s["problem"]:
            updates.state["on_exit"] = (updates.ready(conn), "0")
            out["updating"] = s["version"]
    if SERVER:
        threading.Timer(0.3, SERVER.shutdown).start()  # after this answer is sent
    return out


@route("GET", r"/api/whatsnew")
def whats_new(conn, q, body):
    if CONFIG["demo"] or CONFIG["practice"]:
        return {"version": about.VERSION, "sections": []}
    return {"version": about.VERSION, "sections": updates.whats_new(conn, everything=bool(q.get("all")))}


@route("POST", r"/api/whatsnew/seen")
def whats_new_seen(conn, q, body):
    store.save_settings(conn, {"seen_version": about.VERSION})
    return {"ok": True}


@route("GET", r"/api/updates")
def get_updates(conn, q, body):
    return updates.status(conn)


@route("PUT", r"/api/updates")
def put_updates(conn, q, body):
    return updates.save(conn, body)


@route("POST", r"/api/updates/look")
def look_for_updates(conn, q, body):
    s = updates.look(conn, force=True)
    if s["version"] and s["auto"]:
        updates.download(conn)
    return updates.status(conn)


@route("POST", r"/api/updates/install")
def install_update(conn, q, body):
    """Update now: close, then the installer puts the new version in and opens it again."""
    path = updates.download(conn)
    if not path:
        s = updates.status(conn)
        raise UserError(s["problem"] or (f"Version {s['version']} can't be installed from here. Download it from the release page instead."
                                         if s["version"] else "There's no newer version to install."))
    updates.state["on_exit"] = (path, "1")
    if SERVER:
        threading.Timer(0.3, SERVER.shutdown).start()
    return {"ok": True, "version": updates.status(conn)["version"]}


@route("GET", r"/api/dashboard")
def dashboard(conn, q, body):
    return store.dashboard(conn)


@route("GET", r"/api/budget")
def budget(conn, q, body):
    return store.budget(conn, q.get("month"))


@route("GET", r"/api/compare")
def compare(conn, q, body):
    return store.compare(conn, (q.get("months") or "").split(","))


@route("GET", r"/api/invest")
def invest(conn, q, body):
    return {"months": store.invest_history(conn, min(36, int(q.get("months") or 12)))}


@route("GET", r"/api/trends")
def trends(conn, q, body):
    return store.trends(conn, int(q.get("months") or 12))


# accounts
@route("GET", r"/api/accounts")
def list_accounts(conn, q, body):
    return store.accounts(conn)


@route("POST", r"/api/accounts")
def create_account(conn, q, body):
    return {"id": store.save_account(conn, body)}


@route("PUT", r"/api/accounts/(\d+)")
def update_account(conn, q, body, aid):
    return {"id": store.save_account(conn, body, int(aid))}


@route("DELETE", r"/api/accounts/(\d+)")
def delete_account(conn, q, body, aid):
    store.delete_account(conn, int(aid))
    return {"ok": True}


@route("GET", r"/api/accounts/(\d+)/balances")
def list_balances(conn, q, body, aid):
    return store.balances(conn, int(aid))


@route("POST", r"/api/accounts/(\d+)/balances")
def add_balances(conn, q, body, aid):
    entries = body.get("entries") or [body]
    for e in entries:
        store.set_balance(conn, int(aid), e.get("date") or store.today(), int(e["balance"]), e.get("source") or "manual")
    conn.commit()
    return {"saved": len(entries)}


@route("POST", r"/api/accounts/(\d+)/nothing-new")
def nothing_new(conn, q, body, aid):
    store.nothing_new(conn, int(aid))
    return {"ok": True}


@route("DELETE", r"/api/accounts/(\d+)/nothing-new")
def undo_nothing_new(conn, q, body, aid):
    store.undo_nothing_new(conn, int(aid))
    return {"ok": True}


@route("DELETE", r"/api/balances/(\d+)")
def delete_balance(conn, q, body, bid):
    conn.execute("DELETE FROM balances WHERE id=?", (int(bid),))
    conn.commit()
    return {"ok": True}


# transactions
@route("GET", r"/api/transactions")
def list_transactions(conn, q, body):
    r = store.transactions(conn, q)
    insights.attach_recurring(conn, r["transactions"])
    return r


@route("POST", r"/api/transactions")
def create_transaction(conn, q, body):
    return store.create_transaction(conn, body)


@route("POST", r"/api/transactions/bulk")
def bulk(conn, q, body):
    fields = {k: body[k] for k in ("category_id", "hidden", "add_tag", "remove_tag") if k in body}
    return {"updated": store.bulk_update(conn, body.get("ids") or [], fields)}


@route("GET", r"/api/tags")
def get_tags(conn, q, body):
    return {"tags": store.tag_list(conn)}


# recurring, the forecast and the Review page (insights.py)
@route("GET", r"/api/recurring")
def get_recurring(conn, q, body):
    return insights.find(conn) | {"forecast": insights.forecast(conn, q.get("account_id"), int(q.get("days") or 90))}


@route("PUT", r"/api/recurring")
def put_recurring(conn, q, body):
    insights.mark(conn, str(body.get("key") or ""), body.get("status"), body.get("cadence"))
    return {"ok": True}


@route("PUT", r"/api/recurring/share")
def put_share(conn, q, body):
    insights.save_share(conn, body.get("key"), body.get("pct"), body.get("cents"))
    return {"ok": True}


@route("PUT", r"/api/recurring/amount")
def put_recurring_amount(conn, q, body):
    insights.save_amount(conn, body.get("key"), body.get("cents"))
    return {"ok": True}


@route("POST", r"/api/transactions/(\d+)/recurring")
def repeats(conn, q, body, tid):
    return {"key": insights.mark_transaction(conn, int(tid), body.get("cadence"))}


@route("POST", r"/api/transactions/(\d+)/expected")
def expect_charge(conn, q, body, tid):
    return {"key": insights.expect_transaction(conn, int(tid))}


@route("PUT", r"/api/forecast")
def put_forecast(conn, q, body):
    if "account_id" in body:
        store.save_settings(conn, {"forecast_account": str(int(body["account_id"] or 0) or "")})
    if "floor" in body:
        store.save_settings(conn, {"forecast_floor": str(int(body["floor"] or 0))})
    return {"ok": True}


@route("GET", r"/api/review")
def get_review(conn, q, body):
    return insights.review(conn)


@route("PUT", r"/api/review")
def put_review(conn, q, body):
    if body.get("item"):
        insights.set_seen(conn, str(body["item"]), body.get("seen", True))
    if body.get("flag_again"):
        insights.forget_expected(conn, str(body["flag_again"]))
    insights.save_review_settings(conn, body)
    return insights.review(conn)


@route("GET", r"/api/reports")
def get_report(conn, q, body):
    return insights.period_report(conn, q.get("start"), q.get("end")) | {"history": insights.spending_history(conn)}


@route("GET", r"/api/reports/history")
def get_report_history(conn, q, body):
    return insights.spending_history(conn, f=insights.history_filter(q))


@route("GET", r"/api/reports/networth")
def get_networth(conn, q, body):
    return insights.networth_history(conn, fine=True)


@route("GET", r"/api/reports/networth\.csv")
def networth_csv(conn, q, body):
    return Raw(insights.networth_csv(conn, q.get("by", "month")).encode("utf-8-sig"), "text/csv; charset=utf-8", f"wealthwright-net-worth-{store.today()}.csv")


@route("GET", r"/api/reports\.csv")
def report_csv(conn, q, body):
    r = insights.period_report(conn, q.get("start"), q.get("end"))
    return Raw(insights.report_csv(conn, r["start"], r["end"]).encode("utf-8-sig"), "text/csv; charset=utf-8",
               f"wealthwright-report-{r['start']}-to-{r['end']}.csv")


@route("GET", r"/api/cards/(\d+)/cycle")
def get_card_cycle(conn, q, body, aid):
    return insights.card_cycle_info(conn, int(aid))


@route("PUT", r"/api/cards/(\d+)/cycle")
def put_card_cycle(conn, q, body, aid):
    insights.save_card_cycle(conn, int(aid), body)
    return {"ok": True}


@route("PUT", r"/api/cards/(\d+)/due")
def put_card_due(conn, q, body, aid):
    insights.save_card_due(conn, int(aid), (body or {}).get("amount"))
    return {"ok": True}


@route("DELETE", r"/api/cards/(\d+)/cycle")
def del_card_cycle(conn, q, body, aid):
    insights.forget_card_cycle(conn, int(aid))
    return {"ok": True}


@route("GET", r"/api/statements")
def get_statements(conn, q, body):
    if q.get("account_id"):
        return {"statements": insights.statements_for(conn, int(q["account_id"]))}
    return {"accounts": insights.statement_checks(conn)}


@route("POST", r"/api/statements")
def post_statement(conn, q, body):
    return insights.save_statement(conn, body)


@route("DELETE", r"/api/statements/(\d+)")
def del_statement(conn, q, body, sid):
    insights.delete_statement(conn, int(sid))
    return {"ok": True}


@route("GET", r"/api/transactions/(\d+)/rules")
def get_transaction_rules(conn, q, body, tid):
    return {"rules": store.transaction_rules(conn, int(tid))}


@route("GET", r"/api/transactions/(\d+)/transfer-match")
def transfer_match(conn, q, body, tid):
    return {"match": store.transfer_match(conn, int(tid))}


@route("PUT", r"/api/transactions/(\d+)")
def update_transaction(conn, q, body, tid):
    return store.update_transaction(conn, int(tid), body)


@route("DELETE", r"/api/transactions/(\d+)")
def delete_transaction(conn, q, body, tid):
    conn.execute("DELETE FROM transactions WHERE id=?", (int(tid),))
    conn.commit()
    return {"ok": True}


@route("PUT", r"/api/transactions/(\d+)/splits")
def splits(conn, q, body, tid):
    return store.set_splits(conn, int(tid), body.get("splits") or [], body.get("tags"))


# returns: purchases paired with a later credit
@route("GET", r"/api/returns")
def returns(conn, q, body):
    return {"pairs": store.find_returns(conn, int(q.get("days") or store.RETURN_WINDOW))}


@route("GET", r"/api/returns/reviewed")
def reviewed_returns(conn, q, body):
    return store.reviewed_returns(conn)


@route("POST", r"/api/returns/net-out")
def net_out_return(conn, q, body):
    return store.net_out_return(conn, body.get("purchase_id"), body.get("credit_id"), bool(body.get("undo")))


@route("POST", r"/api/returns/dismiss")
def dismiss_return(conn, q, body):
    return store.dismiss_return(conn, body.get("purchase_id"), body.get("credit_id"), bool(body.get("undo")))


# categories & rules
@route("POST", r"/api/categories")
def create_category(conn, q, body):
    return {"id": store.save_category(conn, body)}


@route("PUT", r"/api/categories/(\d+)")
def update_category(conn, q, body, cid):
    return {"id": store.save_category(conn, body, int(cid))}


@route("GET", r"/api/checklist")
def get_checklist(conn, q, body):
    return store.checklist(conn)


@route("POST", r"/api/checklist")
def add_checklist_item(conn, q, body):
    return {"id": store.save_checklist_item(conn, body)}


@route("PUT", r"/api/checklist/(\d+)")
def update_checklist_item(conn, q, body, iid):
    if "done" in body:
        store.tick_checklist(conn, int(iid), body["period"], body["done"])
    elif "move" in body:
        store.move_checklist_item(conn, int(iid), int(body["move"]))
    elif "indent" in body:
        store.indent_checklist_item(conn, int(iid), bool(body["indent"]))
    else:
        store.save_checklist_item(conn, body, int(iid))
    return {"ok": True}


@route("DELETE", r"/api/checklist/(\d+)")
def delete_checklist_item(conn, q, body, iid):
    conn.execute("UPDATE checklist_items SET parent_id=NULL WHERE parent_id=?", (int(iid),))  # sub-items stay, as main items
    conn.execute("DELETE FROM checklist_items WHERE id=?", (int(iid),))
    conn.commit()
    return {"ok": True}


@route("PUT", r"/api/categories/(\d+)/fund")
def put_fund(conn, q, body, cid):
    return store.save_fund(conn, int(cid), body or {})


@route("PUT", r"/api/fund-months")
def put_fund_month(conn, q, body):
    return store.save_fund_month(conn, body or {})


@route("POST", r"/api/fund-extras")
def post_fund_extra(conn, q, body):
    return store.add_fund_extra(conn, body or {})


@route("DELETE", r"/api/fund-extras/(\d+)")
def delete_fund_extra(conn, q, body, eid):
    return store.delete_fund_extra(conn, int(eid))


@route("GET", r"/api/categories/(\d+)/seasonal")
def get_seasonal(conn, q, body, cid):
    return store.seasonal_plan(conn, int(cid))


@route("PUT", r"/api/categories/(\d+)/seasonal")
def put_seasonal(conn, q, body, cid):
    return store.save_seasonal(conn, int(cid), body or {})


@route("DELETE", r"/api/categories/(\d+)")
def delete_category(conn, q, body, cid):
    store.delete_category(conn, int(cid), int(q["move_to"]) if q.get("move_to") else None)
    return {"ok": True}


@route("GET", r"/api/rules")
def list_rules(conn, q, body):
    return store.rules(conn)


def _save_and_apply(conn, body, rule_id=None):
    """Save a rule, then run it on past transactions: apply = 'uncategorized', 'all', or nothing."""
    rid = store.save_rule(conn, body, rule_id)
    mode = body.get("apply")
    applied = store.apply_rules(conn, rid, overwrite=(mode == "all")) if mode in ("uncategorized", "all") else 0
    tags = store.tag_rule_matches(conn, rid) if mode in ("uncategorized", "all") else {}
    # Matches the rule would change but left alone because they already have a category: worth saying so.
    skipped = store.apply_rules(conn, rid, overwrite=True, dry_run=True) if mode == "uncategorized" else 0
    return {"id": rid, "applied": applied, "skipped": skipped, "tags": tags}


@route("POST", r"/api/rules")
def create_rule(conn, q, body):
    return _save_and_apply(conn, body)


@route("PUT", r"/api/rules/(\d+)")
def update_rule(conn, q, body, rid):
    return _save_and_apply(conn, body, int(rid))


@route("POST", r"/api/rules/preview")
def preview_rule(conn, q, body):
    return store.rule_preview(conn, body.get("match_text"), body.get("account_id"),
                              body.get("amount_min"), body.get("amount_max"))


@route("DELETE", r"/api/rules/(\d+)")
def delete_rule(conn, q, body, rid):
    conn.execute("DELETE FROM rules WHERE id=?", (int(rid),))
    conn.commit()
    return {"ok": True}


@route("POST", r"/api/rules/apply")
def apply_rules(conn, q, body):
    return {"applied": store.apply_rules(conn)}


# import
@route("POST", r"/api/import/preview")
def import_preview(conn, q, body):
    return store.import_preview(conn, body)


@route("POST", r"/api/import/commit")
def import_commit(conn, q, body):
    return store.import_commit(conn, body)


@route("GET", r"/api/imports")
def list_imports(conn, q, body):
    return store.imports(conn)


@route("DELETE", r"/api/imports/(\d+)")
def undo_import(conn, q, body, iid):
    return {"removed": store.undo_import(conn, int(iid))}


# auto-import from the watched folder
SCAN_LOCK = threading.Lock()  # the page asks for a scan on load and on focus; never run two at once


@route("POST", r"/api/inbox/scan")
def inbox_scan(conn, q, body):
    with SCAN_LOCK:
        return inbox.scan(conn)


@route("GET", r"/api/inbox")
def inbox_list(conn, q, body):
    return {**inbox.settings(conn), "items": inbox.items(conn), **({"folder": "Downloads"} if CONFIG["demo"] else {})}


@route("PUT", r"/api/inbox/settings")
def inbox_settings(conn, q, body):
    inbox.save_settings(conn, body)
    with SCAN_LOCK:
        result = inbox.scan(conn)
    return {**result, "items": inbox.items(conn)}


@route("GET", r"/api/inbox/(\d+)/file")
def inbox_file(conn, q, body, iid):
    return inbox.file_payload(conn, int(iid))


@route("POST", r"/api/inbox/(\d+)/status")
def inbox_status(conn, q, body, iid):
    inbox.set_status(conn, int(iid), body.get("status"))
    return {"ok": True}


# settings, monthly report, export
@route("GET", r"/api/settings")
def get_settings(conn, q, body):
    return store.get_settings(conn)


@route("PUT", r"/api/settings")
def put_settings(conn, q, body):
    return store.save_settings(conn, {k: v for k, v in body.items() if k in (
        "report_to", "watch_enabled", "watch_folder", "household", "report_voice", "report_choice", "setup_done", "report_details")})


# the setup guide for new users
@route("GET", r"/api/setup")
def setup_status(conn, q, body):
    return store.setup_status(conn)


# dashboard and report parts, and add-ons
@route("GET", r"/api/layout/(dashboard|report)")
def get_layout(conn, q, body, where):
    return {"parts": addons.layout(conn, where)}


@route("PUT", r"/api/layout/(dashboard|report)")
def put_layout(conn, q, body, where):
    return {"parts": addons.save_layout(conn, where, body.get("parts"))}


@route("GET", r"/api/cards")
def dashboard_cards(conn, q, body):
    return {"parts": addons.layout(conn, "dashboard"), "cards": addons.run_cards(conn, "dashboard")}


@route("GET", r"/api/addons")
def list_addons(conn, q, body):
    own = [i for i in addons.load(conn) if i["id"].startswith("my-")]
    return {"addons": own, "folder": "Demo data" if CONFIG["demo"] else str(addons.folder(conn))}


@route("POST", r"/api/addons/check")
def check_addon(conn, q, body):
    return addons.check(conn, body.get("text"))


@route("POST", r"/api/addons")
def save_addon(conn, q, body):
    addon = addons.validate(addons.read_text(body.get("text")))
    if addon["type"] == "card":
        addons.check(conn, body.get("text"))  # don't keep a card that doesn't run
    return {"id": addons.save(conn, addon, body.get("replace")), "kind": addon["type"]}


@route("DELETE", r"/api/addons/([^/]+)")
def delete_addon(conn, q, body, aid):
    addons.remove(conn, unquote(aid))
    return {"ok": True}


@route("GET", r"/api/guide/(cards|banks)")
def ai_guide(conn, q, body, topic):
    """What to give an AI: the guide, plus category names for cards. Nothing with an amount, shop or account in it."""
    text = addons.guide(topic)
    return {"text": text + ("\n\n## My categories\n\n" + addons.describe(conn) if topic == "cards" else "")}


def _upload(body):
    try:
        return body.get("filename") or "", base64.b64decode(body.get("content") or "", validate=True)
    except (binascii.Error, ValueError):
        raise UserError("Couldn't read the uploaded file.")


@route("POST", r"/api/bank-layouts/mask")
def mask_upload(conn, q, body):
    name, raw = _upload(body)
    try:
        return {**masking.mask_file(name, raw), "name": masking.mask_name(name)}
    except pdftext.PDFError as e:
        raise UserError(f"Couldn't read this PDF: {e}.")


@route("POST", r"/api/bank-layouts/test")
def test_bank_layout(conn, q, body):
    name, raw = _upload(body)
    addon = addons.validate(addons.read_text(body.get("text")))
    if addon["type"] != "bank":
        raise UserError("That's a card, not a bank layout.")
    try:
        return {"name": addon["name"], **layouts.test(addon, name, raw)}
    except pdftext.PDFError as e:
        raise UserError(f"Couldn't read this PDF: {e}.")


# changes an AI suggested, and what it may see
@route("GET", r"/api/assistant")
def get_assistant(conn, q, body):
    return {"access": assistant.access(conn), "levels": assistant.ACCESS, "waiting": assistant.waiting(conn),
            "python": "python" if CONFIG["demo"] else sys.executable.replace("pythonw.exe", "python.exe"),
            "server": "mcp_server.py" if CONFIG["demo"] else str(HERE / "mcp_server.py"),
            "db": "finance.db" if CONFIG["demo"] else CONFIG["db"]}


@route("PUT", r"/api/assistant")
def put_assistant(conn, q, body):
    assistant.set_access(conn, body.get("access"))
    return {"access": assistant.access(conn)}


@route("POST", r"/api/assistant/(\d+)")
def decide_suggestion(conn, q, body, sid):
    assistant.decide(conn, int(sid), bool(body.get("approve")))
    return {"ok": True}


# automatic bank sync through SimpleFIN
@route("GET", r"/api/simplefin")
def simplefin_status(conn, q, body):
    return simplefin.status(conn)


@route("POST", r"/api/simplefin/connect")
def simplefin_connect(conn, q, body):
    return simplefin.connect(conn, body.get("token"))


@route("PUT", r"/api/simplefin/accounts")
def simplefin_match(conn, q, body):
    return simplefin.match(conn, body.get("accounts"))


@route("POST", r"/api/simplefin/sync")
def simplefin_sync(conn, q, body):
    with SCAN_LOCK:
        return simplefin.sync(conn, bool(body.get("force")))


@route("DELETE", r"/api/simplefin")
def simplefin_disconnect(conn, q, body):
    simplefin.disconnect(conn)
    return {"ok": True}


@route("GET", r"/api/report/auto")
def report_auto(conn, q, body):
    return mailer.auto_status(conn)


@route("PUT", r"/api/report/auto")
def report_auto_set(conn, q, body):
    mailer.set_auto(conn, bool(body.get("enabled")), CONFIG["db"], body.get("day"), body.get("progress_days"), body.get("start"), body.get("wait"))
    return mailer.auto_status(conn)


@route("PUT", r"/api/report/gmail")
def report_gmail(conn, q, body):
    mailer.save_account(conn, body.get("from"), body.get("password"))
    return mailer.auto_status(conn)


AFTER_GOOGLE = {"page": "/#/reports?tab=email&"}  # where in the page the sign-in began


@route("POST", r"/api/report/google")
def report_google_start(conn, q, body):
    AFTER_GOOGLE["page"] = "/#/setup?step=report&" if body.get("back") == "setup" else "/#/reports?tab=email&"
    redirect = f"http://127.0.0.1:{CONFIG['port']}/api/oauth/callback"
    return {"url": mailer.start_google(body.get("client_id"), body.get("client_secret"), redirect)}


@route("GET", r"/api/oauth/callback")
def report_google_done(conn, q, body):
    """Google sends the browser here after sign-in; go back to where it began either way."""
    try:
        mailer.finish_google(conn, q)
        target, msg = AFTER_GOOGLE["page"] + "gmail=connected", "Gmail connected."
    except UserError as e:
        target, msg = AFTER_GOOGLE["page"] + "gmail=" + quote(str(e)), str(e)
    page = (f'<!doctype html><meta charset="utf-8"><meta http-equiv="refresh" content="0;url={html.escape(target)}">'
            f'<title>Wealthwright</title><p style="font-family:system-ui">{html.escape(msg)} '
            f'<a href="{html.escape(target)}">Back to Wealthwright</a></p>')
    return Raw(page.encode(), "text/html; charset=utf-8")


@route("DELETE", r"/api/report/gmail")
def report_gmail_remove(conn, q, body):
    mailer.remove_account(conn)
    return mailer.auto_status(conn)


@route("POST", r"/api/report/send")
def report_send(conn, q, body):
    to = mailer.send(conn, body.get("month"), body.get("note") or "", body.get("to"), test=bool(body.get("test")))
    return {"sent_to": to}


@route("POST", r"/api/report")
def report_preview(conn, q, body):
    d = report.data(conn, body.get("month"))
    return {"month": d["month"], "label": d["label"], "subject": report.subject(d),
            "html": report.render_html(d, body.get("note") or ""), "attached": report.details_name(d) if d.get("details") else ""}


@route("GET", r"/api/report/transactions.pdf")
def report_transactions(conn, q, body):
    d = report.data(conn, q.get("month"), details=True)
    return Raw(report.details_pdf(d), "application/pdf", report.details_name(d))


@route("POST", r"/api/report/eml")
def report_eml(conn, q, body):
    d = report.data(conn, body.get("month"))
    to = body.get("to")
    if to and not (store.get_settings(conn).get("report_to") or "").strip():
        store.save_settings(conn, {"report_to": to})
    return Raw(report.eml(d, to or store.get_settings(conn).get("report_to"), body.get("note") or ""),
               "message/rfc822", f"Spending report {d['label']}.eml")


@route("GET", r"/api/export/transactions.csv")
def export(conn, q, body):
    return Raw(store.export_csv(conn, q).encode("utf-8-sig"), "text/csv; charset=utf-8",
               f"wealthwright-transactions-{store.today()}.csv")


# ---------------------------------------------------------------- server

class Handler(BaseHTTPRequestHandler):
    server_version = f"{about.NAME}/{about.VERSION}"

    def log_message(self, fmt, *args):  # keep the console quiet
        pass

    def _send(self, code, payload, ctype="application/json; charset=utf-8", extra=None):
        data = payload if isinstance(payload, bytes) else json.dumps(payload, default=str).encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(data)

    def _host_ok(self):
        # Refuse requests addressed to any other host name (guards against DNS-rebinding pages).
        host = (self.headers.get("Host") or "").split(":")[0].lower()
        return host in ("127.0.0.1", "localhost", "[::1]")

    def _handle(self, method):
        if not self._host_ok():
            return self._send(403, {"error": "Forbidden"})
        url = urlparse(self.path)
        path = url.path
        if not path.startswith("/api/"):
            return self._static(path) if method == "GET" else self._send(405, {"error": "Method not allowed"})
        if method != "GET" and "application/json" not in (self.headers.get("Content-Type") or ""):
            return self._send(415, {"error": "Send JSON"})
        q = {k: v[0] for k, v in parse_qs(url.query).items()}
        body = {}
        length = int(self.headers.get("Content-Length") or 0)
        if length:
            try:
                body = json.loads(self.rfile.read(length) or b"{}")
            except json.JSONDecodeError:
                return self._send(400, {"error": "Bad JSON"})
        if CONFIG["demo"] and any(m == method and re.fullmatch(rx, path) for m, rx in DEMO_BLOCKED):
            return self._send(400, {"error": "That's switched off in the demo."})
        if CONFIG["practice"] and (method, path) == ("PUT", "/api/report/auto") and body.get("enabled"):
            return self._send(400, {"error": "Automatic emails are switched off in a practice copy, so it can't change your real schedule."})
        if CONFIG["practice"] and path == "/api/backups" and method != "GET":
            return self._send(400, {"error": "A practice copy doesn't back up anywhere, so it can't mix with your real backups."})
        for m, rx, fn in ROUTES:
            match = rx.match(path)
            if m == method and match:
                conn = store.connect(CONFIG["db"])
                try:
                    if q.get("savings") == "0":  # a page with its savings switch off: leave savings categories out
                        store.leave_out_savings(conn)
                    result = fn(conn, q, body, *match.groups())
                    if isinstance(result, Raw):
                        return self._send(200, result.data, result.ctype, result.headers)
                    return self._send(200, result)
                except UserError as e:
                    conn.rollback()
                    return self._send(400, {"error": str(e)})
                except Exception as e:  # show the error in the page instead of a silent failure
                    conn.rollback()
                    traceback.print_exc()
                    return self._send(500, {"error": f"{type(e).__name__}: {e}"})
                finally:
                    conn.close()
        return self._send(404, {"error": "Not found"})

    def _static(self, path):
        rel = "index.html" if path in ("", "/") else path.lstrip("/")
        if rel not in PAGES:
            return self._send(404, b"Not found", "text/plain")
        ctype = mimetypes.guess_type(rel)[0] or "application/octet-stream"
        if ctype.startswith("text/") or ctype.endswith("javascript"):
            ctype += "; charset=utf-8"
        self._send(200, PAGES[rel], ctype, {"Content-Security-Policy": PAGE_RULES} if rel == "index.html" else None)

    def do_GET(self):
        self._handle("GET")

    def do_POST(self):
        self._handle("POST")

    def do_PUT(self):
        self._handle("PUT")

    def do_DELETE(self):
        self._handle("DELETE")


class Server(ThreadingHTTPServer):
    """Only one copy of Wealthwright may hold the port. On Windows, the usual SO_REUSEADDR lets a second copy bind the
    same port and quietly share it, so an old copy (with old code) can keep answering the browser."""
    allow_reuse_address = os.name != "nt"
    daemon_threads = True

    def server_bind(self):
        if os.name == "nt":
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()


def say(msg, bad=False):
    """Tell the person something. An installed copy has no window to print in, so problems get a message box."""
    print(msg)
    if bad and WINDOWLESS and os.name == "nt":
        import ctypes
        ctypes.windll.user32.MessageBoxW(None, msg, about.NAME, 0x40)


WINDOWLESS = sys.stdout is None


def _log_to_file():
    """With no window, errors go to a small log next to the data."""
    f = Path(CONFIG["db"]).parent / "log.txt"
    f.parent.mkdir(parents=True, exist_ok=True)
    sys.stdout = sys.stderr = open(f, "w" if f.exists() and f.stat().st_size > 500_000 else "a", encoding="utf-8", buffering=1)


def ask_running(port, path="/api/version", post=False):
    """What's answering on the port: None (nothing), a dict (a copy of this app), or "other"."""
    req = urllib.request.Request(f"http://127.0.0.1:{port}{path}", data=b"{}" if post else None,
                                 headers={"Content-Type": "application/json"}, method="POST" if post else "GET")
    try:
        with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(req, timeout=5) as r:
            data = json.loads(r.read(2000))
            return data if isinstance(data, dict) else "other"
    except urllib.error.HTTPError as e:
        return {"app": about.NAME, "old": True} if b'"Not found"' in e.read(200) else "other"
    except urllib.error.URLError as e:
        return None if isinstance(e.reason, (ConnectionRefusedError, TimeoutError)) else "other"
    except (OSError, ValueError):
        return "other"


def quit_running(port):
    """Ask the running copy to close, and wait until it has."""
    ask_running(port, "/api/quit", post=True)
    for _ in range(40):
        if ask_running(port) is None:
            return True
        time.sleep(0.25)
    return False


def make_way(port, no_browser):
    """Deal with a copy that's already running. True means carry on and start."""
    r = ask_running(port)
    if r is None:
        return True
    if r == "other" or r.get("app") != about.NAME:
        say(f"Another program is using port {port}, which {about.NAME} needs. Close it, or start {about.NAME} with --port and another number.", bad=True)
    elif r.get("old"):
        say(f"An older copy of {about.NAME} is still running. Close its window, then start it again.", bad=True)
    elif r.get("db") != _db_key():
        say(f"{about.NAME} is already running with a different data file. Quit that one first, or start this one with --port and another number.", bad=True)
    elif r.get("stamp") == STAMP:
        print(f"{about.NAME} is already running at http://127.0.0.1:{port}.")
        if not no_browser:
            webbrowser.open(f"http://127.0.0.1:{port}")
        sys.exit(0)
    else:
        print("Closing the older version that was running...")
        if quit_running(port):
            return True
        say(f"An older copy of {about.NAME} is still running and didn't close. Restart the computer, then start it again.", bad=True)
    sys.exit(1)


def wait_for_update(port, no_browser):
    """Opened again while a new version is going in: wait until it's open, or until its files are in place and then
    open it, since an update made when quitting doesn't open it by itself."""
    for _ in range(updates.STARTING):
        if isinstance(ask_running(port), dict):
            break
        if about.stamp() != STAMP:  # the new files are in
            time.sleep(5)
            subprocess.Popen([sys.executable, str(Path(__file__).resolve()), *sys.argv[1:], "--updated"], close_fds=True)
            return
        time.sleep(1)
    else:
        say(f"{about.NAME} is still being updated. Try again in a minute.", bad=True)
        return
    if not no_browser:
        webbrowser.open(f"http://127.0.0.1:{port}")


def practice_names():
    """Windows shares these between every copy on an account, so practice uses names of its own."""
    mailer.CRED_TARGET += " (practice)"
    mailer.OAUTH_TARGET += " (practice)"
    mailer.TASK_NAME += " (practice)"
    simplefin.TARGET += " (practice)"


def remove():
    """Run by the uninstaller: take away the scheduled task and saved sign-ins this copy set up. Data stays."""
    if not Path(CONFIG["db"]).exists():
        return
    conn = store.connect(CONFIG["db"])
    try:
        s = store.get_settings(conn)
        if s.get("auto_send") == "1":
            mailer.unschedule()
        if mailer.connected(s):
            mailer._cred_delete(mailer.CRED_TARGET)
            mailer._cred_delete(mailer.OAUTH_TARGET)
        if conn.execute("SELECT 1 FROM simplefin_accounts LIMIT 1").fetchone():
            mailer._cred_delete(simplefin.TARGET)
    finally:
        conn.close()


def open_data():
    """Back up, then open the data with this version, which may change how it's stored."""
    try:
        backups.before_update(CONFIG["db"], STAMP)
        backups.run(CONFIG["db"])
    except (OSError, sqlite3.Error) as e:
        say(f"{about.NAME} couldn't back up your data ({e}), so it stopped before changing anything. Is the disk full?", bad=True)
        sys.exit(1)
    store.init(CONFIG["db"])
    conn = store.connect(CONFIG["db"])
    try:
        backups.opened(conn, STAMP)
    finally:
        conn.close()


def reports_due():
    """The task runs every half hour: stop here when the open app has just checked, before touching the data."""
    conn = store.connect(CONFIG["db"])
    try:
        return mailer.check_due(conn, every=mailer.CHECK_EVERY - 5)
    except sqlite3.Error:
        return True  # not set up yet; open_data() sees to it
    finally:
        conn.close()


def main():
    global SERVER
    p = argparse.ArgumentParser(description="Wealthwright personal finance tracker")
    p.add_argument("--db", default=os.environ.get("WEALTHWRIGHT_DB", CONFIG["db"]), help="path to the SQLite database file")
    p.add_argument("--port", type=int, default=None)
    p.add_argument("--demo", action="store_true", help="open a made-up household instead of your own data")
    p.add_argument("--new-user", action="store_true", help="open an empty practice copy, to see what a new person sees")
    p.add_argument("--no-browser", action="store_true", help="don't open a browser tab")
    p.add_argument("--send-report", action="store_true",
                   help="send last month's report if it's due, then exit (run by the scheduled task)")
    p.add_argument("--quit", action="store_true", help="close the copy that's running, then exit")
    p.add_argument("--remove", action="store_true", help=argparse.SUPPRESS)
    p.add_argument("--updated", action="store_true", help=argparse.SUPPRESS)  # opened by the installer after an update
    p.add_argument("--version", action="version", version=f"{about.NAME} {about.VERSION}")
    args = p.parse_args()
    args.port = args.port or (8770 if args.demo else 8771 if args.new_user else int(os.environ.get("WEALTHWRIGHT_PORT", CONFIG["port"])))
    CONFIG.update(db=str(Path(args.db).expanduser().resolve()), port=args.port, demo=args.demo, practice=args.new_user and not args.demo)
    if args.demo:  # always in its own folder, whatever --db says, so it can never replace real data
        CONFIG["db"] = str(Path(tempfile.gettempdir()) / "wealthwright-demo" / "demo.db")
    elif args.new_user:  # its own folder and its own saved sign-ins, so it can't touch the real ones
        CONFIG["db"] = str(Path(tempfile.gettempdir()) / "wealthwright-new-user" / "finance.db")
        practice_names()
    if WINDOWLESS:
        _log_to_file()
    if args.quit or args.remove:
        for port in {args.port, 8770, 8771}:
            r = ask_running(port)
            if isinstance(r, dict) and r.get("stamp") == STAMP:  # only this copy, not another one on the computer
                quit_running(port)
        if args.remove:
            remove()
        return
    usual = not (args.send_report or args.demo or args.new_user)
    if usual and updates.can_install() and updates.installing() and not args.updated:
        wait_for_update(args.port, args.no_browser)
        return
    if usual:
        updates.tidy()
    if not args.send_report:
        make_way(args.port, args.no_browser)
    if usual and not args.updated and updates.at_start(CONFIG["db"], args.no_browser):
        return  # the installer puts the new version in and opens it
    if args.demo:
        shutil.rmtree(Path(CONFIG["db"]).parent, ignore_errors=True)
        demo.build(CONFIG["db"])
    elif args.new_user:  # start over each time
        shutil.rmtree(Path(CONFIG["db"]).parent, ignore_errors=True)
        for target in (mailer.CRED_TARGET, mailer.OAUTH_TARGET, simplefin.TARGET):
            mailer._cred_delete(target)
    Path(CONFIG["db"]).parent.mkdir(parents=True, exist_ok=True)
    if args.send_report and not (args.demo or args.new_user):
        if not reports_due():
            return
        open_data()
        conn = store.connect(CONFIG["db"])
        try:
            before = store.get_settings(conn).get("auto_send_last_run") or ""
            result = mailer.run_auto(conn)
            if json.dumps(result) not in before:  # every half hour: only what's new goes in the log
                print(result)
        finally:
            conn.close()
        return
    if args.demo or args.new_user:
        store.init(CONFIG["db"])
    else:
        open_data()
    conn = store.connect(CONFIG["db"])
    if not (args.demo or args.new_user):
        updates.note_version(conn)
    try:  # keep the scheduled task pointed at this copy of the app and this database
        if store.get_settings(conn).get("auto_send") == "1":
            mailer.schedule(CONFIG["db"])
    except UserError as e:
        print(f"Couldn't refresh the monthly report task: {e}")
    finally:
        conn.close()
    mimetypes.add_type("text/javascript", ".js")
    mimetypes.add_type("text/css", ".css")
    try:
        SERVER = Server(("127.0.0.1", args.port), Handler)
    except OSError:
        say(f"{about.NAME} couldn't open port {args.port}. If it's already starting, wait a moment and try again.", bad=True)
        sys.exit(1)
    url = f"http://127.0.0.1:{args.port}"
    print(f"Wealthwright is running at {url}\nData: {'made up, for showing people' if args.demo else 'empty, for practice' if args.new_user else CONFIG['db']}\nTo stop, click Quit in the page or close this window.")
    if not args.no_browser:
        threading.Timer(0.6, lambda: webbrowser.open(url)).start()
    stop = threading.Event()
    if not (args.demo or args.new_user):
        threading.Thread(target=backups.keep_going, args=(CONFIG["db"], stop), daemon=True).start()
        threading.Thread(target=mailer.keep_going, args=(CONFIG["db"], stop), daemon=True).start()
        threading.Thread(target=updates.keep_going, args=(CONFIG["db"], stop), daemon=True).start()
    try:
        SERVER.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        SERVER.server_close()
        stop.set()
        if not (args.demo or args.new_user):
            backups.run(CONFIG["db"])  # what changed since the last one
        if updates.state["on_exit"]:
            updates.run_installer(*updates.state["on_exit"])


if __name__ == "__main__":
    main()
