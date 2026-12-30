"""MCP server đọc mặt bằng, mặt đứng kết cấu DWG/DXF, trả về cấu kiện. Đơn vị kết quả: mm.

    open_form()     -> mở trang kéo thả mặt bằng và mặt đứng, chọn layer, sửa số liệu, bấm Lưu
    get_elements()  -> MCP đọc lại số liệu + đường dẫn DXF, Excel

Luồng: DWG -> DXF -> nét, chữ -> khung trục -> cấu kiện theo layer kỹ sư chọn -> cao độ từ mặt đứng
       nút "Chuyển sang bảng chọn lanh tô" ghi vào lanhto_kysu.xlsx của Server_2b_select
"""
import json
import logging
import math
import os
import re
import shutil
import subprocess
import tempfile
import threading
import unicodedata
import webbrowser
from bisect import bisect_left
from collections import Counter, defaultdict
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote

import pandas as pd
from ezdxf import path as ezpath
from ezdxf import recover
from mcp.server.mcpserver import MCPServer

logging.getLogger("ezdxf").setLevel(logging.ERROR)
mcp = MCPServer("thientran_is_reading_dwg")

base = Path(__file__).resolve().parent
OUT_DIR = base / "mat_bang"
LAYER_FILE = OUT_DIR / "layer_da_chon.json"
MAX_MB = 200
MAX_PREVIEW = 80_000

BEARING = 200
T_RANGE = (60, 450)
BEAM_RANGE = (100, 900)
COL_RANGE = (100, 6000)

KINDS = {"lanh_to": "Lanh tô", "cua": "Cửa", "tuong": "Tường", "cot": "Cột, vách", "dam": "Dầm", "thang": "Thang", "truc": "Trục", "khac": "Khác"}
TABLES = ["lanh_to", "dam", "cot", "tuong"]
GROUPS = {"lanh_to": "LanhTo", "dam": "Dam", "cot": "Cot", "thang": "Thang", "tuong": "Tuong"}
SECTION = "cat"
PREFIX = {"lanh_to": "LT", "dam": "D", "cot": "C", "tuong": "T"}
UNITS = {"mm": 1, "cm": 10, "m": 1000}
RE_TRUC = re.compile(r"^(?:[A-Z]{0,2}\d{1,2}[A-Z]?|[A-Z])[*']*$")
RE_CAO = re.compile(r"^[±+\-]?\d{1,3}[.,]\d{3}$")
RE_LT = re.compile(r"^(?:LANH ?TO|LTO|L\.T|LT)\s*[-.:_]?\s*\d{1,3}[A-Z]?(?:[.\-]\d+)?(?![\dX])")
RE_COT = re.compile(r"^(?:C|V|TR)\s*[-.]?\s*\d{1,3}[A-Z]?(?![\dX])")
RE_DAM = re.compile(r"^(?:DK|DP|DS|DN|DM|D|GT|G)\s*[-.]?\s*\d{1,3}[A-Z]?(?:[.\-]\d+)?(?![\dX])")
RE_SIZE = re.compile(r"(?<!\d)(\d{2,4})\s*[Xx×*]\s*(\d{2,4})(?!\d)")

HELP_DWG = ("Máy chưa có chương trình đổi DWG sang DXF. Cài ODA File Converter hoặc thả file dxf")


def find_converter():
    """Trả về đường dẫn ODA File Converter hoặc None."""
    if p := shutil.which("ODAFileConverter"):
        return p
    for env in ("ProgramFiles", "ProgramFiles(x86)", "ProgramW6432"):
        root = os.environ.get(env)
        if root and (found := sorted(Path(root).glob("ODA/*/ODAFileConverter.exe"))):
            return str(found[-1])
    return None


def run_hidden(cmd, cwd):
    kw = {}
    if os.name == "nt":
        si = subprocess.STARTUPINFO()
        si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        kw = {"startupinfo": si, "creationflags": subprocess.CREATE_NO_WINDOW}
    try:
        return subprocess.run(cmd, cwd=cwd, stdin=subprocess.DEVNULL, capture_output=True, timeout=300, **kw)
    except subprocess.TimeoutExpired:
        raise ValueError("Đổi DWG sang DXF quá 5 phút, đã dừng")


def to_dxf(data: bytes, name: str) -> Path:
    """Ghi file vào mat_bang/, đổi sang DXF nếu là DWG."""
    stem = re.sub(r"[^\w .\-()]+", "_", Path(name.replace("\\", "/")).stem).strip(" .") or "mat_bang"
    ext = Path(name).suffix.lower()
    OUT_DIR.mkdir(exist_ok=True)
    out = OUT_DIR / f"{stem}.dxf"
    if ext == ".dxf":
        out.write_bytes(data)
        return out
    if ext != ".dwg":
        raise ValueError("Chỉ nhận file .dwg hoặc .dxf")
    if not data.startswith(b"AC10"):
        raise ValueError("File này không phải DWG hợp lệ (hoặc cũ hơn AutoCAD R13)")
    exe = find_converter()
    if not exe:
        raise ValueError(HELP_DWG)
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        src, dst = Path(tmp) / "in", Path(tmp) / "out"
        src.mkdir(); dst.mkdir()
        (src / "plan.dwg").write_bytes(data)
        made = dst / "plan.dxf"
        r = run_hidden([exe, str(src), str(dst), "ACAD2018", "DXF", "0", "1", "plan.dwg"], tmp)
        if not made.exists() or made.stat().st_size < 500:
            raise ValueError(f"Không đổi được DWG sang DXF: {r.stderr.decode(errors='replace')[-300:].strip()}")
        shutil.copyfile(made, out)
    return out


_T = {"¸µ¶·¹": "áàảãạ", "¨¾»¼½Æ": "ăắằẳẵặ", "©ÊÇÈÉË": "âấầẩẫậ", "®": "đ", "ÐÌÎÏÑ": "éèẻẽẹ", "ªÕÒÓÔÖ": "êếềểễệ",
      "Ý×ØÜÞ": "íìỉĩị", "ãßáâä": "óòỏõọ", "«èåæçé": "ôốồổỗộ", "¬íêëìî": "ơớờởỡợ", "óïñòô": "úùủũụ",
      "\u00adøõö÷ù": "ưứừửữự", "ýúûüþ": "ýỳỷỹỵ", "¡¢§£¤¥¦": "ĂÂĐÊÔƠƯ"}
TCVN3 = str.maketrans({a: b for k, v in _T.items() for a, b in zip(k, v)})
TCVN3_SIGN = set("¸¶·¹¨¾»¼½©ª«¬§¡¢£¤¥¦\u00ad")


def fix_text(s: str, font: str) -> str:
    """Chữ font .VnTime, .VnArial (TCVN3) -> Unicode."""
    if font.lower().startswith(".vn") or TCVN3_SIGN & set(s):
        s = s.translate(TCVN3)
    return re.sub(r"\s+", " ", s).strip()


def plain(s: str) -> str:
    """Bỏ dấu, viết hoa, để so tên."""
    s = unicodedata.normalize("NFD", s.replace("đ", "d").replace("Đ", "D"))
    return "".join(c for c in s if not unicodedata.combining(c)).upper()


class Plan:
    """Bản vẽ đã trải phẳng. seg: (x0,y0,x1,y1,layer,sid) ; loop: (pts,layer,sid) ; wide: (a,b,width,layer,sid)."""

    def __init__(self, dxf: Path):
        self.dxf = dxf
        try:
            self.doc, _ = recover.readfile(dxf)
        except Exception as e:
            raise ValueError(f"Không đọc được DXF: {e}")
        self.segs, self.curves, self.loops, self.wides, self.texts, self.tips = [], [], [], [], [], []
        self.notes, self.skipped, self.bad = [], Counter(), 0
        self.sid = 0
        self.hidden = {l.dxf.name.lower() for l in self.doc.layers if l.is_off() or l.is_frozen()}
        self.fonts = {s.dxf.name.lower(): (s.dxf.font or "") for s in self.doc.styles}
        for e in self.doc.modelspace():
            self.walk(e, None, 0)
        for x in [b.name for b in self.doc.blocks if b.block is not None and b.block.is_xref]:
            self.notes.append(f"Bản vẽ có tham chiếu ngoài (xref) “{x}”, nét trong đó không nằm trong file này. "
                              "Trong AutoCAD hãy BIND xref rồi lưu lại")
        if not self.segs and not self.wides:
            raise ValueError("Không thấy nét vẽ nào trong Model (có thể mặt bằng nằm trong xref hoặc Layout)")
        if self.skipped:
            self.notes.append("Bỏ qua layer đang tắt/đóng băng: " + ", ".join(k for k, _ in self.skipped.most_common(8)))
        if self.bad:
            self.notes.append(f"{self.bad} đối tượng bị lỗi, không đọc được")
        self.unit = self.guess_unit()

    def walk(self, e, parent_layer, depth):
        try:
            layer = e.dxf.get("layer", "0")
            if layer == "0" and parent_layer:
                layer = parent_layer
            if layer.lower() in self.hidden:
                self.skipped[layer] += 1
                return
            if e.dxf.get("invisible", 0):
                return
            t = e.dxftype()
            if t == "INSERT":
                for a in e.attribs:
                    if not a.is_invisible:
                        self.add_text(a, layer)
                if depth < 8:
                    for item in (e.multi_insert() if e.mcount > 1 else (e,)):
                        for v in item.virtual_entities():
                            if v.dxftype() != "ATTDEF":
                                self.walk(v, layer, depth + 1)
                return
            self.sid += 1
            self.add(e, t, layer, self.sid)
        except Exception:
            self.bad += 1

    def add(self, e, t, layer, sid):
        if t == "LINE":
            self.poly([e.dxf.start, e.dxf.end], False, layer, sid)
        elif t in ("LWPOLYLINE", "POLYLINE"):
            if t == "LWPOLYLINE":
                pts, closed, bulge = list(e.vertices_in_wcs()), e.closed, e.has_arc
                widths = [(p[2] or e.dxf.const_width, p[3] or e.dxf.const_width) for p in e.get_points("xyseb")]
            else:
                if not (e.is_2d_polyline or e.is_3d_polyline):
                    return
                pts, closed, bulge = list(e.points_in_wcs()), e.is_closed, e.has_arc
                w = e.dxf.get("default_start_width", 0)
                widths = [(v.dxf.get("start_width", 0) or w, 0) for v in e.vertices]
            if bulge:
                return self.curve(e, layer)
            if len(pts) >= 2 and widths and widths[0][0] > 0 and straight(pts) and not closed:
                self.wides.append((xy(pts[0]), xy(pts[-1]), widths[0][0], layer, sid))
            self.poly(pts, closed, layer, sid)
        elif t in ("SOLID", "TRACE"):
            v = e.wcs_vertices()
            self.poly(v, True, layer, sid)
        elif t == "HATCH":
            for p in ezpath.from_hatch(e):
                pts = [xy(v) for v in p.flattening(20)]
                if len(pts) > 3:
                    if math.dist(pts[0], pts[-1]) < 1e-6:
                        pts = pts[:-1]
                    self.loops.append((pts, layer, sid, True))
        elif t == "CIRCLE":
            c, r = xy(e.ocs().to_wcs(e.dxf.center)), e.dxf.radius / math.cos(math.pi / 24)
            self.loops.append(([(c[0] + r * math.cos(a), c[1] + r * math.sin(a)) for a in
                                [math.tau * i / 24 for i in range(24)]], layer, sid, False))
            self.curve(e, layer)
        elif t in ("ARC", "ELLIPSE", "SPLINE"):
            self.curve(e, layer)
        elif t in ("TEXT", "ATTRIB", "MTEXT"):
            self.add_text(e, layer)
        elif t == "LEADER":
            v = [xy(p) for p in e.vertices]
            if len(v) > 1:
                self.tips.append((v[-1], v[0]))
        elif t in ("MULTILEADER", "MLEADER"):
            ctx = e.context
            if ctx.mtext:
                tip = next((xy(l.vertices[0]) for ld in ctx.leaders for l in ld.lines if l.vertices), None)
                from ezdxf.tools.text import plain_mtext
                s = plain_mtext(ctx.mtext.default_content)
                self.put_text(s, "", xy(ctx.mtext.insert), ctx.char_height or 1, 0, layer, tip)

    def poly(self, pts, closed, layer, sid):
        pts = [xy(p) for p in pts]
        q = [p for i, p in enumerate(pts) if i == 0 or math.dist(p, pts[i - 1]) > 1e-6]
        if len(q) > 3 and math.dist(q[0], q[-1]) < 1e-6:
            q.pop(); closed = True
        if len(q) < 2:
            return
        for a, b in zip(q, q[1:] + (q[:1] if closed and len(q) > 2 else [])):
            self.segs.append((*a, *b, layer, sid))
        if closed and len(q) > 2:
            self.loops.append((q, layer, sid, False))

    def curve(self, e, layer):
        p = ezpath.make_path(e)
        box = [xy(v) for v in p.control_vertices()]
        size = max(max(v[i] for v in box) - min(v[i] for v in box) for i in (0, 1)) or 1
        pts = [xy(v) for v in p.flattening(size / 60)]
        self.curves += [(*a, *b, layer) for a, b in zip(pts, pts[1:])]

    def add_text(self, e, layer):
        font = self.fonts.get(e.dxf.get("style", "Standard").lower(), "")
        if e.dxftype() == "MTEXT":
            s, h, p = e.plain_text(), e.dxf.char_height, xy(e.dxf.insert)
            rot, ap = e.get_rotation(), e.dxf.attachment_point - 1
            col, row = ap % 3, ap // 3
        else:
            s, h, rot = e.plain_text(), e.dxf.height, e.dxf.get("rotation", 0)
            al, p1, p2 = e.get_placement()
            if xy(p1) == (0, 0) and math.dist((0, 0), xy(e.dxf.insert)) > h * (len(s) + 1):
                p1, p2 = e.dxf.insert, None
            p = xy(e.ocs().to_wcs(p1)); n = al.name
            if n in ("ALIGNED", "FIT") and p2 is not None:
                q = xy(e.ocs().to_wcs(p2)); p = ((p[0] + q[0]) / 2, (p[1] + q[1]) / 2); n = "CENTER"
            col = 0 if "LEFT" in n else 2 if "RIGHT" in n else 1
            row = 0 if "TOP" in n else 1 if "MIDDLE" in n else 2
        lines = s.split("\n")
        w, hh = max(len(x) for x in lines) * h * .75, h * (1 + 1.6 * (len(lines) - 1))
        dx, dy = (1 - col) * w / 2, (row - 1) * hh / 2
        a = math.radians(rot)
        c = (p[0] + dx * math.cos(a) - dy * math.sin(a), p[1] + dx * math.sin(a) + dy * math.cos(a))
        self.put_text(s, font, c, h, rot, layer, None)

    def put_text(self, s, font, c, h, rot, layer, tip):
        s = fix_text(s, font)
        if s:
            self.texts.append({"s": s, "p": plain(s), "c": c, "h": h, "rot": rot % 180, "layer": layer, "tip": tip})

    def guess_unit(self) -> str:
        xs = sorted(s[0] for s in self.segs) or [0]
        ys = sorted(s[1] for s in self.segs) or [0]
        n = len(xs)
        ext = max(v[min(n - 1, int(n * .98))] - v[int(n * .02)] for v in (xs, ys))
        ins = self.doc.header.get("$INSUNITS", 0)
        if ins == 6 and ext < 2000 or ext < 300:
            return "m"
        return "cm" if ins == 5 and ext < 50_000 else "mm"


def xy(p):
    return (float(p[0]), float(p[1]))


def straight(pts):
    a, b = pts[0], pts[-1]
    L = math.dist(xy(a), xy(b))
    return L > 0 and all(abs((b[0]-a[0])*(p[1]-a[1]) - (b[1]-a[1])*(p[0]-a[0])) / L < L * .002 + 1e-9 for p in pts)


def frame(a, b):
    """Chiều dài, vectơ dọc u, vectơ ngang n."""
    L = math.dist(a, b)
    u = ((b[0] - a[0]) / L, (b[1] - a[1]) / L)
    return L, u, (-u[1], u[0])


def as_box(pts):
    """Hình chữ nhật bao theo cạnh dài nhất: (tim đầu, tim cuối, bề rộng, độ đầy)."""
    k = max(range(len(pts)), key=lambda i: math.dist(pts[i - 1], pts[i]))
    a, b = pts[k - 1], pts[k]
    if math.dist(a, b) < 1e-9:
        return None
    _, u, n = frame(a, b)
    s = [(p[0]-a[0])*u[0] + (p[1]-a[1])*u[1] for p in pts]
    r = [(p[0]-a[0])*n[0] + (p[1]-a[1])*n[1] for p in pts]
    S, R, m = max(s) - min(s), max(r) - min(r), (max(r) + min(r)) / 2
    if min(S, R) < 1e-9:
        return None
    area = abs(sum(pts[i-1][0]*pts[i][1] - pts[i][0]*pts[i-1][1] for i in range(len(pts)))) / 2
    if S < R:
        mid = (max(s) + min(s)) / 2
        p0 = (a[0] + u[0]*mid + n[0]*min(r), a[1] + u[1]*mid + n[1]*min(r))
        return p0, (p0[0] + n[0]*R, p0[1] + n[1]*R), S, area / (S*R)
    p0 = (a[0] + u[0]*min(s) + n[0]*m, a[1] + u[1]*min(s) + n[1]*m)
    return p0, (p0[0] + u[0]*S, p0[1] + u[1]*S), R, area / (S*R)


def seg_dist(p, a, b):
    L2 = (b[0]-a[0])**2 + (b[1]-a[1])**2
    t = max(0, min(1, ((p[0]-a[0])*(b[0]-a[0]) + (p[1]-a[1])*(b[1]-a[1])) / L2)) if L2 else 0
    return math.dist(p, (a[0] + t*(b[0]-a[0]), a[1] + t*(b[1]-a[1])))


def line_loops(segs):
    """Ghép các LINE rời thành vòng kín (cột, lanh tô vẽ bằng 4 nét)."""
    node = defaultdict(list)
    for i, s in enumerate(segs):
        for p in (s[:2], s[2:4]):
            node[(round(p[0]), round(p[1]))].append(i)
    seen, out = set(), []
    for i in range(len(segs)):
        if i in seen:
            continue
        comp, stack = [], [i]
        seen.add(i)
        while stack:
            j = stack.pop(); comp.append(j)
            for p in (segs[j][:2], segs[j][2:4]):
                for k in node[(round(p[0]), round(p[1]))]:
                    if k not in seen:
                        seen.add(k); stack.append(k)
        keys = {(round(p[0]), round(p[1])) for j in comp for p in (segs[j][:2], segs[j][2:4])}
        if 3 <= len(comp) <= 12 and len(keys) == len(comp) and all(len(node[k]) == 2 for k in keys):
            pts, j, at = [], comp[0], segs[comp[0]][:2]
            for _ in comp:
                s = segs[j]; pts.append(at)
                near = math.dist(at, s[:2]) <= math.dist(at, s[2:4])
                at = s[2:4] if near else s[:2]
                nx = [k for k in node[(round(at[0]), round(at[1]))] if k != j]
                if not nx:
                    break
                j = nx[0]
            out.append((pts, set(comp)))
    return out


def pairs(segs, lo, hi, min_len=300):
    """Cặp nét song song cách nhau lo..hi: (tim đầu, tim cuối, khoảng cách). Nét gần nhau được ghép trước."""
    groups = defaultdict(list)
    for i, s in enumerate(segs):
        L = math.dist(s[:2], s[2:4])
        if L < 50:
            continue
        a = math.degrees(math.atan2(s[3]-s[1], s[2]-s[0])) % 180
        groups[round(a) % 180].append(i)
    out = []
    for ang, ids in groups.items():
        u = (math.cos(math.radians(ang)), math.sin(math.radians(ang))); n = (-u[1], u[0])
        rows = []
        for i in ids:
            s = segs[i]
            q = sorted((s[0]*u[0] + s[1]*u[1], s[2]*u[0] + s[3]*u[1]))
            rows.append((((s[0]+s[2])*n[0] + (s[1]+s[3])*n[1]) / 2, *q))
        rows.sort()
        off = [r[0] for r in rows]
        cand = []
        for i, r in enumerate(rows):
            for j in range(bisect_left(off, r[0] + lo - .5, i + 1), len(rows)):
                if off[j] > r[0] + hi + .5:
                    break
                p, q = max(r[1], rows[j][1]), min(r[2], rows[j][2])
                if q - p >= min_len:
                    cand.append((off[j] - r[0], p, q, i, j))
        used = defaultdict(list)
        for d, p, q, i, j in sorted(cand, key=lambda c: (round(c[0]), c[1] - c[2])):
            left = [(p, q)]
            for x, y in used[i, 1] + used[j, -1]:
                left = [w for a, b in left for w in ((a, min(b, x)), (max(a, y), b)) if w[1] - w[0] >= min_len]
            for a, b in left:
                used[i, 1].append((a, b)); used[j, -1].append((a, b))
                used[i, -1].append((a, b)); used[j, 1].append((a, b))
                m = off[i] + d / 2
                out.append(((a*u[0] + m*n[0], a*u[1] + m*n[1]), (b*u[0] + m*n[0], b*u[1] + m*n[1]), d))
    return out


def dedupe(items, tol):
    """Bỏ hình trùng (nét viền + nét tô của cùng một cấu kiện)."""
    grid, out = defaultdict(list), []
    for it in items:
        a, b = it["a"], it["b"]
        c = ((a[0]+b[0])/2, (a[1]+b[1])/2); L = math.dist(a, b)
        g = (int(c[0] // 500), int(c[1] // 500))
        if any(math.dist(c, c2) < tol and abs(L - L2) < 2*tol for x in (-1, 0, 1) for y in (-1, 0, 1)
               for c2, L2 in grid[g[0]+x, g[1]+y]):
            continue
        grid[g].append((c, L)); out.append(it)
    return out


def size_of(s: str):
    """'220x200' -> (220, 200); số dưới 100 hiểu là cm."""
    if m := RE_SIZE.search(s):
        a, b = int(m[1]), int(m[2])
        return (a*10, b*10) if a < 100 and b < 100 else (a, b)
    return None


def scaled(plan: Plan | None, k: float):
    """Đưa toàn bộ về mm."""
    if plan is None:
        return [], [], [], []
    m = lambda p: (p[0]*k, p[1]*k)
    segs = [(s[0]*k, s[1]*k, s[2]*k, s[3]*k, s[4], s[5]) for s in plan.segs]
    loops = [([m(p) for p in L[0]], *L[1:]) for L in plan.loops]
    wides = [(m(w[0]), m(w[1]), w[2]*k, w[3], w[4]) for w in plan.wides]
    texts = [{**t, "c": m(t["c"]), "h": t["h"]*k, "tip": m(t["tip"]) if t["tip"] else None} for t in plan.texts]
    for near, tip in plan.tips:
        q = m(near)
        best = min((t for t in texts if t["tip"] is None), key=lambda t: math.dist(t["c"], q), default=None)
        if best and math.dist(best["c"], q) < best["h"] * (3 + .4*len(best["s"])):
            best["tip"] = m(tip)
    return segs, loops, wides, texts


def gap(v, values):
    """Khoảng cách từ v đến đoạn [min, max] của values, nằm trong thì bằng 0."""
    return max(min(values) - v, v - max(values), 0)


def inside(p, box):
    return box[0] <= p[0] <= box[2] and box[1] <= p[1] <= box[3]


def strips(loops, texts, i):
    """Dãy tên trục thẳng hàng, mỗi tên nằm trong một vòng tròn. i=0: hàng ngang, i=1: cột dọc.
    Tên lặp lại hoặc đổi kiểu tên (X sang Y, số sang chữ) là bắt đầu dãy khác."""
    rings = [(b[0], b[1], b[2]/2) for p, *_ in loops if len(p) == 24 and (b := as_box(p)) and b[2] >= 400]
    rings = [(((a[0]+b[0])/2, (a[1]+b[1])/2), r) for a, b, r in rings]
    marks = []
    for t in texts:
        if RE_TRUC.match(t["p"]) and (c := next((c for c, r in rings if math.dist(c, t["c"]) < r), None)):
            marks.append((c[1-i], c[i], t["s"]))
    marks.sort()
    lines = []
    for m in marks:
        if not lines or m[0] - lines[-1][-1][0] > 200:
            lines.append([])
        lines[-1].append(m)
    style = lambda s: re.match(r"[A-Z]*(?=\d)|", s)[0] if re.search(r"\d", s) else "chữ"
    out = []
    for line in lines:
        run = {}
        for at, pos, name in sorted(line, key=lambda m: m[1]) + [(0, 0, "")]:
            if run and (not name or name in run or style(name) != style(next(iter(run)))):
                if len(run) > 1:
                    out.append({"at": line[0][0], "ax": run})
                run = {}
            run[name] = pos
    return out


def find_views(loops, texts):
    """Tách bản vẽ thành các khung: mặt bằng có trục hai phương, mặt đứng chỉ có hàng trục ngang phía dưới."""
    rows, cols = strips(loops, texts, 0), strips(loops, texts, 1)
    far = lambda r, c: gap(c["at"], r["ax"].values()) + gap(r["at"], c["ax"].values())
    groups = []
    for c in cols:
        near = min((far(r, c) for r in rows), default=0)
        g = ({i for i, r in enumerate(rows) if far(r, c) <= 1.5*near}, [c])
        for old in [o for o in groups if o[0] & g[0]]:
            groups.remove(old)
            g = (g[0] | old[0], old[1] + g[1])
        groups.append(g)
    order = lambda d: dict(sorted(d.items(), key=lambda a: a[1]))
    plans, faces = [], []
    for ids, cs in groups:
        rs = [rows[i] for i in ids]
        if not rs:
            continue
        x = order({k: v for r in rs for k, v in r["ax"].items()})
        y = order({k: v for c in cs for k, v in c["ax"].items()})
        mx, my = max(gap(c["at"], x.values()) for c in cs), max(gap(r["at"], y.values()) for r in rs)
        plans.append({"x": x, "y": y, "box": [min(x.values())-mx, min(y.values())-my, max(x.values())+mx, max(y.values())+my]})
    used = {i for ids, _ in groups for i in ids}
    for i, r in enumerate(rows):
        if i in used:
            continue
        x0, x1 = min(r["ax"].values()), max(r["ax"].values())
        top = min((o["at"] for o in rows if o["at"] > r["at"] + 1000), default=r["at"] + 200_000)
        side = [gap(p, (x0, x1))/2 for o in rows if o is not r and abs(o["at"] - r["at"]) < 1000 for p in o["ax"].values()]
        m = min([3000, *side])
        faces.append({"x": r["ax"], "box": [x0-m, r["at"], x1+m, top]})
    for v in (plans, faces):
        v.sort(key=lambda f: (-round(f["box"][1]/5000), f["box"][0]))
        for i, f in enumerate(v, 1):
            f["id"] = i
    return plans, faces


def levels(texts, box):
    """Các chữ cao độ (+3.900) trong khung: (cao độ mm, y của chữ)."""
    return [(round(float(t["s"].lstrip("±+").replace(",", "."))*1000), t["c"][1]) for t in texts
            if RE_CAO.match(t["s"]) and inside(t["c"], box)]


def zero_line(segs, texts, box):
    """y của cốt 0.000 trên mặt đứng: vị trí khớp nhiều cặp (chữ cao độ, nét ngang dài) nhất."""
    wide = [box[0]-5000, box[1], box[2]+5000, box[3]]
    ys = {round(s[1]) for s in segs if abs(s[1]-s[3]) < 1 and abs(s[0]-s[2]) >= 3000 and box[1] <= s[1] <= box[3]}
    vote = Counter(round(y - z) for z, ty in set(levels(texts, wide)) for y in ys if abs(y - ty) <= 1500)
    return vote.most_common(1)[0][0] if vote else None


def outlines(segs, loops, layers):
    """Các vòng kín trên layer đã chọn, kể cả vòng ghép từ nét rời."""
    return [p for p, lay, *_ in loops if lay in layers] + [p for p, _ in line_loops([s for s in segs if s[4] in layers])]


def bounds(pts):
    xs, ys = [p[0] for p in pts], [p[1] for p in pts]
    return min(xs), min(ys), max(xs), max(ys)


def drop_shafts(polys):
    """Bỏ lỗ thang máy: hình chữ nhật cạnh từ 1000 có hình khác nằm lọt bên trong, và mọi hình nằm trong nó."""
    area = lambda b: (b[2] - b[0]) * (b[3] - b[1])
    boxes = [bounds(p) for p in polys]
    within = lambda a, b: inside((a[0]+5, a[1]+5), b) and inside((a[2]-5, a[3]-5), b) and area(b) > 1.05*area(a)
    big = [b for p, b in zip(polys, boxes) if (q := as_box(p)) and q[3] > .95 and q[2] >= 1000]
    holes = {b for b in big if any(within(a, b) for a in boxes)}
    return [p for p, b in zip(polys, boxes) if b not in holes and not any(within(b, h) for h in holes)]


def openings(segs, solid, doors):
    """Lỗ cửa: khoảng hở trên tim tường giữa hai mép tường hoặc cột, có nét cửa chạm gần cả hai đầu.
    solid: layer tường và cột; doors: layer cửa."""
    out = []
    walls = pairs([s for s in segs if s[4] in solid], *T_RANGE)
    door = [s for s in segs if s[4] in doors]
    for i, j in ((0, 1), (1, 0)):
        edges = [s for s in segs if s[4] in solid and abs(s[i] - s[i+2]) < 1]
        lines = {}
        for a, b, t in walls:
            if abs(a[j] - b[j]) < 1:
                key = next((k for k in lines if abs(k[0] - a[j]) < 30 and abs(k[1] - t) < 20), (a[j], t))
                lines.setdefault(key, []).append(sorted((a[i], b[i])))
        for (c, t), parts in lines.items():
            stops = sorted({round(s[i]) for s in edges if min(s[j], s[j+2]) <= c - .3*t and max(s[j], s[j+2]) >= c + .3*t})
            near = [(s[i], s[i+2]) for s in door if max(abs(s[j] - c), abs(s[j+2] - c)) <= t/2 + 150]
            for p, q in zip(stops, stops[1:]):
                if not 500 <= q - p <= 6000 or any(x <= (p + q)/2 <= y for x, y in parts):
                    continue
                at = [v for pair in near for v in pair if p - 20 <= v <= q + 20]
                if at and min(at) <= p + 100 and max(at) >= q - 100:
                    out.append({"a": (p, c) if i == 0 else (c, p), "b": (q, c) if i == 0 else (c, q), "t": t, "i": i})
    kept = []
    for o in sorted(out, key=lambda o: math.dist(o["a"], o["b"])):
        i = o["i"]
        if not any(k["i"] == i and abs(k["a"][1-i] - o["a"][1-i]) < 300 and k["a"][i] < o["b"][i] and o["a"][i] < k["b"][i] for k in kept):
            kept.append(o)
    return kept


def lintel_shapes(segs, loops, wides, layers):
    """Hình lanh tô trên layer đã chọn: nét có bề dày, chữ nhật dài, cặp nét song song, cuối cùng là nét đơn."""
    out, used = [], set()
    segs = [s for s in segs if s[4] in layers]

    def put(a, b, t, sids):
        if T_RANGE[0] <= t <= T_RANGE[1] and max(400, 1.5*t) <= math.dist(a, b) <= 12_000:
            out.append({"a": a, "b": b, "t": t})
            used.update(sids)
    for a, b, w, lay, sid in wides:
        if lay in layers:
            put(a, b, w, {sid})
    rest = [(p, {sid}) for p, lay, sid, _ in loops if lay in layers and sid not in used]
    loose = [s for s in segs if s[5] not in used]
    rest += [(p, {loose[i][5] for i in ids}) for p, ids in line_loops(loose)]
    for pts, sids in rest:
        if (box := as_box(pts)) and box[3] > .95:
            put(*box[:3], sids)
    left = [s for s in segs if s[5] not in used]
    out += [{"a": a, "b": b, "t": d} for a, b, d in pairs(left, *T_RANGE, min_len=400)]
    if not out:
        out = [{"a": s[:2], "b": s[2:4], "t": None} for s in left if math.dist(s[:2], s[2:4]) >= 500]
    return dedupe(out, 30)


def stair_shapes(segs, layers):
    """Mỗi cụm nét liền nhau trên layer thang là một thang, lấy hộp bao."""
    cells = defaultdict(list)
    for s in segs:
        if s[4] in layers:
            n = int(math.dist(s[:2], s[2:4]) // 400) + 1
            for i in range(n + 1):
                cells[int((s[0] + (s[2]-s[0])*i/n) // 400), int((s[1] + (s[3]-s[1])*i/n) // 400)].append(s)
    out = []
    while cells:
        stack, group = [next(iter(cells))], []
        while stack:
            g = stack.pop()
            if g in cells:
                group += cells.pop(g)
                stack += [(g[0]+i, g[1]+j) for i in (-1, 0, 1) for j in (-1, 0, 1)]
        xs, ys = [v for s in group for v in (s[0], s[2])], [v for s in group for v in (s[1], s[3])]
        x0, x1, y0, y1 = min(xs), max(xs), min(ys), max(ys)
        if min(x1-x0, y1-y0) >= 600:
            a, b, t = as_box([(x0, y0), (x1, y0), (x1, y1), (x0, y1)])[:3]
            out.append({"a": a, "b": b, "t": t})
    return out


def tag(shapes, labels, reach=lambda t: max(8*t["h"], 600)):
    """Ghép tên với hình gần nhất, mỗi tên một hình. Trả về các tên không ghép được."""
    cand = []
    for i, s in enumerate(shapes):
        for j, t in enumerate(labels):
            p = t["tip"] or t["c"]
            d = seg_dist(p, s["a"], s["b"]) - (s["t"] or 0)/2
            if d <= (max(300, 3*t["h"]) if t["tip"] else reach(t)):
                ang = math.degrees(math.atan2(s["b"][1]-s["a"][1], s["b"][0]-s["a"][0])) % 180
                diff = abs(ang - t["rot"]) % 180
                skew = min(diff, 180 - diff) > 20 and not t["tip"]
                cand.append((d + (2*t["h"] if skew else 0), i, j))
    got_s, got_t = {}, set()
    for d, i, j in sorted(cand):
        if i not in got_s and j not in got_t:
            got_s[i] = labels[j]; got_t.add(j)
    for i, s in enumerate(shapes):
        s["label"] = got_s.get(i)
    return [t["s"] for j, t in enumerate(labels) if j not in got_t]


def read_label(t, rx, texts):
    """Tách chữ thành tên và tiết diện. Tiết diện có thể nằm ở dòng chữ ngay cạnh."""
    if not t:
        return "", None
    end = rx.match(t["p"]).end()
    near = [q["s"] for q in texts if q is not t and not rx.match(q["p"]) and math.dist(q["c"], t["c"]) < 3.5*t["h"]]
    return t["s"][:end].strip(" -.:"), next((x for s in (t["s"][end:], *near) if (x := size_of(s))), None)


class Cross:
    """Tra nhanh các nét ngắn cắt ngang (mép cửa, mép cột)."""

    def __init__(self, segs):
        self.g = defaultdict(list)
        for s in segs:
            L = math.dist(s[:2], s[2:4])
            if 60 <= L <= 1500:
                for q in {(int(p[0] // 1000), int(p[1] // 1000)) for p in (s[:2], s[2:4], ((s[0]+s[2])/2, (s[1]+s[3])/2))}:
                    self.g[q].append((s, L))

    def along(self, a, b, t):
        """Vị trí (tính từ a) và chiều dài các nét vuông góc, phủ qua tim lanh tô."""
        L, u, n = frame(a, b)
        half, out = (t or 100) * .3, {}
        x0, x1 = sorted((a[0], b[0])); y0, y1 = sorted((a[1], b[1]))
        for gx in range(int((x0-300) // 1000), int((x1+300) // 1000) + 1):
            for gy in range(int((y0-300) // 1000), int((y1+300) // 1000) + 1):
                for s, sl in self.g[gx, gy]:
                    if sl > max(3*(t or 220), 700):
                        continue
                    if abs((s[2]-s[0])*u[0] + (s[3]-s[1])*u[1]) > .05*sl:
                        continue
                    r = sorted((s[k]-a[0])*n[0] + (s[k+1]-a[1])*n[1] for k in (0, 2))
                    pos = ((s[0]+s[2])/2 - a[0])*u[0] + ((s[1]+s[3])/2 - a[1])*u[1]
                    if r[0] <= -half and r[1] >= half and -20 <= pos <= L + 20:
                        out[round(pos)] = min(sl, out.get(round(pos), 1e9))
        pos = []
        for p in sorted(out):
            if not pos or p - pos[-1][0] > 15:
                pos.append((p, out[p]))
        return pos


def measure(s, cross, bearing):
    """Nhịp thông thủy = khoảng cách 2 mép cửa; không thấy mép thì lấy chiều dài trừ 2 gối."""
    L = math.dist(s["a"], s["b"]); note = []
    pos = cross.along(s["a"], s["b"], s["t"])
    if s["t"] is None and pos:
        ls = sorted(x[1] for x in pos)
        if T_RANGE[0] <= ls[len(ls)//2] <= T_RANGE[1]:
            s["t"] = ls[len(ls)//2]
    inner = [p for p, _ in pos if 40 <= p <= L - 40]
    left, right = [p for p in inner if p < L*.4], [p for p in inner if p > L*.6]
    if left and right:
        clear, how, goi = right[-1] - left[0], "đo 2 mép cửa", (left[0], L - right[-1])
        if len(inner) > 2:
            note.append(f"có {len(inner)} nét cắt ngang, có thể qua nhiều ô cửa")
        if max(goi) > 500:
            note.append(f"gối dài bất thường {max(goi):.0f}")
    elif any(p < 40 for p, _ in pos) and any(p > L - 40 for p, _ in pos) and not inner:
        clear, how, goi = L, "nét vẽ khớp ô cửa", None
    else:
        clear, how, goi = L - 2*bearing, f"suy ra: dài trừ 2 gối {bearing:g}", None
        note.append("không thấy đủ 2 mép cửa, cần kiểm tra")
        if clear < 300:
            clear = L; how = "chiều dài nét vẽ"
    return round(clear), how, goi, note


def natural(s):
    return [int(x) if x.isdigit() else x for x in re.split(r"(\d+)", s or "~")]


def element(s, name="", h=None, **more):
    return {"ten": name, "dai": round(math.dist(s["a"], s["b"])), "b": round(s["t"]) if s["t"] else None, "h": h, **more,
            "p1": [round(v) for v in s["a"]], "p2": [round(v) for v in s["b"]]}


def near_axis(axes, v):
    """Tên trục tại v (lệch không quá 300), hoặc hai trục kẹp hai bên."""
    name = min(axes, key=lambda k: abs(axes[k] - v))
    if abs(axes[name] - v) <= 300:
        return name
    low, high = [k for k in axes if axes[k] < v], [k for k in axes if axes[k] > v]
    return f"{low[-1]}-{high[0]}" if low and high else f"ngoài {name}"


def give_names(items, plans, prefix):
    """Đặt tên cho cấu kiện chưa có tên: theo từng mặt bằng, hàng trục Y từ trên xuống, trong hàng từ trái qua phải.
    Cột ở các tầng lệch nhau không quá 300 dùng chung một tên."""
    rows = {v["id"]: [y - min(v["y"].values()) for y in v["y"].values()] for v in plans}

    def order(e):
        row = min(rows[e["mb"]], key=lambda y: abs(y - e["y"])) if e["mb"] else round(e["y"], -3)
        return e["mb"] or 0, -row, e["x"], -e["y"]
    used, columns, n = {e["ten"] for e in items}, [], 0
    for e in sorted((e for e in items if not e["ten"]), key=order):
        name = next((c["ten"] for c in columns if c["mb"] != e["mb"] and math.dist((c["x"], c["y"]), (e["x"], e["y"])) <= 300), None)
        while name is None:
            n += 1
            name = f"{prefix}{n}" if f"{prefix}{n}" not in used else None
        e.update(ten=name, tu_dat=True)
        if prefix == "C":
            columns.append(e)


def place(items, plans, prefix):
    """Gắn khung mặt bằng, trục và tọa độ tim tính từ giao hai trục đầu. Bỏ hình nằm ngoài mọi khung."""
    out = []
    for e in items:
        c = [(a + b)/2 for a, b in zip(e["p1"], e["p2"])]
        v = next((v for v in plans if inside(c, v["box"])), None)
        if v:
            e.update(mb=v["id"], truc=f"{near_axis(v['x'], c[0])} / {near_axis(v['y'], c[1])}",
                     x=round(c[0] - min(v["x"].values())), y=round(c[1] - min(v["y"].values())))
        elif plans:
            continue
        else:
            e.update(mb=None, truc="", x=round(c[0]), y=round(c[1]))
        out.append({**e, "day": None, "nguon": "", "tu_dat": False})
    if prefix:
        give_names(out, plans, prefix)
    out.sort(key=lambda e: (natural(e["ten"]), e["mb"] or 0, e["x"], e["y"]))
    for i, e in enumerate(out, 1):
        e["id"] = i
    return out


def locate(face, plan):
    """Phương của mặt đứng trên mặt bằng (0: X, 1: Y) và hàm đổi hoành độ mặt đứng sang mặt bằng."""
    for i, d in enumerate("xy"):
        same = [k for k in face["x"] if k in plan[d]]
        if len(same) > 1:
            a, b = same[0], same[-1]
            flip = 1 if (plan[d][b] - plan[d][a]) * (face["x"][b] - face["x"][a]) > 0 else -1
            return i, lambda u: plan[d][a] + flip*(u - face["x"][a])
    return None, None


def cuts(polys, u):
    """Các đoạn đặc trên đường thẳng đứng tại u: (đáy, đỉnh, bề rộng hình)."""
    out = []
    for p in polys:
        x0, _, x1, _ = bounds(p)
        if x0 < u < x1:
            ys = sorted(a[1] + (u - a[0])*(b[1] - a[1])/(b[0] - a[0]) for a, b in zip(p, p[1:] + p[:1]) if (a[0] < u) != (b[0] < u))
            out += [(lo, hi, x1 - x0) for lo, hi in zip(ys[::2], ys[1::2])]
    return sorted(out)


def beam_at(polys, u, level):
    """Dầm bị cắt tại u, mặt trên sát sàn level: (đáy, đỉnh) hoặc None."""
    return next(((lo, hi) for lo, hi, _ in cuts(polys, u) if level - 300 <= hi <= level + 50 and 200 <= hi - lo <= BEAM_RANGE[1]), None)


def from_front(items, face, v, i, shapes):
    """Mặt đứng nằm trên một trục: đỉnh cửa cho đáy lanh tô; hộp lanh tô, dầm vẽ sẵn cho đáy và h.
    Một ô cửa trên mặt đứng chỉ gắn cho lỗ cửa gần trục đó nhất."""
    axis, floor, top, name = v["yx"[i]][face["nam_tren"]], v["cao_do"], v["tren"], f"mặt đứng {face['id']}"
    off = lambda e: abs((e["p1"][1-i] + e["p2"][1-i])/2 - axis)
    boxes, used = {k: [bounds(p) for p in ps] for k, ps in shapes.items()}, set()
    for kind in ("lanh_to", "dam"):
        for e in sorted((e for e in items[kind] if e["mb"] == v["id"]), key=off):
            lo, hi = sorted((e["p1"][i], e["p2"][i]))
            if hi - lo <= abs(e["p1"][1-i] - e["p2"][1-i]):
                continue
            if kind == "lanh_to":
                hit = [b for b in boxes["cua"] if b not in used and abs(b[0]-lo) <= 60 and abs(b[2]-hi) <= 60
                       and floor - 50 <= b[1] < floor + 1500 and b[3] < top]
                if hit:
                    b = min(hit, key=lambda b: b[1])
                    used.add(b)
                    e.update(day=round(b[3]), nguon=f"đỉnh cửa, {name}")
            if off(e) > 500:
                continue
            hit = [b for b in boxes[kind] if min(b[2], hi) - max(b[0], lo) >= .5*min(b[2]-b[0], hi-lo)
                   and b[2] - b[0] >= 1.5*(b[3] - b[1]) and BEAM_RANGE[0] <= b[3] - b[1] <= BEAM_RANGE[1]
                   and (abs(b[3] - floor) <= 500 if kind == "dam" else floor < b[1] < top)]
            if hit:
                b = min(hit, key=lambda b: abs(b[3 if kind == "dam" else 1] - floor))
                e.update(day=round(b[1]), h=e["h"] or round(b[3] - b[1]), nguon=name)


def from_section(items, face, v, i, polys):
    """Mặt cắt: h dầm, chiều cao tường dưới dầm, h lanh tô của các cấu kiện chạy vuông góc với mặt cắt.
    Hình sát đáy dầm có thể là tường nên không lấy làm lanh tô, chỉ ghi khoảng trống."""
    floor, top, name = v["cao_do"], v["tren"], f"mặt cắt {face['id']}"
    for kind in ("dam", "tuong", "lanh_to"):
        for e in items[kind]:
            if e["mb"] != v["id"] or abs(e["p1"][i] - e["p2"][i]) > abs(e["p1"][1-i] - e["p2"][1-i]):
                continue
            u = (e["p1"][i] + e["p2"][i])/2
            beam = beam_at(polys, u, floor if kind == "dam" else top)
            if kind == "dam" and beam:
                e.update(day=round(beam[0]), h=e["h"] or round(beam[1] - beam[0]), nguon=name)
            if kind == "tuong" and beam:
                e.update(cao=round(beam[0] - floor), nguon=f"đến đáy dầm, {name}")
            if kind == "lanh_to":
                hit = [c for c in cuts(polys, u) if floor + 1500 < c[0] < top and c[2] <= 1.3*(e["b"] or 0) and T_RANGE[0] <= c[1] - c[0] <= 600 and c[1] <= top - 100
                       and not (beam and c[1] > beam[0] - 20) and (e["day"] is None or abs(c[0] - e["day"]) <= 50)]
                if hit:
                    e.update(day=round(hit[0][0]), h=e["h"] or round(hit[0][1] - hit[0][0]), nguon=name)
                elif beam and e["day"] and not e["h"]:
                    e["nguon"] += f"; còn {beam[0] - e['day']:.0f} đến đáy dầm"


def analyze(plan, face_plan=None, layers=None, unit=None, bearing=BEARING, on_axis=None, floors=None) -> dict:
    """Đọc mặt bằng, ghép thêm mặt đứng nếu có. layers: loại layer; on_axis: mặt đứng số mấy nằm trên trục nào, hoặc là mặt cắt;
    floors: cao độ sàn (mm) của từng khung mặt bằng, để trống thì lấy cao độ lớn nhất ghi trong khung."""
    unit = unit or (plan or face_plan).unit
    k = UNITS[unit]
    segs, loops, wides, texts = scaled(plan, k)
    f_segs, f_loops, _, f_texts = scaled(face_plan, k)
    notes = [n for p in (plan, face_plan) if p for n in p.notes]
    count = Counter(s[4] for s in segs + f_segs) + Counter(l[1] for l in loops + f_loops if l[3]) + Counter(t["layer"] for t in texts + f_texts)
    saved = json.loads(LAYER_FILE.read_text("utf-8")) if LAYER_FILE.exists() else {}
    kinds = {n: "khac" for n in count} | {n: v for n, v in {**saved, **(layers or {})}.items() if n in count and v in KINDS}
    of = lambda kind: {n for n, v in kinds.items() if v == kind}
    plans, faces = find_views(loops, texts)[0], find_views(f_loops, f_texts)[1]
    if plan and not of("lanh_to") | of("cua"):
        notes.append("Chưa chọn layer lanh tô hoặc cửa. Hãy chọn trong bảng Layer rồi bấm Đọc lại")
    if of("cua") and not of("tuong"):
        notes.append("Chưa chọn layer tường nên chưa đo được lỗ cửa")
    if plan and not plans:
        notes.append("Không thấy khung trục (tên trục trong vòng tròn), tọa độ lấy theo gốc bản vẽ")

    lintels = lintel_shapes(segs, loops, wides, of("lanh_to"))
    beams = [{"a": a, "b": b, "t": round(d/5)*5} for a, b, d in pairs([s for s in segs if s[4] in of("dam")], *BEAM_RANGE)]
    walls = [{"a": a, "b": b, "t": round(d/5)*5} for a, b, d in pairs([s for s in segs if s[4] in of("tuong")], *T_RANGE)]
    mid = lambda s: ((s["a"][0] + s["b"][0])/2, (s["a"][1] + s["b"][1])/2)
    parts = [[s for s in segs if inside(s[:2], v["box"])] for v in plans] or [segs]
    gaps = [o for part in parts for o in openings(part, of("tuong") | of("cot"), of("cua"))
            if all(math.dist(mid(o), mid(s)) > 500 for s in lintels)]
    lintels += gaps
    cols = dedupe([{"a": b[0], "b": b[1], "t": b[2], "fill": b[3]} for p in drop_shafts(outlines(segs, loops, of("cot")))
                   if (b := as_box(p)) and COL_RANGE[0] <= b[2] and math.dist(b[0], b[1]) <= COL_RANGE[1]], 30)
    orphan = tag(lintels, [t for t in texts if RE_LT.match(t["p"])]) + tag(beams, [t for t in texts if RE_DAM.match(t["p"])])
    tag(cols, [t for t in texts if RE_COT.match(t["p"])], lambda t: max(5*t["h"], 500))

    items = {kind: [] for kind in GROUPS}
    cross = Cross([s for s in segs if s[4] not in of("lanh_to") | of("truc")])
    for s in lintels:
        if s in gaps:
            clear, how, goi, note = round(math.dist(s["a"], s["b"])), "đo giữa hai mép tường", None, []
        else:
            clear, how, goi, note = measure(s, cross, bearing)
        name, size = read_label(s["label"], RE_LT, texts)
        if size and s["t"] and abs(size[0] - s["t"]) > 15:
            note.append(f"chữ ghi b={size[0]}, nét vẽ {s['t']:.0f}")
        s["t"] = s["t"] or (size[0] if size else None)
        note += ["tên tự đặt"] * (not name) + ["chưa biết bề dày"] * (s["t"] is None)
        items["lanh_to"].append(element(s, name, size[1] if size else None, thong_thuy=clear, cach_do=how, luu_y=note,
                                        goi=[round(g) for g in goi] if goi else None))
    for s in beams:
        name, size = read_label(s["label"], RE_DAM, texts)
        items["dam"].append(element(s, name, size[1] if size else None))
    for s in cols:
        d = math.dist(s["a"], s["b"])
        shape = "tròn" if .7 < s["fill"] < .83 and abs(d - s["t"]) < .05*d else "chữ nhật" if s["fill"] > .95 else "khác"
        items["cot"].append(element(s, read_label(s["label"], RE_COT, texts)[0], round(d), hinh=shape, cao=None))
    items["thang"] = [element(s) for s in stair_shapes(segs, of("thang"))]
    items["tuong"] = [element(s, cao=None) for s in walls]
    total = sum(map(len, items.values()))
    items = {kind: place(v, plans, PREFIX.get(kind)) for kind, v in items.items()}
    if lost := total - sum(map(len, items.values())):
        notes.append(f"Bỏ qua {lost} hình nằm ngoài khung trục mặt bằng")

    for v in plans:
        v["cao_do"] = (floors or {}).get(str(v["id"]), max((z for z, _ in levels(texts, v["box"])), default=None))
    marks = [v["cao_do"] for v in plans if v["cao_do"] is not None] + [z for f in faces for z, _ in levels(f_texts, f["box"])]
    for v in plans:
        v["tren"] = min((z for z in marks if v["cao_do"] is not None and z >= v["cao_do"] + 2000), default=None)
        for e in items["cot"] + items["tuong"]:
            if e["mb"] == v["id"] and v["tren"] is not None:
                e.update(day=v["cao_do"], cao=v["tren"] - v["cao_do"], nguon="cao độ hai sàn")
    for f in faces:
        f["nam_tren"] = (on_axis or {}).get(str(f["id"]), "")
    for f in sorted(faces, key=lambda f: f["nam_tren"] == SECTION):
        if not f["nam_tren"]:
            continue
        zero = zero_line(f_segs, f_texts, f["box"])
        if zero is None:
            notes.append(f"Mặt đứng {f['id']}: không tìm được cốt 0.000 nên chưa ghép được")
            continue
        polys = {kind: outlines(f_segs, f_loops, of(kind)) for kind in ("cua", "lanh_to", "dam", "cot")}
        polys = {kind: [p for p in ps if inside(p[0], f["box"])] for kind, ps in polys.items()}
        polys["cat"] = polys["lanh_to"] + polys["dam"] + polys["cot"] + [p for p, *_, hatch in f_loops if hatch and inside(p[0], f["box"])]
        for v in plans:
            i, to = locate(f, v)
            if i is None or v["cao_do"] is None:
                continue
            local = {**v, "tren": math.inf if v["tren"] is None else v["tren"]}
            shapes = {kind: [[(to(x), y - zero) for x, y in p] for p in ps] for kind, ps in polys.items()}
            if f["nam_tren"] == SECTION:
                from_section(items, f, local, i, shapes["cat"])
            elif f["nam_tren"] in v["yx"[i]]:
                from_front(items, f, local, i, shapes)
    axes = {}
    for d in "xy":
        axes[d.upper()] = {}
        for v in plans:
            for name, pos in v[d].items():
                axes[d.upper()].setdefault(name, round(pos - min(v[d].values())))
        axes[d.upper()] = dict(sorted(axes[d.upper()].items(), key=lambda a: a[1]))
    return {"file": (plan or face_plan).dxf.name, "dxf_path": str((plan or face_plan).dxf), "don_vi": unit,
            "goi_gia_dinh": bearing, "ghi_chu": notes, "cau_kien": items, "truc": axes, "mat_bang": plans, "mat_dung": faces,
            "ten_khong_co_net": dict(sorted(Counter(orphan).items(), key=lambda x: natural(x[0]))),
            "layer": [{"ten": n, "loai": kinds[n], "so_net": c} for n, c in count.most_common()]}


def by_type(lintels) -> list:
    """Gộp theo tên. Cùng tên mà khác nhịp: lấy nhịp lớn nhất (an toàn) và cảnh báo."""
    g = defaultdict(list)
    for x in lintels:
        if x["ten"]:
            g[x["ten"]].append(x)
    out = []
    for name, v in sorted(g.items(), key=lambda x: natural(x[0])):
        big = max(v, key=lambda x: x["thong_thuy"])
        spans, bs, hs = (sorted({x[k] for x in v if x[k]}) for k in ("thong_thuy", "b", "h"))
        note = []
        if spans[-1] - spans[0] > 10:
            note.append("cùng tên nhưng khác nhịp: " + ", ".join(map(str, spans)) + "; lấy lớn nhất")
        if len(bs) > 1:
            note.append("cùng tên nhưng khác bề dày: " + ", ".join(map(str, bs)))
        if len(hs) > 1:
            note.append("cùng tên nhưng khác chiều cao: " + ", ".join(map(str, hs)) + "; lấy nhỏ nhất")
        out.append({"ten": name, "so_luong": len(v), "thong_thuy": big["thong_thuy"], "b": big["b"],
                    "h": hs[0] if hs else None, "goi": big["goi"], "luu_y": note})
    return out


class State:
    plans: dict = {}
    data: dict | None = None
    saved = False
    excel = ""


ST, LOCK = State(), threading.RLock()


def refresh(**options):
    """Tính lại từ các bản vẽ đang mở."""
    result = analyze(ST.plans.get("mat_bang"), ST.plans.get("mat_dung"), **options)
    ST.data, ST.saved, ST.excel = result, False, ""


def need():
    if ST.data is None:
        raise ValueError("Chưa có bản vẽ nào, hãy thả file vào trước")
    return ST.data


def accept(tables: dict):
    """Nhận các bảng lanh tô, dầm, cột, tường kỹ sư đã sửa trên trang."""
    items, done = need()["cau_kien"], {}
    for kind in TABLES:
        old, done[kind] = {x["id"]: x for x in items[kind]}, []
        for r in tables[kind]:
            x = dict(old[int(r["id"])])
            for k in ("thong_thuy", "dai", "b", "h", "cao"):
                if k not in r:
                    continue
                v = None if r[k] in (None, "") else float(r[k])
                if v is None and k in ("thong_thuy", "dai") or v is not None and not (math.isfinite(v) and v > 0):
                    raise ValueError(f"{KINDS[kind]} {r['id']}: {k} phải lớn hơn 0")
                v = int(v) if v is not None and v == int(v) else v
                if k == "thong_thuy" and v != x[k]:
                    x.update(cach_do="kỹ sư nhập", luu_y=[], goi=None)
                x[k] = v
            name = str(r.get("ten") or "").strip()
            if name != x["ten"]:
                x.update(ten=name, tu_dat=False)
                if "luu_y" in x:
                    x["luu_y"] = [n for n in x["luu_y"] if n != "tên tự đặt"]
            done[kind].append(x)
    items.update(done)


def save_excel(tables: dict) -> dict:
    """Nhận bảng đã sửa rồi ghi ra Excel."""
    accept(tables)
    d = need()
    path = OUT_DIR / (Path(d["file"]).stem + "_cau_kien.xlsx")
    flat = lambda rows: pd.DataFrame([{k: "; ".join(map(str, v)) if isinstance(v, list) else v for k, v in r.items()} for r in rows])
    sheets = {"LanhTo_TongHop": flat(by_type(d["cau_kien"]["lanh_to"])),
              **{name: flat(d["cau_kien"][kind]) for kind, name in GROUPS.items()},
              "Truc": flat([{"phuong": p, "truc": n, "toa_do": v} for p, ax in d["truc"].items() for n, v in ax.items()]),
              "Layer": flat(d["layer"]),
              "GhiChu": flat([{"ghi_chu": n} for n in (f"Đơn vị bản vẽ: {d['don_vi']}, kết quả: mm", *d["ghi_chu"])])}
    try:
        with pd.ExcelWriter(path, engine="openpyxl") as w:
            for name, df in sheets.items():
                (df if len(df.columns) else pd.DataFrame({"": ["không có"]})).to_excel(w, sheet_name=name, index=False)
    except PermissionError:
        raise ValueError(f"Hãy đóng {path.name} trong Excel rồi lưu lại")
    ST.saved, ST.excel = True, str(path)
    return {"path": str(path)}


def send_to_select() -> dict:
    """Ghi các loại lanh tô vào lanhto_kysu.xlsx. Loại đã có: chỉ đổi nhịp, bề dày, h (nếu bản vẽ có ghi)."""
    import Server_2b_select as sel
    types = by_type(need()["cau_kien"]["lanh_to"])
    if not types:
        raise ValueError("Chưa có lanh tô nào có tên")
    if miss := [t["ten"] for t in types if not t["b"]]:
        raise ValueError("Chưa có bề dày: " + ", ".join(miss))
    old = {str(r["Name"]): r for r in sel.load_rows()}
    rows = []
    for t in types:
        r = {**sel.default_row, **old.get(t["ten"], {}), "Name": t["ten"], "l_lt": t["thong_thuy"] / 1000,
             "b_lt": t["b"], "b_tuong": t["b"]}
        if t["h"]:
            r["h_lt"] = t["h"]
        if t["goi"] and abs(t["goi"][0] - t["goi"][1]) <= 10 and min(t["goi"]) > 0:
            r["h_goi"] = round(sum(t["goi"]) / 2)
        rows.append({k: r[k] for k in sel.default_row})
    names = {t["ten"] for t in types}
    rows += [{k: r[k] for k in sel.default_row} for n, r in old.items() if n not in names]
    backup = ""
    if sel.output_path.exists():
        p = sel.output_path
        backup = str(p.with_name(f"{p.stem}_truoc_{datetime.now():%Y%m%d_%H%M%S}.xlsx"))
        shutil.copyfile(p, backup)
    sel.save_rows(rows)
    return {"path": str(sel.output_path), "n": len(types), "giu_lai": len(rows) - len(types), "backup": backup}


PAGE = r"""<!DOCTYPE html><html lang="vi"><meta charset="utf-8"><title>Đọc bản vẽ kết cấu</title>
<style>
body{font:14px "Segoe UI",Arial,sans-serif;margin:24px;color:#1c2733;background:#f5f7f9}
h1{font-size:20px;margin:0 0 4px} h2{font-size:15px;margin:20px 0 6px} p{margin:0 0 12px;color:#54616e}
#drops{display:grid;grid-template-columns:1fr 1fr;gap:16px}
.drop{border:2px dashed #9aa8b5;background:#fff;padding:22px;text-align:center;cursor:pointer}
.drop strong,.drop span{display:block}
.drop.on,.drop:focus-visible{border-color:#1769aa;background:#eaf3fa;outline:none}
.wrap{overflow:auto;background:#fff;border:1px solid #d5dce3}
#main{display:grid;grid-template-columns:minmax(0,1fr) minmax(0,1fr);gap:16px}
@media(max-width:1100px){#main{grid-template-columns:minmax(0,1fr)}}
#main .wrap{max-height:520px} canvas{display:block;width:100%;height:520px;background:#fff;border:1px solid #d5dce3;box-sizing:border-box;cursor:grab}
table{border-collapse:collapse;width:100%} th{font-weight:600;font-size:12px;padding:6px;background:#e9eef2;text-align:left;position:sticky;top:0}
td{padding:4px 6px;border-top:1px solid #e6ebef;vertical-align:top} tr.sel td{background:#fff3d6}
input,select{font:inherit;padding:4px;border:1px solid #b8c3cd;box-sizing:border-box;width:72px;background:#fff}
select{width:auto} input:focus,select:focus{outline:2px solid #1769aa}
button{font:inherit;padding:6px 12px;border:1px solid #9aa8b5;background:#fff;cursor:pointer}
button.main{background:#1769aa;color:#fff;border-color:#1769aa;font-weight:600}
.bar{margin:12px 0;display:flex;gap:8px 12px;align-items:center;flex-wrap:wrap}
.ok{color:#17703a;font-weight:600}.bad{color:#b3261e;font-weight:600}.num{color:#54616e}.warn{color:#8a5200;font-size:12px}
.cards{display:grid;grid-template-columns:repeat(auto-fit,minmax(260px,1fr));gap:16px} ul{margin:4px 0 0;padding-left:18px}
[hidden]{display:none!important}
</style>
<h1>Đọc bản vẽ kết cấu</h1>
<p>Thả file DWG hoặc DXF. File chỉ xử lý trên máy này, không gửi lên mạng.</p>
<div id="drops">
 <div class="drop" data-k="mat_bang" role="button" tabindex="0"><strong>Mặt bằng</strong><span>Kéo thả vào đây, hoặc bấm để chọn file</span></div>
 <div class="drop" data-k="mat_dung" role="button" tabindex="0"><strong>Mặt đứng</strong><span>Kéo thả vào đây, hoặc bấm để chọn file</span></div>
</div>
<input id="file" type="file" accept=".dwg,.dxf" hidden>
<div class="bar"><span id="msg" role="status"></span></div>
<div id="res" hidden>
 <ul id="notes" class="warn"></ul>
 <div class="bar">
  <label>Xem <select id="mode"><option value="mat_bang">Mặt bằng</option><option value="mat_dung">Mặt đứng</option></select></label>
  <label>Cấu kiện <select id="kind"></select></label>
 </div>
 <div id="main"><div><canvas id="cv"></canvas><p class="num">Lăn chuột để phóng to, kéo để di chuyển, bấm vào cấu kiện để chọn dòng.</p></div>
 <div><div class="wrap"><table><thead><tr id="th"></tr></thead><tbody id="tb"></tbody></table></div>
 <div class="bar"><button id="save" class="main">Lưu số liệu</button><button id="send">Chuyển sang bảng chọn lanh tô</button><span id="msg2" role="status"></span></div></div></div>
 <h2>Tổng hợp</h2><div class="cards" id="cards"></div>
 <h2>Khung trục và layer</h2><p>Chọn loại cho layer, chọn trục cho từng mặt đứng rồi bấm “Đọc lại”. Loại layer được nhớ cho các bản vẽ sau.</p>
 <div class="bar">
  <label>Đơn vị bản vẽ <select id="unit"><option>mm</option><option>cm</option><option>m</option></select></label>
  <label>Gối 1 bên khi không thấy mép cửa (mm) <input id="bear" type="number" min="0"></label>
  <button id="again" class="main">Đọc lại</button>
 </div>
 <div class="cards">
  <div class="wrap" style="max-height:320px"><table><thead><tr><th>Layer</th><th>Số nét</th><th>Loại</th></tr></thead><tbody id="ly"></tbody></table></div>
  <div class="wrap" style="max-height:320px"><table><thead><tr><th>Khung</th><th>Trục</th><th>Cao độ sàn (mm) / Mặt đứng nằm trên trục</th></tr></thead><tbody id="vw"></tbody></table></div>
 </div>
</div>
<script>
const KINDS=__KINDS__, TABLES=__TABLES__, $=i=>document.getElementById(i), el=(t,p={})=>Object.assign(document.createElement(t),p);
const HEAD={ten:"Tên",thong_thuy:"Thông thủy",dai:"Dài",b:"b",h:"h",cao:"Cao"}, FIELDS={lanh_to:["ten","thong_thuy","b","h"],dam:["ten","dai","b","h"],cot:["ten","b","h","cao"],tuong:["ten","dai","b","cao"]};
const say=(o,c,t)=>{o.className=c;o.textContent=t}, cell=(tr,t)=>tr.append(el("td",{textContent:t}));
let D=null, V=null, view=null, sel=null;
const list=()=>D.cau_kien[$("kind").value];
$("kind").append(...TABLES.map(k=>el("option",{value:k,textContent:KINDS[k]})));
$("kind").onchange=()=>{sel=null;table();draw()};
$("mode").onchange=()=>{home();draw()};
async function call(u,b,h={"Content-Type":"application/json"}){let r;
  try{r=await fetch(u,{method:"POST",headers:h,body:b})}catch{throw Error("Mất kết nối với server. Nhờ Claude mở lại trang này.")}
  const j=await r.json(); if(j.error)throw Error(j.error); return j}
const file=$("file"); let into="mat_bang";
for(const d of document.querySelectorAll(".drop")){
  d.onclick=()=>{into=d.dataset.k;file.click()}; d.onkeydown=e=>{if(e.key=="Enter"||e.key==" "){e.preventDefault();d.click()}};
  d.ondragover=()=>d.classList.add("on"); d.ondragleave=()=>d.classList.remove("on");
  d.ondrop=e=>{d.classList.remove("on");if(e.dataTransfer.files[0])send(e.dataTransfer.files[0],d.dataset.k)}}
addEventListener("dragover",e=>e.preventDefault()); addEventListener("drop",e=>e.preventDefault());
file.onchange=()=>{if(file.files[0])send(file.files[0],into);file.value=""};
async function send(f,k){
  if(!/\.(dwg|dxf)$/i.test(f.name))return say($("msg"),"bad","Chỉ nhận file .dwg hoặc .dxf");
  say($("msg"),"num","Đang đọc "+f.name+"…");
  try{const r=await call("/upload",f,{"Content-Type":"application/octet-stream","X-File-Name":encodeURIComponent(f.name),"X-Kind":k});
    $("mode").value=k;show(r,true);document.querySelector(`[data-k=${k}] span`).textContent=f.name;say($("msg"),"ok","Đã đọc "+f.name)}
  catch(e){say($("msg"),"bad",e.message)}}
$("again").onclick=async()=>{const pack=n=>Object.fromEntries([...document.querySelectorAll(`[data-${n}]`)].map(s=>[s.dataset[n],s.value]));
  say($("msg"),"num","Đang đọc lại…");
  try{show(await call("/analyze",JSON.stringify({layers:pack("layer"),floors:pack("floor"),on_axis:pack("face"),unit:$("unit").value,bearing:$("bear").value})),false);say($("msg"),"ok","Đã đọc lại")}catch(e){say($("msg"),"bad",e.message)}};
function show(r,fit){D=r.data;V=r.view;sel=null;$("res").hidden=false;$("unit").value=D.don_vi;$("bear").value=D.goi_gia_dinh;say($("msg2"),"","");
  $("notes").replaceChildren(...D.ghi_chu.map(t=>el("li",{textContent:t})));
  $("ly").replaceChildren(...D.layer.map(l=>{const tr=el("tr"),s=el("select"),c=el("td");s.dataset.layer=l.ten;s.setAttribute("aria-label","Loại của layer "+l.ten);
    for(const k in KINDS)s.append(el("option",{value:k,textContent:KINDS[k]}));s.value=l.loai;c.append(s);cell(tr,l.ten);cell(tr,l.so_net);tr.append(c);return tr}));
  const names=[...Object.keys(D.truc.X),...Object.keys(D.truc.Y)];
  $("vw").replaceChildren(...D.mat_bang.map(v=>{const i=el("input",{type:"number",step:"any",value:v.cao_do??""});i.dataset.floor=v.id;
      return frame("MB"+v.id,Object.keys(v.x).join(", ")+" / "+Object.keys(v.y).join(", "),i)}),
    ...D.mat_dung.map(v=>{const s=el("select");s.dataset.face=v.id;s.append(el("option",{value:"",textContent:"chưa chọn"}),el("option",{value:"cat",textContent:"Mặt cắt"}),...names.map(n=>el("option",{value:n,textContent:n})));s.value=v.nam_tren;
      return frame("MĐ"+v.id,Object.keys(v.x).join(", "),s)}));
  table();cards();if(fit||!view)home();draw()}
function frame(name,axes,input){const tr=el("tr"),c=el("td");input.setAttribute("aria-label",name);c.append(input);cell(tr,name);cell(tr,axes);tr.append(c);return tr}
function table(){const f=FIELDS[$("kind").value];
  $("th").replaceChildren(...["#",...f.map(k=>HEAD[k]),"MB","Trục","Tọa độ x; y","Cao độ đáy","Nguồn cao độ",""].map(t=>el("th",{textContent:t})));
  $("tb").replaceChildren(...list().map(row));
  if(!list().length){const tr=el("tr");tr.append(el("td",{colSpan:f.length+7,textContent:"Chưa có. Chọn layer cho loại này ở bảng Layer bên dưới rồi bấm Đọc lại."}));$("tb").append(tr)}}
function row(x){const kind=$("kind").value,tr=el("tr");tr.x=x;cell(tr,x.id);
  for(const k of FIELDS[kind]){const i=el("input",{value:x[k]??"",type:k=="ten"?"text":"number",step:"any"});i.setAttribute("aria-label",HEAD[k]+" "+x.id);
    i.oninput=()=>{x[k]=i.value;if(k=="ten")x.tu_dat=false;say($("msg2"),"num","Có thay đổi chưa lưu");draw();cards()};const td=el("td");td.append(i);tr.append(td)}
  cell(tr,x.mb??"");cell(tr,x.truc);cell(tr,x.x+"; "+x.y);cell(tr,x.day??"");cell(tr,x.nguon);
  const d=el("td"),b=el("button",{textContent:"Bỏ"});b.onclick=e=>{e.stopPropagation();D.cau_kien[kind]=D.cau_kien[kind].filter(y=>y!==x);tr.remove();if(sel===x)sel=null;say($("msg2"),"num","Có thay đổi chưa lưu");cards();draw()};
  d.append(b);tr.append(d);tr.onclick=()=>pick(x,true);return tr}
function cards(){const C=(t,a)=>{const d=el("div"),u=el("ul");d.append(el("strong",{textContent:t}));(a.length?a:["chưa có"]).forEach(s=>u.append(el("li",{textContent:s})));d.append(u);return d};
  const size=(k,x)=>x.hinh=="tròn"?"Ø"+x.b:k=="tuong"?"dày "+x.b:k=="thang"?x.b+"×"+x.dai:(x.b||"?")+(x.h?"×"+x.h:"")+(x.hinh=="khác"?" (tiết diện khác chữ nhật)":"");
  const group=(k,a)=>{const g={};for(const x of a)(g[[x.tu_dat?"":x.ten,size(k,x)].filter(Boolean).join(" ")]??=[]).push(x);
    return Object.entries(g).map(([n,v])=>`${n}: ${v.length}`+(k=="lanh_to"?", nhịp "+[...new Set(v.map(x=>+x.thong_thuy))].sort((a,b)=>a-b).join(" / "):k=="dam"||k=="tuong"?`, dài ${(v.reduce((s,x)=>s+ +x.dai,0)/1000).toFixed(1)} m`:""))};
  const axes=p=>Object.entries(D.truc[p]).map(([n,v])=>`${n} (${v})`).join(", "), lost=Object.entries(D.ten_khong_co_net);
  $("cards").replaceChildren(...["dam","cot","thang","tuong","lanh_to"].map(k=>C(`${KINDS[k]}: ${D.cau_kien[k].length}`,group(k,D.cau_kien[k]))),
   C("Trục (tọa độ mm)",["X","Y"].map(p=>`Phương ${p}: ${axes(p)||"chưa có"}`)),
   ...(lost.length?[C("Tên không có nét vẽ bên cạnh",lost.map(([k,n])=>`${k}: ${n} chỗ`))]:[]))}
const cv=$("cv"),cx=cv.getContext("2d");
const COLOR={tuong:"#7b8794",cot:"#1c2733",dam:"#5a8f5a",thang:"#6a8caf",truc:"#c9b8d8",khac:"#c3cbd3",lanh_to:"#e0a090",cua:"#d9a35b"};
function home(){const r=cv.getBoundingClientRect(),v=V[$("mode").value];if(!v)return view=null;const[x0,y0,x1,y1]=v.box,k=Math.min(r.width/(x1-x0||1),r.height/(y1-y0||1))*.94;
  view={k,x:(x0+x1)/2,y:(y0+y1)/2}}
const S=(x,y,r)=>[(x-view.x)*view.k+r.width/2,(view.y-y)*view.k+r.height/2];
const shown=()=>$("mode").value=="mat_bang"?list():[];
let raf=0;const draw=()=>{raf||=requestAnimationFrame(()=>{raf=0;paint()})};
function paint(){const r=cv.getBoundingClientRect(),q=devicePixelRatio||1,m=$("mode").value;cv.width=r.width*q;cv.height=r.height*q;cx.setTransform(q,0,0,q,0,0);
  if(!view||!V[m])return;const lines=V[m].lines;
  cx.lineWidth=1;for(const k in lines){const a=lines[k];cx.strokeStyle=COLOR[k];cx.beginPath();
    for(let i=0;i<a.length;i+=4){const[x,y]=S(a[i],a[i+1],r),[u,v]=S(a[i+2],a[i+3],r);cx.moveTo(x,y);cx.lineTo(u,v)}cx.stroke()}
  cx.font="600 12px Segoe UI,Arial";cx.textAlign="center";
  for(const x of shown()){const a=S(...x.p1,r),b=S(...x.p2,r);cx.strokeStyle=x===sel?"#e08a00":"#c62828";cx.lineWidth=Math.max(x===sel?6:3,(+x.b||0)*view.k);cx.globalAlpha=.65;
    cx.beginPath();cx.moveTo(...a);cx.lineTo(...b);cx.stroke();cx.globalAlpha=1;cx.fillStyle="#8e1a1a";if(x===sel||x.ten&&(!x.tu_dat||x.dai*view.k>24))cx.fillText(x.ten||"#"+x.id,(a[0]+b[0])/2,(a[1]+b[1])/2-6-cx.lineWidth/2)}
  cx.fillStyle="#1769aa";for(const v of D[m]){const p=S((v.box[0]+v.box[2])/2,v.box[1],r);cx.fillText((m=="mat_bang"?"MB":"MĐ")+v.id,p[0],p[1]+14)}}
cv.addEventListener("wheel",e=>{if(!view)return;e.preventDefault();const r=cv.getBoundingClientRect(),f=Math.exp(-e.deltaY*.0015);
  const mx=(e.clientX-r.left-r.width/2),my=(e.clientY-r.top-r.height/2);view.x+=mx/view.k*(1-1/f);view.y-=my/view.k*(1-1/f);view.k*=f;draw()},{passive:false});
let drag=null;cv.onpointerdown=e=>{drag={x:e.clientX,y:e.clientY,m:0};cv.setPointerCapture(e.pointerId)};
cv.onpointermove=e=>{if(!drag||!view)return;const dx=e.clientX-drag.x,dy=e.clientY-drag.y;drag.m+=Math.abs(dx)+Math.abs(dy);view.x-=dx/view.k;view.y+=dy/view.k;drag.x=e.clientX;drag.y=e.clientY;draw()};
cv.onpointerup=e=>{const m=drag?.m;drag=null;if(m>4||!D||!view)return;const r=cv.getBoundingClientRect(),px=e.clientX-r.left,py=e.clientY-r.top;let best=null,bd=14;
  for(const x of shown()){const a=S(...x.p1,r),b=S(...x.p2,r),l=(b[0]-a[0])**2+(b[1]-a[1])**2||1,t=Math.max(0,Math.min(1,((px-a[0])*(b[0]-a[0])+(py-a[1])*(b[1]-a[1]))/l));
    const d=Math.hypot(px-a[0]-t*(b[0]-a[0]),py-a[1]-t*(b[1]-a[1]));if(d<bd){bd=d;best=x}}if(best)pick(best,false)};
function pick(x,zoom){sel=x;for(const tr of $("tb").children){const on=tr.x===x;tr.classList.toggle("sel",on);if(on&&!zoom)tr.scrollIntoView({block:"nearest"})}
  if(zoom){if($("mode").value!="mat_bang"){$("mode").value="mat_bang";home()}view.x=(x.p1[0]+x.p2[0])/2;view.y=(x.p1[1]+x.p2[1])/2;view.k=Math.max(view.k,cv.getBoundingClientRect().width/(Math.max(x.dai,1000)*6))}draw()}
addEventListener("resize",draw);
const rows=()=>JSON.stringify(Object.fromEntries(TABLES.map(k=>[k,D.cau_kien[k].map(x=>Object.fromEntries(["id",...FIELDS[k]].map(f=>[f,x[f]])))])));
$("save").onclick=async()=>{try{const r=await call("/save",rows());say($("msg2"),"ok","Đã lưu "+r.path+". Quay lại Claude và nói “đã lưu mặt bằng”.")}catch(e){say($("msg2"),"bad",e.message)}};
$("send").onclick=async()=>{try{const r=await call("/send",rows());say($("msg2"),"ok",`Đã chuyển ${r.n} loại lanh tô`+(r.giu_lai?`, giữ nguyên ${r.giu_lai} loại cũ`:"")+". Nhờ Claude mở bảng chọn lanh tô để chọn thép.")}catch(e){say($("msg2"),"bad",e.message)}};
if(__READY__)call("/current","{}").then(r=>show(r,true)).catch(()=>{});
</script></html>"""


def view_of(plan: Plan) -> dict:
    """Nét vẽ (mm) để hiện trên trang, chia theo loại layer. Quá nhiều nét thì giữ các nét dài."""
    d = need()
    k = UNITS[d["don_vi"]]
    kind = {l["ten"]: l["loai"] for l in d["layer"]}
    every = [s[:5] for s in plan.segs] + plan.curves
    if len(every) > MAX_PREVIEW:
        every = sorted(every, key=lambda s: -math.dist(s[:2], s[2:4]))[:MAX_PREVIEW]
    lines = defaultdict(list)
    for s in every:
        lines[kind.get(s[4], "khac")] += [round(v * k) for v in s[:4]]
    xs, ys = sorted(s[0]*k for s in every), sorted(s[1]*k for s in every)
    n = len(xs); lo, hi = int(n * .005), min(n - 1, int(n * .995))
    return {"lines": lines, "box": [xs[lo], ys[lo], xs[hi], ys[hi]]}


def pack(_=None):
    return {"data": need(), "view": {k: view_of(p) for k, p in ST.plans.items()}}


def redo(body: dict) -> dict:
    """Đọc lại theo lựa chọn trên trang và nhớ loại layer kỹ sư đã chọn."""
    need()
    bearing = float(body.get("bearing") or 0)
    if not 0 <= bearing <= 1000:
        raise ValueError("Gối phải từ 0 đến 1000 mm")
    saved = json.loads(LAYER_FILE.read_text("utf-8")) if LAYER_FILE.exists() else {}
    saved = {k: v for k, v in {**saved, **body["layers"]}.items() if v in KINDS and v != "khac"}
    LAYER_FILE.write_text(json.dumps(saved, ensure_ascii=False, indent=1), "utf-8")
    refresh(unit=body["unit"], bearing=bearing, on_axis=body["on_axis"],
            floors={k: float(v) if v else None for k, v in body["floors"].items()})
    return pack()


def do_send(tables):
    save_excel(tables)
    return send_to_select()


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def allowed(self):
        """Chỉ nhận yêu cầu từ chính trang này trên máy này."""
        host = f"127.0.0.1:{self.server.server_port}"
        return self.headers.get("Host") == host and self.headers.get("Origin", f"http://{host}") == f"http://{host}"

    def reply(self, body: str, kind: str):
        data = body.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", f"{kind}; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if self.path != "/" or not self.allowed():
            return self.send_error(404)
        self.reply(PAGE.replace("__KINDS__", json.dumps(KINDS, ensure_ascii=False)).replace("__TABLES__", json.dumps(TABLES))
                   .replace("__READY__", "true" if ST.data else "false"), "text/html")

    def do_POST(self):
        actions = {"/analyze": redo, "/save": save_excel, "/send": do_send, "/current": pack}
        want = "application/octet-stream" if self.path == "/upload" else "application/json"
        if (self.path != "/upload" and self.path not in actions) or not self.allowed() or self.headers.get("Content-Type") != want:
            return self.send_error(404)
        try:
            n = int(self.headers["Content-Length"])
            if n > MAX_MB * 1024**2:
                self.close_connection = True
                raise ValueError(f"File quá lớn (tối đa {MAX_MB} MB)")
            raw = self.rfile.read(n)
            with LOCK:
                if self.path == "/upload":
                    kind = "mat_dung" if self.headers.get("X-Kind") == "mat_dung" else "mat_bang"
                    ST.plans[kind] = Plan(to_dxf(raw, unquote(self.headers.get("X-File-Name", ""))))
                    refresh()
                    result = pack()
                else:
                    result = actions[self.path](json.loads(raw))
        except Exception as e:
            result = {"error": str(e) or type(e).__name__}
        self.reply(json.dumps(result, ensure_ascii=False), "application/json")


web = None


def summary() -> dict:
    d = need()
    return {"status": "ok", "ky_su_da_luu": ST.saved, "file": d["file"], "don_vi_ban_ve": d["don_vi"],
            "lanh_to_theo_loai": by_type(d["cau_kien"]["lanh_to"]), **d["cau_kien"],
            **{k: d[k] for k in ("ten_khong_co_net", "truc", "mat_bang", "mat_dung", "ghi_chu", "dxf_path")},
            "layer": {l["ten"]: l["loai"] for l in d["layer"][:60]}, "excel_path": ST.excel}


@mcp.tool()
def open_form() -> str:
    """Mở trang để kỹ sư kéo thả file DWG/DXF mặt bằng và mặt đứng, chọn layer, xem cấu kiện trên bản vẽ và sửa số liệu.
    Sau khi gọi, chờ kỹ sư bấm Lưu và báo lại rồi mới gọi get_elements."""
    global web
    if web is None:
        web = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=web.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{web.server_port}/"
    webbrowser.open(url)
    return url if find_converter() else f"{url}\nLưu ý: {HELP_DWG}."


# @mcp.tool()
# def read_plan(path: str, layers: dict[str, str] | None = None, unit: str = "", bearing: float = BEARING) -> dict:
#     """Đọc thẳng file mặt bằng DWG/DXF theo đường dẫn, trả về cấu kiện (mm).
#     layers: loại layer do kỹ sư chọn, vd {"NET DAM": "dam"}; loại: lanh_to, dam, cot, thang, tuong, truc, khac.
#     unit: mm, cm, m; để trống thì tự đoán. bearing: gối 1 bên, chỉ dùng khi không thấy mép cửa."""
#     p = Path(path).expanduser()
#     if not p.is_file():
#         return {"status": "error", "message": f"Không thấy file {p}"}
#     try:
#         with LOCK:
#             ST.plans = {"mat_bang": Plan(to_dxf(p.read_bytes(), p.name))}
#             refresh(layers=layers, unit=unit, bearing=bearing)
#             return summary()
#     except (ValueError, KeyError, OSError) as e:
#         return {"status": "error", "message": str(e)}


@mcp.tool()
def get_elements() -> dict:
    """Đọc cấu kiện đang mở: lanh tô (thong_thuy, b, h), dầm, cột, thang, tường, kèm trục và tọa độ.
    x, y: tim cấu kiện tính từ giao hai trục đầu; day: cao độ đáy; cao: chiều cao cột, tường.
    Chiều cao và cao độ là sơ bộ, nguon ghi lấy từ đâu, day = null là chưa xác định được.
    ky_su_da_luu = false: số liệu máy đọc, kỹ sư chưa xác nhận. Luôn báo lại các mục luu_y và ghi_chu.
    tu_dat = true: tên do máy đặt theo thứ tự trục, không có trên bản vẽ.
    h = null nghĩa là bản vẽ không ghi chiều cao, không tự đoán."""
    if ST.data is None:
        return {"status": "empty", "message": "Chưa có mặt bằng nào, hãy gọi open_form"}
    with LOCK:
        return summary()


if __name__ == "__main__":
    mcp.run()
