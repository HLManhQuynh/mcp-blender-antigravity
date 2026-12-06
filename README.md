# Antigravity Blender MCP Server

MCP Server & Blender Add-on tự xây dựng giúp **Antigravity** kết nối và điều khiển trực tiếp **Blender 4.x / 5.x** (đã kiểm thử trên **Blender 5.3.0**) qua ngôn ngữ tự nhiên.

---

## 1. Kiến Trúc Hoạt Động

```text
Antigravity Agent
    ↕  MCP Protocol (Stdio, mcp 2.x MCPServer)
MCP Server (src/blender_mcp/server.py)
    ↕  TCP Socket JSON (127.0.0.1:9876, 4-byte length-prefixed framing)
Blender Add-on (addon/blender_mcp_addon.py, background thread)
    ↕  queue.Queue + bpy.app.timers
Blender Main Thread (bpy API — an toàn, không crash UI)
```

---

## 2. Cấu Trúc Thư Mục

```text
mcp-blender-antigravity/
├── README.md                           # Tài liệu hướng dẫn sử dụng
├── pyproject.toml                      # Khai báo package & dependencies
├── addon/
│   └── blender_mcp_addon.py            # Add-on cài vào Blender (Socket Server + N-Panel UI)
├── src/
│   └── blender_mcp/
│       ├── __init__.py
│       ├── protocol.py                 # Giao thức TCP JSON có length-prefix
│       ├── client.py                   # TCP Client có auto-reconnect & xử lý lỗi
│       └── server.py                   # MCP Server (19 tools + 1 resource)
├── scripts/
│   └── install_addon.ps1               # Script cài/cập nhật nhanh add-on vào Blender (Windows)
└── tests/
    ├── test_protocol.py                # Unit test giao thức & client (pytest)
    └── test_blender_addon_headless.py  # Integration test chạy trực tiếp trên Blender (headless)
```

---

## 3. Hướng Dẫn Cài Đặt

**Yêu cầu:**
- Python >= 3.11
- Blender 4.x hoặc 5.x (đã kiểm thử trên Blender 5.3.0)

### Bước 1: Clone repo & cài môi trường Python

```bash
git clone https://github.com/HLManhQuynh/mcp-blender-antigravity.git
cd mcp-blender-antigravity
```

**Trên Windows (PowerShell):**

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
```

**Trên macOS / Linux:**

```bash
python3 -m venv .venv
./.venv/bin/python -m pip install -e ".[dev]"
```

### Bước 2: Cài đặt Add-on vào Blender

**Cách 1 — Cài nhanh trên Windows (1 lệnh PowerShell):**

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\install_addon.ps1 -BlenderVersion 5.3
```

*(Thay `5.3` bằng phiên bản Blender bạn đang dùng; nếu không tìm thấy, script sẽ tự động chọn phiên bản mới nhất có trong `%APPDATA%\Blender Foundation\Blender\`.)*

**Cách 2 — Cài thủ công trong Blender (Windows / macOS / Linux):**
1. Mở Blender → **Edit → Preferences → Add-ons**.
2. Nhấn nút mũi tên góc trên bên phải → **Install from Disk...**.
3. Chọn file `<path-to-repo>/addon/blender_mcp_addon.py`.

**Kích hoạt Add-on:**
1. Trong **Preferences → Add-ons**, tìm `Antigravity Blender MCP`.
2. Tích chọn để bật Add-on.

### Bước 3: Cấu hình MCP trong Antigravity

Mở file cấu hình MCP toàn cục của Antigravity:
- **Windows:** `C:\Users\<TenUser>\.gemini\config\mcp_config.json`
- **macOS / Linux:** `~/.gemini/config/mcp_config.json`

Thêm mục `blender-mcp` (thay `<path-to-repo>` bằng đường dẫn tuyệt đối tới thư mục repo bạn vừa clone):

**Ví dụ trên Windows:**

```json
{
  "mcpServers": {
    "blender-mcp": {
      "command": "C:\\path\\to\\mcp-blender-antigravity\\.venv\\Scripts\\python.exe",
      "args": [
        "-m",
        "blender_mcp.server"
      ],
      "env": {
        "BLENDER_HOST": "127.0.0.1",
        "BLENDER_PORT": "9876"
      }
    }
  }
}
```

**Ví dụ trên macOS / Linux:**

```json
{
  "mcpServers": {
    "blender-mcp": {
      "command": "/path/to/mcp-blender-antigravity/.venv/bin/python",
      "args": [
        "-m",
        "blender_mcp.server"
      ],
      "env": {
        "BLENDER_HOST": "127.0.0.1",
        "BLENDER_PORT": "9876"
      }
    }
  }
}
```

> **Lưu ý:** Sau khi thêm hoặc chỉnh sửa `mcp_config.json`, hãy reload/khởi động lại phiên Antigravity (hoặc kiểm tra tại **Additional Options (...) → MCP Servers**) để Antigravity nạp danh sách tool của `blender-mcp`.

---

## 4. Hướng Dẫn Sử Dụng Hàng Ngày

1. **Mở Blender**.
2. Trong cửa sổ **3D Viewport**, nhấn phím **`N`** để mở Sidebar bên phải.
3. Chọn tab **`Antigravity MCP`**.
4. Giữ nguyên Port `9876` (hoặc đổi nếu cần) rồi nhấn **`Start Server`**.
   - Khi thấy `Status: Running (:9876)` là Blender đã sẵn sàng nhận lệnh.
5. Quay lại **Antigravity** và chat yêu cầu dựng 3D tự nhiên, ví dụ:
   - *"Kiểm tra kết nối với Blender và mô tả scene hiện tại."*
   - *"Xóa khối Cube mặc định, tạo một chiếc bàn gỗ đơn giản và đặt một quả cầu kim loại vàng lên trên, sau đó chụp ảnh viewport cho tôi xem."*
   - *"Đặt đèn Area sáng ấm chiếu chéo góc 45 độ, đặt camera hướng vào trung tâm và render ảnh độ phân giải 1280x720."*

---

## 5. Danh Sách MCP Tools & Resource (19 Tools + 1 Resource)

### Resource
| URI | Mô tả |
| :--- | :--- |
| `blender://scene/info` | Đọc nhanh JSON tóm tắt scene hiện tại của Blender |

### Nhóm 1: Scene & Quan Sát
| Tool | Mô tả |
| :--- | :--- |
| `ping_blender` | Kiểm tra kết nối, phiên bản Blender và số lượng object |
| `get_scene_info` | Lấy toàn bộ thông tin scene, collections, objects, materials, camera, render settings |
| `get_object_info` | Lấy thông tin chi tiết 1 object (transform, bounding box, mesh, modifiers, materials...) |
| `get_viewport_screenshot` | Chụp ảnh PNG 3D Viewport gửi trực tiếp về cho AI quan sát |

### Nhóm 2: Dựng Hình & Biến Đổi (Objects)
| Tool | Mô tả |
| :--- | :--- |
| `create_primitive` | Tạo `cube`, `sphere`, `ico_sphere`, `cylinder`, `cone`, `plane`, `torus`, `monkey`, `empty`, `camera`, `light` |
| `modify_object` | Thay đổi vị trí (`location`), góc xoay theo độ (`rotation`), tỷ lệ (`scale`), đổi tên, ẩn/hiện |
| `delete_object` | Xóa 1 hoặc nhiều object theo tên |
| `duplicate_object` | Nhân bản object (độc lập hoặc linked) tới vị trí mới |
| `set_parent` | Gán hoặc gỡ quan hệ cha-con (parenting) giữ nguyên vị trí world |

### Nhóm 3: Vật Liệu (Materials - Principled BSDF)
| Tool | Mô tả |
| :--- | :--- |
| `list_materials` | Liệt kê tất cả material và thuộc tính cơ bản |
| `create_material` | Tạo mới (hoặc cập nhật) material Principled BSDF và gán luôn vào object |
| `assign_material` | Gán material có sẵn vào slot vật liệu của object |
| `set_material_properties` | Chỉnh `base_color`, `metallic`, `roughness`, `alpha`, `ior`, `emission_color`, `emission_strength` |

### Nhóm 4: Camera, Ánh Sáng & Render
| Tool | Mô tả |
| :--- | :--- |
| `setup_camera` | Tạo/chỉnh camera, hỗ trợ `target` tự động xoay camera nhìn thẳng vào điểm mục tiêu |
| `setup_light` | Tạo/chỉnh đèn (`POINT`, `SUN`, `SPOT`, `AREA`), hỗ trợ `target`, `energy`, `color`, `size` |
| `render_scene` | Render ảnh PNG bằng `EEVEE` hoặc `CYCLES`, tùy chỉnh độ phân giải & samples |

### Nhóm 5: Import / Export 3D
| Tool | Mô tả |
| :--- | :--- |
| `import_model` | Nhập file `.glb`, `.gltf`, `.fbx`, `.obj`, `.stl` |
| `export_model` | Xuất toàn bộ scene hoặc các object chỉ định ra `.glb`, `.gltf`, `.fbx`, `.obj`, `.stl` |

### Nhóm 6: Nâng Cao (Power Tool)
| Tool | Mô tả |
| :--- | :--- |
| `execute_blender_code` | Chạy bất kỳ đoạn mã Python `bpy` / `bmesh` nào trên main thread của Blender, bắt `stdout`/`stderr`, hỗ trợ `Ctrl+Z` undo |

---

## 6. Biến Môi Trường Tùy Chọn

Có thể chỉnh trong mục `env` của `mcp_config.json`:

| Biến | Mặc định | Ý nghĩa |
| :--- | :--- | :--- |
| `BLENDER_HOST` | `127.0.0.1` | Địa chỉ IP của Blender Add-on |
| `BLENDER_PORT` | `9876` | Cổng TCP (phải khớp với ô Port trong N-Panel của Blender) |
| `BLENDER_TIMEOUT` | `60.0` | Thời gian chờ tối đa (giây) cho mỗi lệnh (tăng lên nếu render Cycles lâu) |

---

## 7. Chạy Kiểm Thử (Testing)

### Unit Test giao thức TCP & Client
```powershell
.\.venv\Scripts\python.exe -m pytest -v tests\test_protocol.py
```

### Integration Test trực tiếp trên Blender (Headless)
```powershell
& "<path-to-blender>\blender.exe" --background --python tests\test_blender_addon_headless.py
```

---

## 8. Xử Lý Sự Cố Thường Gặp (Troubleshooting)

- **Lỗi `Cannot connect to Blender Add-on at 127.0.0.1:9876`:**
  - Kiểm tra xem bạn đã mở Blender chưa, đã bật add-on `Antigravity Blender MCP` chưa và đã nhấn **`Start Server`** trong **N-Panel → Antigravity MCP** chưa.
  - Kiểm tra Port trong Blender có trùng với `BLENDER_PORT` trong `mcp_config.json` không.
- **Antigravity chưa hiện tools của `blender-mcp`:**
  - Mở phiên chat mới hoặc khởi động lại Antigravity để nạp lại `C:\Users\<TenUser>\.gemini\config\mcp_config.json`.
  - Kiểm tra đường dẫn `.venv\Scripts\python.exe` có chính xác không.
- **Lỗi `No 3D Viewport found` khi gọi `get_viewport_screenshot`:**
  - Đảm bảo cửa sổ Blender đang mở một workspace có khu vực **3D Viewport** (như tab *Layout* mặc định).
- **Cập nhật code Add-on sau khi chỉnh sửa:**
  - Chạy lại `.\scripts\install_addon.ps1`, sau đó tắt/bật lại Add-on trong Blender (hoặc mở lại Blender).
