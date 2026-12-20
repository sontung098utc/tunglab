# GUSTONN AI — Hệ thống Sản xuất & Phân phối Nội dung Công nghệ 5.0 Tự động (`tunglab`)

Hệ thống tự động hóa 100% tiếng Việt cho thương hiệu **GUSTONN AI** (và nhánh dịch vụ B2B Giai đoạn 2 **GUSTONN AI Solutions**), tối ưu chạy ổn định trên **Linux VPS không GPU (~4 vCPU / 8GB RAM)**.

## Kiến trúc dịch vụ

| Dịch vụ | Vai trò | Giới hạn tài nguyên (CPU / RAM) |
| --- | --- | --- |
| `postgres` | PostgreSQL 16 lưu 3 bảng lõi (`content_pipeline`, `monetization_offers`, `weekly_optimization_logs`) & schema `n8n` | 0.75 vCPU / 1024 MB |
| `n8n` | 5 workflow tự động (Săn trend → Viết kịch bản → Render & Duyệt Telegram → Đăng đa nền tảng → Tối ưu tuần) | 1.00 vCPU / 1536 MB |
| `nocodb` | Bảng điều khiển trực quan & **Công tắc Chuyển Phễu 2 Giai đoạn** | 0.75 vCPU / 1024 MB |
| `media-worker` | FastAPI + Edge-TTS + Pillow + FFmpeg CPU (`libx264 veryfast`, `MAX_CONCURRENT_RENDERS=1`) | 2.00 vCPU / 2560 MB |

## 3 lệnh chạy Local & Đẩy lên Server

### 1. Chạy kiểm thử cục bộ (Gate 1 & Gate 2)
```powershell
cd tunglab
python tests/test_validate_stack.py
python tests/smoke_test_render.py
```

### 2. Đẩy toàn bộ stack lên Linux VPS (tự chuẩn hóa LF, tạo Swap 4GB nếu RAM ≤ 8GB, build & check `/health`)
- **Từ Windows PowerShell:**
```powershell
.\scripts\deploy_to_server.ps1 -Server "root@YOUR_SERVER_IP" -RemoteDir "/opt/tunglab"
```
- **Từ Linux / macOS:**
```bash
bash ./scripts/deploy_to_server.sh root@YOUR_SERVER_IP /opt/tunglab
```

### 3. Import 1 phát cả 5 workflow vào n8n trên Server
```bash
ssh root@YOUR_SERVER_IP "cd /opt/tunglab && bash ./scripts/import_n8n_workflows.sh"
```

## Công tắc Chuyển Phễu (Giai đoạn 1 → Giai đoạn 2)
- **Giai đoạn 1:** 4 offer (`external_affiliate`, `tiktok_shop`, `lead_magnet`) đang bật (`is_active = TRUE`, priority 50–80).
- **Giai đoạn 2 (GUSTONN AI Solutions):** Mở NocoDB (`http://<SERVER_IP>:8080`) → bảng `monetization_offers` → bật `is_active = TRUE` cho dòng `COMPANY_SERVICE_MAIN_01` (`priority = 100`). Workflow 02 & 04 tự động chuyển toàn bộ CTA sang dịch vụ B2B mà không cần sửa workflow.
