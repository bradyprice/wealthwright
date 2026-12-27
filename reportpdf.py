"""The PDF attached to the emailed report: every transaction, by category (standard library only).

Mail apps can't fold sections open inside an email, and Gmail on a computer shows an attached web page as code, so
it's a PDF, which they all open. The first page lists the categories; tapping one goes to its transactions. Pages are
narrow so they're readable on a phone.
"""
import zlib

W, H, M = 420, 720, 26  # page size and margin, in points
INK, MUTED, LINE, GREEN, PALE = "0.11 0.14 0.13", "0.40 0.44 0.42", "0.89 0.91 0.89", "0.12 0.44 0.36", "0.95 0.96 0.95"
# Helvetica's own widths for characters 32 to 126, in thousandths of the type size
WIDTHS = [int(x) for x in (
    "278 278 355 556 556 889 667 191 333 333 389 584 278 333 278 278 556 556 556 556 556 556 556 556 556 556 278 278 584 584 584 556 "
    "1015 667 667 722 722 667 611 778 722 278 500 667 556 833 722 778 667 778 722 667 611 722 667 944 667 667 611 278 278 278 469 556 "
    "333 556 556 500 556 556 278 556 556 222 222 500 222 833 556 556 556 556 333 500 278 556 500 722 500 500 500 334 260 334 584").split()]


def _width(text, size, bold=False):
    w = sum(WIDTHS[ord(ch) - 32] if 32 <= ord(ch) <= 126 else 600 for ch in text) * size / 1000
    return w * 1.07 if bold and any(ch.isalpha() for ch in text) else w  # digits are the same width in bold


def _fit(text, size, room, bold=False):
    text = " ".join(str(text or "").split())
    if _width(text, size, bold) <= room:
        return text
    while text and _width(text + "…", size, bold) > room:
        text = text[:-1]
    return text.rstrip() + "…"


def _escape(text):
    """As a PDF string. Its built-in fonts only have Western European letters; anything else becomes a question mark."""
    return b"(" + text.encode("cp1252", "replace").replace(b"\\", b"\\\\").replace(b"(", b"\\(").replace(b")", b"\\)") + b")"


class _Doc:
    def __init__(self):
        self.pages = []  # [{"ops": [...], "links": [(box, name)]}]
        self.places = {}  # name -> (page number, y)
        self.new_page()

    def new_page(self):
        self.pages.append({"ops": [], "links": []})
        self.y = H - M

    def room(self, need):
        """True if a new page had to be started to fit `need` points."""
        if self.y - need >= M + 16:
            return False
        self.new_page()
        return True

    def text(self, x, text, size=10, color=INK, bold=False, right=False):
        if right:
            x -= _width(text, size, bold)
        self.pages[-1]["ops"].append(b"BT /F%d %g Tf %s rg %.2f %.2f Td %s Tj ET"
                                     % (2 if bold else 1, size, color.encode(), x, self.y, _escape(text)))

    def box(self, y, height, color):
        self.pages[-1]["ops"].append(b"%s rg %g %.2f %g %.2f re f" % (color.encode(), M, y, W - 2 * M, height))

    def link(self, top, bottom, name):
        self.pages[-1]["links"].append(((M, bottom, W - M, top), name))

    def place(self, name, above):
        self.places[name] = (len(self.pages) - 1, min(H, self.y + above))

    def bytes(self, title):
        n = len(self.pages)
        for i, p in enumerate(self.pages):
            self.y = 16
            p["ops"].append(b"")
            for x, t, right in ((M, "Back to the list" if i else "", False), (W - M, f"{i + 1} of {n}", True)):
                if t:
                    x -= _width(t, 8.5) if right else 0
                    p["ops"].append(b"BT /F1 8.5 Tf %s rg %.2f 16 Td %s Tj ET" % ((MUTED if right else GREEN).encode(), x, _escape(t)))
            if i:
                p["links"].append(((M, 8, M + 90, 30), "top"))
        objs = [b"<< /Type /Catalog /Pages 2 0 R >>", None,
                b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>",
                b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold /Encoding /WinAnsiEncoding >>",
                b"<< /Title " + _escape(title) + b" >>"]
        first = len(objs) + 1  # each page is two objects: itself, then what's drawn on it
        objs[1] = b"<< /Type /Pages /Count %d /Kids [%s] >>" % (n, b" ".join(b"%d 0 R" % (first + 2 * i) for i in range(n)))
        for i, p in enumerate(self.pages):
            notes = b"".join(
                b"<< /Type /Annot /Subtype /Link /Border [0 0 0] /Rect [%.2f %.2f %.2f %.2f] /Dest [%d 0 R /XYZ 0 %.2f null] >> "
                % (*box, first + 2 * self.places[name][0], self.places[name][1]) for box, name in p["links"])
            objs.append(b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 %d %d] /Resources << /Font << /F1 3 0 R /F2 4 0 R >> >> "
                        b"/Contents %d 0 R /Annots [%s] >>" % (W, H, first + 2 * i + 1, notes))
            data = zlib.compress(b"\n".join(p["ops"]))
            objs.append(b"<< /Length %d /Filter /FlateDecode >>\nstream\n" % len(data) + data + b"\nendstream")
        out, at = b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n", []
        for i, o in enumerate(objs):
            at.append(len(out))
            out += b"%d 0 obj\n" % (i + 1) + o + b"\nendobj\n"
        start = len(out)
        out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objs) + 1) + b"".join(b"%010d 00000 n \n" % a for a in at)
        return out + b"trailer\n<< /Size %d /Root 1 0 R /Info 5 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objs) + 1, start)


def build(title, sections, money, day):
    """`sections`: report._details(). `money(cents)` and `day(iso)` write amounts and dates the way the report does."""
    d, right = _Doc(), W - M
    d.place("top", M)
    d.y -= 16
    d.text(M, _fit(title, 19, W - 2 * M, True), 19, bold=True)
    d.y -= 17
    d.text(M, "Tap a category to go to its transactions. A minus is money that came back.", 9.5, MUTED)

    def split(g):  # a category with sub-categories lists them too
        return len(g["parts"]) > 1 or g["parts"][0]["name"] != g["name"]

    buckets = {g["id"]: f"{si}.{gi}" for si, s in enumerate(sections) for gi, g in enumerate(s["groups"]) if g.get("id")}

    for si, s in enumerate(sections):
        d.room(70)
        d.y -= 27
        d.text(M, s["title"], 12, GREEN, bold=True)
        d.y -= 6
        for gi, g in enumerate(s["groups"]):
            d.room(22)
            d.box(d.y, 0.6, LINE)
            top = d.y
            d.y -= 15
            d.text(M, _fit(g["name"], 11, 230, True), 11, bold=True)
            d.text(right, money(g["total"]), 11, bold=True, right=True)
            d.y -= 6
            d.link(top, d.y, f"{si}.{gi}" if split(g) else buckets.get(g["parts"][0].get("bucket"), f"{si}.{gi}"))
            for pi, p in enumerate(g["parts"] if split(g) else []):
                d.room(16)
                top = d.y
                d.y -= 10
                d.text(M + 14, _fit(p["name"], 9.5, 230), 9.5, MUTED)
                d.text(right, money(p["total"]), 9.5, MUTED, right=True)
                d.y -= 5
                d.link(top, d.y, buckets.get(p.get("bucket"), f"{si}.{gi}.{pi}"))  # a bucket: to what was bought from it

    if len(d.pages) == 1:  # the list has the first page to itself; if it ran over, carry on below it
        d.new_page()
    for si, s in enumerate(sections):
        for gi, g in enumerate(s["groups"]):
            if d.y < H - M:
                d.y -= 16
            d.room(95)

            def heading(more=""):
                d.box(d.y - 24, 24, PALE)
                d.y -= 16
                d.text(M + 8, _fit(g.get("head", g["name"]) + more, 12, 260, True), 12, bold=True)
                d.text(right - 8, money(g["total"]), 12, bold=True, right=True)
                d.y -= 8
            d.place(f"{si}.{gi}", 6)
            heading()
            for pi, p in enumerate(g["parts"]):
                if d.room(48):
                    heading(" (continued)")
                d.place(f"{si}.{gi}.{pi}", 6)
                if split(g):
                    d.y -= 18
                    d.text(M + 8, _fit(p["name"], 10, 250, True), 10, GREEN, bold=True)
                    d.text(right - 8, money(p["total"]), 10, GREEN, bold=True, right=True)
                    d.y -= 6
                if p["note"]:
                    d.y -= 12
                    d.text(M + 8, _fit(p["note"], 9.5, W - 2 * M - 16), 9.5, MUTED)
                    d.y -= 5
                for i, r in enumerate(p["rows"]):
                    if d.room(17):
                        heading(" (continued)")
                    elif i:
                        d.box(d.y, 0.5, LINE)
                    d.y -= 12
                    amount = money(r["amount"])
                    d.text(M + 8, day(r["date"]), 9.5, MUTED)
                    d.text(M + 50, _fit(r["payee"], 10, W - 2 * M - 70 - _width(amount, 10)), 10)
                    d.text(right - 8, amount, 10, GREEN if r["amount"] < 0 else INK, right=True)
                    d.y -= 5
    return d.bytes(title)
