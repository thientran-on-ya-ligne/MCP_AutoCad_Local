"""MCP server vẽ chi tiết lanh tô (DXF). Đơn vị vẽ: mm thật, y hướng lên.

Tên tool theo nhóm:  file_*  bản vẽ | draw_*  nét cơ bản | part_*  cấu kiện, cốt thép
                     mark_*  ký hiệu | detail_*  chi tiết hoàn chỉnh | plan_*  mặt bằng | sheet_*  tờ giấy
Cài:  pip install "mcp[cli]" ezdxf matplotlib
"""
import io
import json
import logging
import math
import re
from contextlib import contextmanager
from pathlib import Path
from typing import Literal

import ezdxf
from ezdxf import bbox as ezbbox
from pydantic import BaseModel, Field

import Server_1_pencil as draw               # bút vẽ dùng chung
import Live_view

try:                                    # mcp 1.x
    from mcp.server.fastmcp import FastMCP, Image
    from mcp.server.fastmcp.exceptions import ToolError
except ImportError:                     # mcp 2.x
    from mcp.server.mcpserver import MCPServer as FastMCP, Image
    from mcp.server.mcpserver.exceptions import ToolError

logging.getLogger("ezdxf").setLevel(logging.WARNING)
mcp = FastMCP("thientran_is_detailing_lanh_to")
out_dtr = Path.home() / "Documents" / "LanhTo"      # nơi lưu khi đường dẫn là tương đối

# ───────────────────────── 0. CẤU HÌNH ─────────────────────────
BORDER, STEEL, NODE, DIM, TEXT, NOTE, HATCH, AXIS, HIDDEN, COLUMN, PLAN, SHEET = (
    "CDC.03.BORDER", "CDC.05.STEEL", "STEEL_NODE", "CDC.02.DIM", "CDC.06.TEXT", "CDC.11.NOTE",
    "CDC.10.HATCH", "CDC.01.AXIS", "CDC.04.HIDDEN", "CDC.09.COLUMN", "KCS_LANH_TO", "CDC-KHUNGTEN")
LAYERS = {BORDER: (3, 25), STEEL: (4, 35), NODE: (6, 25), DIM: (1, 13), TEXT: (2, 18), NOTE: (8, 13),
          HATCH: (9, 9), AXIS: (160, 13), HIDDEN: (8, 13), COLUMN: (4, 25), PLAN: (3, 35), SHEET: (9, 35)}
PAPER = {"A0": (1189, 841), "A1": (841, 594), "A2": (594, 420), "A3": (420, 297)}
TITLE_W = 85            # bề rộng khung tên, mm giấy
COVER = 20              # lớp bảo vệ khi thể hiện
Point = tuple[float, float]

# Thành phần có thể bật/tắt trong các tool detail_*
PARTS = {"elevation": "mặt cắt dọc", "sections": "mặt cắt ngang", "wall": "tường, cột và nét tô", "rebar": "cốt thép",
         "tags": "chú thích thép, ghi chú", "dims": "kích thước", "level": "cao độ", "cut": "ký hiệu vị trí cắt",
         "axis": "trục", "title": "tên chi tiết"}
PRESETS = {"full": set(PARTS),                                                          # đầy đủ như bản vẽ mẫu
           "formwork": {"elevation", "wall", "dims", "level", "axis", "title"},         # hình dạng, không thép
           "rebar": set(PARTS) - {"wall", "level"},                                     # cốt thép, không tường
           "sections": set(PARTS) - {"elevation", "cut"},                               # chỉ mặt cắt ngang
           "outline": {"elevation", "dims", "title"}}                                   # đường bao và kích thước
Part = Literal["elevation", "sections", "wall", "rebar", "tags", "dims", "level", "cut", "axis", "title"]
Preset = Literal["full", "formwork", "rebar", "sections", "outline"]
GATED = {"lintel", "tall", "section", "post", "tie"}                                    # cụm chịu ảnh hưởng của bật/tắt


class State:
    """Bản vẽ đang mở. items: id -> danh sách handle, để sửa cả nhóm một lần."""
    hidden: set[str] = set()                                # thành phần đang tắt, giữ nguyên qua file_new

    def new(self, scale: float, paper: str):
        self.S, self.paper = scale, paper
        self.doc = d = ezdxf.new("R2010", setup=True, units=4)
        d.header["$LTSCALE"] = scale * 0.5
        d.header["$INSUNITS"] = 4
        for name, (color, lw) in LAYERS.items():
            d.layers.add(name, color=color, lineweight=lw,
                         linetype={AXIS: "CENTER", HIDDEN: "DASHED"}.get(name, "Continuous"))
        d.styles.add("LT", font="arial.ttf").dxf.width = 0.7
        ds = d.dimstyles.add("LT")
        for k, v in dict(dimscale=scale, dimtxt=2.5, dimasz=1, dimexe=1, dimdle=1, dimexo=0, dimgap=0.8, dimtad=1,
                         dimtih=0, dimtoh=0, dimtix=1, dimtofl=1, dimdec=0, dimzin=8, dimrnd=1, dimfxlon=1,
                         dimfxl=5, dimclrd=1, dimclre=1, dimclrt=2, dimtxsty="LT", dimblk="ARCHTICK").items():
            ds.set_dxf_attrib(k, v)
        self.msp = d.modelspace()
        draw.use(d)                                         # bút của server 1 vẽ vào bản vẽ này
        self.items: dict[str, tuple[str, list[str]]] = {}
        self.sections: dict[tuple, int] = {}                # tiết diện -> số mặt cắt
        self.drawn: set[tuple] = set()                      # mặt cắt đã vẽ
        self.plan_origin = (0.0, 0.0)
        if paper == "FIT":                                  # không khung giấy: xếp hàng rộng 600 mm giấy, dài tùy ý
            self.area = (0.0, -math.inf, 600 * scale, 0.0)
        else:
            w, h = (v * scale for v in PAPER[paper])
            self.area = (25 * scale, 10 * scale, w - (TITLE_W + 13) * scale, h - 15 * scale)   # x0,y0,x1,y1
        self.x, self.y, self.row_h = self.area[0], self.area[3], 0.0
        self.warnings: list[str] = []
        self.overflow = False

ST = State()
Live_view.attach(mcp, lambda: ST.doc)

# ───────────────────────── 1. BÚT VẼ ─────────────────────────
def belongs(name):
    """Gắn cả một hàm của Pen vào thành phần name."""
    def deco(fn):
        def run(self, *a, **k):
            with self.part(name):
                return fn(self, *a, **k)
        run.__doc__ = fn.__doc__
        return run
    return deco


class Pen:
    """Vẽ quanh gốc (ox, oy) và ghi lại khung bao. dry=True: chỉ đo kích thước để dàn trang."""
    def __init__(self, ox=0.0, oy=0.0, dry=False, gated=False):
        self.hidden, self.group = (ST.hidden if gated else set()), None
        self.ox, self.oy, self.dry, self.S = ox, oy, dry, ST.S
        self.ents, self.box = [], [math.inf, math.inf, -math.inf, -math.inf]

    def sees(self, part):
        return part not in self.hidden

    @contextmanager
    def part(self, name):
        """Mọi nét vẽ trong khối with thuộc thành phần name."""
        old, self.group = self.group, name
        yield
        self.group = old

    def _off(self, default):
        return (self.group or default) in self.hidden

    def _pt(self, p):
        b = self.box
        b[0], b[1], b[2], b[3] = min(b[0], p[0]), min(b[1], p[1]), max(b[2], p[0]), max(b[3], p[1])
        return (p[0] + self.ox, p[1] + self.oy)

    def _keep(self, make):
        if not self.dry:
            self.ents.append(make())

    def line(self, pts, layer=BORDER, closed=False, width=0.0):
        if self._off({STEEL: "rebar", NODE: "rebar", NOTE: "tags", AXIS: "axis"}.get(layer)):
            return
        q = [self._pt(p) + ((p[2] if len(p) > 2 else 0),) for p in pts]        # p[2] = bulge
        self._keep(lambda: draw.polyline(q, closed, layer, width))

    def rect(self, x0, y0, x1, y1, layer=BORDER, width=0.0):
        self.line([(x0, y0), (x1, y0), (x1, y1), (x0, y1)], layer, True, width)

    def circle(self, c, r, layer=NOTE):
        if self._off("axis" if layer == AXIS else "tags"):
            return
        self._pt((c[0] - r, c[1] - r)); self._pt((c[0] + r, c[1] + r))
        self._keep(lambda: draw.circle((c[0] + self.ox, c[1] + self.oy), r, layer))

    def dot(self, c, d):
        """Mặt cắt thanh thép: chấm đặc đường kính d."""
        self.line([(c[0] - d / 4, c[1], 1), (c[0] + d / 4, c[1], 1)], NODE, True, d / 2)

    def text(self, s, p, h=2.5, align="LEFT", rot=0.0, layer=TEXT):
        """h: chiều cao chữ, mm giấy."""
        if self._off("tags"):
            return
        h, w = h * self.S, tw(s, h * self.S)
        dx = {"L": 0, "M": -w / 2, "C": -w / 2, "R": -w}["R" if "RIGHT" in align else align[0]]
        dy = -h / 2 if align.startswith("MIDDLE") else 0
        for a, b in ((dx, dy), (dx + w, dy + h)):
            self._pt((p[0] - b, p[1] + a) if rot == 90 else (p[0] + a, p[1] + b))
        self._keep(lambda: draw.text_line(s, (p[0] + self.ox, p[1] + self.oy), h, rot, align, 0.7, "LT", layer))

    def hatch(self, pts, kind="brick", k=1.0):
        """k: hệ số độ thưa của nét tô."""
        if self._off("rebar" if kind == "solid" else "wall"):
            return
        q = [self._pt(p) for p in pts]
        S = self.S * k
        pats = {"brick": [("ANSI31", S * .8)], "concrete": [("ANSI32", S * 1.1), ("AR-CONC", S * .04)],
                "block": [("AR-B816", S * .02)], "solid": [("SOLID", 1)]}[kind]
        for name, scale in pats:
            self._keep(lambda: draw.hatch(q, name, scale, HATCH))

    def zigzag(self, a, b):
        """Đường cắt lìa từ a đến b."""
        L = math.dist(a, b); u = ((b[0] - a[0]) / L, (b[1] - a[1]) / L); n = (-u[1], u[0]); S = self.S
        at = lambda t, o: (a[0] + u[0] * t + n[0] * o, a[1] + u[1] * t + n[1] * o)
        m = L / 2
        with self.part("wall"):
            self.line([at(-S, 0), at(m - S, 0), at(m - S / 2, S), at(m + S / 2, -S), at(m + S, 0), at(L + S, 0)], NOTE)

    def dims(self, vals, base, vertical=False, texts=None, flip=False):
        """Chuỗi kích thước qua các toạ độ vals. base: toạ độ đường kích thước.
        Vật thể nằm phía trên (ngang) hoặc bên trái (đứng); flip=True thì ngược lại."""
        if self._off("dims"):
            return
        S = self.S; o = (-6 if vertical != flip else 6) * S
        for i, (a, b) in enumerate(zip(vals, vals[1:])):
            if abs(b - a) < 1e-6:
                continue
            t = (texts[i] if texts else None) or "<>"
            p, q = ((base, a), (base, b)) if vertical else ((a, base), (b, base))
            s = f"{b - a:.0f}" if t == "<>" else t
            for e in (p, q):
                self._pt((e[0] - 4 * S, e[1]) if vertical else (e[0], e[1] - S))
            self._pt((base + S, b) if vertical else (b, base + 5 * S))

            def make():
                B = (p[0] + self.ox, p[1] + self.oy)
                P, Q = [(v[0] + self.ox + o * vertical, v[1] + self.oy + o * (not vertical)) for v in (p, q)]
                tight = tw(s, 2.5 * S) > abs(b - a) - S   # chữ dài hơn đoạn đo: đẩy lên trên
                return draw.linear_dimension(P, Q, B, vertical, t, tight, "LT", DIM)
            self._keep(make)

    # — ký hiệu —
    def tag(self, anchor, y, label, mark="*", side=1, node=None, x_text=None):
        """Chú thích thép: từ anchor tới cao độ y, kẻ ngang, chữ và vòng tròn số hiệu. side=-1: sang trái."""
        S = self.S; x = anchor[0] if x_text is None else x_text
        w = tw(label, 2.5 * S) + 2.6 * S; xe = x + side * w; r = 2.6 * S
        self.line([anchor] + ([node] if node else []) + [(x, y), (xe, y)], NOTE)
        self.text(label, (min(x, xe) + S, y + .6 * S))
        if mark:
            self.circle((xe + side * r, y), r); self.text(mark, (xe + side * r, y), 2.5, "MIDDLE_CENTER")

    def tick(self, p):
        d = .8 * self.S; self.line([(p[0] - d, p[1] - d), (p[0] + d, p[1] + d)], NOTE, width=.2 * self.S)

    @belongs("level")
    def level(self, p, label, flip=False):
        S = self.S; x, y = p; t = 2.2 * S; k = -1 if flip else 1
        self.line([(x - 3 * S, y), (x + 3 * S, y)], NOTE)
        self.line([(x, y), (x - t, y + t), (x + t, y + t)], NOTE, True)
        self.hatch([(x, y), (x - k * t, y + t), (x, y + t)], "solid")
        labels = label.split("\n"); w = max(tw(s, 2.5 * S) for s in labels) + 2 * S
        self.line([(x, y + t), (x, y + 3.6 * S)], NOTE); self.line([(x, y + 3.6 * S), (x + k * w, y + 3.6 * S)], NOTE)
        for i, s in enumerate(reversed(labels)):
            self.text(s, (x + S if k > 0 else x - w + S, y + (4.3 + i * 3.4) * S))

    @belongs("cut")
    def cut(self, x, y_top, y_bot, no):
        """Cặp ký hiệu mặt cắt đứng |no ở trên và dưới."""
        S = self.S
        for y in (y_top, y_bot):
            self.line([(x, y), (x, y + 5.5 * S)], NOTE, width=.4 * S); self.text(str(no), (x + .8 * S, y + .4 * S), 5)

    @belongs("title")
    def title(self, x, y, s, sub=None):
        S = self.S; w = tw(s, 5 * S)
        self.text(s, (x, y), 5, "CENTER"); self.line([(x - w / 2, y - 1.2 * S), (x + w / 2, y - 1.2 * S)], TEXT)
        for i, t in enumerate((sub or "").split("\n") if sub else []):
            self.text(t, (x, y - (5.2 + 4 * i) * S), 2.5, "CENTER")


def tw(s, h):
    """Bề rộng chữ ước tính (Arial, width factor 0.7)."""
    return len(re.sub(r"%%[cCpPuU]", "0", s)) * h * 0.42


def dia(s: str) -> str:
    """'2D12' / '2Ø12' / '2phi12' -> '2%%C12'."""
    return re.sub(r"(?i)(?<=\d)(?:d|ø|φ|phi)(?=\d)|^(?:d|ø|φ|phi)(?=\d)", "%%C", s.strip())


def bars(s: str) -> list[float]:
    """'2D12+1D14' -> [12, 12, 14]."""
    out = []
    for part in filter(None, (s or "").split("+")):
        m = re.fullmatch(r"(\d+)%%C(\d+(?:\.\d+)?)", dia(part))
        if not m:
            raise ToolError(f"Thép '{part}' sai dạng, ví dụ đúng: 2D12")
        out += [float(m[2])] * int(m[1])
    return out


def stir(s: str) -> tuple[float, float]:
    """'D6a200' -> (6, 200)."""
    m = re.fullmatch(r"%%C(\d+(?:\.\d+)?)a(\d+)", dia(s))
    if not m or not float(m[2]):
        raise ToolError(f"Thép đai '{s}' sai dạng, ví dụ đúng: D6a200")
    return float(m[1]), float(m[2])


def commit(kind, pen) -> str:
    n = sum(k == kind for k, _ in ST.items.values()) + 1
    while f"{kind}{n}" in ST.items:
        n += 1
    ST.items[f"{kind}{n}"] = (kind, list(pen.ents))
    return f"{kind}{n}"


def place(kind, fn, at=None) -> dict:
    """Vẽ fn(pen). at=None: tự xếp trái sang phải, trên xuống dưới trong khung giấy."""
    if at is None:
        dry = Pen(dry=True, gated=kind in GATED); fn(dry); x0, y0, x1, y1 = dry.box
        w, h, gap = x1 - x0, y1 - y0, 10 * ST.S; ax0, ay0, ax1, _ = ST.area
        if ST.x > ax0 and ST.x + w > ax1:
            ST.x, ST.y, ST.row_h = ax0, ST.y - ST.row_h - gap, 0
        if ST.x + w > ax1 or ST.y - h < ay0:
            ST.overflow = True; ST.warnings.append("Hết chỗ trên tờ giấy: tăng khổ giấy/tỉ lệ hoặc tách sang bản vẽ mới.")
        at = (ST.x - x0, ST.y - y1); ST.x += w + gap; ST.row_h = max(ST.row_h, h)
        if kind == "table" and ST.y == ST.area[3] and ax1 - ST.x > (ax1 - ax0) * .4:
            ST.area = (ST.x, *ST.area[1:]); ST.row_h = 0            # bảng chiếm cột trái, chi tiết xếp bên phải
    pen = Pen(*at, gated=kind in GATED); fn(pen)
    b = pen.box; ox, oy = at
    return {"id": commit(kind, pen), "bbox": [round(v) for v in (b[0] + ox, b[1] + oy, b[2] + ox, b[3] + oy)]}


def result(data) -> dict:
    w, ST.warnings = list(dict.fromkeys(ST.warnings)), []
    return {"items": data, **({"warnings": w} if w else {})}


# ───────────────────────── 2. HÌNH CHI TIẾT ─────────────────────────
class Section(BaseModel):
    """Mặt cắt lanh tô hoặc trụ."""
    b: float = Field(200, gt=0, description="Bề rộng = bề dày tường")
    h: float = Field(140, gt=0, description="Chiều cao tiết diện")
    top: str = Field("", description="Thép trên, vd 2D10. Rỗng = lanh tô 1 lớp thép")
    bottom: str = Field("2D12", description="Thép dưới, vd 3D14 hoặc 2D12+1D14")
    stirrup: str = Field("D6a200", description="Thép đai, vd D6a200")
    marks: list[str] = Field(["*", "*", "*"], min_length=3, max_length=3, description="Số hiệu thép [trên, đai, dưới]")


class SectionDetail(Section):
    title: str = Field("", description="vd Lt-1 hoặc TR-2; rỗng = tự đánh số 1-1, 2-2...")
    note: str = Field("", description="Dòng dưới tên, vd (L = 1500)")
    level: str = Field("", description="Ký hiệu cao độ đáy, vd +A; có thì chú thích thép nằm bên trái")
    wall_above: bool = True


class Lintel(Section):
    """Lanh tô điển hình: mặt cắt dọc và mặt cắt ngang."""
    name: str = Field(description="vd Lt-1")
    spans: list[float] = Field(min_length=1, description="Bề rộng các ô cửa, trái sang phải")
    piers: list[float] = Field([], description="Bề rộng mảng tường giữa các ô cửa (số ô cửa - 1)")
    bearing: Point = Field((250, 250), description="Đoạn gối trái, phải; phía cột BTCT thường 50")
    left: Literal["brick", "concrete"] = "brick"
    right: Literal["brick", "concrete"] = "brick"
    column_w: float = Field(400, description="Bề rộng cột/vách BTCT")
    wall: Literal["slope", "full"] = Field("slope", description="Tường trên lanh tô: cắt xiên (mẫu 1, 2) hoặc xây kín (mẫu 3)")
    dowel: str = Field("", description="Thép chờ trong cột, vd 4D12")
    dowel_len: Point | None = Field(None, description="[neo trong cột, nối với lanh tô]; mặc định 30d, 30d (khoan cấy: 10d, 30d)")
    dowel_from: str = Field("", description="Tên cột có thép chờ, vd C2")
    drill: str = Field("", description="Đường kính lỗ khoan cấy, vd D12; có thì ghi chú nhồi keo epoxy")
    level: str = Field("Lt", description="Ký hiệu cao độ đáy lanh tô")


class TallLintel(Section):
    """Lanh tô đỡ mảng tường có trụ đứng (Lt-16, Lt-VK8, Lt-VK11)."""
    name: str
    bays: list[float] = Field(min_length=1, description="Bề rộng các mảng tường giữa các trụ")
    post_w: float = Field(200, description="Bề rộng trụ")
    post: str = Field("4D10", description="Thép dọc trụ")
    post_stirrup: str = "D6a200"
    wall_h: float = Field(1080, gt=0, description="Chiều cao tường trên lanh tô")
    gap_h: float = Field(0, ge=0, description="Khoảng hở đỉnh tường - đáy dầm")
    beam_h: float = Field(180, gt=0, description="Chiều cao dầm/sàn phía trên")
    door_h: float = Field(0, ge=0, description="Cao từ sàn dưới tới đáy lanh tô; 0 = không thể hiện sàn dưới")
    support: Literal["brick", "concrete"] = "brick"
    support_w: float = 400
    dowel: str = Field("", description="Thép chờ mỗi đầu khi gối BTCT, vd 4D12")
    dowel_len: Point | None = Field(None, description="Mặc định 30d, 30d")
    top_level: str = "CAO ĐỘ TẦNG"
    bottom_level: str = Field("", description="Rỗng = CAO ĐỘ TẦNG nếu có door_h, ngược lại Lt")
    axes: tuple[str, str] | None = Field(None, description="Tên trục hai gối, vd ['C','D']")
    column_names: tuple[str, str] | None = Field(None, description="Tên cột hai gối, vd ['C-7','C-8']")


def check_bars(s: Section, who):
    ds = stir(s.stirrup)[0]
    for label, st in (("trên", s.top), ("dưới", s.bottom)):
        d = bars(st)
        if len(d) > 1 and (s.b - 2 * COVER - 2 * ds - sum(d)) / (len(d) - 1) < 25:
            ST.warnings.append(f"{who}: thép {label} {st} quá dày trong b={s.b:.0f} (khe hở < 25mm).")


def section_key(s: Section) -> tuple:
    return (s.b, s.h, dia(s.top), dia(s.bottom), dia(s.stirrup))


def section_no(s: Section) -> int:
    """Tiết diện giống nhau dùng chung một số mặt cắt."""
    return ST.sections.setdefault(section_key(s), len(ST.sections) + 1)


def fig_section(p: Pen, s: SectionDetail):
    S, b, h, c = p.S, s.b, s.h, COVER
    ds, _ = stir(s.stirrup); bot, top = bars(s.bottom), bars(s.top); side = -1 if s.level else 1
    wt = 5.5 * S if s.wall_above else 0
    p.rect(0, 0, b, h)
    if wt:
        with p.part("wall"):
            p.hatch([(0, h), (b, h), (b, h + wt), (0, h + wt)])
            p.line([(0, h), (0, h + wt)]); p.line([(b, h), (b, h + wt)]); p.zigzag((0, h + wt), (b, h + wt))

    def row(ds_, y):
        n = len(ds_); x0 = c + ds; w = b - 2 * x0
        return [(b / 2 if n == 1 else x0 + d / 2 + i * (w - d) / (n - 1), y(d)) for i, d in enumerate(ds_)]
    pb, r = row(bot, lambda d: c + ds + d / 2), 1.5 * ds
    pt = row(top, lambda d: h - c - ds - d / 2)
    if top and len(bot) == 1 and len(top) == 1:         # tiết diện hẹp: đai chữ C
        x = b / 2 - bot[0] / 2 - ds / 2; k = bot[0] + ds
        p.line([(x + k, c + 3 * ds), (x + k, c + k / 2, -1), (x, c + k / 2), (x, h - c - k / 2, -1),
                (x + k, h - c - k / 2), (x + k, h - c - 3 * ds)], STEEL)
        st_pt = (x, h / 2)
    elif top:
        k = math.tan(math.pi / 8)
        p.line([(c + r, c), (b - c - r, c, k), (b - c, c + r), (b - c, h - c - r, k), (b - c - r, h - c),
                (c + r, h - c, k), (c, h - c - r), (c, c + r, k)], STEEL, True)
        st_pt = (b - c if side > 0 else c, h / 2)
    else:                                               # 1 lớp: đai là thanh ngang có móc
        y = c + ds + max(bot) + ds / 2; k = 3 * ds
        p.line([(c + k, y - k), (c, y - k, -1), (c, y), (b - c, y, -1), (b - c, y - k), (b - c - k, y - k)], STEEL)
        st_pt = (b * .6, y)
    for q, d in zip(pb + pt, bot + top):
        p.dot(q, max(d, .5 * S))
    edge = b if side > 0 else 0
    xt = edge + side * 3 * S
    y_top, y_st, y_bot = h + 3.2 * S, h / 2, -3.2 * S
    if y_top - y_st < 5.6 * S:
        y_top = y_st + 5.6 * S
    if y_st - y_bot < 5.6 * S:
        y_bot = y_st - 5.6 * S
    ends = []
    for pts, y, label, mark in ((pt, y_top, s.top, s.marks[0]), (pb, y_bot, s.bottom, s.marks[2])):
        if pts:
            for q in pts:
                p.line([q, (q[0] + side * 1.5 * S, y)], NOTE)
            start = min if side > 0 else max
            ends.append(((start(q[0] for q in pts) + side * 1.5 * S, y), y, label, mark))
    p.tick(st_pt)
    if top:
        ends.append((st_pt, y_st, s.stirrup, s.marks[1]))
        for a, y, label, mark in ends:
            p.line([a, (xt, y)], NOTE); p.tag((xt, y), y, dia(label), mark, side)
    else:
        p.line([st_pt, (st_pt[0], y_top)], NOTE)
        ends.append(((st_pt[0], y_top), y_top, s.stirrup, s.marks[1]))
        for a, y, label, mark in ends:
            p.line([a, (xt, y)], NOTE); p.tag((xt, y), y, dia(label), mark, side)
    yd = (y_bot if p.sees("tags") else 0) - 9 * S
    p.dims([0, b], yd)
    if side > 0:
        p.dims([0, h], -5 * S, True, flip=True)
    else:
        p.dims([0, h], b + 9 * S, True); p.level((b + 15 * S, 0), s.level)
    p.title(b / 2, yd - (9 if p.sees("dims") else -1) * S, s.title, s.note)


def lanes(tags, y0, step):
    """Xếp chú thích vào các tầng để không đè nhau. tags: [(x, rộng, ...)]; trả [(tag, y)]."""
    out, lane, start = [], 0, math.inf
    for t in sorted(tags, key=lambda t: -t[0]):         # phải sang trái: tầng xa hơn nằm bên trái
        if t[0] + t[1] > start:
            lane += 1
        start = t[0]; out.append((t, y0 + lane * step))
    return out


def tag_w(p, label, mark="*"):
    return tw(label, 2.5 * p.S) + (9 if mark else 3.6) * p.S


def dowel_len(s, dowel):
    d = max(bars(dowel)); return s.dowel_len or ((10 if getattr(s, "drill", "") else 30) * d, 30 * d)


def fig_lintel(p: Pen, L: Lintel, no: int):
    S, h, c, e = p.S, L.h, COVER, 3 * p.S
    bl, br = L.bearing; edges = [0, bl]
    for i, sp in enumerate(L.spans):
        edges.append(edges[-1] + sp); edges.append(edges[-1] + (L.piers[i] if i < len(L.piers) else br))
    T = edges[-1]; i = L.spans.index(max(L.spans)); o0, o1 = edges[1 + 2 * i], edges[2 + 2 * i]
    ds, sp = stir(L.stirrup); bot, single = bars(L.bottom), not L.top
    col = {"L": L.left == "concrete", "R": L.right == "concrete"}

    # chú thích: gom trước để biết cần bao nhiêu tầng
    dw = dowel_len(L, L.dowel) if L.dowel else None
    ends = [k for k in "LR" if col[k]] if dw else []
    note = "THÉP CHỜ TỪ " + L.dowel_from if L.dowel_from else ""; right_note = note and ends == ["R"]
    cut_x = o1 - 6 * S - (max(dw[1], tag_w(p, note, "") if right_note else 0) if "R" in ends and o1 == T - br else 0)
    low, up = [], []                                    # (x, rộng, điểm neo, nhãn, số hiệu)
    def add(where, x, y, label, mark="*"):
        w = tag_w(p, label, mark); x = max(o0 + 2 * S, min(x, cut_x - w - S)); where.append((x, w, y, label, mark))
    add(low, o0 + .55 * (o1 - o0), c, dia(L.bottom), L.marks[2])
    if single:
        xs = [c + ds + k * (T - 2 * (c + ds)) / max(1, round((T - 2 * c) / sp)) for k in range(max(1, round((T - 2 * c) / sp)) + 1)]
        add(up, o0 + .3 * (o1 - o0), 0, dia(L.stirrup), L.marks[1])
    else:
        add(up, o0 + .45 * (o1 - o0), h - c, dia(L.top), L.marks[0])
        add(low, o0 + .25 * (o1 - o0), h / 2, dia(L.stirrup), L.marks[1])
    if "L" in ends:
        add(low, bl + 2.5 * S, h * .35, dia(L.dowel))
        if note:
            up.append((bl + dw[1] * .4, tag_w(p, note, ""), h * .65, note, ""))
    if "R" in ends and (right_note or not single):
        low.append((T - br - max(dw[1] * .95, 10 * S), tag_w(p, dia(L.dowel)), h * .35, dia(L.dowel), "*"))
    low_y, up_y = lanes(low, -4.5 * S, -5 * S), lanes(up, h + 4.5 * S, 5 * S)
    hs = max(9.5 * S, -min(y for _, y in low_y) + 4 * S)
    if not p.sees("wall") and not p.sees("tags"):
        hs = 8 * S if p.sees("cut") else 0
    ht = max([10 * S] + [y - h + 6 * S for _, y in up_y])

    # tường, cột
    def brick_end(X, b):                                # X: ánh xạ để dùng chung cho đầu phải
        rise = min((b + 6 * S + e) * .68, ht + 6 * S)
        pts = [(-e, -hs), (b, -hs), (b, 0), (0, 0), (0, h)]
        if L.wall == "slope":
            pts += [(b + 6 * S, h), (-e, h + rise)]; p.zigzag(*(X(q) for q in pts[-2:]))
        else:
            pts += [(b, h), (b, h + ht), (-e, h + ht)]
        p.hatch([X(q) for q in pts])
        p.line([X((b, 0)), X((b, -hs))]); p.zigzag(X((-e, -hs)), X((b, -hs)))
        p.zigzag(X((-e, -hs)), X((-e, pts[-1][1])))

    def conc_end(X, b):
        w = L.column_w
        p.hatch([X(q) for q in [(b - w, -hs), (b, -hs), (b, 0), (0, 0), (0, h), (b, h), (b, h + ht), (b - w, h + ht)]], "concrete")
        p.line([X((b, -hs)), X((b, 0))]); p.line([X((b, h)), X((b, h + ht))])
        for y in (-hs, h + ht):
            p.zigzag(X((b - w, y)), X((b, y)))
        p.zigzag(X((b - w, -hs)), X((b - w, h + ht)))
    with p.part("wall"):
        for k, X, b in (("L", lambda q: q, bl), ("R", lambda q: (T - q[0], q[1]), br)):
            (conc_end if col[k] else brick_end)(X, b)
        if L.wall == "full":
            p.hatch([(bl, h), (T - br, h), (T - br, h + ht), (bl, h + ht)])
            p.zigzag((bl if col["L"] else -e, h + ht), (T - br if col["R"] else T + e, h + ht))
        for k in range(len(L.piers)):
            a, b = edges[2 + 2 * k], edges[3 + 2 * k]
            p.hatch([(a, -hs), (b, -hs), (b, 0), (a, 0)]); p.zigzag((a, -hs), (b, -hs))
            p.line([(a, 0), (a, -hs)]); p.line([(b, 0), (b, -hs)])

    # lanh tô và cốt thép
    p.rect(0, 0, T, h)
    if single:
        k = min(3 * ds + bot[0], h - 2 * c)
        p.line([(c + 2.5 * k, c + k), (c + k / 2, c + k, 1), (c + k / 2, c), (T - c - k / 2, c, 1),
                (T - c - k / 2, c + k), (T - c - 2.5 * k, c + k)], STEEL)
        yd = c + bot[0] / 2 + ds / 2 + 3
        for x in xs:
            p.dot((x, yd), max(ds, .5 * S))
    else:
        p.line([(c, c + 10), (c, h - c), (T - c, h - c), (T - c, c + 10)], STEEL); p.line([(c + 10, c), (T - c - 10, c)], STEEL)
    for k in ends:
        X = (lambda x: x) if k == "L" else (lambda x: T - x); b = bl if k == "L" else br
        ys = (h * .5,) if single else (h * .35, h * .65)
        for y in ys:
            p.line([(X(b - dw[0]), y), (X(b + dw[1]), y)], STEEL)
            if L.drill:
                p.line([(X(b), y - 6), (X(b - dw[0] - 5), y - 6), (X(b - dw[0] - 5), y + 6), (X(b), y + 6)], NOTE)
        yy = max([h + ht] + [y for _, y in up_y]) + 6 * S
        if p.sees("rebar"):
            p.dims(sorted(X(v) for v in (b - dw[0], b, b + dw[1])), yy, flip=True)
        if L.drill:
            x = X(b - dw[0] * .5); t = "KHOAN TẠO LỖ " + dia(L.drill); w = tw(t, 2.5 * S) + 2 * S; q = -hs - 4.5 * S
            sg = -1 if k == "L" else 1
            p.line([(x, ys[0]), (x, q), (x + sg * w, q)], NOTE); x0 = min(x, x + sg * w) + S
            p.text(t, (x0, q + .6 * S)); p.text("NHỒI KEO EPOXY", (x0, q - 3.2 * S))

    # chú thích
    for (x, _, ya, label, mark), y in low_y + up_y:
        if label == dia(L.stirrup) and single:
            k = min(range(len(xs) - 1), key=lambda j: abs(xs[j] - x)); a, b = xs[k], xs[k + 1]
            p.line([(a, yd), (a, y)], NOTE); p.line([(b, yd), (b, y)], NOTE); p.tag((a, y), y, label, mark)
        elif label == dia(L.stirrup) and ya == h / 2:
            step = min(sp, (o1 - o0) / 4); x0 = max(bl * .5, x - step)
            for j in range(3):
                p.line([(x0 + j * step, c), (x0 + j * step, h - c)], STEEL)
            p.line([(x0, ya), (x0 + 2 * step, ya)], NOTE); p.tick((x0, ya)); p.tick((x0 + 2 * step, ya))
            p.tag((x, ya), y, label, mark)
        elif mark:
            p.tick((x, ya)); p.tag((x, ya), y, label, mark)
        else:
            p.tag((x, ya), y, label, "")
    if right_note:
        x = T - br - S; p.tag((x, h * .65), h + 4.5 * S, note, "", -1)
    p.cut(cut_x, h + 2 * S, -7.5 * S, no)

    # kích thước, cao độ, tên
    xr = max(T + e, T - br + L.column_w if col["R"] else 0) + 7 * S
    p.dims([0, h], xr, True); p.level((xr + 6 * S, 0), L.level)
    y1 = -hs - (13 if L.drill and ends else 9) * S
    p.dims(edges, y1); p.dims([0, T], y1 - 6 * S); p.title(T / 2, y1 - (15 if p.sees("dims") else -1) * S, L.name)


def fig_tall(p: Pen, L: TallLintel, no: int, post_no: int):
    S, h, c, w = p.S, L.h, COVER, L.support_w
    X = [0]                                             # mép các mảng tường và trụ
    for i, b in enumerate(L.bays):
        X.append(X[-1] + b)
        if i < len(L.bays) - 1:
            X.append(X[-1] + L.post_w)
    T = X[-1]; y1 = h + L.wall_h; y2 = y1 + L.gap_h; y3 = y2 + L.beam_h
    dd = min(L.door_h, 24 * S) if L.door_h else 14 * S; bot, top = -dd - (6 * S if L.door_h else 0), y3 + 6 * S
    brick = L.support == "brick"; ins = w - 25 if brick else 50
    for sg, x0 in ((-1, 0), (1, T)):
        a, b = sorted((x0, x0 + sg * w)); i0, i1 = sorted((x0, x0 + sg * ins))
        with p.part("wall"):
            p.hatch([(a, bot), (b, bot), (b, 0), (a, 0)], L.support)
            p.hatch([(a, h), (b, h), (b, y2 if brick else top), (a, y2 if brick else top)], L.support)
            o0, o1 = (i1, b) if sg > 0 else (a, i0)
            p.hatch([(o0, 0), (o1, 0), (o1, h), (o0, h)], L.support)
            if brick:
                p.hatch([(a, y3), (b, y3), (b, top), (a, top)])
            p.line([(a, bot), (a, top)]); p.line([(b, bot), (b, top)]); p.zigzag((a, bot), (b, bot)); p.zigzag((a, top), (b, top))
        if L.axes:
            with p.part("axis"):
                xa = x0 + sg * w / 2
                p.line([(xa, bot - 21 * S), (xa, top + 3 * S)], AXIS); p.circle((xa, bot - 25 * S), 4 * S, AXIS)
                p.text(L.axes[sg > 0], (xa, bot - 25 * S), 5, "MIDDLE_CENTER")
        if L.column_names:
            n = L.column_names[sg > 0]; q = tw(n, 2.5 * S) + 3 * S
            p.line([(x0 + sg * 2 * S, -dd * .8), (x0 - sg * q, -dd * .8)], NOTE); p.text(n, (min(x0, x0 - sg * q) + S, -dd * .8 + .6 * S))
    for y in (y2, y3):                                  # có khoảng hở: đáy dầm là nét khuất
        p.line([(0 if not brick else -w, y), (T if not brick else T + w, y)], HIDDEN if L.gap_h and y == y2 else BORDER)
    p.rect(-ins, 0, T + ins, h)
    if L.door_h:
        for sg, x0 in ((-1, 0), (1, T)):
            p.line([(x0, -dd), (x0 + sg * w, -dd)])
    # mảng tường, trụ
    for i in range(len(L.bays)):
        a, b = X[2 * i], X[2 * i + 1]
        p.hatch([(a, h), (b, h), (b, y1), (a, y1)]); p.rect(a, h, b, y1)
        if brick and L.wall_h > 24 * S and i in (0, len(L.bays) - 1):
            p.text("XÂY TƯỜNG", ((a + b) / 2, h + L.wall_h * .32), 3.75, "CENTER")
    pd, ps = bars(L.post), stir(L.post_stirrup)[1]
    for i in range(len(L.bays) - 1):
        a, b = X[2 * i + 1], X[2 * i + 2]; f = 4 * S; ybar = y3 - c
        sides = [(a + c, -1), (b - c, 1)] if len(pd) >= 4 else [((a + b) / 2, -1)]
        for x, sg in sides:
            p.line([(x + sg * f, ybar), (x, ybar), (x, c + 10), (x + sg * f, c + 10)], STEEL)
        for k in range(int((L.wall_h - 60) // ps) + 1):
            for x, sg in sides:
                p.dot((x - sg * 8, h + 40 + k * ps), .6 * S)
        xb = sides[-1][0]; low = L.wall_h < 24 * S; yb = h + L.wall_h * .8 if not low else y1 + (3 * S if L.gap_h > 6 * S else -3 * S)
        if len(sides) > 1:
            p.line([(sides[0][0], yb), (xb, yb)], NOTE); p.tick((sides[0][0], yb))
        p.tick((xb, yb)); p.tag((xb, yb), yb, dia(L.post), x_text=b + 2 * S)
        ys = h + 40 + max(1, round((L.wall_h * .55 - 40) / ps)) * ps; yl = min(ys, yb - 6 * S); ys = min(ys, y1 - 40)
        p.tag((xb, ys), yl, dia(L.post_stirrup), x_text=b + 2 * S)
        yc = h + (1.5 if low else 5) * S
        for x, al in ((a - 2 * S, "RIGHT"), (b + 2 * S, "LEFT")):
            with p.part("cut"):
                q = tw(str(post_no), 5 * S); p.text(str(post_no), (x, yc), 5, al)
                p.line([(x, yc - S), (x + (-q if al == "RIGHT" else q), yc - S)], NOTE, width=.3 * S)
    # cốt thép lanh tô
    e = ins - c
    p.line([(-e, c + 10), (-e, h - c), (T + e, h - c), (T + e, c + 10)] if L.top else [(-e, h - c), (T + e, h - c)], STEEL)
    p.line([(-e + 10, c), (T + e - 10, c)], STEEL)
    m0, m1 = X[2 * (len(L.bays) // 2)], X[2 * (len(L.bays) // 2) + 1]; xm = m0 + .4 * (m1 - m0)
    if L.top:
        p.tick((xm, h - c)); p.tag((xm, h - c), h + 4 * S, dia(L.top), L.marks[0])
    p.tick((xm, c)); p.tag((xm, c), -5 * S, dia(L.bottom), L.marks[2])
    sp = stir(L.stirrup)[1]; dw = dowel_len(L, L.dowel) if L.dowel and not brick else (0, 0)
    xc = max(X[1] * .25, dw[1] + 2 * S); x0 = max(X[1] * .5, xc + 6 * S)
    for j in range(3):
        p.line([(x0 + j * sp, c), (x0 + j * sp, h - c)], STEEL)
    p.line([(x0, h / 2), (x0 + 2 * sp, h / 2)], NOTE); p.tick((x0, h / 2)); p.tick((x0 + 2 * sp, h / 2))
    p.tag((x0 + sp / 2, h / 2), -5 * S, dia(L.stirrup), L.marks[1]); p.cut(xc, h + 2 * S, -8 * S, no)
    if L.dowel and not brick:
        for sg, xf in ((-1, 0), (1, T)):
            for y in (h * .35, h * .65):
                p.line([(xf + sg * dw[0], y), (xf - sg * dw[1], y)], STEEL)
            if p.sees("rebar"):
                p.dims(sorted((xf + sg * dw[0], xf, xf - sg * dw[1])), h + 9 * S, flip=True)
            xa = xf + sg * w * .45; p.tick((xa, h * .35)); p.tag((xa, h * .35), -5 * S, dia(L.dowel), side=sg)
    # kích thước, cao độ, tên
    xr = T + w + (tag_w(p, dia(L.dowel)) - w * .4 if L.dowel and not brick else 0) + 8 * S
    ys = [0, h, y1] + ([y2] if L.gap_h else []) + [y3]
    p.dims(ys, xr, True); p.dims([0, y3], xr + 7 * S, True)
    if L.door_h:
        p.dims([-dd, 0], xr, True, [f"{L.door_h:.0f}"]); p.dims([-dd, 0], xr + 7 * S, True, [f"{L.door_h:.0f}"])
    p.level((xr + 13 * S, y3), L.top_level)
    p.level((xr + 13 * S, -dd if L.door_h else 0), L.bottom_level or ("CAO ĐỘ TẦNG" if L.door_h else "Lt"))
    yd = bot - 9 * S
    half = [w / 2] if L.axes else []; v = half[0] if half else 0
    p.dims([-w] + [-q for q in half] + X + [T + q for q in half] + [T + w], yd); p.dims([-v, T + v], yd - 6 * S); p.title(T / 2, yd - (15 if p.sees("dims") else -1) * S, L.name)


class WallPost(BaseModel):
    """Trụ tường: mặt đứng và mặt cắt ngang."""
    name: str = Field(description="vd TR-1")
    width: float = Field(200, gt=0, description="Bề rộng trụ dọc theo tường")
    thickness: float = Field(100, gt=0, description="Bề dày tường")
    height: float = Field(3300, gt=0)
    bars: str = Field("4D14", description="Tổng thép dọc, số chẵn")
    stirrup: str = "D6a200"
    tie: str = Field("D6a500", description="Râu thép liên kết với tường")
    tie_len: float = 400
    lap: float = Field(400, description="Đoạn nối thép cấy")
    anchor: float = Field(100, description="Chiều sâu khoan cấy")
    drill: str = "D16"
    beam_h: float = Field(300, description="Chiều cao dầm/sàn (thể hiện)")
    top_level: str = "+3.300"
    bottom_level: str = Field("%%p0.000", description="%%p = dấu ±; nhiều tầng thì xuống dòng bằng \\n")
    counts: dict[str, str] = Field({}, description='Số lượng theo tầng, vd {"1":"08","8":"11"}')
    draw_height: float = Field(0, description="Chiều cao hình khi thu ngắn; 0 = tối đa 3000. Số ghi vẫn là height")


class WallTie(BaseModel):
    """Liên kết tường với cột/vách BTCT bằng râu thép khoan cấy."""
    title: str = "CHI TIẾT LIÊN KẾT TƯỜNG - VÁCH"
    thickness: float = Field(100, gt=0)
    height: float = Field(3300, gt=0)
    tie: str = "D6a500"
    tie_len: float = 400
    embed: float = 60
    drill: str = "D8"
    column_w: float = 200
    top_level: str = "+3.300"
    bottom_level: str = "%%p0.000"
    draw_height: float = 0


def counts_row(p, name, counts, xc, y):
    S = p.S; cw, r = 18 * S, 6 * S; W = (len(counts) + 2) * cw; x = xc - W / 2
    p.rect(x, y, x + W, y + 2 * r); p.line([(x + cw, y + r), (x + W, y + r)]); p.text(name, (x + cw / 2, y + r), 3, "MIDDLE_CENTER")
    for i, (a, b) in enumerate([("TẦNG", "SỐ LƯỢNG"), *counts.items()], 1):
        p.line([(x + i * cw, y), (x + i * cw, y + 2 * r)])
        p.text(a, (x + (i + .5) * cw, y + 1.5 * r), 2.5, "MIDDLE_CENTER"); p.text(b, (x + (i + .5) * cw, y + .5 * r), 2.5, "MIDDLE_CENTER")


def tie_ys(H, draw, a):
    n = max(1, round(H / a)); return [(k + .4) * draw / n for k in range(n)]


def hook(p, x0, x1, y, ends="LR"):
    k = .9 * p.S; L, R = "L" in ends, "R" in ends
    p.line(([(x0 + 3 * k, y + k), (x0, y + k, 1)] if L else []) + [(x0, y), (x1, y, 1 if R else 0)] + ([(x1, y + k), (x1 - 3 * k, y + k)] if R else []), STEEL)


def fig_post(p: Pen, P: WallPost, no: int):
    S, b, t = p.S, P.width, P.thickness; D = P.draw_height or min(P.height, 3000)
    n = bars(P.bars); half = max(1, math.ceil(len(n) / 2)); m = P.tie_len + 12 * S; xl, xr = -m, b + m; bh = P.beam_h
    # mặt đứng
    for a, q in ((xl, 0), (b, xr)):
        p.hatch([(a, 0), (q, 0), (q, D), (a, D)], "block")
    for y in (-bh, 0, D, D + bh):
        p.line([(xl, y), (xr, y)])
    for x in (0, b):
        p.line([(x, 0), (x, D)])
    for x in (xl, xr):
        p.zigzag((x, -bh), (x, D + bh))
    xs = [b / 2] if half == 1 else [COVER + 5 + i * (b - 2 * COVER - 10) / (half - 1) for i in range(half)]
    dr = float(re.sub(r"\D", "", P.drill) or 16)
    for x in xs:
        p.line([(x, 0), (x, D)], STEEL)
        for y0, sg in ((0, 1), (D, -1)):
            p.line([(x + 8, y0 - sg * P.anchor), (x + 8, y0 + sg * P.lap)], STEEL)
            q = sorted((y0 - sg * P.anchor, y0)); d = max(dr, .8 * S) / 2
            p.hatch([(x + 8 - d, q[0]), (x + 8 + d, q[0]), (x + 8 + d, q[1]), (x + 8 - d, q[1])], "solid")
    ps = stir(P.stirrup)[1] * D / P.height
    for k in range(int(D // ps) + 1):
        p.line([(COVER, 30 + k * ps), (b - COVER, 30 + k * ps)], STEEL) if 30 + k * ps < D else None
    ty = tie_ys(P.height, D, stir(P.tie)[1])
    for y in ty:
        hook(p, -P.tie_len, b + P.tie_len, y)
    # chú thích đặt ngoài tường để không đè hatch gạch
    xt = xr + 4 * S; mid = ty[len(ty) // 2]
    for x, y, label in ((xs[-1], D - P.lap * .6, P.bars), (xs[-1], D * .62, P.bars), (b + P.tie_len * .6, mid, P.tie),
                        (b - COVER, 30 + ps * int(D * .3 // ps), P.stirrup), (xs[-1], P.lap * .5, P.bars)):
        p.tick((x, y)); p.tag((x, y), y, dia(label), x_text=xt)
    for y, sg in ((D + P.anchor * .6, 1), (-P.anchor * .6, -1)):
        q = f"KHOAN CẤY LỖ {P.drill} (L={P.anchor:.0f})"; ww = tw(q, 2.5 * S) + 2 * S; yy = y + (5 * S if sg > 0 else -2 * S)
        p.line([(xs[-1] + 8, y), (xt, yy), (xt + ww, yy)], NOTE); p.text(q, (xt + S, yy + .6 * S))
        p.text("PHỤT KEO HILTI (RAMSET)", (xt + S, yy - 3.2 * S)); p.text("HOẶC TƯƠNG ĐƯƠNG", (xt + S, yy - 6.6 * S))
    x1 = xt + 38 * S
    p.dims([0, D], x1, True, [f"{P.height:.0f}"]); p.level((x1 + 7 * S, D), P.top_level); p.level((x1 + 7 * S, 0), P.bottom_level)
    p.dims([-bh, 0, P.lap], xl - 7 * S, True, ["H dầm", None], True); p.dims([D - P.lap, D, D + bh], xl - 7 * S, True, [None, "H dầm"], True)
    p.dims([-P.tie_len, 0, b, b + P.tie_len], -bh - 8 * S)
    for x, al in ((xl - 14 * S, "CENTER"), (xr + 5 * S, "LEFT")):
        with p.part("cut"):
            p.text(str(no), (x, D * .45), 5, al); p.line([(x - 2 * S, D * .45 - S), (x + 3 * S, D * .45 - S)], NOTE, width=.3 * S)
    if P.counts:
        counts_row(p, P.name, P.counts, b / 2, D + bh + 16 * S)
    p.title(b / 2, -bh - 18 * S, P.name)
    # mặt cắt ngang
    y0 = -bh - 45 * S - t
    for a, q in ((xl, 0), (b, xr)):
        p.hatch([(a, y0), (q, y0), (q, y0 + t), (a, y0 + t)], "block"); p.line([(a, y0), (q, y0)]); p.line([(a, y0 + t), (q, y0 + t)])
    p.rect(0, y0, b, y0 + t); p.zigzag((xl, y0), (xl, y0 + t)); p.zigzag((xr, y0), (xr, y0 + t))
    p.rect(COVER, y0 + COVER, b - COVER, y0 + t - COVER, STEEL)
    for x in xs:
        for y in (y0 + COVER + 10, y0 + t - COVER - 10):
            p.dot((x, y), max(n[0], .5 * S))
    hook(p, -P.tie_len, b + P.tie_len, y0 + t / 2 - .5 * S)
    for x, y, yy, label, sg in ((xs[0], y0 + t - COVER - 10, 5, P.bars, -1), (COVER + (b - 2 * COVER) * .3, y0 + t - COVER, 11, P.stirrup, -1),
                                (b + P.tie_len * .5, y0 + t / 2 - .5 * S, 5, P.tie, 1)):
        p.tick((x, y)); p.tag((x, y), y0 + t + yy * S, dia(label), side=sg)
    p.dims([y0, y0 + t], xl - 7 * S, True, flip=True); p.dims([-P.tie_len, 0, b, b + P.tie_len], y0 - 8 * S)
    p.title(b / 2, y0 - 17 * S, f"{no}-{no}")


def fig_tie(p: Pen, W: WallTie, no: int):
    S, cw = p.S, W.column_w; D = W.draw_height or min(W.height, 3000); wl = W.tie_len + 50; a = stir(W.tie)[1]
    q = 8 * S; note = (f"KHOAN CẤY LỖ {W.drill} (L={W.embed:.0f})", "PHỤT KEO HILTI (RAMSET)", "HOẶC TƯƠNG ĐƯƠNG")

    def tie(y):
        hook(p, -W.tie_len, W.embed, y, "L"); p.rect(0, y - .5 * S, W.embed + 5, y + .5 * S, NOTE)

    def labels(y):
        p.line([(cw * .7, y), (cw + 24 * S, y)], NOTE); p.text("VÁCH BTCT", (cw + 5 * S, y + .6 * S)); p.text("CỘT BTCT", (cw + 5 * S, y - 3.2 * S))
    p.hatch([(0, -q), (cw, -q), (cw, D + q), (0, D + q)], "concrete"); p.line([(0, -q), (0, D + q)]); p.zigzag((cw, -q), (cw, D + q))
    p.line([(-wl, -q), (-wl, D + q)]); p.zigzag((-wl, D + q), (cw, D + q)); p.zigzag((-wl, -q), (cw, -q))
    for y in (0, D):
        p.line([(-wl, y), (0, y)])
    ys = tie_ys(W.height, D, a)
    for y in ys:
        tie(y)
    xm = -W.tie_len * .5; y = ys[len(ys) // 2]
    p.line([(xm, ys[max(0, len(ys) // 2 - 1)]), (xm, ys[min(len(ys) - 1, len(ys) // 2 + 1)])], NOTE); p.tick((xm, y))
    p.tag((xm, y), y + 3 * S, dia(W.tie), side=-1, x_text=-wl - 3 * S, node=(xm, y + 3 * S)); labels(D * .8)
    x0 = -wl - 40 * S; yn = ys[-1] - 2 * S
    p.line([(W.embed / 2, ys[-1]), (-wl - 2 * S, yn), (x0, yn)], NOTE)
    for i, s in enumerate(note):
        p.text(s, (x0 + S, yn + (.6 if i == 0 else -3.2 * i) * S))
    x1 = cw + 32 * S
    p.dims([0, D], x1, True, [f"{W.height:.0f}"]); p.level((x1 + 7 * S, D), W.top_level); p.level((x1 + 7 * S, 0), W.bottom_level)
    p.dims([-wl, 0, W.embed], -q - 8 * S)
    for x in (-wl - 7 * S, cw + 4 * S):
        with p.part("cut"):
            p.text(str(no), (x, D * .3), 5); p.line([(x, D * .3 - S), (x + 4 * S, D * .3 - S)], NOTE, width=.3 * S)
    p.title(0, -q - 18 * S, W.title)
    t = W.thickness; y0 = -q - 44 * S - t                 # mặt cắt ngang
    p.hatch([(0, y0 - q), (cw, y0 - q), (cw, y0 + t + q), (0, y0 + t + q)], "concrete"); p.line([(0, y0 - q), (0, y0 + t + q)])
    p.zigzag((cw, y0 - q), (cw, y0 + t + q)); p.zigzag((0, y0 - q), (cw, y0 - q)); p.zigzag((0, y0 + t + q), (cw, y0 + t + q))
    p.line([(0, y0), (-wl, y0), (-wl, y0 + t), (0, y0 + t)]); tie(y0 + t / 2); labels(y0 + t / 2)
    p.tick((xm, y0 + t / 2)); p.tag((xm, y0 + t / 2), y0 + t + 5 * S, dia(W.tie), side=-1)
    p.dims([y0, y0 + t], -wl - 6 * S, True, flip=True); p.dims([-wl, 0, W.embed], y0 - q - 7 * S); p.title(0, y0 - q - 17 * S, f"{no}-{no}")


# ───────────────────────── 3. TOOLS ─────────────────────────
Kind = Literal["brick", "concrete", "block", "solid"]


# — file: bản vẽ —
@mcp.tool()
def file_new(scale: float = 25, paper: Literal["A0", "A1", "A2", "A3", "FIT"] = "A1") -> str:
    """Tạo bản vẽ trống (xóa bản đang mở). FIT: không khung giấy, vừa khít hình, hợp khi vẽ ít lanh tô.
    Chi tiết dùng scale=25, mặt bằng dùng 100-150. Mỗi tờ giấy là một bản vẽ."""
    if scale <= 0:
        raise ToolError("scale phải > 0")
    ST.new(scale, paper)
    return f"Bản vẽ mới {paper}, tỉ lệ 1/{scale:g}. Vùng vẽ (x0,y0,x1,y1) = {[round(v) if math.isfinite(v) else None for v in ST.area]}"


def choose(preset, show, hide) -> set[str]:
    """Tính các thành phần bị tắt từ bộ chọn sẵn, phần thêm và phần bớt."""
    on = (PRESETS[preset] | set(show)) - set(hide)
    if not on & {"elevation", "sections"}:
        raise ToolError("Cần giữ ít nhất elevation (mặt cắt dọc) hoặc sections (mặt cắt ngang)")
    if "rebar" not in on:
        on -= {"tags"}                                      # không có thép thì bỏ chú thích thép
    if not {"elevation", "sections"} <= on:
        on -= {"cut"}                                       # chỉ có một loại hình thì không cần ký hiệu cắt
    return set(PARTS) - on


@mcp.tool()
def file_show(preset: Preset = "full", show: list[Part] = [], hide: list[Part] = []) -> dict:
    """Chọn thành phần sẽ vẽ, áp dụng cho các tool detail_* gọi sau đó. Người dùng chưa nói rõ thì hỏi trước khi vẽ.
    preset: full (đầy đủ) | formwork (hình dạng, không thép) | rebar (cốt thép, không tường) | sections (chỉ mặt cắt ngang)
    | outline (đường bao, kích thước). show/hide: thêm/bớt từng phần, vd hide=['wall','level']."""
    ST.hidden = choose(preset, show, hide)
    return {"ve": {k: v for k, v in PARTS.items() if k not in ST.hidden}, "tat": {k: PARTS[k] for k in PARTS if k in ST.hidden}}


@mcp.tool()
def file_save(path: str = "lanh_to.dxf") -> str:
    """Lưu DXF. Đường dẫn tương đối được lưu vào Documents/LanhTo."""
    f = Path(path).expanduser(); f = (f if f.is_absolute() else out_dtr / f).with_suffix(".dxf")
    f.parent.mkdir(parents=True, exist_ok=True); ST.doc.saveas(f)
    return str(f)


@mcp.tool()
def file_preview(item: str = "") -> Image:
    """Xem ảnh cả bản vẽ, hoặc phóng to một item, để kiểm tra trước khi lưu."""
    from ezdxf.addons.drawing import Frontend, RenderContext
    from ezdxf.addons.drawing.config import BackgroundPolicy, ColorPolicy, Configuration
    from ezdxf.addons.drawing.matplotlib import MatplotlibBackend
    from matplotlib.backends.backend_agg import FigureCanvasAgg
    from matplotlib.figure import Figure
    ents = [ST.doc.entitydb[h] for h in find(item)] if item else list(ST.msp)
    box = ezbbox.extents(ents, fast=True)
    if not box.has_data:
        raise ToolError("Bản vẽ đang trống")
    (x0, y0, _), (x1, y1, _) = box.extmin, box.extmax; m = .02 * max(x1 - x0, y1 - y0); w, h = x1 - x0 + 2 * m, y1 - y0 + 2 * m
    k = 16 / max(w, h); fig = Figure(figsize=(max(w * k, 1), max(h * k, 1))); FigureCanvasAgg(fig); ax = fig.add_axes((0, 0, 1, 1))
    cfg = Configuration(color_policy=ColorPolicy.BLACK, background_policy=BackgroundPolicy.WHITE)
    Frontend(RenderContext(ST.doc), MatplotlibBackend(ax), config=cfg).draw_entities(ents)
    ax.set_xlim(x0 - m, x1 + m); ax.set_ylim(y0 - m, y1 + m); ax.set_axis_off()
    buf = io.BytesIO(); fig.savefig(buf, format="png", dpi=110)
    return Image(data=buf.getvalue(), format="png")


@mcp.tool()
def file_items() -> list[dict]:
    """Liệt kê các item đã vẽ: id và khung bao."""
    out = []
    for i, (_, hs) in ST.items.items():
        b = ezbbox.extents((ST.doc.entitydb[h] for h in hs), fast=True)
        out.append({"id": i, "bbox": [round(v) for v in (*b.extmin.vec2, *b.extmax.vec2)] if b.has_data else None})
    return out


def find(item):
    if item not in ST.items:
        raise ToolError(f"Không có item '{item}'. Đang có: {', '.join(ST.items) or 'chưa có gì'}")
    return ST.items[item][1]


@mcp.tool()
def file_edit(item: str, action: Literal["move", "copy", "delete"], dx: float = 0, dy: float = 0) -> str:
    """Di chuyển, sao chép hoặc xóa cả một item."""
    hs = find(item)
    if action == "delete":
        for h in hs:
            draw.delete(h)
        del ST.items[item]
        return f"Đã xóa {item}"
    if action == "copy":
        pen = Pen(); pen.ents = [draw.copy(h, dx, dy) for h in hs]
        return commit(ST.items[item][0], pen)
    for h in hs:
        draw.move(h, dx, dy)
    return item


# — draw: nét cơ bản —
def one(kind, fn):
    pen = Pen(); fn(pen); return commit(kind, pen)


@mcp.tool()
def draw_polyline(points: list[Point], closed: bool = False, layer: str = BORDER, width: float = 0) -> str:
    """Đường thẳng / đa tuyến / đa giác."""
    return one("line", lambda p: p.line(points, layer, closed, width))


@mcp.tool()
def draw_circle(center: Point, radius: float, layer: str = BORDER) -> str:
    """Đường tròn."""
    return one("circle", lambda p: p.circle(center, radius, layer))


@mcp.tool()
def draw_text(content: str, position: Point, height: float = 2.5, rotation: Literal[0, 90] = 0) -> str:
    """Ghi chữ tiếng Việt. height tính bằng mm trên giấy."""
    return one("text", lambda p: p.text(content, position, height, "LEFT", rotation))


@mcp.tool()
def draw_hatch(points: list[Point], kind: Kind = "brick") -> str:
    """Tô vùng kín: brick (tường gạch), concrete (BTCT), block (gạch xây mặt đứng), solid."""
    return one("hatch", lambda p: p.hatch(points, kind))


# — part: cấu kiện, cốt thép —
@mcp.tool()
def part_block(corner1: Point, corner2: Point, kind: Literal["brick", "concrete", "block", "none"] = "brick",
               breaks: str = "") -> str:
    """Mảng tường, cột, dầm hình chữ nhật. breaks: cạnh có đường cắt lìa, gồm các chữ L R T B, vd 'LB'."""
    (x0, x1), (y0, y1) = sorted((corner1[0], corner2[0])), sorted((corner1[1], corner2[1]))

    def fn(p):
        if kind != "none":
            p.hatch([(x0, y0), (x1, y0), (x1, y1), (x0, y1)], kind)
        for k, a, b in (("L", (x0, y0), (x0, y1)), ("R", (x1, y0), (x1, y1)), ("T", (x0, y1), (x1, y1)), ("B", (x0, y0), (x1, y0))):
            p.zigzag(a, b) if k in breaks.upper() else p.line([a, b])
    return one("block", fn)


@mcp.tool()
def part_rebar(points: list[Point]) -> str:
    """Thanh thép nhìn dọc: đường gấp khúc."""
    return one("rebar", lambda p: p.line(points, STEEL))


@mcp.tool()
def part_rebar_dots(start: Point, end: Point, spacing: float, diameter: float = 12) -> str:
    """Dãy thép nhìn đầu (chấm tròn) rải đều từ start đến end."""
    if spacing <= 0:
        raise ToolError("spacing phải > 0")
    n = max(1, round(math.dist(start, end) / spacing))
    return one("dots", lambda p: [p.dot((start[0] + (end[0] - start[0]) * i / n, start[1] + (end[1] - start[1]) * i / n), diameter)
                                  for i in range(n + 1)])


# — mark: ký hiệu —
@mcp.tool()
def mark_dims(coords: list[float], base: float, vertical: bool = False, texts: list[str] | None = None,
              flip: bool = False) -> str:
    """Chuỗi kích thước liên tục. coords: các x (hoặc y nếu vertical); base: vị trí đường kích thước. texts: ghi đè số.
    Chân kích thước hướng lên / sang trái; flip=True thì hướng xuống / sang phải."""
    if texts and len(texts) != len(coords) - 1:
        raise ToolError("texts phải có đúng len(coords) - 1 phần tử")
    return one("dim", lambda p: p.dims(coords, base, vertical, texts, flip))


@mcp.tool()
def mark_rebar(anchor: Point, y: float, label: str, mark: str = "*", to_left: bool = False) -> str:
    """Chú thích thép, vd label '2D12', kèm vòng tròn số hiệu. y: cao độ dòng chữ."""
    return one("tag", lambda p: (p.tick(anchor), p.tag(anchor, y, dia(label), mark, -1 if to_left else 1)))


@mcp.tool()
def mark_symbol(kind: Literal["level", "cut", "axis", "title"], position: Point, label: str, y2: float = 0) -> str:
    """level: cao độ | cut: mặt cắt (ký hiệu tại position và lặp lại ở y2) | axis: vòng tròn trục | title: tên chi tiết."""
    x, y = position

    def fn(p):
        if kind == "level": p.level(position, label)
        elif kind == "cut": p.cut(x, y, y2, label)
        elif kind == "title": p.title(x, y, label)
        else: p.circle(position, 4 * p.S, AXIS); p.text(label, position, 5, "MIDDLE_CENTER")
    return one(kind, fn)


# — detail: chi tiết hoàn chỉnh —
@mcp.tool()
def detail_lintels(lintels: list[Lintel]) -> dict:
    """Vẽ nhiều lanh tô một lần, tự xếp vào giấy: tường/cột, thép, thép chờ, kích thước, cao độ, tên.
    Mặt cắt ngang tự đánh số, tiết diện trùng nhau chỉ vẽ một lần. Muốn bớt thành phần: gọi file_show trước."""
    for L in lintels:                                   # kiểm tra hết rồi mới vẽ
        if len(L.piers) != len(L.spans) - 1:
            raise ToolError(f"{L.name}: cần {len(L.spans) - 1} giá trị piers cho {len(L.spans)} ô cửa")
        if L.dowel and "concrete" not in (L.left, L.right):
            raise ToolError(f"{L.name}: có thép chờ thì left hoặc right phải là 'concrete'")
        bars(L.dowel); check_bars(L, L.name)
        if L.dowel and dowel_len(L, L.dowel)[0] > L.column_w - COVER:
            ST.warnings.append(f"{L.name}: thép chờ neo {dowel_len(L, L.dowel)[0]:.0f} dài hơn cột {L.column_w:.0f}, cần bẻ móc hoặc giảm.")
    out = []
    for L in lintels:
        no = section_no(L)
        if "elevation" not in ST.hidden:
            out.append({"name": L.name, "section": no, **place("lintel", lambda p: fig_lintel(p, L, no))})
    return result(out + new_sections(lintels))


@mcp.tool()
def detail_quick(lintels: list[Lintel], path: str = "lanh_to_nhanh.dxf", preset: Preset = "full", show: list[Part] = [],
                 hide: list[Part] = [], frame: bool = False, scale: float = 25):
    """Vẽ nhanh 1 vài lanh tô trong MỘT lần gọi: chọn thành phần, vẽ, lưu DXF, trả ảnh xem trước.
    frame=False: chỉ có hình, vừa khít. frame=True: có khung tên, tự chọn khổ giấy nhỏ nhất (A3 đến A0).
    Không ảnh hưởng bản vẽ đang mở. preset/show/hide như file_show."""
    old, hidden = dict(ST.__dict__), choose(preset, show, hide)
    try:
        ST.hidden = hidden
        for paper in ("A3", "A2", "A1", "A0") if frame else ("FIT",):
            file_new(scale, paper); out = detail_lintels(lintels)
            if not ST.overflow:
                break
        if frame:
            sheet_frame(TitleInfo(title=", ".join(L.name for L in lintels[:3]), number=""))
        info = {"path": file_save(path), "paper": paper, "tat": sorted(hidden), **out}
        return [json.dumps(info, ensure_ascii=False), file_preview()]
    finally:
        ST.__dict__.clear(); ST.__dict__.update(old); draw.use(ST.doc)


def new_sections(src):
    out = []
    if "sections" in ST.hidden:
        return out
    for s in src:
        key = section_key(s)
        if key not in ST.drawn:
            ST.drawn.add(key); n = ST.sections[key]
            sec = SectionDetail(**{k: getattr(s, k) for k in Section.model_fields}, title=f"{n}-{n}")
            out.append({"name": sec.title, **place("section", lambda p: fig_section(p, sec))})
    return out


@mcp.tool()
def detail_tall_lintel(lintel: TallLintel) -> dict:
    """Lanh tô đỡ mảng tường cao có trụ đứng (mẫu Lt-16, Lt-VK8, Lt-VK11), kèm mặt cắt lanh tô và trụ."""
    n = len(bars(lintel.post)); half = n // 2; d = f"{bars(lintel.post)[0]:g}"
    post = Section(b=lintel.b, h=lintel.post_w if n >= 4 else 100, stirrup=lintel.post_stirrup,
                   top=f"{half}D{d}" if n >= 4 else "", bottom=f"{n - half}D{d}" if n >= 4 else lintel.post)
    bars(lintel.dowel); check_bars(lintel, lintel.name)
    src = [lintel] + ([post] if len(lintel.bays) > 1 else []); nos = [section_no(s) for s in src]
    out = []
    if "elevation" not in ST.hidden:
        out = [{"name": lintel.name, "sections": nos, **place("tall", lambda p: fig_tall(p, lintel, nos[0], nos[-1]))}]
    return result(out + new_sections(src))


@mcp.tool()
def detail_sections(sections: list[SectionDetail]) -> dict:
    """Vẽ riêng mặt cắt ngang, vd bảng lanh tô điển hình mẫu 3: title 'Lt-1', note '(L = 1500)', level '+A'."""
    for s in sections:
        check_bars(s, s.title or "Mặt cắt")
        if not s.title:
            n = section_no(s); s.title = f"{n}-{n}"; ST.drawn.add(section_key(s))
    return result([{"name": s.title, **place("section", lambda p: fig_section(p, s))} for s in sections])


@mcp.tool()
def detail_wall_post(posts: list[WallPost]) -> dict:
    """Chi tiết trụ tường TR: mặt đứng, râu thép, khoan cấy, số lượng theo tầng và mặt cắt ngang."""
    for P in posts:
        bars(P.bars), stir(P.stirrup), stir(P.tie)
    out = []
    for P in posts:
        n = ST.sections.setdefault(("post", P.model_dump_json()), len(ST.sections) + 1)
        out.append({"name": P.name, "section": n, **place("post", lambda p: fig_post(p, P, n))})
    return result(out)


@mcp.tool()
def detail_wall_tie(tie: WallTie) -> dict:
    """Chi tiết liên kết tường gạch với cột/vách BTCT bằng râu thép khoan cấy."""
    stir(tie.tie); n = ST.sections.setdefault(("tie", tie.model_dump_json()), len(ST.sections) + 1)
    return result([{"name": tie.title, "section": n, **place("tie", lambda p: fig_tie(p, tie, n))}])


# — plan: mặt bằng bố trí —
class PlanWall(BaseModel):
    p1: Point
    p2: Point
    t: float = 200


class PlanColumn(BaseModel):
    center: Point
    b: float = 400
    h: float = 400
    name: str = Field("", description="Có tên (vd TR-2) thì ghi kèm chỉ dẫn")


class PlanLintel(BaseModel):
    name: str
    p1: Point = Field(description="Mép cửa đầu 1, trên tim tường")
    p2: Point = Field(description="Mép cửa đầu 2, trên tim tường")
    t: float = Field(200, description="Bề dày tường")
    bearing: float = 250
    dim: bool = Field(False, description="Ghi bề rộng cửa")


@mcp.tool()
def plan_grid(x_spacings: list[float], y_spacings: list[float], x_names: list[str] | None = None,
              y_names: list[str] | None = None, title: str = "MẶT BẰNG BỐ TRÍ LANH TÔ") -> dict:
    """Lưới trục mặt bằng, kích thước 4 phía. Gốc (0,0) của các tool plan_* là giao trục đầu tiên góc trái dưới."""
    xs, ys = [0.0], [0.0]
    for v in x_spacings: xs.append(xs[-1] + v)
    for v in y_spacings: ys.append(ys[-1] + v)
    xn, yn = x_names or [str(i + 1) for i in range(len(xs))], y_names or [chr(65 + i) for i in range(len(ys))]
    if len(xn) != len(xs) or len(yn) != len(ys):
        raise ToolError(f"Cần {len(xs)} tên trục x và {len(ys)} tên trục y")
    W, H = xs[-1], ys[-1]

    def fn(p):
        S = p.S; o = 10 * S
        for x, n in zip(xs, xn):
            p.line([(x, -o - 14 * S), (x, H + o + 14 * S)], AXIS)
            for y in (-o - 18 * S, H + o + 18 * S):
                p.circle((x, y), 4 * S, AXIS); p.text(n, (x, y), 4, "MIDDLE_CENTER")
        for y, n in zip(ys, yn):
            p.line([(-o - 14 * S, y), (W + o + 14 * S, y)], AXIS)
            for x in (-o - 18 * S, W + o + 18 * S):
                p.circle((x, y), 4 * S, AXIS); p.text(n, (x, y), 4, "MIDDLE_CENTER")
        for sg, b, r in ((-1, -o, 0), (1, W + o, 1)):
            p.dims(ys, b + sg * 2 * S, True, flip=sg < 0); p.dims([0, H], b + sg * 9 * S, True, flip=sg < 0)
        for sg, b in ((-1, -o), (1, H + o)):
            p.dims(xs, b + sg * 2 * S, flip=sg > 0); p.dims([0, W], b + sg * 9 * S, flip=sg > 0)
        p.title(W / 2, -o - 32 * S, title)
        if not p.dry:
            ST.plan_origin = (p.ox, p.oy)
    return result([place("grid", fn)])


@mcp.tool()
def plan_elements(walls: list[PlanWall] = [], columns: list[PlanColumn] = [], lintels: list[PlanLintel] = []) -> dict:
    """Đặt tường, cột, trụ TR và lanh tô (nét đậm + tên) lên mặt bằng. Gọi plan_grid trước."""
    for q in [*walls, *lintels]:
        if tuple(q.p1) == tuple(q.p2):
            raise ToolError("p1 và p2 trùng nhau")
    pen = Pen(*ST.plan_origin); S = pen.S; ids = []

    def frame(a, b):                                    # vector đơn vị dọc và pháp tuyến
        L = math.dist(a, b); u = ((b[0] - a[0]) / L, (b[1] - a[1]) / L); return u, (-u[1], u[0])
    for w in walls:
        _, n = frame(w.p1, w.p2)
        for s in (-w.t / 2, w.t / 2):
            pen.line([(q[0] + n[0] * s, q[1] + n[1] * s) for q in (w.p1, w.p2)], BORDER)
    for c in columns:
        x, y = c.center; r = [(x - c.b / 2, y - c.h / 2), (x + c.b / 2, y - c.h / 2), (x + c.b / 2, y + c.h / 2), (x - c.b / 2, y + c.h / 2)]
        pen.hatch(r, "concrete", .35); pen.line(r, COLUMN, True)
        if c.name:
            q = (x + c.b / 2 + 2 * S, y + c.h / 2 + 3 * S)
            pen.line([r[2], q, (q[0] + tw(c.name, 2.5 * S) + S, q[1])], NOTE); pen.text(c.name, (q[0] + S / 2, q[1] + .6 * S))
    for l in lintels:
        a, b = sorted((tuple(l.p1), tuple(l.p2))); u, n = frame(a, b); vert = abs(u[1]) > abs(u[0]); k = l.bearing
        pen.line([(a[0] - u[0] * k, a[1] - u[1] * k), (b[0] + u[0] * k, b[1] + u[1] * k)], PLAN, width=l.t)
        for q in (a, b):
            pen.line([(q[0] - n[0] * l.t / 2, q[1] - n[1] * l.t / 2), (q[0] + n[0] * l.t / 2, q[1] + n[1] * l.t / 2)], BORDER)
        m = ((a[0] + b[0]) / 2, (a[1] + b[1]) / 2); o = l.t / 2 + S
        pen.text(l.name, (m[0] - o, m[1]) if vert else (m[0], m[1] + o), 2.5, "CENTER", 90 if vert else 0)
        if l.dim and vert:
            pen.dims([a[1], b[1]], m[0] + l.t / 2 + 7 * S, True)
        elif l.dim:
            pen.dims([a[0], b[0]], m[1] - l.t / 2 - 7 * S)
    ids.append({"id": commit("plan", pen), "walls": len(walls), "columns": len(columns), "lintels": len(lintels)})
    return result(ids)


# — sheet: bảng, khung tên —
@mcp.tool()
def sheet_table(rows: list[list[str]], title: str = "BẢNG THỐNG KÊ LANH TÔ",
                headers: list[str] = ["STT", "TÊN CỬA", "LANH TÔ", "SỐ LƯỢNG"],
                widths: list[float] | None = None, rows_per_column: int = 40) -> dict:
    """Bảng thống kê. Dài hơn rows_per_column thì tự tách sang bảng kế bên. widths: mm trên giấy."""
    ws = widths or [max(14, len(h) * 2.6 + 6, *(len(str(r[i])) * 1.6 + 5 for r in rows if i < len(r))) for i, h in enumerate(headers)]
    if any(len(r) != len(headers) for r in rows) or len(ws) != len(headers):
        raise ToolError(f"Mỗi dòng (và widths) phải có đúng {len(headers)} cột")

    def fn(part):
        def draw(p):
            S = p.S; W = sum(ws) * S; r = 7 * S; top = 24 * S; y0 = -len(part) * r
            p.rect(0, y0, W, top); p.text(title, (W / 2, top - 6 * S), 4.5, "MIDDLE_CENTER")
            p.line([(0, 12 * S), (W, 12 * S)]); x = 0
            for j in range(len(part)):
                p.line([(0, -j * r), (W, -j * r)])
            for i, w in enumerate(ws):
                if i: p.line([(x, 12 * S), (x, y0)])
                p.text(headers[i], (x + w * S / 2, 6 * S), 3, "MIDDLE_CENTER")
                for j, row in enumerate(part):
                    p.text(str(row[i]), (x + w * S / 2, -(j + .5) * r), 2.5, "MIDDLE_CENTER")
                x += w * S
        return draw
    n = max(1, rows_per_column)
    return result([place("table", fn(rows[i:i + n])) for i in range(0, max(1, len(rows)), n)])


NOTES = ["1. GHI CHÚ VÀ CẤU TẠO CHUNG XEM BẢN VẼ KC-...", "2. Lt = CAO ĐỘ SÀN + 50 + H", "3. CHIỀU CAO CỬA H XEM BẢN VẼ KIẾN TRÚC",
         "4. KHI THI CÔNG CẦN ĐỐI CHIẾU BẢN VẼ KIẾN TRÚC ĐỂ", "    XÁC ĐỊNH CHÍNH XÁC VỊ TRÍ, CAO ĐỘ CỦA LANH TÔ"]

ST.new(25, "A1")

if __name__ == "__main__":
    mcp.run()
