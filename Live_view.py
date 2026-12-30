"""Xem trực tiếp bản vẽ trên trình duyệt. Chỉ máy này mở được (127.0.0.1).

Dùng:  Live_view.attach(mcp, lambda: doc)   -> server có thêm tool live_view
Không print ra stdout: stdout là kênh giao tiếp MCP.
"""
import hashlib
import threading
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

PORTS = range(8765, 8785)       # mỗi server đang chạy chiếm một cổng

PAGE = """<!doctype html><html lang="vi"><meta charset="utf-8"><title>__NAME__</title>
<style>
html,body{margin:0;height:100%;background:#212830;overflow:hidden;font:13px Arial,sans-serif;color:#ddd}
#v,#v svg{width:100%;height:100%;display:block}#v{cursor:grab}
#v svg path{vector-effect:non-scaling-stroke;stroke-width:1.3px}
#s{position:fixed;left:10px;bottom:8px;background:#0008;padding:4px 8px;border-radius:4px}
</style><div id="v"></div><div id="s">Đang tải...</div>
<script>
const v=document.getElementById('v'),s=document.getElementById('s');
let tag='',home=null,box=null,drag=null;
const el=()=>v.querySelector('svg');
const show=()=>{const e=el();if(e&&box)e.setAttribute('viewBox',box.join(' '))};
const STEP=250;
const sleep=ms=>new Promise(r=>setTimeout(r,ms));
async function draw(n){
  const p=[...v.querySelectorAll('path')].slice(n);
  p.forEach(x=>x.style.visibility='hidden');
  for(const x of p){
    const L=x.getTotalLength()*Math.abs(x.getScreenCTM().a);
    x.style.visibility='';
    x.animate([{strokeDasharray:`${L} ${L}`,strokeDashoffset:L},
               {strokeDasharray:`${L} ${L}`,strokeDashoffset:0}],STEP);
    await sleep(STEP)}}
async function tick(){
  if(!document.hidden)try{
    const r=await fetch('/svg?tag='+tag,{cache:'no-store'});
    if(r.status===200){
      const n=v.querySelectorAll('path').length;
      const same=!box||box.every((x,i)=>x===home[i]);
      v.innerHTML=await r.text();tag=r.headers.get('X-Tag');
      const e=el();
      if(e){e.removeAttribute('width');e.removeAttribute('height');
        home=e.getAttribute('viewBox').split(/[ ,]+/).map(Number);
        if(same)box=[...home];show()}
      else{home=box=null}
      s.textContent=(e?'Cập nhật '+new Date().toLocaleTimeString('vi'):'Bản vẽ trống')
        +' | lăn chuột: zoom, kéo: di chuyển, nhấp đúp: vừa màn hình';
      if(e)await draw(n);
    }else if(r.status!==204)s.textContent='Chưa dựng được hình, đang thử lại...';
  }catch(e){s.textContent='Mất kết nối với server'}
  setTimeout(tick,1000)}
const at=e=>{const p=new DOMPoint(e.clientX,e.clientY).matrixTransform(el().getScreenCTM().inverse());return[p.x,p.y]};
v.addEventListener('wheel',e=>{if(!box)return;e.preventDefault();
  const k=e.deltaY>0?1.2:1/1.2,[x,y]=at(e);
  box=[x-(x-box[0])*k,y-(y-box[1])*k,box[2]*k,box[3]*k];show()},{passive:false});
v.onpointerdown=e=>{if(box){drag=at(e);v.setPointerCapture(e.pointerId)}};
v.onpointermove=e=>{if(drag&&box){const[x,y]=at(e);box[0]+=drag[0]-x;box[1]+=drag[1]-y;show()}};
v.onpointerup=v.onpointercancel=()=>{drag=null};
v.ondblclick=()=>{if(home){box=[...home];show()}};
tick();
</script></html>"""


def render(doc) -> str:
    """Bản vẽ -> SVG; chuỗi rỗng nếu chưa có gì."""
    from ezdxf.addons.drawing import Frontend, RenderContext, layout, svg
    msp = doc.modelspace()
    if not len(msp):
        return ""
    backend = svg.SVGBackend()
    Frontend(RenderContext(doc), backend).draw_layout(msp)
    return backend.get_string(layout.Page(0, 0, layout.Units.mm, layout.Margins.all(5),
                                          max_width=841, max_height=594))


class Viewer:
    def __init__(self, name, get_doc):
        self.name, self.get_doc = name, get_doc
        self.lock = threading.Lock()
        self.svg, self.tag, self.next = "", "", 0.0
        self.url = None

    def current(self):
        """Dựng lại hình tối đa mỗi giây một lần; bản vẽ nặng thì thưa hơn để không làm chậm server."""
        with self.lock:
            if time.monotonic() >= self.next:
                t = time.monotonic()
                try:
                    # Có thể lỗi khi tool đang sửa bản vẽ giữa chừng: giữ hình cũ, lần sau dựng lại
                    self.svg = render(self.get_doc())
                    self.tag = hashlib.md5(self.svg.encode()).hexdigest()
                finally:
                    now = time.monotonic()
                    self.next = now + max(0.8, 5 * (now - t))
            return self.svg, self.tag

    def start(self):
        with self.lock:
            if self.url:
                return self.url
            for port in PORTS:
                try:
                    httpd = Server(("127.0.0.1", port), handler(self))
                    break
                except OSError:
                    continue
            else:
                raise RuntimeError(f"Các cổng {PORTS.start}-{PORTS.stop - 1} đều đang bận")
            threading.Thread(target=httpd.serve_forever, daemon=True).start()
            self.url = f"http://127.0.0.1:{port}/"
            return self.url


class Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = False     # trên Windows, True cho phép hai server chiếm cùng một cổng


def handler(viewer):
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            # Chặn trang web khác giả tên miền để đọc bản vẽ
            if self.headers.get("Host") != f"127.0.0.1:{self.server.server_port}":
                return self.reply(403)
            path, _, query = self.path.partition("?")
            if path == "/":
                return self.reply(200, PAGE.replace("__NAME__", viewer.name), "text/html")
            if path != "/svg":
                return self.reply(404)
            try:
                body, tag = viewer.current()
            except Exception:
                return self.reply(503)
            if query == f"tag={tag}":
                return self.reply(204)
            self.reply(200, body, "image/svg+xml", tag)

        def reply(self, code, body="", kind="text/plain", tag=""):
            data = body.encode()
            self.send_response(code)
            if code != 204:
                self.send_header("Content-Type", f"{kind}; charset=utf-8")
                self.send_header("Content-Length", str(len(data)))
            if tag:
                self.send_header("X-Tag", tag)
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *args):
            pass

    return Handler


def attach(mcp, get_doc):
    """Thêm tool live_view vào server. get_doc: hàm trả về bản vẽ đang mở."""
    viewer = Viewer(mcp.name, get_doc)

    @mcp.tool()
    def live_view(open_browser: bool = True) -> str:
        """Mở trang xem trực tiếp bản vẽ trên trình duyệt, tự cập nhật khi vẽ thêm. Chỉ cần gọi một lần."""
        try:        # chỉ nạp khi cần, để thiếu Pillow thì server vẫn chạy và vẽ bình thường
            import ezdxf.addons.drawing  # noqa: F401
        except ModuleNotFoundError as e:
            raise RuntimeError(f"Live view thiếu thư viện '{e.name}' (PIL = gói Pillow), hãy cài vào .venv") from e
        url = viewer.start()
        if open_browser:
            webbrowser.open(url)
        return url
