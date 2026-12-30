"""Nhap library va module"""
import json
import math
import threading
import webbrowser
from datetime import date
from functools import lru_cache
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pandas as pd
from mcp.server.mcpserver import MCPServer

mcp = MCPServer("thientran_is_selecting_lanh_to")

#%%
"""Duong dan"""
base = Path(__file__).resolve().parent
table_path = base / "Calcul_lanhto.xlsx"      # chi DOC bang vat lieu
output_path = base / "lanhto_kysu.xlsx"       # file ky su luu, dua cho Server 3

#%%
"""Lua chon cach tinh h0
False: h0 = h - a_bv - d_dai - d_doc/2   (a_bv la lop bao ve, giong cach Server 3 ve)
True : h0 = h - a_bv                     (giong Calcul_lanhto.xlsx)
"""
H0_THEO_EXCEL = False

#%%
"""Gia tri goi y khi mo form lan dau (ky su sua duoc het)"""
default_row = {
    "Name": "LT1", "l_lt": 2.4, "b_lt": 220, "h_lt": 200, "h_goi": 200, "a_bv": 25,
    "mac_bt": "B20", "mac_thep": "300V", "n_thepdoc": 2, "d_thepdoc": 12,
    "n_theptren": 2, "d_theptren": 10,
    "d_thepdai": 6, "a_thepdai": 150, "mac_thepdai": "240T",
    "b_tuong": 220, "h_tuong": 1.5, "gam_tuong": 18, "h_trat": 0.03, "gam_trat": 18,
    "gam_bt": 25, "cof_bt": 1.1, "cof_tuong": 1.1, "cof_trat": 1.3,
}
text_cols = ["Name", "mac_bt", "mac_thep", "mac_thepdai"]
int_cols = ["n_thepdoc", "d_thepdoc", "n_theptren", "d_theptren", "d_thepdai"]
zero_ok = ["h_tuong", "h_trat"]               # duoc phep bang 0


@lru_cache
def tables():
    """Doc bang be tong, thep, duong kinh tu Calcul_lanhto.xlsx."""
    bt = pd.read_excel(table_path, sheet_name="Mac_beton", index_col=0)
    thep = pd.read_excel(table_path, sheet_name="Mac_thep", index_col=0)
    phi = pd.read_excel(table_path, sheet_name="Phi_thep")["phi"].dropna().astype(int).tolist()
    return bt, thep, phi


#%%
"""Kiem tra du lieu nhap"""
def clean(raw: dict) -> dict:
    """Ep kieu, bao loi neu thieu hoac sai. Tinh n_thepdai tu buoc dai a_thepdai."""
    bt, thep, phi = tables()
    s = {}
    for k in default_row:
        v = raw.get(k)
        if v is None or str(v).strip() == "":
            raise ValueError(f"Thiếu {k}")
        if k in text_cols:
            s[k] = str(v).strip()
            continue
        try:
            v = float(v)
        except ValueError:
            raise ValueError(f"{k} phải là số")
        if not math.isfinite(v) or v < 0 or (v == 0 and k not in zero_ok):
            raise ValueError(f"{k} phải lớn hơn 0")
        if k in int_cols:
            if v != int(v):
                raise ValueError(f"{k} phải là số nguyên")
            v = int(v)
        s[k] = v

    if s["mac_bt"] not in bt.index:
        raise ValueError(f"Không có mác bê tông {s['mac_bt']}")
    for k in ("mac_thep", "mac_thepdai"):
        if s[k] not in thep.index:
            raise ValueError(f"Không có mác thép {s[k]}")
    for k in ("d_thepdoc", "d_theptren", "d_thepdai"):
        if s[k] not in phi:
            raise ValueError(f"Không có đường kính Ø{s[k]}")
    for k in ("n_thepdoc", "n_theptren"):
        if s[k] < 2:
            raise ValueError(f"{k} phải từ 2 thanh trở lên")     # Server 3 chia cho (n - 1)

    if s["h_lt"] <= 2*s["a_bv"] + 2*s["d_thepdai"] + s["d_thepdoc"] + s["d_theptren"]:
        raise ValueError("h_lt quá nhỏ, không đủ chỗ đặt thép")
    for n, d in (("n_thepdoc", "d_thepdoc"), ("n_theptren", "d_theptren")):
        if clear_gap(s, s[n], s[d]) <= 0:
            raise ValueError(f"b_lt quá nhỏ, không đủ chỗ cho {s[n]}Ø{s[d]}")

    """Server 3 nhan SO THANH dai, ky su nghi theo BUOC dai -> doi, lam tron len"""
    L_dai = s["l_lt"]*1000 + 2*s["h_goi"] - 2*s["a_bv"]
    if L_dai <= 0:
        raise ValueError("Chiều dài quá nhỏ so với lớp bảo vệ")
    s["n_thepdai"] = math.ceil(L_dai / s["a_thepdai"] - 1e-9) + 1
    return s


def clear_gap(s, n, d):
    """Khoang ho giua cac thanh trong 1 lop (mm)."""
    return (s["b_lt"] - 2*s["a_bv"] - 2*s["d_thepdai"] - n*d) / (n - 1)


#%%
"""Tinh toan kiem tra (cong thuc theo sheet Calcul_blackbox)"""
def check(s: dict) -> dict:
    """Chi bao dat / khong dat, KHONG doi lua chon cua ky su."""
    bt, thep, _ = tables()
    Rb, Rbt = bt.loc[s["mac_bt"], ["Rb", "Rbt"]]
    Rs, ar = thep.loc[s["mac_thep"], ["Rs", "ar"]]
    Rsw = thep.loc[s["mac_thepdai"], "Rsw"]
    l, b, h = s["l_lt"], s["b_lt"], s["h_lt"]
    l_tt = l + 2*s["h_goi"]/1000                                    # m

    """Tai trong (kN)"""
    P_lt = l_tt * b * h / 1e6 * s["gam_bt"] * s["cof_bt"]
    vom = s["h_tuong"] >= l/3                                       # hieu ung vom
    S_tuong = l * math.sqrt(3)/2 * l/2 if vom else s["h_tuong"] * l   # m2
    P_tuong = S_tuong * (s["b_tuong"]/1000 * s["gam_tuong"] * s["cof_tuong"]
                         + s["h_trat"] * s["gam_trat"] * s["cof_trat"])
    M = P_tuong*l_tt/6 + P_lt*l_tt/8 if vom else (P_tuong + P_lt)*l_tt/8     # kNm
    Q = (P_lt + P_tuong) / 2                                        # kN

    """Uon"""
    lech = 0 if H0_THEO_EXCEL else s["d_thepdai"] + s["d_thepdoc"]/2
    h0 = (h - s["a_bv"] - lech) / 1000                              # m
    am = M / (Rb * b * h0**2)
    As = s["n_thepdoc"] * math.pi * s["d_thepdoc"]**2 / 4           # mm2
    Att = None
    if am <= ar:
        esp = (1 + math.sqrt(1 - 2*am)) / 2
        Att = max(M / (Rs * 1000 * esp * h0) * 1e6, b*h0)           # b*h0 = 0.1% b.h0

    """Cat"""
    Q_nen = 0.3 * Rb * b * h0                                       # dai be tong chiu nen, nhu Excel
    a_dai = (l_tt*1000 - 2*s["a_bv"]) / (s["n_thepdai"] - 1)        # buoc dai that
    Q_bt = 0.5 * Rbt * b * h0                                       # rieng be tong
    qsw = Rsw * 2 * math.pi * s["d_thepdai"]**2 / 4 / a_dai         # dai 2 nhanh, N/mm
    Q_dai = qsw * h0 if qsw >= 0.25*Rbt*b else 0
    can_dai = Q > Q_bt

    """Danh gia"""
    loi = []
    if am > ar:
        loi.append(f"Bê tông không đủ: am {am:.3f} > aR {ar:.3f} → tăng h, b hoặc mác bê tông")
    elif As < Att:
        loi.append(f"Thiếu thép dưới: có {As:.0f} < cần {Att:.0f} mm²")
    if Q > Q_nen:
        loi.append(f"Bê tông bị ép vỡ do cắt: Q {Q:.1f} > {Q_nen:.1f} kN")
    if can_dai:
        if Q > Q_bt + Q_dai:
            loi.append(f"Thiếu thép đai: Q {Q:.1f} > {Q_bt + Q_dai:.1f} kN")
        a_max = min(0.5*h0*1000, 300)
        if a_dai > a_max:
            loi.append(f"Đai thưa: a{a_dai:.0f} > a{a_max:.0f} mm")
    for ten, n, d, ho_min in (("dưới", s["n_thepdoc"], s["d_thepdoc"], 25),
                              ("trên", s["n_theptren"], s["d_theptren"], 30)):
        ho = clear_gap(s, n, d)
        if ho < max(d, ho_min):
            loi.append(f"Thép {ten} quá sát: khoảng hở {ho:.0f} < {max(d, ho_min)} mm")

    r = lambda x, n=2: None if x is None else round(float(x), n)
    return {"dat": not loi, "canh_bao": loi, "M": r(M), "Q": r(Q), "h0_mm": r(h0*1000, 1),
            "am": r(am, 3), "ar": r(ar, 3), "As": r(As, 0), "Att": r(Att, 0),
            "Q_nen": r(Q_nen, 1), "Q_cat": r(Q_bt + (Q_dai if can_dai else 0), 1),
            "n_thepdai": s["n_thepdai"], "a_thepdai_that": r(a_dai, 0),
            "dai_tong_mm": r(l_tt*1000, 0)}


#%%
"""Luu va doc file"""
def save_rows(raw_rows: list) -> dict:
    if not raw_rows:
        raise ValueError("Chưa có lanh tô nào")
    rows = []
    for i, raw in enumerate(raw_rows, 1):
        try:
            rows.append(clean(raw))
        except ValueError as e:
            raise ValueError(f"Dòng {i}: {e}")
    names = [s["Name"] for s in rows]
    if len(set(names)) < len(names):
        raise ValueError("Tên lanh tô bị trùng")
    kq = [{"Name": s["Name"], **check(s)} for s in rows]
    bang = pd.DataFrame(kq)
    bang["canh_bao"] = bang["canh_bao"].map("; ".join)
    try:
        with pd.ExcelWriter(output_path, engine="openpyxl") as w:
            pd.DataFrame(rows).to_excel(w, sheet_name="Calcul", index=False)
            bang.to_excel(w, sheet_name="KiemTra", index=False)
    except PermissionError:
        raise ValueError(f"Hãy đóng {output_path.name} trong Excel rồi lưu lại")
    return {"path": str(output_path), "n": len(rows)}


def load_rows() -> list:
    if not output_path.exists():
        return []
    return pd.read_excel(output_path, sheet_name="Calcul", dtype={k: str for k in text_cols}).to_dict("records")


def next_dxf() -> str:
    """lanhto_YYYYMMDD_vN.dxf, khong ghi de ban ve cu."""
    n = 1
    while (p := base / f"lanhto_{date.today():%Y%m%d}_v{n}.dxf").exists():
        n += 1
    return str(p)


#%%
"""Trang nhap lieu"""
PAGE = r"""<!DOCTYPE html><html lang="vi"><meta charset="utf-8"><title>Chọn lanh tô</title>
<style>
body{font:14px "Segoe UI",Arial,sans-serif;margin:24px;color:#1c2733;background:#f5f7f9}
h1{font-size:20px;margin:0 0 4px} p{margin:0 0 16px;color:#54616e}
.wrap{overflow-x:auto;background:#fff;border:1px solid #d5dce3}
table{border-collapse:collapse;width:100%} th{font-weight:600;font-size:12px;padding:6px 4px;background:#e9eef2;white-space:nowrap}
th.g{border-left:1px solid #c4cdd6} td{padding:6px 3px 2px} tr.kq td{padding:2px 8px 10px;border-bottom:1px solid #d5dce3}
input,select{font:inherit;padding:4px;border:1px solid #b8c3cd;box-sizing:border-box;width:62px;background:#fff}
select{width:68px} input.Name{width:76px} input:focus,select:focus{outline:2px solid #1769aa}
button{font:inherit;padding:6px 12px;border:1px solid #9aa8b5;background:#fff;cursor:pointer}
button.main{background:#1769aa;color:#fff;border-color:#1769aa;font-weight:600}
.bar{margin:16px 0;display:flex;gap:8px;align-items:center;flex-wrap:wrap}
.ok{color:#17703a;font-weight:600}.bad{color:#b3261e;font-weight:600}.num{color:#54616e}
details{margin-top:16px} details label{display:inline-block;margin:8px 16px 0 0}
</style>
<h1>Chọn lanh tô</h1>
<p>Kích thước tính bằng mm, riêng chiều cao tường tính bằng m. Phần kiểm tra chỉ cảnh báo, không đổi lựa chọn của bạn.</p>
<div class="wrap"><table><thead>
<tr><th></th><th class="g" colspan="5">Kích thước</th><th class="g">Bê tông</th><th class="g" colspan="3">Thép dưới</th>
<th class="g" colspan="2">Thép trên</th><th class="g" colspan="3">Thép đai</th><th class="g" colspan="2">Tường</th><th></th></tr>
<tr><th>Tên</th><th class="g">Dài thông thủy</th><th>Rộng b</th><th>Cao h</th><th>Gối 1 bên</th><th>Lớp bảo vệ</th><th class="g">Mác</th>
<th class="g">Số thanh</th><th>Ø</th><th>Mác</th><th class="g">Số thanh</th><th>Ø</th><th class="g">Ø</th><th>Bước a</th><th>Mác</th>
<th class="g">Dày</th><th>Cao (m)</th><th></th></tr></thead><tbody id="tb"></tbody></table></div>
<div class="bar"><button id="add">Thêm lanh tô</button><button id="save" class="main">Lưu</button><span id="msg" role="status"></span></div>
<details><summary>Trọng lượng riêng và hệ số tải (dùng chung cho mọi lanh tô)</summary><div id="chung"></div></details>
<script>
const D=__DATA__, tb=document.getElementById("tb"), msg=document.getElementById("msg");
const COLS=["Name","l_lt","b_lt","h_lt","h_goi","a_bv","mac_bt","n_thepdoc","d_thepdoc","mac_thep","n_theptren","d_theptren",
"d_thepdai","a_thepdai","mac_thepdai","b_tuong","h_tuong"];
const OPT={mac_bt:D.bt,mac_thep:D.thep,mac_thepdai:D.thep,d_thepdoc:D.phi,d_theptren:D.phi,d_thepdai:D.phi};
const CHUNG={gam_tuong:"Tường (kN/m³)",h_trat:"Tổng dày trát (m)",gam_trat:"Vữa trát (kN/m³)",gam_bt:"Bê tông (kN/m³)",
cof_bt:"Hệ số bê tông",cof_tuong:"Hệ số tường",cof_trat:"Hệ số trát"};
const el=(t,p={})=>Object.assign(document.createElement(t),p);
const post=async(u,b)=>(await fetch(u,{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(b)})).json();
let timer, seq=0;
const changed=()=>{msg.textContent="Có thay đổi chưa lưu";msg.className="num";clearTimeout(timer);timer=setTimeout(test,250)};
for(const k in CHUNG){const l=el("label",{textContent:CHUNG[k]+" "});
  l.append(el("input",{id:k,value:(D.rows[0]||D.def)[k],type:"number",step:"any",oninput:changed}));document.getElementById("chung").append(l)}
function add(r){
  const tr=el("tr"), kq=el("tr",{className:"kq"}), out=el("td",{colSpan:18}); kq.append(out); tr.out=out; tr.f={};
  for(const k of COLS){const td=el("td"); let v=r[k]; if(k=="l_lt")v=Math.round(v*1e4)/10; let i;
    if(OPT[k]){i=el("select");for(const o of OPT[k])i.append(el("option",{value:o,textContent:o}));i.value=v}
    else i=el("input",{value:v,className:k,type:k=="Name"?"text":"number",step:"any"});
    i.setAttribute("aria-label",k); i.oninput=changed; tr.f[k]=i; td.append(i); tr.append(td)}
  const td=el("td"), x=el("button",{textContent:"Xóa"}); x.onclick=()=>{tr.remove();kq.remove();changed()}; td.append(x); tr.append(td); tb.append(tr,kq)}
const trs=()=>[...tb.children].filter(t=>t.f);
const read=()=>trs().map(tr=>{const r={};for(const k of COLS)r[k]=tr.f[k].value;
  r.l_lt=r.l_lt===""?"":r.l_lt/1000; for(const k in CHUNG)r[k]=document.getElementById(k).value; return r});
async function test(){const id=++seq, t=trs(); let res; try{res=await post("/check",read())}catch{lost();return} if(id!=seq)return;
  res.forEach((k,i)=>{const o=t[i].out; o.replaceChildren();
    if(k.error){o.append(el("span",{className:"bad",textContent:k.error}));return}
    o.append(el("span",{className:k.dat?"ok":"bad",textContent:k.dat?"Đạt. ":"Không đạt: "+k.canh_bao.join("; ")+". "}));
    o.append(el("span",{className:"num",textContent:`As ${k.As} / cần ${k.Att??"–"} mm² · am ${k.am} / aR ${k.ar} · Q ${k.Q} / ${Math.min(k.Q_nen,k.Q_cat)} kN · đai ${k.n_thepdai} thanh, thực tế a${k.a_thepdai_that} · dài cả gối ${k.dai_tong_mm} mm`}))})}
const lost=()=>{msg.className="bad";msg.textContent="Mất kết nối với server. Nhờ Claude mở lại bảng nhập."};
document.getElementById("add").onclick=()=>{const a=read(), r={...(a.at(-1)||D.def)}; let n=a.length+1;
  while(a.some(x=>x.Name=="LT"+n))n++; r.Name="LT"+n; add(r); changed()};
document.getElementById("save").onclick=async()=>{let r;try{r=await post("/save",read())}catch{lost();return}
  clearTimeout(timer);test();msg.className=r.error?"bad":"ok";
  msg.textContent=r.error||`Đã lưu ${r.n} lanh tô. Quay lại Claude và nói "vẽ lanh tô vừa chọn".`};
(D.rows.length?D.rows:[D.def]).forEach(add); test();
</script></html>"""


def render_page() -> str:
    bt, thep, phi = tables()
    data = json.dumps({"bt": list(bt.index), "thep": list(thep.index), "phi": phi,
                       "def": default_row, "rows": load_rows()}, ensure_ascii=False)
    return PAGE.replace("__DATA__", data.replace("<", "\\u003c"))


def check_rows(rows: list) -> list:
    out = []
    for raw in rows:
        try:
            out.append(check(clean(raw)))
        except ValueError as e:
            out.append({"error": str(e)})
    return out


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def allowed(self):
        """Chi nhan yeu cau tu chinh may nay."""
        return self.headers.get("Host") == f"127.0.0.1:{self.server.server_port}"

    def reply(self, body: str, kind: str, code: int = 200):
        data = body.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", f"{kind}; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if self.path != "/" or not self.allowed():
            return self.send_error(404)
        try:
            self.reply(render_page(), "text/html")
        except Exception as e:
            self.reply(f"Lỗi: {e}", "text/plain", 500)

    def do_POST(self):
        actions = {"/check": check_rows, "/save": save_rows}
        if (self.path not in actions or not self.allowed()
                or self.headers.get("Content-Type") != "application/json"):
            return self.send_error(404)
        try:
            rows = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            result = actions[self.path](rows)
        except Exception as e:
            result = {"error": str(e)}
        self.reply(json.dumps(result, ensure_ascii=False), "application/json")


#%%
"""Tool cho MCP"""
web = None

@mcp.tool()
def open_form() -> str:
    """Mở bảng nhập trên trình duyệt để kỹ sư tự chọn kích thước, mác bê tông, thép trên, thép dưới, thép đai.
    Sau khi gọi, chờ kỹ sư bấm Lưu và báo lại rồi mới gọi get_selection."""
    global web
    if web is None:
        web = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=web.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{web.server_port}/"
    webbrowser.open(url)
    return url


@mcp.tool()
def get_selection() -> dict:
    """Đọc lựa chọn kỹ sư đã lưu và kết quả kiểm tra. Không tự đổi lựa chọn.
    Nếu tat_ca_dat = false, báo cảnh báo cho kỹ sư và hỏi có vẽ không.
    Để vẽ, gọi export_lintels của server vẽ với data_path và dxf_path trả về ở đây."""
    rows = load_rows()
    if not rows:
        return {"status": "empty", "message": "Kỹ sư chưa lưu lanh tô nào, hãy gọi open_form"}
    lintels = []
    for raw in rows:
        s = clean(raw)
        lintels.append({"chon": s, "kiem_tra": check(s)})
    return {"status": "ok", "tat_ca_dat": all(x["kiem_tra"]["dat"] for x in lintels),
            "luu_luc": pd.Timestamp.fromtimestamp(output_path.stat().st_mtime).strftime("%d/%m/%Y %H:%M"),
            "data_path": str(output_path), "dxf_path": next_dxf(), "lintels": lintels}


if __name__ == "__main__":
    mcp.run()