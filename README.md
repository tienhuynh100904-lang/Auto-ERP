# Auto-ERP – Đọc tin Zalo (giai đoạn 1)

Tool đọc **tin nhắn chưa đọc** trên Zalo Web của các nhóm có tên trong `config.yaml` (mục `groups`) và hiển thị lên giao diện web cục bộ. Tin cũ / đã đọc bị bỏ qua. Mỗi lần bấm **Bật đọc tin**, tool ghi một **mốc**: tin chưa đọc tồn từ trước mốc bị bỏ qua, chỉ báo tin đến sau mốc (tránh mở nhầm chứng từ từ tin cũ).

## Chạy

Nhấp đúp `run.bat`. Lần đầu chạy, tool tự cài thư viện. Sau đó giao diện tự mở tại http://127.0.0.1:8765

1. Bấm **Mở Zalo Web**. Một cửa sổ Edge mới hiện ra, bạn tự quét QR để đăng nhập.
2. Bấm **Bắt đầu đọc**.
3. Nếu nhóm báo "không thấy" hoặc không có tin nào hiện ra, bấm **Chẩn đoán**. Tool sẽ lưu ảnh chụp cấu trúc trang vào `debug/` để chỉnh lại selector trong `config.yaml`.

## Nhận diện yêu cầu mở chứng từ

Tool nhận diện cả tin **viết tự do** lẫn tin theo **cú pháp chuẩn**, không bắt người dùng phải theo một mẫu cố định.

**Viết tự do:** chỉ cần tin có đủ 3 thứ, ở bất kỳ vị trí nào trong câu:
- **Số chứng từ** dạng `XX1234.5678` (bắt buộc có đuôi `.số`, để không nhầm mã vật tư như `NA4909`)
- **Site** nằm trong danh sách `sites` (mặc định TNS, TNZ, VTS)
- Chữ **"mở"** hoặc **"chốt"** (kể cả gõ nhầm "mơ", viết hoa, không dấu)

```
@Thuận mở chốt giùm c PO52611.0017 TNS lý do chỉnh ghi chú
PO12611.0290 - PO12611.0293 - PO12611.0294 - TNS - Điều chỉnh vat  @Thuận mở chốt dùm chị nha
SO12611.0533 TNS MỞ ĐƠN GIÚP CHỊ SỬA GHI CHÚ @Thuận
```

**Cú pháp chuẩn** (nhiều chứng từ nối bằng `&`, các phần ngăn cách bằng ` - `, phần cuối là User):

```
PO12611.0222 & AP2611.0556 - TNS - chỉnh số tiền và ghi chú - thuannm
```

| Loại | Điều kiện | Giao diện |
|---|---|---|
| ✔ **Yêu cầu** | Đúng cú pháp chuẩn, hoặc tin tự do đủ 3 thứ và không có dấu hiệu lạ | Hiện sẵn chứng từ, site, nội dung, người yêu cầu (người gửi trên Zalo) |
| ❓ **Cần xác nhận** | Có số chứng từ nhưng thiếu site, thiếu chữ mở/chốt, có nhiều site, giống câu hỏi ("mở chưa chị?") hoặc giống tin trả lời ("đã mở"), hoặc tin theo kiểu cú pháp chuẩn nhưng sai | Nêu rõ lý do cần người phòng ERP xác nhận |
| **Tin khác** | Không có số chứng từ, chỉ nhắc chứng từ mà không có site / chữ mở, hoặc người gửi là người phòng ERP | Hiện bình thường, không báo |

- **Người phòng ERP** (mục `staff` trong `config.yaml`, mặc định `Thuận`): tin của họ luôn là tin trả lời nên bị bỏ qua. Khớp theo tên đầy đủ hoặc tên cuối ("Minh Thuận" khớp "Thuận").
- Nội dung của tin tự do được **tách tự động** (bỏ chứng từ, site, @tên, từ xã giao) nên có thể chưa chính xác; luôn hiện kèm tin gốc.
- Lọc nhanh bằng các tab **Tất cả / Yêu cầu / Cần xác nhận / Tin khác**. Âm báo và số trên tiêu đề tab chỉ tính với Yêu cầu và Cần xác nhận.
- Ô **Cách nhận diện yêu cầu mở chứng từ** (cột phải) cho dán thử một tin nhắn, có thể nhập thêm người gửi.
- Danh sách site, mẫu số chứng từ, `staff`, `users` chỉnh ở mục `request` trong `config.yaml`. Biểu thức có dấu `\` phải dùng nháy **đơn** trong YAML.
- Giai đoạn này **chỉ nhận diện**, chưa thao tác gì trên ERP. Chỉ tin ✔ **Yêu cầu** mới được thả 👍.
- Nên dùng chế độ đọc **Mở hội thoại**: chế độ Xem trước chỉ thấy tin cuối nên có thể sót yêu cầu, và tin nhiều dòng bị cắt.

## Thả 👍 khi nhận ra yêu cầu

Tool thả reaction like vào **đúng tin yêu cầu** (mức ✔ Yêu cầu) để đánh dấu đã nhận / đã xử lý. Chọn ở dòng **Thả 👍 khi nhận ra yêu cầu**:

| Chế độ | Hoạt động |
|---|---|
| **Tắt** | Không thả gì |
| **Duyệt tay** (mặc định) | Mỗi tin đúng cú pháp có nút **👍 Thả like**, bấm mới thả |
| **Tự động** | Tool tự thả vào mọi tin đúng cú pháp. Bật phải xác nhận, và **mỗi lần chạy lại tool sẽ về chế độ trong `config.yaml`** (mục `react.mode`) |

- **Chỉ chạy với chế độ đọc "Mở hội thoại"** (cần mã từng tin). Thả reaction sẽ bấm vào nhóm nên tin chuyển thành đã đọc.
- Tool chỉ thao tác bên trong đúng tin đó, kiểm tra đúng hội thoại trước khi thả, và **kiểm tra Zalo đã ghi nhận sau khi thả**. Không xác nhận được thì báo ⚠ kèm nút **Thử lại**, không báo thành công giả.
- Không bấm theo tọa độ nếu icon bị che; không thả lặp (ghi nhớ mã tin đã thả trong `reacted.json`, không lưu nội dung tin); giãn cách `min_interval_seconds` giữa 2 lần thả và tối đa `max_per_hour` lần mỗi giờ.
- Khi không thả được và đã tìm thấy tin, tool lưu cấu trúc vùng reaction (không có nội dung tin) vào `debug/react-*.html` để chỉnh selector `react_*` trong `config.yaml`.
- Đổi icon bằng `react.emoji_code`: `/-strong` 👍, `/-heart` ❤, `:>` 😆, `:o` 😮, `:-((` 😢, `:-h` 😡.
- Nên dùng **tài khoản Zalo riêng cho tool**: tự động hóa có thể bị Zalo coi là bất thường.

## Quản lý nhóm theo dõi

Ngay trên giao diện, ở khung **Nhóm theo dõi**: thêm nhóm (gõ tên hoặc chọn từ các hội thoại Zalo đang hiện), sửa tên (✎), đánh dấu ưu tiên (★) và xóa (✕). Thay đổi có hiệu lực ngay, **không cần chạy lại tool**, và được lưu vào `groups.json`.

- Có thể theo dõi **nhóm hoặc cá nhân** (chat 1-1). Chỉ cần nhập đúng tên hiển thị trên Zalo; tool tự nhận ra đó là nhóm hay cá nhân.
- **6 mục mặc định** trong `config.yaml` (mục `groups`) **luôn có sau mỗi lần chạy**, hiện biểu tượng 🔒, không xóa / đổi tên được trên giao diện (chỉ bật/tắt ★ được). Muốn đổi chúng thì sửa `config.yaml`.
- Các mục bạn thêm lưu trong `groups.json`, sửa / xóa tự do. Xóa `groups.json` để chỉ còn các mục mặc định.
- Nếu sửa mã nguồn hoặc `config.yaml` khi tool đang chạy, giao diện hiện thanh cảnh báo vàng "đang chạy bản cũ" — tắt tool (Ctrl+C) và chạy lại `run.bat`.
- Tên phải trùng tên nhóm trên Zalo (không phân biệt hoa/thường và khoảng trắng, nhưng dấu gạch ngang vẫn phải đúng).
- Danh sách tên hội thoại dùng để chọn nhanh chỉ nằm trong RAM, không được lưu.

## Bảo mật

- Trình duyệt dùng **hồ sơ tạm**. Đóng trình duyệt là phiên đăng nhập Zalo bị xóa.
- Tool **không đọc và không lưu** cookie, token hay mật khẩu Zalo.
- Tin nhắn chỉ được giữ trong RAM để hiển thị, không ghi ra đĩa.
- Ảnh chụp DOM trong `debug/` chỉ được tạo khi bạn bấm Chẩn đoán. Ảnh đã bỏ script, link và ảnh, nhưng **vẫn chứa nội dung tin nhắn đang hiển thị**, nên xóa đi sau khi chỉnh xong selector.
- Giao diện chỉ mở trên máy này (127.0.0.1).

## Chế độ đọc

| Chế độ | Cách đọc | Ghi chú |
|---|---|---|
| Xem trước (mặc định) | Đọc dòng tin cuối của nhóm có số chưa đọc | **Tin vẫn chưa đọc** trên Zalo. Nếu có nhiều tin chưa đọc, chỉ thấy tin cuối; tool ghi rõ còn bao nhiêu tin khác. |
| Mở hội thoại | Bấm vào nhóm có tin chưa đọc để đọc đủ | Đọc đủ các tin, nhưng **Zalo sẽ đánh dấu đã đọc** và người gửi thấy "đã xem". |

## Cấu trúc

```
config.yaml           cấu hình: danh sách nhóm, chu kỳ đọc, selector Zalo Web
app/server.py         web server (FastAPI) + WebSocket đẩy tin realtime
app/zalo_reader.py    điều khiển trình duyệt (Playwright), vòng lặp đọc tin
app/js/extract.js     đoạn JS chạy trong trang Zalo để đọc danh sách / tin nhắn
app/js/diagnose.js    đoạn JS chẩn đoán cấu trúc trang
app/static/index.html giao diện
```
