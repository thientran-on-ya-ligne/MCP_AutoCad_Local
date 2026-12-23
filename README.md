## MCP_AutoCad_Local
Chạy local MCP server trước khi hiệu chỉnh và đẩy agent lên server

## Cài đặt
    python -m venv .venv
    source .venv/bin/activate
    .venv\Scripts\activate
    pip install -r requirements.txt

## Json
Truy cập config trong setting -> desktop app -> extension -> edit config của claude và add code json:

{
  "mcpServers": {
    "thientran_is_creating_pencil": {
      "command": "D:\\AI_MCP_CDC\\.venv\\Scripts\\python.exe",
      "args": [
        "D:\\AI_MCP_CDC\\Server_1_pencil.py"
      ]
    },
    "thientran_is_calculating_lanh_to": {
      "command": "D:\\AI_MCP_CDC\\.venv\\Scripts\\python.exe",
      "args": [
        "D:\\AI_MCP_CDC\\Server_2_calcul.py"
      ]
    },
    "thientran_is_drawing_lanh_to": {
      "command": "D:\\AI_MCP_CDC\\.venv\\Scripts\\python.exe",
      "args": [
        "D:\\AI_MCP_CDC\\Server_3_draw.py"
      ]
    }
  },
