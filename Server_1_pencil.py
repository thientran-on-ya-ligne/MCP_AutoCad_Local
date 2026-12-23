import math
import ezdxf
from ezdxf.path import make_path
from ezdxf.math import Matrix44, Vec3, offset_vertices_2d
from mcp.server.mcpserver import MCPServer

SCALE = 20
TEXT_H = 2.5 * SCALE
LAYERS = {
    "CDC.01.AXIS": (160, "CENTER2", 13),
    "CDC.02.DIM": (1, "Continuous", 18),
    "CDC.03.BORDER": (3, "Continuous", 18),
    "CDC.06.TEXT": (2, "Continuous", 18),
    "CDC.08.BEAM":  (40, "Continuous", 18),
    "CDC.09.COLUMN": (7, "Continuous", 18),
    "CDC.10.HATCH": (165, "Continuous", 9),
    "CDC.11.REBAR": (4, "Continuous", 18),
    # "CUA": (4, "Continuous", 25),
    # "NOI_THAT": (8, "Continuous", 18),
    # "KHUAT": (8, "HIDDEN", 18),
}

VN_STYLE = "VN_ARIAL"
VN_FONT = "arial.ttf"

mcp = MCPServer("thientran_is_creating_pencil", instructions=f"Đơn vị mm, tỷ lệ 1:{SCALE}. Layer hợp lệ: 0, {', '.join(LAYERS)}")


def new_doc():
    d = ezdxf.new("R2010", setup=True)
    d.units = ezdxf.units.MM
    d.header["$LTSCALE"] = SCALE
    for name, (color, linetype, lineweight) in LAYERS.items():
        d.layers.add(name, color=color, linetype=linetype, lineweight=lineweight)
    ds = d.dimstyles.duplicate_entry("EZDXF", "TK")
    d.styles.new(VN_STYLE, dxfattribs={"font": VN_FONT})
    ds.dxf.dimtxsty = VN_STYLE       # chữ kích thước dùng Arial
    ds.dxf.dimscale = 1              # các số bên dưới đã nhân SCALE
    ds.dxf.dimtxt = 2.5 * SCALE      # chiều cao chữ số
    ds.dxf.dimasz = 2.5 * SCALE      # chiều dài mũi tên
    ds.dxf.dimtsz = 0                # dùng mũi tên, không dùng gạch chéo
    ds.set_arrows("", "", "")        # mũi tên đặc mặc định
    ds.dxf.dimexe = 1.25 * SCALE
    ds.dxf.dimexo = 1 * SCALE
    ds.dxf.dimgap = 0.8 * SCALE
    ds.dxf.dimtad = 1
    ds.dxf.dimdec = 0
    ds.dxf.dimlfac = 1
    return d


doc = new_doc()
msp = doc.modelspace()


def attr(layer):
    if layer not in doc.layers:
        raise ValueError(f"Layer hợp lệ: 0, {', '.join(LAYERS)}")
    return {"layer": layer}


def get(handle):
    return doc.entitydb[handle]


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
def new_drawing() -> str:
    """Xóa bản vẽ hiện tại, tạo bản vẽ trống."""
    global doc, msp
    doc = new_doc()
    msp = doc.modelspace()
    return "ok"


@mcp.tool()
def save(path: str = "drawing.dxf") -> str:
    doc.saveas(path)
    return path


# ---------- Đối tượng vẽ ----------

@mcp.tool()
def line(start: list[float], end: list[float], layer: str = "0") -> str:
    return msp.add_line(start, end, dxfattribs=attr(layer)).dxf.handle


@mcp.tool()
def polyline(points: list[list[float]], closed: bool = False, layer: str = "0") -> str:
    return msp.add_lwpolyline(points, close=closed, dxfattribs=attr(layer)).dxf.handle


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
    """Tô vùng kín. pattern: SOLID, ANSI31 (gạch chéo), ANSI37 (lưới)..."""
    h = msp.add_hatch(dxfattribs=attr(layer))
    if pattern == "SOLID":
        h.set_solid_fill()
    else:
        h.set_pattern_fill(pattern, scale=scale)
    h.paths.add_polyline_path(points, is_closed=True)
    return h.dxf.handle

@mcp.tool()
def text(content: str, position: list[float], height: float = TEXT_H, rotation: float = 0, layer: str = "CDC.06.TEXT") -> str:
    """Ghi chữ (hỗ trợ tiếng Việt Unicode) tại position."""
    t = msp.add_mtext(content, dxfattribs={
        **attr(layer),
        "style": vn_style(),
        "char_height": height,
        "rotation": rotation,
    })
    t.set_location(position)
    return t.dxf.handle


@mcp.tool()
def dimension(p1: list[float], p2: list[float], offset: float = 10 * SCALE, layer: str = "CDC.02.DIM") -> str:
    """Ghi kích thước giữa p1 và p2; offset là khoảng cách đường kích thước tới đối tượng."""
    d = msp.add_aligned_dim(
        p1, p2,
        distance=offset,
        text="<>",                 # "<>" = tự điền giá trị đo được
        dimstyle="TK",
        dxfattribs=attr(layer),
    )
    d.render()
    return d.dimension.dxf.handle

@mcp.tool()
def leader(points: list[list[float]], note: str, height: float = TEXT_H, layer: str = "CDC.06.TEXT") -> str:
    """Mũi tên chú thích: points[0] là đầu mũi tên, điểm cuối đặt text."""
    ld = msp.add_leader(points, dimstyle="TK", dxfattribs=attr(layer))
    t = msp.add_mtext(note, dxfattribs={**attr(layer), "char_height": height})
    t.set_location(points[-1])
    return ld.dxf.handle


# ---------- Block ----------

@mcp.tool()
def define_block(name: str, entities: list[dict]) -> str:
    """entities: [{"type":"line","start":[0,0],"end":[1,0]}, {"type":"circle","center":[0,0],"radius":1},
    {"type":"arc","center":[0,0],"radius":1,"start":0,"end":90}, {"type":"polyline","points":[[0,0],[1,1]],"closed":false}]"""
    b = doc.blocks.new(name)
    for e in entities:
        t = e["type"]
        if t == "line":
            b.add_line(e["start"], e["end"])
        elif t == "circle":
            b.add_circle(e["center"], e["radius"])
        elif t == "arc":
            b.add_arc(e["center"], e["radius"], e["start"], e["end"])
        elif t == "polyline":
            b.add_lwpolyline(e["points"], close=e.get("closed", False))
    return name


@mcp.tool()
def insert_block(name: str, position: list[float], scale: float = 1, rotation: float = 0, layer: str = "0") -> str:
    ref = msp.add_blockref(name, position, dxfattribs={**attr(layer), "xscale": scale, "yscale": scale, "rotation": rotation})
    return ref.dxf.handle


# ---------- Chỉnh sửa (thao tác theo handle trả về từ các tool vẽ) ----------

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


if __name__ == "__main__":
    mcp.run()