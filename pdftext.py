"""Text with positions from a PDF, standard library only.

Enough of the PDF format for bank statements: objects (also inside object streams), Flate,
ASCII85 and ASCIIHex streams, simple and composite fonts with ToUnicode maps, form XObjects,
and RC4 encryption with an empty open-password (V 1/2, R 2/3; Chase uses this). Not supported:
AES encryption, files that need a password, LZW/RunLength streams, and scanned (image-only)
pages. PDFError messages describe the file's structure and never quote its text, so they are
safe to show.

    doc, pages = extract(raw_bytes)      # pages -> lines -> Chunks (left to right)
    render(line)                         # one line as text, columns roughly where they print
"""
import base64
import hashlib
import math
import re
import zlib
from collections import namedtuple


class PDFError(Exception):
    """A problem with the file's structure. The message never contains the document's text."""


class Name(str):
    pass


class Op(str):
    """A bare keyword: an operator in a content stream."""


Ref = namedtuple("Ref", "num gen")
Chunk = namedtuple("Chunk", "x y x_end size text")  # PDF points, origin bottom-left


class Stream:
    def __init__(self, d, raw):
        self.dict, self.raw, self.key = d, raw, None  # key: RC4 key when the file is encrypted


# ---------------------------------------------------------------- object syntax

WS = b" \t\r\n\x0c\x00"
DELIM = b"()<>[]{}/%"
_NUM = re.compile(rb"[+-]?(?:\d+\.?\d*|\.\d+)")
_REF = re.compile(rb"\s+(\d+)\s+R(?![^\s()<>\[\]{}/%\x00])")
_WORD = re.compile(rb"[^\s()<>\[\]{}/%\x00]+")
_OCTAL = re.compile(rb"[0-7]{1,3}")
_ESC = {ord("n"): b"\n", ord("r"): b"\r", ord("t"): b"\t", ord("b"): b"\b", ord("f"): b"\f"}


def _skip(data, pos):
    n = len(data)
    while pos < n:
        c = data[pos]
        if c in WS:
            pos += 1
        elif c == 0x25:  # % comment
            while pos < n and data[pos] not in b"\r\n":
                pos += 1
        else:
            break
    return pos


def _hex(s):
    s = re.sub(rb"[^0-9A-Fa-f]", b"", s)
    return bytes.fromhex((s + b"0" if len(s) % 2 else s).decode())


def _literal(data, pos):
    out, depth, pos, n = bytearray(), 1, pos + 1, len(data)
    while pos < n:
        c = data[pos]
        if c == 0x5C:  # backslash
            pos += 1
            if pos >= n:
                break
            e = data[pos]
            if e in _ESC:
                out += _ESC[e]
                pos += 1
            elif 0x30 <= e <= 0x37:
                m = _OCTAL.match(data, pos)
                out.append(int(m.group(), 8) & 0xFF)
                pos = m.end()
            elif e == 0x0D:  # line continuation
                pos += 2 if data[pos + 1:pos + 2] == b"\n" else 1
            elif e == 0x0A:
                pos += 1
            else:
                out.append(e)
                pos += 1
            continue
        if c == 0x28:
            depth += 1
        elif c == 0x29:
            depth -= 1
            if depth == 0:
                return bytes(out), pos + 1
        out.append(c)
        pos += 1
    raise PDFError("unterminated string")


def parse(data, pos):
    """One object starting at pos: (object, position after it). Keywords come back as Op."""
    pos = _skip(data, pos)
    if pos >= len(data):
        raise PDFError("unexpected end of data")
    c = data[pos]
    if c == 0x2F:  # /Name
        m = _WORD.match(data, pos + 1)
        raw = m.group() if m else b""
        name = re.sub(rb"#([0-9A-Fa-f]{2})", lambda h: bytes([int(h.group(1), 16)]), raw)
        return Name(name.decode("latin-1")), pos + 1 + len(raw)
    if c == 0x3C:  # << dict >> or <hex>
        if data[pos + 1:pos + 2] == b"<":
            d, pos = {}, pos + 2
            while True:
                pos = _skip(data, pos)
                if data[pos:pos + 2] == b">>":
                    return d, pos + 2
                key, pos = parse(data, pos)
                val, pos = parse(data, pos)
                if isinstance(key, Name):
                    d[str(key)] = val
        end = data.find(b">", pos)
        if end < 0:
            raise PDFError("unterminated hex string")
        return _hex(data[pos + 1:end]), end + 1
    if c == 0x5B:  # [ array ]
        arr, pos = [], pos + 1
        while True:
            pos = _skip(data, pos)
            if pos >= len(data):
                raise PDFError("unterminated array")
            if data[pos] == 0x5D:
                return arr, pos + 1
            v, pos = parse(data, pos)
            arr.append(v)
    if c == 0x28:
        return _literal(data, pos)
    m = _NUM.match(data, pos)
    if m and (m.end() == len(data) or data[m.end()] in WS or data[m.end()] in DELIM):
        s = m.group()
        if b"." in s:
            return float(s), m.end()
        r = _REF.match(data, m.end())
        if r:
            return Ref(int(s), int(r.group(1))), r.end()
        return int(s), m.end()
    m = _WORD.match(data, pos)
    if not m:  # a stray ) ] > { }
        return Op(chr(c)), pos + 1
    w = m.group()
    if w in (b"true", b"false"):
        return w == b"true", m.end()
    if w == b"null":
        return None, m.end()
    return Op(w.decode("latin-1")), m.end()


def _num(v, default=0.0):
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else default


# ---------------------------------------------------------------- streams

def _inflate(data):
    try:
        return zlib.decompressobj().decompress(data)
    except zlib.error:
        raise PDFError("a compressed stream is damaged") from None


def _unpredict(data, parms):
    pred = int(_num(parms.get("Predictor"), 1))
    if pred < 10:
        return data
    colors, bpc = int(_num(parms.get("Colors"), 1)), int(_num(parms.get("BitsPerComponent"), 8))
    bpp = max(1, colors * bpc // 8)
    row = (int(_num(parms.get("Columns"), 1)) * colors * bpc + 7) // 8
    out, prev = bytearray(), bytearray(row)
    for i in range(0, len(data), row + 1):
        ft, cur = data[i], bytearray(data[i + 1:i + 1 + row])
        for j in range(len(cur)):
            left = cur[j - bpp] if j >= bpp else 0
            up, ul = prev[j], (prev[j - bpp] if j >= bpp else 0)
            if ft == 1:
                cur[j] = (cur[j] + left) & 255
            elif ft == 2:
                cur[j] = (cur[j] + up) & 255
            elif ft == 3:
                cur[j] = (cur[j] + (left + up) // 2) & 255
            elif ft == 4:
                p = left + up - ul
                pa, pb, pc = abs(p - left), abs(p - up), abs(p - ul)
                cur[j] = (cur[j] + (left if pa <= pb and pa <= pc else up if pb <= pc else ul)) & 255
        out += cur
        prev = cur
    return bytes(out)


# ---------------------------------------------------------------- encryption

_PAD = bytes.fromhex("28BF4E5E4E758A4164004E56FFFA01082E2E00B6D0683E802F0CA9FE6453697A")


def _rc4(key, data):
    s, j = list(range(256)), 0
    for i in range(256):
        j = (j + s[i] + key[i % len(key)]) & 255
        s[i], s[j] = s[j], s[i]
    out, i, j = bytearray(len(data)), 0, 0
    for k, b in enumerate(data):
        i = (i + 1) & 255
        j = (j + s[i]) & 255
        s[i], s[j] = s[j], s[i]
        out[k] = b ^ s[(s[i] + s[j]) & 255]
    return bytes(out)


def _decrypt_strings(o, key):
    if isinstance(o, bytes):
        return _rc4(key, o)
    if isinstance(o, list):
        return [_decrypt_strings(x, key) for x in o]
    if isinstance(o, dict):
        return {k: _decrypt_strings(v, key) for k, v in o.items()}
    return o


# ---------------------------------------------------------------- fonts

_GLYPHS = {
    "space": " ", "exclam": "!", "quotedbl": '"', "numbersign": "#", "dollar": "$", "percent": "%",
    "ampersand": "&", "quotesingle": "'", "quoteright": "’", "quoteleft": "‘",
    "parenleft": "(", "parenright": ")", "asterisk": "*", "plus": "+", "comma": ",", "hyphen": "-",
    "minus": "-", "period": ".", "slash": "/", "colon": ":", "semicolon": ";", "less": "<",
    "equal": "=", "greater": ">", "question": "?", "at": "@", "bracketleft": "[", "backslash": "\\",
    "bracketright": "]", "underscore": "_", "bar": "|", "braceleft": "{", "braceright": "}",
    "asciitilde": "~", "asciicircum": "^", "grave": "`", "endash": "–", "emdash": "—",
    "bullet": "•", "ellipsis": "…", "nbspace": " ", "copyright": "©",
    "registered": "®", "trademark": "™", "degree": "°", "cent": "¢",
    "section": "§", "fi": "fi", "fl": "fl", "ff": "ff",
}
_DIGITS = "zero one two three four five six seven eight nine".split()


def _glyph(name):
    name = name.split(".")[0]
    if len(name) == 1 and name.isalpha():
        return name
    if name in _GLYPHS:
        return _GLYPHS[name]
    if name in _DIGITS:
        return str(_DIGITS.index(name))
    m = re.fullmatch(r"uni((?:[0-9A-Fa-f]{4})+)", name)
    if m:
        return "".join(chr(int(m.group(1)[i:i + 4], 16)) for i in range(0, len(m.group(1)), 4))
    m = re.fullmatch(r"u([0-9A-Fa-f]{4,6})", name)
    return chr(int(m.group(1), 16)) if m else None


def _utf16(h):
    h = re.sub(rb"[^0-9A-Fa-f]", b"", h)
    if len(h) % 4:
        h = h.rjust(len(h) + 4 - len(h) % 4, b"0")
    return bytes.fromhex(h.decode()).decode("utf-16-be", "replace")


class Font:
    def __init__(self, doc, d):
        self.doc = doc
        self.subtype = str(doc.get(d.get("Subtype")) or "")
        self.composite = self.subtype == "Type0"
        base = str(doc.get(d.get("BaseFont")) or "?")
        self.unicode, self.ranges, self.widths, self.encoding, self.scale = {}, [], {}, {}, 1.0
        tu = doc.get(d.get("ToUnicode"))
        if isinstance(tu, Stream):
            self._cmap(doc.decode(tu))
        enc = doc.get(d.get("Encoding"))
        if self.composite:
            self.default_width = 1000.0
            kids = doc.get(d.get("DescendantFonts")) or [None]
            desc = doc.get(kids[0]) if isinstance(kids, list) and kids else None
            if isinstance(desc, dict):
                self.default_width = _num(doc.get(desc.get("DW")), 1000.0)
                self._w_array(doc.get(desc.get("W")) or [])
            encname = str(enc) if isinstance(enc, Name) else "embedded CMap"
            if not self.ranges:
                self.ranges = [(2, 0, 0xFFFF)]
        else:
            self.default_width = 500.0
            first = int(_num(doc.get(d.get("FirstChar")), 0))
            for i, w in enumerate(doc.get(d.get("Widths")) or []):
                self.widths[first + i] = _num(doc.get(w), 500.0)
            fd = doc.get(d.get("FontDescriptor"))
            if isinstance(fd, dict) and "MissingWidth" in fd:
                self.default_width = _num(doc.get(fd["MissingWidth"]), 500.0)
            base_enc, diffs = enc, None
            if isinstance(enc, dict):
                base_enc, diffs = doc.get(enc.get("BaseEncoding")), doc.get(enc.get("Differences"))
            codec = "mac_roman" if base_enc == "MacRomanEncoding" else "cp1252"
            for code in range(256):
                try:
                    self.encoding[code] = bytes([code]).decode(codec)
                except UnicodeDecodeError:
                    pass
            code = 0
            for item in diffs or []:
                item = doc.get(item)
                if isinstance(item, (int, float)):
                    code = int(item)
                elif isinstance(item, Name):
                    ch = _glyph(item)
                    if ch is None:
                        self.encoding.pop(code, None)
                    else:
                        self.encoding[code] = ch
                    code += 1
            if self.subtype == "Type3":  # widths are in glyph space, scaled by FontMatrix, not 1/1000
                fm = doc.get(d.get("FontMatrix"))
                if isinstance(fm, list) and fm and _num(doc.get(fm[0])):
                    self.scale = _num(doc.get(fm[0])) * 1000.0
            encname = str(base_enc) if base_enc else "built-in"
            if diffs:
                encname += " + Differences"
            self.ranges = [(1, 0, 255)]
        doc.stats["fonts"][base] = (f"{self.subtype}, {encname}, "
                                    + ("ToUnicode" if self.unicode else "no ToUnicode"))

    def _cmap(self, data):
        def toks(block):
            return re.findall(rb"<[0-9A-Fa-f\s]*>|\[|\]", block)

        def val(t):
            return int(re.sub(rb"[^0-9A-Fa-f]", b"", t) or b"0", 16)

        for block in re.findall(rb"begincodespacerange(.*?)endcodespacerange", data, re.S):
            t = toks(block)
            for lo, hi in zip(t[0::2], t[1::2]):
                self.ranges.append((len(re.sub(rb"[^0-9A-Fa-f]", b"", lo)) // 2, val(lo), val(hi)))
        self.ranges.sort()
        for block in re.findall(rb"beginbfchar(.*?)endbfchar", data, re.S):
            t = toks(block)
            for src, dst in zip(t[0::2], t[1::2]):
                self.unicode[val(src)] = _utf16(dst)
        for block in re.findall(rb"beginbfrange(.*?)endbfrange", data, re.S):
            t, i = toks(block), 0
            while i + 2 < len(t):
                lo, hi, dst = val(t[i]), val(t[i + 1]), t[i + 2]
                if dst == b"[":
                    j, k = i + 3, 0
                    while j < len(t) and t[j] != b"]":
                        self.unicode[lo + k] = _utf16(t[j])
                        j, k = j + 1, k + 1
                    i = j + 1
                else:
                    digits = re.sub(rb"[^0-9A-Fa-f]", b"", dst)
                    start = int(digits or b"0", 16)
                    for k in range(min(hi - lo, 0xFFFF) + 1):
                        self.unicode[lo + k] = _utf16(format(start + k, f"0{len(digits)}X").encode())
                    i += 3

    def _w_array(self, w):
        get, i = self.doc.get, 0
        while i + 1 < len(w):
            a, b = get(w[i]), get(w[i + 1])
            if isinstance(b, list):
                for k, x in enumerate(b):
                    self.widths[int(_num(a)) + k] = _num(get(x), self.default_width)
                i += 2
            elif i + 2 < len(w):
                width = _num(get(w[i + 2]), self.default_width)
                for code in range(int(_num(a)), min(int(_num(b)), int(_num(a)) + 0xFFFF) + 1):
                    self.widths[code] = width
                i += 3
            else:
                break

    def codes(self, s):
        """(code, byte count) for each character code in a shown string."""
        i = 0
        while i < len(s):
            n = 1
            if self.composite:
                n = 2
                for nb, lo, hi in self.ranges:
                    if i + nb <= len(s) and lo <= int.from_bytes(s[i:i + nb], "big") <= hi:
                        n = nb
                        break
            yield int.from_bytes(s[i:i + n], "big"), n
            i += n

    def char(self, code):
        ch = self.unicode.get(code)
        if ch is None and not self.composite:
            ch = self.encoding.get(code)
        if ch is None or (len(ch) == 1 and ord(ch) < 32):
            self.doc.stats["unmapped"] += 1
            return "?"
        return ch

    def width(self, code):
        """Advance width in thousandths of the font size."""
        return self.widths.get(code, self.default_width) * self.scale


# ---------------------------------------------------------------- document

_OBJ = re.compile(rb"(\d+)\s+(\d+)\s+obj\b")


class Document:
    def __init__(self, data):
        self.data = data
        self.objects, self.gens, self.trailer, self._fonts = {}, {}, {}, {}
        self.stats = {"filters": set(), "fonts": {}, "unmapped": 0, "rotated": 0, "pages": []}
        self._scan()
        for m in re.finditer(rb"trailer\s*<<", data):
            try:
                d, _ = parse(data, m.end() - 2)
                self.trailer.update(d)
            except PDFError:
                pass
        for obj in list(self.objects.values()):
            if isinstance(obj, Stream) and obj.dict.get("Type") == "XRef":
                self.trailer.update(obj.dict)
        if self.trailer.get("Encrypt") is not None:
            self._decrypt(self.trailer["Encrypt"])
        for obj in list(self.objects.values()):
            if isinstance(obj, Stream) and obj.dict.get("Type") == "ObjStm":
                self._unpack(obj)

    def _scan(self):
        data, pos = self.data, 0
        while True:
            m = _OBJ.search(data, pos)
            if not m:
                return
            try:
                obj, end = parse(data, m.end())
            except PDFError:
                pos = m.end()
                continue
            after = _skip(data, end)
            if isinstance(obj, dict) and data.startswith(b"stream", after):
                start = after + 6
                if data[start:start + 2] == b"\r\n":
                    start += 2
                elif data[start:start + 1] in (b"\n", b"\r"):
                    start += 1
                length = obj.get("Length")
                if isinstance(length, int) and data[start + length:start + length + 40].lstrip().startswith(b"endstream"):
                    stop = start + length
                else:
                    stop = data.find(b"endstream", start)
                    if stop < 0:
                        return
                    if data[stop - 2:stop] == b"\r\n":
                        stop -= 2
                    elif data[stop - 1:stop] in (b"\n", b"\r"):
                        stop -= 1
                obj = Stream(obj, data[start:stop])
                end = data.find(b"endstream", stop) + 9
            self.objects[int(m.group(1))] = obj
            self.gens[int(m.group(1))] = int(m.group(2))
            pos = end

    def _decrypt(self, enc_ref):
        """Standard security handler, RC4, empty user password: what opens without a prompt."""
        enc = self.get(enc_ref)
        enc = enc if isinstance(enc, dict) else {}

        def g(k):
            return self.get(enc.get(k))

        v, r = int(_num(g("V"))), int(_num(g("R")))
        if g("Filter") != "Standard" or v not in (1, 2) or r not in (2, 3):
            raise PDFError(f"the PDF is encrypted (Filter {g('Filter')}, V {v}, R {r}); "
                           "that kind isn't supported yet")
        n = 5 if v == 1 else max(5, min(16, int(_num(g("Length"), 40)) // 8))
        o, u, p = g("O"), g("U"), int(_num(g("P")))
        ids = self.get(self.trailer.get("ID"))
        id0 = self.get(ids[0]) if isinstance(ids, list) and ids else b""
        if not (isinstance(o, bytes) and isinstance(u, bytes) and isinstance(id0, bytes)):
            raise PDFError("the PDF's encryption settings are damaged")
        h = hashlib.md5(_PAD + o[:32] + (p & 0xFFFFFFFF).to_bytes(4, "little") + id0).digest()
        if r >= 3:
            for _ in range(50):
                h = hashlib.md5(h[:n]).digest()
        key = h[:n]
        if r == 2:
            ok = _rc4(key, _PAD) == u[:32]
        else:
            x = _rc4(key, hashlib.md5(_PAD + id0).digest())
            for i in range(1, 20):
                x = _rc4(bytes(b ^ i for b in key), x)
            ok = x == u[:16]
        if not ok:
            raise PDFError("the PDF needs a password to open")
        skip = enc_ref.num if isinstance(enc_ref, Ref) else None
        for num, obj in self.objects.items():
            if num == skip or (isinstance(obj, Stream) and obj.dict.get("Type") == "XRef"):
                continue
            k = hashlib.md5(key + num.to_bytes(3, "little")
                            + self.gens.get(num, 0).to_bytes(2, "little")).digest()[:min(n + 5, 16)]
            if isinstance(obj, Stream):
                obj.dict, obj.key = _decrypt_strings(obj.dict, k), k
            else:
                self.objects[num] = _decrypt_strings(obj, k)

    def _unpack(self, stream):
        try:
            data = self.decode(stream)
        except PDFError:
            return
        first = int(_num(self.get(stream.dict.get("First")), 0))
        nums = [int(x) for x in re.findall(rb"\d+", data[:first])]
        for num, off in zip(nums[0::2], nums[1::2]):
            if num not in self.objects:
                try:
                    self.objects[num], _ = parse(data, first + off)
                except PDFError:
                    pass

    def get(self, o):
        for _ in range(32):
            if not isinstance(o, Ref):
                return o
            o = self.objects.get(o.num)
        return None

    def decode(self, s):
        s = self.get(s)
        if not isinstance(s, Stream):
            return b""
        filters, parms = self.get(s.dict.get("Filter")), self.get(s.dict.get("DecodeParms"))
        filters = [] if filters is None else filters if isinstance(filters, list) else [filters]
        parms = parms if isinstance(parms, list) else [parms] * len(filters)
        data = _rc4(s.key, s.raw) if s.key else s.raw
        for f, p in zip(filters, parms + [None] * len(filters)):
            f = str(self.get(f))
            self.stats["filters"].add(f)
            if f in ("FlateDecode", "Fl"):
                data = _inflate(data)
                p = self.get(p)
                if isinstance(p, dict):
                    data = _unpredict(data, {k: self.get(v) for k, v in p.items()})
            elif f in ("ASCII85Decode", "A85"):
                t = re.sub(rb"\s", b"", data)
                t = (t[2:] if t.startswith(b"<~") else t).split(b"~>")[0]
                try:
                    data = base64.a85decode(t)
                except ValueError:
                    raise PDFError("an ASCII85 stream is damaged") from None
            elif f in ("ASCIIHexDecode", "AHx"):
                data = _hex(data.split(b">")[0])
            else:
                raise PDFError(f"a stream uses the {f} filter, which isn't supported yet")
        return data

    def pages(self):
        root = self.get(self.trailer.get("Root"))
        if not isinstance(root, dict):
            root = next((o for o in self.objects.values()
                         if isinstance(o, dict) and o.get("Type") == "Catalog"), None)
        out = []
        if isinstance(root, dict):
            self._walk(self.get(root.get("Pages")), {}, out, set())
        if not out:
            out = [o for _, o in sorted(self.objects.items())
                   if isinstance(o, dict) and o.get("Type") == "Page"]
        return out

    def _walk(self, node, inherited, out, seen):
        if not isinstance(node, dict) or id(node) in seen:
            return
        seen.add(id(node))
        inh = dict(inherited)
        for k in ("Resources", "MediaBox"):
            if k in node:
                inh[k] = node[k]
        if "Kids" in node:
            for kid in self.get(node["Kids"]) or []:
                self._walk(self.get(kid), inh, out, seen)
        else:
            page = dict(inh)
            page.update(node)
            out.append(page)

    def font(self, ref):
        key = ref if isinstance(ref, Ref) else id(ref)
        if key not in self._fonts:
            d = self.get(ref)
            self._fonts[key] = Font(self, d) if isinstance(d, dict) else None
        return self._fonts[key]


# ---------------------------------------------------------------- content streams

IDENT = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)


def _mul(m, n):
    a, b, c, d, e, f = m
    A, B, C, D, E, F = n
    return (a * A + b * C, a * B + b * D, c * A + d * C, c * B + d * D, e * A + f * C + E, e * B + f * D + F)


def _apply(m, x, y):
    return x * m[0] + y * m[2] + m[4], x * m[1] + y * m[3] + m[5]


_EI = re.compile(rb"EI(?=[\s/\[<(%]|$)")
_OPERATORS = set("""b B b* B* BDC BI BMC BT BX c cm CS cs d d0 d1 Do DP EI EMC ET EX f F f* G g gs h i ID j J K k
l m M MP n q Q re RG rg ri s S SC sc SCN scn sh T* Tc Td TD Tf Tj TJ TL Tm Tr Ts Tw Tz v w W W* y ' \"""".split())
_COLORS = {"G": 1, "DeviceGray": 1, "CalGray": 1, "I": 1, "Indexed": 1,
           "RGB": 3, "DeviceRGB": 3, "CalRGB": 3, "CMYK": 4, "DeviceCMYK": 4}


def _image_end(data, start, d):
    """Where inline image data starting at start ends, from the image's own size or encoding; None if unknown.
    Searching for 'EI' alone isn't safe: the bytes can hold 'EI', and some writers put none of the
    whitespace around it that the spec suggests."""
    f = d.get("F", d.get("Filter"))
    if isinstance(f, list):
        f = f[0] if len(f) == 1 else "several"
    if f is None:
        w, h = _num(d.get("W", d.get("Width")), -1), _num(d.get("H", d.get("Height")), -1)
        cs = d.get("CS", d.get("ColorSpace"))
        if d.get("IM", d.get("ImageMask")) is True:
            colors, bpc = 1, 1
        else:
            colors = _COLORS.get(str(cs[0] if isinstance(cs, list) and cs else cs))
            bpc = _num(d.get("BPC", d.get("BitsPerComponent")), -1)
        if colors and w > 0 and h > 0 and bpc > 0:
            return start + int(h) * ((int(w) * colors * int(bpc) + 7) // 8)
        return None
    if f in ("Fl", "FlateDecode"):
        z = zlib.decompressobj()
        try:
            z.decompress(data[start:])
        except zlib.error:
            return None
        return len(data) - len(z.unused_data) if z.eof else None
    if f in ("AHx", "ASCIIHexDecode"):
        i = data.find(b">", start)
        return i + 1 if i >= 0 else None
    if f in ("A85", "ASCII85Decode"):
        i = data.find(b"~>", start)
        return i + 2 if i >= 0 else None
    if f in ("DCT", "DCTDecode"):
        i = data.find(b"\xff\xd9", start)
        return i + 2 if i >= 0 else None
    return None


def _skip_inline_image(data, pos, ops, diag):
    """pos is just after the ID operator. Returns the position after EI."""
    d = {str(k): v for k, v in zip(ops[0::2], ops[1::2]) if isinstance(k, Name)}
    start = pos + 1  # ID is followed by one whitespace byte
    end = _image_end(data, start, d)
    if end is not None:
        after = _skip(data, end)
        if data.startswith(b"EI", after):
            diag["inline images"]["by size"] = diag["inline images"].get("by size", 0) + 1
            return after + 2
    for m in _EI.finditer(data, start):  # the first 'EI' followed by real content: operands, then an operator
        nxt, ok = m.end(), False
        for _ in range(12):
            nxt = _skip(data, nxt)
            if nxt >= len(data):
                ok = True
                break
            try:
                tok, nxt = parse(data, nxt)
            except PDFError:
                break
            if isinstance(tok, Op):
                ok = str(tok) in _OPERATORS
                break
        if ok:
            diag["inline images"]["by search"] = diag["inline images"].get("by search", 0) + 1
            return m.end()
    diag["inline images"]["end not found"] = diag["inline images"].get("end not found", 0) + 1
    return len(data)


def _run(doc, data, resources, ctm, out, diag, depth=0):
    res = doc.get(resources)
    res = res if isinstance(res, dict) else {}
    fonts, xobjs = doc.get(res.get("Font")) or {}, doc.get(res.get("XObject")) or {}
    gs = {"ctm": ctm, "tc": 0.0, "tw": 0.0, "th": 1.0, "tl": 0.0, "ts": 0.0, "font": None, "fs": 0.0}
    stack, tm, tlm, ops, pos = [], IDENT, IDENT, [], 0

    def show(s, tm):
        font = gs["font"]
        diag["shows"] += 1
        if font is None or not isinstance(s, bytes):
            diag["no font"] += 1
            return tm
        fs, th, tc, tw = gs["fs"], gs["th"], gs["tc"], gs["tw"]
        text, adv = [], 0.0
        for code, nb in font.codes(s):
            text.append(font.char(code))
            adv += (font.width(code) / 1000.0 * fs + tc + (tw if nb == 1 and code == 32 else 0.0)) * th
        m = _mul(tm, gs["ctm"])
        if abs(m[1]) > abs(m[0]):
            doc.stats["rotated"] += 1
        else:
            x0, y0 = _apply(m, 0.0, gs["ts"])
            x1, _ = _apply(m, adv, gs["ts"])
            out.append(Chunk(x0, y0, x1, abs(fs * math.hypot(m[2], m[3])), "".join(text)))
        return _mul((1.0, 0.0, 0.0, 1.0, adv, 0.0), tm)

    def newline(tx, ty):
        return _mul((1.0, 0.0, 0.0, 1.0, tx, ty), tlm)

    while True:
        pos = _skip(data, pos)
        if pos >= len(data):
            break
        try:
            obj, pos = parse(data, pos)
        except PDFError as e:
            diag["stopped"] = f"at {pos * 100 // max(len(data), 1)}% ({e})"
            break
        if not isinstance(obj, Op):
            ops.append(obj)
            continue
        op = str(obj)
        diag["ops"][op] = diag["ops"].get(op, 0) + 1
        try:
            if op == "q":
                stack.append(dict(gs))
            elif op == "Q":
                if stack:
                    gs = stack.pop()
            elif op == "cm":
                gs["ctm"] = _mul(tuple(_num(v) for v in ops[-6:]), gs["ctm"])
            elif op == "BT":
                tm = tlm = IDENT
            elif op == "Tf":
                ref = fonts.get(ops[-2]) if isinstance(fonts, dict) else None
                gs["font"], gs["fs"] = (doc.font(ref) if ref is not None else None), _num(ops[-1])
            elif op in ("Tc", "Tw", "TL", "Ts"):
                gs[op.lower()] = _num(ops[-1])
            elif op == "Tz":
                gs["th"] = _num(ops[-1], 100.0) / 100.0
            elif op in ("Td", "TD"):
                tx, ty = _num(ops[-2]), _num(ops[-1])
                if op == "TD":
                    gs["tl"] = -ty
                tm = tlm = newline(tx, ty)
            elif op == "Tm":
                tm = tlm = tuple(_num(v) for v in ops[-6:])
            elif op == "T*":
                tm = tlm = newline(0.0, -gs["tl"])
            elif op == "Tj":
                tm = show(ops[-1], tm)
            elif op == "'":
                tm = tlm = newline(0.0, -gs["tl"])
                tm = show(ops[-1], tm)
            elif op == '"':
                gs["tw"], gs["tc"] = _num(ops[-3]), _num(ops[-2])
                tm = tlm = newline(0.0, -gs["tl"])
                tm = show(ops[-1], tm)
            elif op == "TJ":
                for item in ops[-1]:
                    if isinstance(item, bytes):
                        tm = show(item, tm)
                    else:
                        tm = _mul((1.0, 0.0, 0.0, 1.0, -_num(item) / 1000.0 * gs["fs"] * gs["th"], 0.0), tm)
            elif op == "Do" and depth < 10 and isinstance(xobjs, dict):
                xo = doc.get(xobjs.get(ops[-1]))
                kind = str(xo.dict.get("Subtype")) if isinstance(xo, Stream) else "missing"
                diag["xobjects"][kind] = diag["xobjects"].get(kind, 0) + 1
                if kind == "Form":
                    m = doc.get(xo.dict.get("Matrix"))
                    m = tuple(_num(doc.get(v)) for v in m) if isinstance(m, list) and len(m) == 6 else IDENT
                    _run(doc, doc.decode(xo), xo.dict.get("Resources") or resources,
                         _mul(m, gs["ctm"]), out, diag, depth + 1)
            elif op == "ID":  # inline image data: skip past EI
                start, pos = pos, _skip_inline_image(data, pos, ops, diag)
                diag["inline image bytes"] += pos - start
        except (IndexError, TypeError, ValueError, KeyError, ZeroDivisionError):
            diag["bad operators"] += 1  # malformed operands: skip the operator
        ops = []


def page_chunks(doc, page):
    """Text pieces on a page. Also appends counts (never text) to doc.stats["pages"], for diagnosing."""
    contents = doc.get(page.get("Contents"))
    parts = contents if isinstance(contents, list) else [contents]
    data = b"\n".join(doc.decode(p) for p in parts)
    annots = doc.get(page.get("Annots"))
    diag = {"content bytes": len(data), "shows": 0, "no font": 0, "bad operators": 0, "xobjects": {},
            "annotations": len(annots) if isinstance(annots, list) else 0, "stopped": None,
            "ops": {}, "inline image bytes": 0, "inline images": {}}
    out = []
    _run(doc, data, page.get("Resources"), IDENT, out, diag)
    diag["pieces"] = len(out)
    diag["blank pieces"] = sum(1 for c in out if not c.text.strip())
    doc.stats["pages"].append(diag)
    return out


# ---------------------------------------------------------------- layout

def lines(chunks):
    """Chunks grouped into lines, top of the page first, each line left to right."""
    rows = []
    for c in sorted(chunks, key=lambda c: (-c.y, c.x)):
        if not c.text.strip():
            continue
        if rows and abs(rows[-1][0] - c.y) <= max(1.5, 0.3 * c.size):
            rows[-1][1].append(c)
        else:
            rows.append([c.y, [c]])
    return [sorted(cs, key=lambda c: c.x) for _, cs in rows]


def render(line, char_pt=4.5):
    """A line as text: touching pieces joined, small gaps one space, wide gaps padded to the
    column where the piece prints (about char_pt points per character)."""
    s, prev = "", None
    for c in line:
        size = max(c.size, 1.0)
        if prev is None:
            s = " " * max(0, int(round(c.x / char_pt)))
        else:
            gap = c.x - prev.x_end
            if gap > 0.8 * size:
                s = s.rstrip().ljust(max(int(round(c.x / char_pt)), len(s.rstrip()) + 2))
            elif gap > 0.15 * size and not s.endswith(" ") and not c.text.startswith(" "):
                s += " "
        s += c.text
        prev = c
    return s.rstrip()


def extract(data):
    """(Document, pages): each page a list of lines, each line a list of Chunks."""
    doc = Document(data)
    pages = doc.pages()
    if not pages:
        raise PDFError("no pages found; is this a PDF?")
    return doc, [lines(page_chunks(doc, p)) for p in pages]
