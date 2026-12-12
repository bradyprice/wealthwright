"""Turn a PDF bank statement into a masked layout that's safe to share.

    python tools\\mask_statement.py "C:\\Users\\you\\Downloads\\statement.pdf" [OUT.html] [--no-open]

Writes data\\masked_statement.html (data\\ is git-ignored) and opens it in the browser. In it every
digit is 9 and every word that isn't on the KEEP list of statement headings is X's and x's of the
same length and case, so the layout (columns, date and amount formats, section headings)
survives while names, addresses, merchants, account numbers and amounts don't. Masked text is
gray, so anything that slipped through stands out in black. Nothing from the PDF is printed to
the console, error messages included. Check the page before sharing it.
"""
import html
import re
import sys
import traceback
import webbrowser
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import pdftext  # noqa: E402
from masking import KEEP, mask  # noqa: E402,F401

OUT = ROOT / "data" / "masked_statement.html"

PAGE = """<!doctype html>
<html lang="en"><head><meta charset="utf-8"><title>Masked statement</title>
<style>
  body {{ font: 15px/1.5 system-ui, sans-serif; margin: 0; background: #f4f5f7; color: #1d2330; }}
  header {{ background: #fff; border-bottom: 1px solid #dde1e7; padding: 20px 32px; }}
  h1 {{ font-size: 20px; margin: 0 0 6px; }}
  header p {{ margin: 4px 0; max-width: 820px; }}
  .key {{ font-family: Consolas, monospace; background: #f4f5f7; padding: 1px 5px; border-radius: 4px; }}
  details {{ margin-top: 10px; color: #5b6475; font-size: 13px; }}
  details pre {{ margin: 6px 0 0; }}
  main {{ padding: 24px 32px 48px; }}
  section {{ background: #fff; border: 1px solid #dde1e7; border-radius: 8px; margin-bottom: 20px; }}
  h2 {{ font-size: 13px; text-transform: uppercase; letter-spacing: .06em; color: #5b6475;
        margin: 0; padding: 10px 16px; border-bottom: 1px solid #eceef2; }}
  pre.page {{ margin: 0; padding: 12px 16px; overflow-x: auto; font: 12.5px/1.55 Consolas, monospace; }}
  .m {{ color: #b3b9c4; }}
  .empty {{ color: #a33; font-style: italic; }}
</style></head><body>
<header>
  <h1>Masked statement</h1>
  <p><span class="key"><span class="m">Gray</span></span> is masked: numbers are 9s, other words are Xxxx.
     Black is kept: statement headings and transaction types.</p>
  <p><b>Before sharing, scan the black text.</b> If any of it is personal (a name, address, merchant
     or number), don't share; tell Claude which kind of word got through.</p>
  <details><summary>Technical details</summary><pre>{tech}</pre></details>
</header>
<main>
{pages}
</main>
</body></html>
"""

def _where(e):
    """Exception type and code location only: an exception's message can quote the data."""
    frames = traceback.extract_tb(e.__traceback__)
    f = frames[-1] if frames else None
    return type(e).__name__ + (f" at {Path(f.filename).name} line {f.lineno}" if f else "")


def shade(masked_line):
    """HTML for one masked line, with the masked parts (Xxxx words, 9s) gray."""
    return re.sub(r"\b[Xx]+\b|9+", lambda m: f'<span class="m">{m.group()}</span>', html.escape(masked_line))


def main(argv):
    opts = [a for a in argv[1:] if a.startswith("--")]
    args = [a for a in argv[1:] if not a.startswith("--")]
    if not args:
        print(__doc__.strip().splitlines()[2].strip())
        return 2
    out = Path(args[1]) if len(args) > 1 else OUT
    try:
        raw = Path(args[0]).read_bytes()
    except OSError:
        print("Couldn't open that file. Check the path.")
        return 1
    try:
        doc, pages = pdftext.extract(raw)
        sections = []
        for i, page in enumerate(pages, 1):
            body = "\n".join(shade(mask(pdftext.render(line))) for line in page)
            if not page:
                body = '<span class="empty">No text on this page: probably a scanned image.</span>'
            sections.append(f'<section><h2>Page {i}</h2><pre class="page">{body}</pre></section>')
    except pdftext.PDFError as e:
        print(f"Couldn't read the PDF: {e}")
        return 1
    except Exception as e:  # noqa: BLE001
        print(f"The PDF reader failed: {_where(e)}")
        return 1
    st = doc.stats
    lines = sum(map(len, pages))
    tech = [
        f"pages: {len(pages)}   lines: {lines}   streams: {', '.join(sorted(st['filters'])) or 'uncompressed'}",
        f"unreadable characters (shown as ?): {st['unmapped']}   rotated text skipped: {st['rotated']}",
    ] + [f"font {name}: {desc}" for name, desc in sorted(st["fonts"].items())] + [
        f"page {i}: {d['content bytes']} content bytes, {d['shows']} text draws ({d['no font']} without a font), "
        f"{d['pieces']} pieces ({d['blank pieces']} blank), {d['bad operators']} bad operators, "
        f"xobjects {d['xobjects'] or 'none'}, {d['annotations']} annotations, "
        + (f"stopped {d['stopped']}" if d["stopped"] else "read to the end")
        + f", {d['inline image bytes']} inline image bytes skipped (image ends {d['inline images'] or 'none'}), operators: "
        + " ".join(f"{op}×{n}" for op, n in sorted(d["ops"].items(), key=lambda kv: -kv[1]))
        for i, d in enumerate(st["pages"], 1)]
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(PAGE.format(tech=html.escape("\n".join(tech)), pages="\n".join(sections)),
                   encoding="utf-8")
    print(f"Done: {len(pages)} page(s), {lines} line(s), {st['unmapped']} unreadable character(s).")
    print(f"Wrote {out}")
    if "--no-open" not in opts:
        webbrowser.open(out.resolve().as_uri())
    print("Check it for anything personal before telling Claude to read it.")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
