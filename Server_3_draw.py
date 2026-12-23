import pandas as pd
from mcp.server.mcpserver import MCPServer

import Server_1_pencil as draw
from Server_1_pencil import rectangle, line, circle, dimension, text

draw.SCALE = 20

mcp = MCPServer("thientran_is_drawing_lanh_to")

cols = ["Name", "l_lt", "b_lt", "h_lt", "h_goi", "a_bv", "n_thepdoc", "d_thepdoc",
        "n_theptren", "d_theptren", "n_thepdai", "d_thepdai"]

def read_file(path):
    df = pd.read_csv(path) if path.lower().endswith(".csv") else pd.read_excel(path, sheet_name="Calcul")
    missing = set(cols) - set(df.columns)
    if missing:
        raise ValueError(f"Missing: {missing}")
    if df[cols].isna().any().any():
        raise ValueError("Blank")
    return df.to_dict("records")


def draw_lanhto(s, x, y):
    L, b, h = s["l_lt"]*1000 + 2 * s["h_goi"], s["b_lt"], s["h_lt"]
    c = s["a_bv"]
    xs = x + L + 1000
    beam, bar, dim, txt = "CDC.08.BEAM", "CDC.11.REBAR", "CDC.02.DIM", "CDC.06.TEXT"

    rectangle([x, y], [x + L, y + h], beam)         #lanh to mat cat 1 xy
    rectangle([xs, y], [xs + b, y + h], beam)       #lanh to mat cat 2 yz
    rectangle([xs + c, y + c], [xs + b - c, y + h - c], bar)    #thep dai
    
    a_thepdai = (L - 2*c) / (s["n_thepdai"] - 1)
    for i in range(int(s["n_thepdai"])):
        xd = x + c + i * a_thepdai
        line([xd, y + c], [xd, y + h - c], bar)
    
    for n, d, top in [(s["n_thepdoc"], s["d_thepdoc"], False), (s["n_theptren"], s["d_theptren"], True)]:
        yb = y + h - c if top else y + c
        line([x + c, yb], [x + L - c, yb], bar)
        for i in range(int(n)):
            if top:
                circle([xs + c + d/2 + i * (b - 2*c - d) / (n - 1), (y + h - c - d/2)] , d/2, bar)        
            else:
                circle([xs + c + d/2 + i * (b - 2*c - d) / (n - 1), (y + c + d/2)] , d/2, bar)
                
    dimension([x, y], [x + L, y], -200, dim)
    dimension([xs, y], [xs + b, y], -200, dim)
    dimension([xs, y], [xs, y + h], 200, dim)
    text(f'{s["Name"]}: {int(s["n_thepdoc"])}Ø{int(s["d_thepdoc"])} dưới, '
         f'{int(s["n_theptren"])}Ø{int(s["d_theptren"])} trên, đai Ø{int(s["d_thepdai"])}a{round(a_thepdai)}',
         [x, y + h + 200], layer=txt)

@mcp.tool()
def export_lintels(data_path: str, dxf_path: str = "lanhto.dxf") -> str:
    """Đọc bảng lanh tô từ Excel và xuất bản vẽ DXF."""
    rows = read_file(data_path)
    draw.new_drawing()
    y = 0
    for s in rows:
        draw_lanhto(s, 0, y)
        y -= s["h_lt"] + 1000
    return draw.save(dxf_path)

if __name__ == "__main__":
    mcp.run()