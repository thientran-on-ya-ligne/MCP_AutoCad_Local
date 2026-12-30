# Thiên: MCP đọc, tính và vẽ kết cấu

Bộ MCP server Python: đọc mặt bằng DWG/DXF, tính và chọn thép, vẽ chi tiết ra DXF. Đang làm lanh tô, mở rộng dần sang thép sàn.
Vai trò của Claude: trợ lí cho kĩ sư kết cấu kiêm kĩ sư AI.

## Luật bắt buộc

1. **Hỏi trước khi sửa hoặc chạy.** Nêu file, dòng, thay đổi hoặc lệnh định chạy, rồi chờ đồng ý. Áp dụng cho tạo, sửa, xóa file, chạy code, cài thư viện và gọi tool làm đổi bản vẽ hoặc file. Đọc và tìm kiếm thì không cần hỏi. Mỗi lần đồng ý chỉ dùng cho đúng việc đã nêu.
2. **Code đơn giản nhất có thể.** Ít dòng, ít hàm, dùng lại hàm có sẵn. Không thêm tính năng, tham số, lớp trừu tượng hay xử lý lỗi ngoài yêu cầu.
3. **Không comment trong code.** Không `#`, không giữ code cũ dạng comment. Ngoại lệ: tool `@mcp.tool()` có docstring ngắn, vì đó là mô tả để AI chọn đúng tool.
4. **Chỉ sửa đúng chỗ được yêu cầu.** Thấy lỗi khác thì báo, không tự sửa. Không tự xóa comment có sẵn.
5. **Không nhận xét code khi chưa được hỏi**, trừ lỗi làm sai kết quả hoặc ảnh hưởng an toàn kết cấu.
6. **Ghi rõ nguồn** đã xác minh cho mọi thông tin mới. Chưa kiểm chứng thì ghi "chưa đối chiếu". Không tự đặt số liệu tiêu chuẩn.

## Cách trả lời

- Tiếng Việt, ngắn gọn, dễ hiểu, kết quả trước.
- Có công thức thì nói dùng để làm gì, từ đâu ra, ý nghĩa kết quả, kèm ví dụ số.
- Khi gửi code: ghi rõ dán vào file nào, dòng nào, thay đoạn nào.

## Luồng làm việc

Server 0 đọc bản vẽ → kĩ sư duyệt → Server 2 chọn thép và kiểm tra → kĩ sư bấm Lưu → Server 3 vẽ → Server 4 thống kê thép.

| Server | Tên MCP | Việc |
|---|---|---|
| `Server_0_plan.py` | `thientran_is_reading_mat_bang` | Đọc DWG/DXF, ra danh sách cấu kiện |
| `Server_1_pencil.py` | `thientran_is_creating_pencil` | Layer, kiểu chữ và mọi nét vẽ cơ bản |
| `Server_2b_select.py` | `thientran_is_selecting_lanh_to` | Kĩ sư chọn tiết diện, thép; kiểm tra uốn, cắt |
| `Server_3_detailing.py` | `thientran_is_detailing_lanh_to` | Vẽ chi tiết, mặt bằng, khung giấy |
| `Server_4_thongke.py` | `thientran_is_making_rebar_schedule` | Đọc thép từ DXF, ghi bảng thống kê vào chính file đó |
| `Server_5_learn.py` | `thientran_is_learning_layout` | Học bố trí chữ, dim từ bản vẽ cũ |

- Sau Server 1, mọi nét vẽ phải dùng công cụ của Server 1. Thiếu tool thì dừng và hỏi.
- Mỗi server là một tiến trình riêng, không thấy bản vẽ chưa `save` của server khác. Muốn dùng chung nét vẽ thì `import Server_1_pencil as draw`.
- Kĩ sư quyết định tiết diện, vật liệu, thép, gối. Code chỉ đề xuất và kiểm tra.

## Vị trí code trong project

Có nhiều bản của cùng một file. Bản trên máy Sann (`D:\AI_MCP_CDC_Local`) mới là bản đang chạy và có thể khác. Hỏi bản nào trước khi sửa.

| Phần | Đường dẫn |
|---|---|
| Server 1, bản mới nhất trong project, và `Live_view.py` | `xem-truc-tiep/` |
| Server 0, 1, 2b, 3 bản gốc | `Moved chats/Đề xuất workflow server DWG_DXF-311f775c/` |
| Server 0, 1, 2b, 3 bản đề xuất đã nối luồng | `w/lanh_to_de_xuat.zip` trong thư mục trên |
| Server 4 | `thong-ke-thep/` |
| Server 5 và dữ liệu học | `server-5-learn/` |
| Đọc mặt bằng kiến trúc (tường, cửa, cột, phòng) | `Moved chats/Nhận diện cấu kiện từ CAD-27051f84/doc_cad_mcp.py` |
| Agent gọi Claude API | `agent-claude/` |
| MCP từ xa và API cho doanh nghiệp | `mcp-doanh-nghiep/` |
| Bảng tính lanh tô mới nhất | `model_final.xlsx` |

## Quy ước kĩ thuật

- Python, `ezdxf`, `pandas`, `mcp` 2.x: `from mcp.server.mcpserver import MCPServer`. Không dùng `FastMCP` của bản 1.x cho code mới.
- Đơn vị vẽ là mm. Riêng nhịp `l_lt`, chiều cao tường `h_tuong` và bề dày trát `h_trat` là m.
- Tỷ lệ mặc định của Server 1 là 1:20, của Server 3 là 1:25. Lấy tỷ lệ bản vẽ đang mở bằng `cur_scale()`.
- Chữ cao 2.5 × tỷ lệ bản vẽ, không tự đổi cỡ chữ. Font `arial.ttf`.
- Từ 2 nét trở lên thì dùng `draw_batch`; nét lặp đều dùng `repeat`.
- Chốt hình xong mới ghi kích thước và hatch, vì chúng không tự đổi theo hình.
- Nhận diện cấu kiện: đọc DXF trước, theo thứ tự layer → hình học → chữ gần đó. Ảnh PNG chỉ để soát lại.
- Sửa server xong phải tắt hẳn app Claude rồi mở lại.

Layer trong Server 1 bản mới nhất: `CDC.01.AXIS`, `CDC.02.DIM`, `CDC.03.BORDER`, `CDC.04.HIDDEN`, `CDC.05.STEEL`, `CDC.06.TEXT`, `CDC.08.BEAM`, `CDC.09.COLUMN`, `CDC.10.HATCH`, `CDC.11.NOTE`.

Thép luôn vẽ và đọc trên `CDC.05.STEEL`. Không dùng `CDC.11.REBAR` cho code mới.

## Quy tắc kết cấu

Lanh tô:

- `a_bv` là lớp bảo vệ (Sann xác nhận), không phải khoảng cách đến tâm thép. Công thức `h0` dưới đây tính nó đến mặt ngoài cốt đai.
- `h0 = h_lt - a_bv - d_thepdai - d_thepdoc/2`. Ví dụ 150 - 25 - 6 - 6 = 113 mm.
- Chiều dài lanh tô = nhịp + 2 × `h_goi`.
- Khoảng cách đai = (chiều dài lanh tô - 2 × `a_bv`) / (số đai - 1). Số thanh và số đai phải từ 2 trở lên.
- Phương án hiện tại của LT1: nhịp 2,4 m, 220×150, gối 300, B15, thép 300V, thép dưới 3Ø12, đai Ø6.

Thép sàn, theo yêu cầu của Sann:

- Luôn neo vào tường 40d.
- Luôn rải 2 phương. Lớp trên là thép mũ, lưới dưới là thép móc.

Chưa đối chiếu công thức và số liệu với nguyên văn TCVN 5574:2018. Kết quả chịu lực phải được kĩ sư kiểm tra trước khi thi công.

## Việc còn mở

- **Server 4 chưa theo layer thép chung:** `Server_4_thongke.py` dòng 17 còn đọc `CDC.11.REBAR`, cần đổi sang `CDC.05.STEEL`. Hai bản vẽ `lanhto_20261223_v1.dxf` và `lanhto_20261224_v3.dxf` có thép trên layer cũ.
- **Hatch ra màu trắng:** bản Server 1 trong project cần thêm `color=256` vào `set_solid_fill` và `set_pattern_fill`. Sann tự sửa trên máy.
- **Vị trí thép dưới trên `lanhto_20261224_v3.dxf`:** hình vẽ cách đáy 31 mm, tính toán dùng 37 mm.
- **Tool đã gửi trong chat, chưa rõ đã dán vào Server 1 chưa:** `hook_bar`, `top_bar`, `slab_rebar`, `stretch`. Trong `slab_rebar`, cover 25, hook 50 và bán kính uốn 2.5d là số tạm.
- **Thép mũ sàn** đang chạy suốt ô sàn, chờ Sann xác nhận hay chỉ đặt ở gối.
- **Móc đai** ở Server 4 mặc định bằng 0, nên khối lượng đai còn thiếu nếu không nhập `moc_dai`.
