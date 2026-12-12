"""PDF text extraction and the statement masking tool, against a PDF built here with made-up text.

Run from anywhere: python tests/test_pdftext.py
"""
import base64
import hashlib
import re
import subprocess
import sys
import tempfile
import zlib
from pathlib import Path

APP = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(APP))
sys.path.insert(0, str(APP / "tools"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import pdftext  # noqa: E402
from mask_statement import mask  # noqa: E402
from pdfmaker import file_key, rc4  # noqa: E402

fails = []


def check(label, cond, detail=""):
    print(("PASS " if cond else "FAIL ") + label + (f"  [{detail}]" if detail and not cond else ""))
    if not cond:
        fails.append(label)


def stream(data, extra=b"", flate=True):
    if flate:
        data, extra = zlib.compress(data), extra + b" /Filter /FlateDecode"
    return data, extra  # formatted (and encrypted) when the file is written


def build(encrypt=None):
    page1 = b"""
BT /F1 10 Tf 1 0 0 1 36 700 Tm (ACCOUNT ACTIVITY) Tj ET
BT /F1 9 Tf 36 680 Td (11/04) Tj 60 0 Td [(ST) 20 (ARBUCKS) -300 (STORE 123)] TJ ET
BT /F1 9 Tf 1 0 0 1 520 680 Tm (-4.75) Tj ET
q 1 0 0 1 0 -20 cm BT /F2 9 Tf 36 680 Td <000100020003> Tj ET Q
BI /W 6 /H 1 /BPC 8 /CS /G ID  EI Q
EI
BI /W 4 /H 1 /BPC 8 /CS /G /F /AHx ID 00ff2800>EI
BI /W 3 /H 2 /BPC 8 /CS /CS0 ID xEI\xff(EI 7 junk
EI Q
""" + b"BI /W 40 /H 10 /BPC 8 /CS /G /F /Fl ID " + zlib.compress(bytes(400)) + b"""EI
BT /F1 9 Tf 36 620 Td (\\001\\002) Tj ET
"""
    page1b = base64.a85encode(b"/X1 Do BT /F1 9 Tf 0 1 -1 0 590 300 Tm (SIDEWAYS) Tj ET") + b"~>"
    cmap = b"""/CIDInit /ProcSet findresource begin 12 dict begin begincmap
1 begincodespacerange <0000> <FFFF> endcodespacerange
1 beginbfchar <0001> <0042> endbfchar
1 beginbfrange <0002> <0003> <0061> endbfrange
endcmap end end"""
    packed = {  # these three go into an object stream
        5: b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /FirstChar 32 /Widths 7 0 R"
           b" /Encoding << /BaseEncoding /WinAnsiEncoding /Differences [1 /dollar /five] >> >>",
        6: b"<< /Type /Font /Subtype /Type0 /BaseFont /ABCDEF+Test /Encoding /Identity-H"
           b" /DescendantFonts [11 0 R] /ToUnicode 12 0 R >>",
        11: b"<< /Type /Font /Subtype /CIDFontType2 /BaseFont /ABCDEF+Test /DW 600 /W [1 [500 500]] >>",
    }
    header, body = [], b""
    for num, obj in packed.items():
        header.append(b"%d %d" % (num, len(body)))
        body += obj + b"\n"
    header = b" ".join(header) + b"\n"
    objs = {
        1: b"<< /Type /Catalog /Pages 2 0 R >>",
        2: b"<< /Type /Pages /Kids [3 0 R 10 0 R] /Count 2"
           b" /Resources << /Font << /F1 5 0 R /F2 6 0 R >> /XObject << /X1 8 0 R >> >> >>",
        3: b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents [4 0 R 9 0 R] >>",
        4: stream(page1),
        7: b"[" + b" 500" * 95 + b"]",
        8: stream(b"BT /F1 9 Tf 36 680 Td (Payment Thank You) Tj ET",
                  b" /Type /XObject /Subtype /Form /BBox [0 0 612 792] /Matrix [1 0 0 1 0 -40]"),
        9: stream(page1b, b" /Filter /ASCII85Decode", flate=False),
        10: b"<< /Type /Page /Parent 2 0 R /Contents 13 0 R >>",
        12: stream(cmap),
        13: stream(b"BT /F1 9 Tf 36 700 Td (Page two total 1,234.56) Tj ET"),
        20: stream(header + body, b" /Type /ObjStm /N 3 /First %d" % len(header)),
    }
    title = b"Made-up (statement)"
    key, trailer = None, b""
    if encrypt == "aes":
        objs[21] = b"<< /Filter /Standard /V 4 /R 4 >>"
        trailer = b" /Encrypt 21 0 R"
    elif encrypt:
        o, p, id0 = bytes(range(32)), -3904, b"\x01\x23\x45\x67\x89\xab\xcd\xef" * 2
        v, r, key, u = file_key(encrypt.replace("-password", ""), o, p, id0)
        if encrypt.endswith("-password"):
            u = bytes(32)  # not what an empty password gives
        objs[21] = (b"<< /Filter /Standard /V %d /R %d /Length %d /P %d /O <%s> /U <%s> >>"
                    % (v, r, len(key) * 8, p, o.hex().encode(), u.hex().encode()))
        trailer = b" /Encrypt 21 0 R /ID [<%s> <%s>]" % (id0.hex().encode(), id0.hex().encode())

    def secret(num, data):
        if not key:
            return data
        return rc4(hashlib.md5(key + num.to_bytes(3, "little") + b"\0\0").digest()[:min(len(key) + 5, 16)], data)

    objs[22] = b"<< /Title <%s> >>" % secret(22, title).hex().encode()
    out = b"%PDF-1.5\n%\xe2\xe3\xcf\xd3\n"
    for num, obj in objs.items():
        if isinstance(obj, tuple):
            data = secret(num, obj[0])
            obj = b"<< /Length %d%s >>\nstream\n" % (len(data), obj[1]) + data + b"\nendstream"
        out += b"%d 0 obj\n" % num + obj + b"\nendobj\n"
    return out + b"trailer\n<< /Root 1 0 R /Info 22 0 R%s >>\n%%%%EOF\n" % trailer


def page_text(pdf):
    doc, pages = pdftext.extract(pdf)
    return doc, [[pdftext.render(line) for line in page] for page in pages]


pdf = build()
doc, text = page_text(pdf)
check("two pages, in order", len(text) == 2, len(text))
p1 = text[0]
check("five lines on page 1, top first", len(p1) == 5, p1)
check("plain text", p1[0].strip() == "ACCOUNT ACTIVITY", p1[0])
check("kerned pieces joined, wide kerning is a space", "STARBUCKS STORE 123" in p1[1], p1[1])
check("columns stay apart", p1[1].strip().startswith("11/04 ") and p1[1].endswith(" -4.75")
      and p1[1].index("-4.75") > 100, p1[1])
check("composite font through ToUnicode, cm applied", p1[2].strip() == "Bab", p1[2])
check("form XObject text, moved by its matrix", p1[3].strip() == "Payment Thank You", p1[3])
check("Differences glyph names, after an inline image", p1[4].strip() == "$5", p1[4])
check("rotated text skipped", doc.stats["rotated"] == 1, doc.stats["rotated"])
check("inline image ends found by size, then by search", doc.stats["pages"][0]["inline images"]
      == {"by size": 3, "by search": 1}, doc.stats["pages"][0]["inline images"])
check("page 2 inherits resources", text[1] == ["        Page two total 1,234.56"], text[1])
check("no unmapped characters", doc.stats["unmapped"] == 0, doc.stats["unmapped"])
check("fonts reported", set(doc.stats["fonts"]) == {"Helvetica", "ABCDEF+Test"}, doc.stats["fonts"])

for mode in ("rc4-40", "rc4-128"):
    try:
        edoc, etext = page_text(build(encrypt=mode))
        check(f"{mode} encrypted: same text", etext == text, etext)
        check(f"{mode} encrypted: strings decrypted", edoc.get(edoc.trailer["Info"])["Title"]
              == b"Made-up (statement)", edoc.get(edoc.trailer["Info"]))
    except pdftext.PDFError as e:
        check(f"{mode} encrypted: reads", False, str(e))
try:
    pdftext.extract(build(encrypt="rc4-40-password"))
    check("PDF needing a password refused", False)
except pdftext.PDFError as e:
    check("PDF needing a password refused", "password" in str(e), str(e))
try:
    pdftext.extract(build(encrypt="aes"))
    check("AES-encrypted PDF refused", False)
except pdftext.PDFError as e:
    check("AES-encrypted PDF refused, with its method", "V 4, R 4" in str(e), str(e))
try:
    pdftext.extract(b"hello STARBUCKS")
    check("non-PDF refused", False)
except pdftext.PDFError as e:
    check("non-PDF refused without quoting it", "STARBUCKS" not in str(e), str(e))

check("mask: digits and unknown words", mask("STARBUCKS 11/04 -4.75 Payment Jordan")
      == "XXXXXXXXX 99/99 -9.99 Payment Xxxxxx", mask("STARBUCKS 11/04 -4.75 Payment Jordan"))

tmp = Path(tempfile.mkdtemp())
(tmp / "s.pdf").write_bytes(pdf)
(tmp / "bad.pdf").write_bytes(b"%PDF-1.4\n1 0 obj << /Type /Catalog /Pages 2 0 R >> endobj\n"
                              b"2 0 obj << /Type /Page /Contents 3 0 R >> endobj\n"
                              b"3 0 obj << /Length 5 /Filter /LZWDecode >>\nstream\nSTARB\nendstream endobj")
script = str(APP / "tools" / "mask_statement.py")
run = subprocess.run([sys.executable, script, str(tmp / "s.pdf"), str(tmp / "m.html"), "--no-open"],
                     capture_output=True, text=True)
page = (tmp / "m.html").read_text(encoding="utf-8") if (tmp / "m.html").exists() else ""
masked = re.sub(r"<[^>]+>", "", page)
check("tool writes the masked page", run.returncode == 0 and "99/99" in masked
      and "XXXXXXXXX XXXXX 999" in masked and "Page 2" in masked, run.stdout + run.stderr)
check("masked parts gray, kept words not", '<span class="m">XXXXXXXXX</span>' in page
      and 'Payment <span class="m">Xxxxx</span>' in page, page[-1500:])
check("tool output holds no text from the PDF", "STARBUCKS" not in masked + run.stdout
      and "Thank" not in masked and "1,234" not in masked, masked)
run = subprocess.run([sys.executable, script, str(tmp / "bad.pdf"), str(tmp / "b.html"), "--no-open"],
                     capture_output=True, text=True)
check("tool reports an unsupported filter without quoting the file",
      run.returncode == 1 and "LZWDecode" in run.stdout and "STARB" not in run.stdout + run.stderr,
      run.stdout + run.stderr)

print(f"\n{len(fails)} failure(s)")
sys.exit(1 if fails else 0)
