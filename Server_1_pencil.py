import inspect
import math
import ezdxf
from ezdxf.path import make_path
from ezdxf.math import Matrix44, Vec3, offset_vertices_2d
from ezdxf.enums import TextEntityAlignment
from mcp.server.mcpserver import MCPServer
from mcp.server import CacheHint
try:
    import Live_view
except ModuleNotFoundError as e:        # thiếu Live_view.py thì vẫn vẽ được, chỉ không có xem trực tiếp
    if e.name != "Live_view":
        raise
    Live_view = None

SCALE = 20
TEXT_H = 2.5 * SCALE
LAYERS = {
    "CDC.01.AXIS": (160, "CENTER2", 13),
    "CDC.02.DIM": (1, "Continuous", 13),
    "CDC.03.BORDER": (3, "Continuous", 18),
    "CDC.04.HIDDEN": (8, "DASHED", 13),
    "CDC.05.STEEL": (4, "Continuous", 18),
    "CDC.06.TEXT": (2, "Continuous", 18),
    "CDC.08.BEAM":  (40, "Continuous", 18),
    "CDC.09.COLUMN": (4, "Continuous", 18),
    "CDC.10.HATCH": (165, "Continuous", 9),
    "CDC.11.NOTE": (8, "Continuous", 13),
}

VN_STYLE = "VN_ARIAL"
VN_FONT = "arial.ttf"

# System prompt và prompt caching, hệ thống tools và tối ưu token
mcp = MCPServer("thientran_is_creating_pencil", instructions=f"Đơn vị mm, tỷ lệ mặc định 1:{SCALE}. Layer hợp lệ: 0, {', '.join(LAYERS)}.\n"
                "Chỉ vẽ bằng tool của server này. Nếu tool không làm được yêu cầu, hãy dừng lại, nói rõ thiếu gì và hỏi người dùng.\n"
                "Tất cả text trong khung vẽ PHẢI cùng scale"
                "Chỉ dùng script ngoài khi người dùng đồng ý, theo thứ tự: "
                "save -> sửa bản sao của file -> open_drawing bản sao đó -> vẽ tiếp.",
                cache_hints={"tools/list": CacheHint(ttl_ms=3_600_000, scope="public")})

if Live_view:
    Live_view.attach(mcp, lambda: doc)
def new_doc(scale: float = SCALE):
    d = ezdxf.new("R2010", setup=True)
    d.units = ezdxf.units.MM
    d.header["$LTSCALE"] = scale * 0.5
    return add_standards(d, scale)


def add_detail_styles(d, scale):
    if "LT" not in d.styles:
        d.styles.add("LT", font=VN_FONT).dxf.width = 0.7
    if "LT" not in d.dimstyles:
        ds = d.dimstyles.add("LT")
        for k, v in dict(dimscale=scale, dimtxt=2.5, dimasz=1, dimexe=1, dimdle=1, dimexo=0, dimgap=0.8, dimtad=1,
                         dimtih=0, dimtoh=0, dimtix=1, dimtofl=1, dimdec=0, dimzin=8, dimrnd=1, dimfxlon=1,
                         dimfxl=5, dimclrd=1, dimclre=1, dimclrt=2, dimtxsty="LT", dimblk="ARCHTICK").items():
            ds.set_dxf_attrib(k, v)


def add_standards(d, scale: float = SCALE):
    """Thêm layer, kiểu chữ, kiểu kích thước còn thiếu; cái đã có thì giữ nguyên."""
    for name, (color, linetype, lineweight) in LAYERS.items():
        if name not in d.layers:
            d.layers.add(name, color=color, lineweight=lineweight,
                         linetype=linetype if linetype in d.linetypes else "Continuous")
    if VN_STYLE not in d.styles:
        d.styles.new(VN_STYLE, dxfattribs={"font": VN_FONT})
    add_detail_styles(d, scale)
    if "TK" in d.dimstyles:
        return d
    ds = d.dimstyles.duplicate_entry("EZDXF", "TK") if "EZDXF" in d.dimstyles else d.dimstyles.new("TK")
    ds.dxf.dimtxsty = VN_STYLE       # chữ kích thước dùng Arial
    ds.dxf.dimscale = 1              # các số bên dưới đã nhân SCALE
    ds.dxf.dimtxt = 2.5 * scale      # chiều cao chữ số
    ds.dxf.dimasz = 2.5 * scale      # chiều dài mũi tên
    ds.dxf.dimtsz = 0                # dùng mũi tên, không dùng gạch chéo
    ds.set_arrows("", "", "")        # mũi tên đặc mặc định
    ds.dxf.dimexe = 1.25 * scale
    ds.dxf.dimexo = 1 * scale
    ds.dxf.dimgap = 0.8 * scale
    ds.dxf.dimtad = 1
    ds.dxf.dimdec = 0
    ds.dxf.dimlfac = 1
    return d
doc = new_doc()
msp = doc.modelspace()


def use(d):
    """Chuyển bút vẽ sang bản vẽ d (server khác import file này sẽ gọi)."""
    global doc, msp
    doc, msp = d, d.modelspace()


def attr(layer):
    if layer not in doc.layers:
        raise ValueError(f"Layer hợp lệ: {', '.join(l.dxf.name for l in doc.layers)}")
    return {"layer": layer}


def get(handle):
    e = doc.entitydb.get(handle)
    if e is None or not e.is_alive:
        raise ValueError(f"Handle '{handle}' không tồn tại hoặc đã bị xóa")
    return e


def cur_scale():
    """Tỷ lệ của bản vẽ hiện tại, suy ra từ cỡ chữ kiểu TK (2.5 mm trên giấy)."""
    if "TK" not in doc.dimstyles:
        return SCALE
    ds = doc.dimstyles.get("TK").dxf
    return ds.dimtxt * (ds.dimscale or 1) / 2.5


def cross(p, q):
    return p.x * q.y - p.y * q.x


def segments(e):
    pts = list(make_path(e).flattening(1))
    return list(zip(pts, pts[1:]))


def hit(a, b, c, d):
    r, s = b - a, d - c
    k = cross(r, s)
    if abs(k) < 1e-9:
        return None
    u = cross(c - a, r) / k
    return cross(c - a, s) / k if -1e-9 <= u <= 1 + 1e-9 else None


def params(a, b, boundary):
    ts = [hit(a, b, c, d) for c, d in segments(boundary)]
    return [t for t in ts if t is not None]


def vn_style() -> str:
    """Tạo kiểu chữ tiếng Việt nếu bản vẽ chưa có."""
    styles = msp.doc.styles
    if VN_STYLE not in styles:
        styles.new(VN_STYLE, dxfattribs={"font": VN_FONT})
    return VN_STYLE

# ---------- Layer / file ----------

@mcp.tool()
def new_drawing(scale: float = SCALE) -> str:
    """Xóa bản vẽ hiện tại, tạo bản vẽ trống. scale: mẫu số tỷ lệ, vd 25."""
    use(new_doc(scale))
    return "ok"


@mcp.tool()
def open_drawing(path: str, scale: float = SCALE) -> str:
    """Mở file DXF có sẵn (vd do server detailing lưu) để vẽ thêm. Bản vẽ hiện tại bị thay thế.
    scale: chỉ dùng khi file chưa có kiểu kích thước TK."""
    use(add_standards(ezdxf.readfile(path), scale))
    return f"{path}: {len(msp)} đối tượng"


@mcp.tool()
def save(path: str = "drawing.dxf") -> str:
    doc.saveas(path)
    return path


# ---------- Đối tượng vẽ ----------

@mcp.tool()
def line(start: list[float], end: list[float], layer: str = "0") -> str:
    return msp.add_line(start, end, dxfattribs=attr(layer)).dxf.handle


@mcp.tool()
def polyline(points: list[list[float]], closed: bool = False, layer: str = "0", width: float = 0) -> str:
    """Điểm [x, y] hoặc [x, y, bulge]; bulge = tan(góc cung / 4), 1 = nửa đường tròn. width: bề dày nét."""
    pts = [(p[0], p[1], p[2] if len(p) > 2 else 0) for p in points]
    return msp.add_lwpolyline(pts, format="xyb", close=closed, dxfattribs={**attr(layer), "const_width": width}).dxf.handle


@mcp.tool()
def circle(center: list[float], radius: float, layer: str = "0") -> str:
    return msp.add_circle(center, radius, dxfattribs=attr(layer)).dxf.handle


@mcp.tool()
def arc(center: list[float], radius: float, start_angle: float, end_angle: float, layer: str = "0") -> str:
    """Góc tính bằng độ, ngược chiều kim đồng hồ."""
    return msp.add_arc(center, radius, start_angle, end_angle, dxfattribs=attr(layer)).dxf.handle


@mcp.tool()
def rectangle(corner1: list[float], corner2: list[float], layer: str = "0") -> str:
    (x1, y1), (x2, y2) = corner1, corner2
    pts = [(x1, y1), (x2, y1), (x2, y2), (x1, y2)]
    return msp.add_lwpolyline(pts, close=True, dxfattribs=attr(layer)).dxf.handle


@mcp.tool()
def ellipse(center: list[float], major_axis: list[float], ratio: float = 0.5, layer: str = "0") -> str:
    """major_axis: vector trục dài từ tâm; ratio = trục ngắn / trục dài."""
    return msp.add_ellipse(center, major_axis, ratio, dxfattribs=attr(layer)).dxf.handle


@mcp.tool()
def polygon(center: list[float], radius: float, sides: int, layer: str = "0") -> str:
    cx, cy = center
    pts = [(cx + radius * math.cos(2 * math.pi * i / sides),
            cy + radius * math.sin(2 * math.pi * i / sides)) for i in range(sides)]
    return msp.add_lwpolyline(pts, close=True, dxfattribs=attr(layer)).dxf.handle


# ---------- Ký hiệu, chú thích ----------

@mcp.tool()
def hatch(points: list[list[float]], pattern: str = "ANSI31", scale: float = SCALE, layer: str = "CDC.10.HATCH") -> str:
    """ Mở file DXF có sẵn (vd do server detailing lưu) để vẽ thêm. Bản vẽ hiện tại bị thay thế
        Tô vùng kín. pattern: SOLID, ANSI31 (gạch chéo), ANSI37 (lưới)..."""
    h = msp.add_hatch(dxfattribs=attr(layer))
    if pattern == "SOLID":
        h.set_solid_fill(color=256)
    else:
        h.set_pattern_fill(pattern, color=256, scale=cur_scale() if scale is None else scale)
    h.paths.add_polyline_path(points, is_closed=True)
    return h.dxf.handle


@mcp.tool()
def dimension(p1: list[float], p2: list[float], offset: float | None = None, layer: str = "CDC.02.DIM") -> str:
    """Ghi kích thước giữa p1 và p2; offset là khoảng cách đường kích thước tới đối tượng."""
    d = msp.add_aligned_dim(
        p1, p2,
        distance= 10 * cur_scale() if offset is None else offset,
        text="<>",                 # "<>" = tự điền giá trị đo được
        dimstyle="TK",
        dxfattribs=attr(layer),
    )
    d.render()
    return d.dimension.dxf.handle

@mcp.tool()
def linear_dimension(p1: list[float], p2: list[float], base: list[float], vertical: bool = False, label: str = "<>",
                     text_outside: bool = False, dimstyle: str = "TK", layer: str = "CDC.02.DIM") -> str:
    """Kích thước ngang/đứng, đường kích thước đi qua base. label: ghi đè số đo. text_outside: đẩy chữ ra ngoài khi đoạn ngắn."""
    d = msp.add_linear_dim(base=base, p1=p1, p2=p2, angle=90 if vertical else 0, text=label, dimstyle=dimstyle,
                           override={"dimtad": 1, "dimtmove": 2} if text_outside else {}, dxfattribs=attr(layer))
    d.render()
    return d.dimension.dxf.handle


def text_h():
    return 2.5 * cur_scale()


@mcp.tool()
def text(content: str, position: list[float], rotation: float = 0, layer: str = "CDC.06.TEXT") -> str:
    """Ghi chữ tại position. Chiều cao chữ tự lấy theo tỷ lệ bản vẽ."""
    t = msp.add_mtext(content, dxfattribs={**attr(layer), "style": vn_style(), "width": 0.75,
                                           "char_height": text_h(), "rotation": rotation})
    t.set_location(position)
    return t.dxf.handle


def text_line(content, position, height, rotation, align, width, style, layer):
    t = msp.add_text(content, height=height, rotation=rotation,
                     dxfattribs={**attr(layer), "style": style, "width": width})
    t.set_placement(position, align=TextEntityAlignment[align])
    return t.dxf.handle


@mcp.tool()
def leader(points: list[list[float]], note: str, layer: str = "CDC.06.TEXT") -> str:
    """Mũi tên chú thích: points[0] là đầu mũi tên, điểm cuối đặt chữ. Chiều cao chữ tự lấy theo tỷ lệ bản vẽ."""
    ld = msp.add_leader(points, dimstyle="TK", dxfattribs=attr(layer))
    text(note, points[-1], layer=layer)
    return ld.dxf.handle


# ---------- Vẽ thép ----------
def bar_end(p, u, n, leg, r, angle):
    if leg <= 0:
        return [p]
    a = math.radians(angle)
    t = p - u * r
    e = t + n * r + (u * math.sin(a) - n * math.cos(a)) * r
    tip = e + (u * math.cos(a) + n * math.sin(a)) * leg
    return [t, e, tip] if r else [p, tip]


def bent_bar(p1, p2, leg1, leg2, r, angle, side, layer):
    a, b = Vec3(p1), Vec3(p2)
    if r < 0 or (b - a).magnitude <= 2 * r:
        raise ValueError("Cần r >= 0 và khoảng cách p1-p2 > 2r")
    u = (b - a).normalize()
    n = Vec3(-u.y, u.x) * side
    start, end = bar_end(a, -u, n, leg1, r, angle)[::-1], bar_end(b, u, n, leg2, r, angle)
    k = side * math.tan(math.radians(angle) / 4)
    pts = [[v.x, v.y, 0] for v in start + end]
    if len(start) == 3:
        pts[1][2] = k
    if len(end) == 3:
        pts[len(start)][2] = k
    return polyline(pts, layer=layer)


@mcp.tool()
def hook_bar(p1: list[float], p2: list[float], leg: float, r: float, angle: float = 180, flip: bool = False,
             layer: str = "CDC.05.STEEL") -> str:
    """Thép móc hai đầu. p1, p2: hai mép ngoài của thanh (tim thép). leg: đoạn thẳng sau móc.
    r: bán kính uốn tới tim thép. angle: 90, 135 hoặc 180. Móc nằm bên trái hướng p1->p2, flip: đổi bên."""
    if angle not in (90, 135, 180) or r <= 0 or leg <= 0:
        raise ValueError("angle phải là 90, 135 hoặc 180; r và leg phải > 0")
    return bent_bar(p1, p2, leg, leg, r, angle, -1 if flip else 1, layer)


@mcp.tool()
def top_bar(p1: list[float], p2: list[float], leg1: float, leg2: float, r: float = 0,
            layer: str = "CDC.05.STEEL") -> str:
    """Thép mũ, hai chân bẻ 90 độ xuống dưới. p1, p2: hai đầu thanh (tim thép).
    leg1, leg2: chiều cao chân tại p1, p2 tính từ tim thanh; 0 = không bẻ. r: bán kính uốn, 0 = góc vuông."""
    if min(leg1, leg2) < 0 or any(0 < x <= r for x in (leg1, leg2)):
        raise ValueError("leg phải bằng 0 hoặc lớn hơn r")
    return bent_bar(p1, p2, max(leg1 - r, 0), max(leg2 - r, 0), r, 90, -1 if p2[0] >= p1[0] else 1, layer)

@mcp.tool()
def slab_rebar(corner1: list[float], corner2: list[float], wall: float, d_bot: float, a_bot: float,
               d_top: float, a_top: float, cover: float = 25, hook: float = 50) -> list[str]:
    """Thép sàn 2 phương trên MẶT BẰNG: lớp dưới thép móc, lớp trên thép mũ, tự neo 40d (tính cả đoạn móc) vào tường, tự ghi Ø và bước.
    corner1, corner2: hai góc trong của ô sàn. wall: bề dày tường. d_*: đường kính, a_*: bước thép.
    cover: từ mép ngoài tường tới tim thép. hook: đoạn thẳng tối thiểu sau móc."""
    (x1, x2), (y1, y2) = sorted((corner1[0], corner2[0])), sorted((corner1[1], corner2[1]))
    if wall <= cover:
        raise ValueError("Cần wall > cover")
    out = []
    for d, a, k, top in ((d_bot, a_bot, 1 / 3, False), (d_top, a_top, 2 / 3, True)):
        h = min(40 * d, wall - cover)
        leg = 40 * d - h
        x, y, t = x1 + (x2 - x1) * k, y1 + (y2 - y1) * k, 1.5 * text_h()
        for p1, p2, pos, rot in (([x1 - h, y], [x2 + h, y], [(x1 + x2) / 2, y + t], 0),
                                 ([x, y1 - h], [x, y2 + h], [x - t, (y1 + y2) / 2], 90)):
            out += [top_bar(p1, p2, leg, leg) if top else hook_bar(p1, p2, max(leg, hook), 2.5 * d),
                    text(f"Ø{d:g}a{a:g}", pos, rot)]
    return out

# ---------- Block ----------

@mcp.tool()
def define_block(name: str, entities: list[dict]) -> str:
    """entities: [{"type":"line","start":[0,0],"end":[1,0]}, {"type":"circle","center":[0,0],"radius":1},
    {"type":"arc","center":[0,0],"radius":1,"start":0,"end":90}, {"type":"polyline","points":[[0,0],[1,1]],"closed":false}]"""
    b = doc.blocks.new(name)
    try:
        for e in entities:
            t = e["type"]
            if t == "line":
                b.add_line(e["start"], e["end"])
            elif t == "circle":
                b.add_circle(e["center"], e["radius"])
            elif t == "arc":
                b.add_arc(e["center"], e["radius"], e["start"], e["end"])
            elif t == "polyline":
                b.add_lwpolyline(e["points"], format="xyb", close=e.get("closed", False))
            else:
                raise ValueError(f"type '{t}' không có. Hợp lệ: line, circle, arc, polyline")
    except Exception as err:
        doc.blocks.delete_block(name, safe=False)
        raise ValueError(f"Block '{name}' chưa được tạo: {err}")
    return name


@mcp.tool()
def insert_block(name: str, position: list[float], scale: float = 1, rotation: float = 0, layer: str = "0") -> str:
    if name not in doc.blocks:
        raise ValueError(f"Block '{name}' chưa có, hãy gọi define_block trước")
    ref = msp.add_blockref(name, position, dxfattribs={**attr(layer), "xscale": scale, "yscale": scale, "rotation": rotation})
    return ref.dxf.handle


# ---------- Tools chỉnh sửa ----------

@mcp.tool()
def move(handle: str, dx: float, dy: float) -> str:
    get(handle).translate(dx, dy, 0)
    return handle


@mcp.tool()
def copy(handle: str, dx: float, dy: float) -> str:
    e = get(handle).copy()
    msp.add_entity(e)
    e.translate(dx, dy, 0)
    return e.dxf.handle


@mcp.tool()
def rotate(handle: str, angle: float, center: list[float] = [0, 0]) -> str:
    cx, cy = center
    m = Matrix44.chain(Matrix44.translate(-cx, -cy, 0), Matrix44.z_rotate(math.radians(angle)), Matrix44.translate(cx, cy, 0))
    get(handle).transform(m)
    return handle


@mcp.tool()
def mirror(handle: str, axis_p1: list[float], axis_p2: list[float], keep_original: bool = True) -> str:
    """Đối xứng qua trục đi qua axis_p1, axis_p2."""
    e = get(handle)
    if e.dxftype() == "DIMENSION":
        raise ValueError("Không mirror được kích thước. Hãy mirror hình rồi ghi kích thước lại")
    if keep_original:
        e = e.copy()
        msp.add_entity(e)
    a, b = Vec3(axis_p1), Vec3(axis_p2)
    ang = (b - a).angle
    m = Matrix44.chain(Matrix44.translate(-a.x, -a.y, 0), Matrix44.z_rotate(-ang),
                       Matrix44.scale(1, -1, 1), Matrix44.z_rotate(ang), Matrix44.translate(a.x, a.y, 0))
    e.transform(m)
    return e.dxf.handle


@mcp.tool()
def array(handle: str, rows: int, cols: int, row_gap: float, col_gap: float) -> list[str]:
    out = []
    for r in range(rows):
        for c in range(cols):
            if r or c:
                out.append(copy(handle, c * col_gap, r * row_gap))
    return out


@mcp.tool()
def offset(handle: str, distance: float) -> str:
    """Tạo nét song song cho line / polyline. Đổi dấu distance để đổi phía."""
    e = get(handle)
    if e.dxftype() == "LINE":
        pts, closed = [e.dxf.start, e.dxf.end], False
    else:
        pts, closed = [Vec3(p[0], p[1]) for p in e.get_points()], e.closed
    new = [(v.x, v.y) for v in offset_vertices_2d(pts, distance, closed)]
    return msp.add_lwpolyline(new, close=closed, dxfattribs={"layer": e.dxf.layer}).dxf.handle


@mcp.tool()
def trim(handle: str, boundary: str, pick: list[float]) -> str:
    """Cắt line `handle` tại giao điểm với `boundary` (line/polyline). Phần chứa điểm `pick` bị bỏ."""
    e = get(handle)
    a, b = e.dxf.start, e.dxf.end
    r = b - a
    ts = [t for t in params(a, b, get(boundary)) if 0 < t < 1]
    tp = (Vec3(pick) - a).dot(r) / r.dot(r)
    lo = max((t for t in ts if t < tp), default=None)
    hi = min((t for t in ts if t > tp), default=None)
    if lo is None and hi is None:
        return "no intersection"
    if lo is not None:
        if hi is not None:
            msp.add_line(a + r * hi, b, dxfattribs=attr(e.dxf.layer))
        e.dxf.end = a + r * lo
    else:
        e.dxf.start = a + r * hi
    return handle


@mcp.tool()
def extend(handle: str, boundary: str, pick: list[float]) -> str:
    """Kéo dài đầu line `handle` gần điểm `pick` tới `boundary` (line/polyline)."""
    e = get(handle)
    a, b = e.dxf.start, e.dxf.end
    r = b - a
    far = (Vec3(pick) - a).dot(r) / r.dot(r) > 0.5
    ts = [t for t in params(a, b, get(boundary)) if (t > 1 if far else t < 0)]
    if not ts:
        return "no intersection"
    if far:
        e.dxf.end = a + r * min(ts)
    else:
        e.dxf.start = a + r * max(ts)
    return handle


@mcp.tool()
def delete(handle: str) -> str:
    msp.delete_entity(get(handle))
    return "deleted"

OPS = {f.__name__: f for f in (line, polyline, circle, arc, rectangle, ellipse, polygon, hatch, text,
                               dimension, linear_dimension, leader, insert_block, hook_bar, top_bar)}

REQUIRED_POINTS = ("start", "end", "center", "corner1", "corner2", "position", "p1", "p2", "base")


def shift(kw, dx, dy):
    """Dời mọi tọa độ trong tham số của một lệnh."""
    mv = lambda p: [p[0] + dx, p[1] + dy, *p[2:]]
    return {k: mv(v) if k in REQUIRED_POINTS else [mv(p) for p in v] if k == "points" else v for k, v in kw.items()}


def run_ops(ops: list[dict], layer: str = "") -> dict:
    """Kiểm tra HẾT rồi mới vẽ; lỗi giữa chừng thì xóa phần đã vẽ. Trả về mọi handle và handle theo id."""
    jobs = []
    for i, raw in enumerate(ops):
        kw = dict(raw)
        name, tag, rep = kw.pop("op", None), kw.pop("id", None), kw.pop("repeat", None)
        if name not in OPS:
            raise ValueError(f"Lệnh {i}: op '{name}' không có. Hợp lệ: {', '.join(OPS)}")
        if layer and "layer" not in kw:
            kw["layer"] = layer
        try:
            inspect.signature(OPS[name]).bind(**kw)
            if "layer" in kw:
                attr(kw["layer"])
            n, dx, dy = rep or (1, 0, 0)
            if not 1 <= n <= 5000:
                raise ValueError("repeat phải có 1 đến 5000 lần")
            jobs += [(i, tag, OPS[name], shift(kw, k * dx, k * dy) if k else kw) for k in range(int(n))]
        except (TypeError, ValueError, IndexError) as e:
            raise ValueError(f"Lệnh {i} ({name}): {e}")
    before, handles, ids = len(msp), [], {}
    try:
        for i, tag, fn, kw in jobs:
            h = fn(**kw)
            handles.append(h)
            if tag:
                ids.setdefault(tag, []).append(h)
    except Exception as e:
        for ent in list(msp)[before:]:
            msp.delete_entity(ent)
        raise ValueError(f"Lệnh {i}: {e}. Đã hủy cả lô, bản vẽ không đổi")
    return {"handles": handles, "ids": ids}


@mcp.tool()
def draw_batch(ops: list[dict], layer: str = "") -> dict:
    """Vẽ nhiều nét trong MỘT lần gọi. Luôn dùng tool này khi có từ 2 nét trở lên.
    Mỗi lệnh: {"op": tên tool vẽ, ...tham số của tool đó}. layer: dùng chung cho lệnh không ghi layer.
    Thêm "repeat": [số lần, dx, dy] để rải đều (đai, chấm thép); "id": "tên" để nhận lại handle mà sửa sau.
    Vd [{"op": "hook_bar", "p1": [0, 0], "p2": [600, 0], "leg": 80, "r": 30},
        {"op": "top_bar", "p1": [0, 600], "p2": [1200, 600], "leg1": 90, "leg2": 90}]"""
    r = run_ops(ops, layer)
    return {"so_net": len(r["handles"]), "ids": r["ids"]}


if __name__ == "__main__":
    mcp.run()