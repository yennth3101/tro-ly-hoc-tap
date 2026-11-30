# Hệ thống Trợ lý Học tập

Ứng dụng web tích hợp AI (Claude) hỗ trợ dạy và học ở bậc đại học. Công nghệ: Python 3.10+, Flask, SQLite, Claude API (`claude-sonnet-5-5`), máy chủ Waitress.

## Chức năng

### Phân hệ Giảng viên
1. **Quản lý học liệu**
   - Tải tài liệu PDF, Word (.docx), PowerPoint (.pptx), TXT, MD; tải được nhiều tệp cùng lúc.
   - Phân loại theo học phần › chương › bài học (mục *Cấu trúc chương / bài*).
   - Chỉnh sửa, bổ sung nội dung, thay tệp, ẩn/hiện với sinh viên, chuyển chương/bài, xoá; thao tác hàng loạt.
   - Đưa vào hoặc gỡ khỏi **kho tri thức AI**: tài liệu được chia đoạn và đánh chỉ mục để AI tra cứu.
2. **Soạn bài giảng bằng AI**
   - Chọn tài liệu hoặc cả chương làm nguồn.
   - Yêu cầu AI tạo: mục tiêu bài học, tóm tắt nội dung, nội dung bài giảng (tiến trình dạy học), ví dụ minh hoạ, câu hỏi ôn tập.
   - Chỉnh sửa từng phần, tạo lại từng phần, xem trước. Đánh dấu “đã rà soát” trước khi công bố.
3. **Xuất bài giảng theo mẫu**
   - Tải lên mẫu Word hoặc PowerPoint của khoa/trường, có đặt các ô như `{{muc_tieu}}`, `{{noi_dung}}`.
   - Ô tự đặt (VD `{{phuong_phap_day_hoc}}`): AI tự viết nội dung theo tên ô.
   - PowerPoint: một slide mẫu chứa `{{slide_tieu_de}}`/`{{slide_noi_dung}}` được nhân thành các slide nội dung do AI tạo, kèm ghi chú lời giảng.
   - Tải về tệp DOCX hoặc PPTX. Có sẵn mẫu giáo án Word và mẫu trình chiếu để dùng ngay hoặc làm mẫu chỉnh sửa.
4. **Ngân hàng câu hỏi và đề kiểm tra**
   - AI tạo câu hỏi trắc nghiệm từ tài liệu của chương/bài theo số câu từng mức độ. Câu AI tạo vào hàng **chờ duyệt**; giảng viên duyệt, sửa từng câu (có nút “Lưu và duyệt câu tiếp theo”) hoặc duyệt hàng loạt.
   - Phân loại theo chương, chủ đề, thành phần kiến thức/kỹ năng, mức độ nhận thức (Nhận biết, Thông hiểu, Vận dụng, Vận dụng cao).
   - Mỗi câu có đáp án, giải thích và **mô tả lỗi của từng phương án nhiễu**, dùng để phân loại lỗi của sinh viên.
   - Tạo đề kiểm tra theo ma trận chương × mức độ. Đặt thời gian làm bài, số lượt, giờ mở/đóng, cho xem đáp án hay không. Xuất đề và đáp án ra Word.
5. **Theo dõi kết quả học tập**
   - Điểm và số lần làm bài của từng sinh viên.
   - Tiến bộ qua các bài kiểm tra (biểu đồ, chỉ số tăng/giảm).
   - Tỉ lệ hoàn thành bài học.
   - Kết quả theo chương, chủ đề, mức độ; thống kê theo từng đề (phân bố điểm).
   - Trang chi tiết từng sinh viên; xuất bảng kết quả ra CSV.
6. **Phân tích lỗi của người học**
   - Câu hỏi thường sai, kèm phương án sai hay bị chọn.
   - Kiến thức/kỹ năng còn yếu.
   - Lỗi phân loại theo thành phần kiến thức; lỗi phổ biến của cả lớp (số sinh viên mắc).
   - AI đề xuất nội dung cần bổ sung hoặc dạy lại. Lọc được theo chương hoặc theo đề.

### Phân hệ Sinh viên
1. **Đọc và khai thác tài liệu**: chọn học phần › chương › bài học, đọc tài liệu và bài giảng, tải tệp gốc, đánh dấu “đã học xong”.
2. **Học với trợ lý AI** (chỉ dựa trên tài liệu giảng viên tải lên, có dẫn nguồn). Chọn phạm vi chương/bài và một trong các chế độ:
   - Hỏi đáp.
   - Giải thích khái niệm khó.
   - Cho ví dụ.
   - Hướng dẫn giải bài tập: gợi mở từng bước, không giải hộ.
   - Kiểm tra mức độ hiểu bài: AI đặt từng câu hỏi, chấm và tổng kết.
3. **Làm bài trắc nghiệm**
   - Làm đề được giao (có đồng hồ đếm giờ, tự nộp khi hết giờ) hoặc tự luyện tập theo chương/bài/mức độ.
   - Nộp bài là có điểm ngay, xem đáp án đúng, giải thích và lỗi tương ứng với lựa chọn sai.
   - Mục **Nội dung cần học lại** gợi ý đúng tài liệu cần đọc lại; nút “AI giải thích vì sao tôi sai”.
4. **Theo dõi tiến trình học tập**: điểm số, biểu đồ tiến bộ, tỉ lệ hoàn thành, kết quả theo chủ đề và chương, khuyến nghị việc nên học tiếp theo, kèm lời khuyên cá nhân từ AI.

---

## 1. Cài đặt trên Windows (nhanh nhất)

1. Cài [Python 3.10 trở lên](https://www.python.org/downloads/). Khi cài, nhớ tích **Add Python to PATH**.
2. Chép thư mục `tro_ly_hoc_tap` vào máy (ví dụ `D:\tro_ly_hoc_tap`).
3. Lấy khoá API Claude tại https://console.anthropic.com, mục **API Keys**.
4. Nhấp đúp **`tao-giang-vien.bat`** để tạo tài khoản giảng viên. Lần đầu sẽ tự cài thư viện, mất 1–2 phút.
5. Nhấp đúp **`chay.bat`**. Lần đầu, tệp `.env` được tạo. Mở tệp đó bằng Notepad, dán khoá vào dòng `ANTHROPIC_API_KEY=`, lưu lại, rồi chạy lại `chay.bat`.
6. Mở trình duyệt vào **http://localhost:8000**.

Sinh viên cùng mạng LAN truy cập bằng `http://<IP-máy-chủ>:8000`. Xem IP bằng lệnh `ipconfig`, và cho phép ứng dụng qua Windows Firewall khi được hỏi.

## 2. Cài đặt bằng dòng lệnh

```bash
cd tro_ly_hoc_tap
python -m venv .venv
# Windows: .venv\Scripts\activate     macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env          # điền ANTHROPIC_API_KEY
python app.py create-teacher
python app.py run             # cổng 8000; "python app.py dev" để phát triển
```

> **Nâng cấp từ phiên bản trước:** cấu trúc dữ liệu đã thay đổi (thêm chương/bài, đề kiểm tra…). Nếu đã chạy bản cũ, hãy xoá hoặc đổi tên tệp `instance/trolyhoctap.db` rồi tạo lại tài khoản giảng viên.

## 3. Quy trình sử dụng gợi ý

**Giảng viên**
1. Vào **Học phần** để tạo học phần, rồi vào **Cấu trúc chương / bài** để tạo chương và bài học.
2. Vào **Quản lý học liệu** để tải tài liệu, chọn chương/bài và để chọn sẵn “Đưa vào kho tri thức AI”.
3. Vào **Ngân hàng câu hỏi** để AI tạo câu hỏi theo chương, rồi duyệt và sửa. Sau đó tạo **Đề kiểm tra** và công bố.
4. Vào **Soạn bài giảng** để AI tạo từng phần, rồi rà soát, lưu và công bố. Vào **Xuất bài giảng theo mẫu** để tải DOCX/PPTX.
5. Gửi **mã lớp** (6 ký tự, xem ở Tổng quan) cho sinh viên. Theo dõi tại **Kết quả học tập** và **Phân tích lỗi**.

**Sinh viên:** đăng ký bằng mã lớp, rồi đọc tài liệu, học với trợ lý AI, làm bài và xem tiến trình.

### Cách làm mẫu Word/PowerPoint riêng
- Mở mẫu của khoa trong Word/PowerPoint và gõ các ô `{{ten_o}}` vào đúng chỗ. Danh sách ô chuẩn có trong trang **Mẫu của tôi**.
- Ô đứng riêng một đoạn (như `{{noi_dung}}`) sẽ được thay bằng nhiều đoạn có tiêu đề và gạch đầu dòng, theo kiểu chữ của mẫu.
- PowerPoint: tạo một slide có tiêu đề `{{slide_tieu_de}}` và nội dung `{{slide_noi_dung}}`. Hệ thống nhân slide này thành các slide nội dung, giữ nguyên bố cục, màu và phông.
- Tải mẫu ví dụ trong ứng dụng để xem cách đặt ô.

## 4. Gửi link cho sinh viên

Có hai cách. Cả hai đều cho một link `https://…` để sinh viên mở trên điện thoại hoặc máy tính ở bất kỳ đâu.

### Cách A — Chia sẻ nhanh từ máy của bạn (miễn phí, dùng ngay)
1. Nhấp đúp **`chia-se-link.bat`**. Lần đầu, tệp sẽ cài công cụ `cloudflared` của Cloudflare (qua winget); cài xong thì chạy lại.
2. Cửa sổ hiện một link dạng `https://ten-ngau-nhien.trycloudflare.com`. Mở link đó, đăng nhập giảng viên.
3. Ở **Tổng quan**, bấm **Sao chép link** trong khung “Link mời sinh viên” rồi gửi cho sinh viên. Sinh viên mở link là đến trang đăng ký, mã lớp đã điền sẵn.

Giới hạn của cách A:
- Máy tính phải **bật và giữ hai cửa sổ** trong suốt thời gian sinh viên học.
- **Link đổi mỗi lần chạy lại**, nên phải gửi lại link mới.
- Phù hợp cho buổi học, buổi kiểm tra trên lớp.

### Cách B — Đưa lên máy chủ đám mây (link cố định, chạy 24/7)
Thư mục đã có sẵn `Dockerfile` và `render.yaml` để triển khai lên [Render](https://render.com). Có thể dùng Railway, Fly.io hoặc VPS tương tự.
1. Tạo kho GitHub (riêng tư) và tải toàn bộ thư mục `tro_ly_hoc_tap` lên. Có thể dùng GitHub Desktop hoặc kéo-thả tệp trên github.com. **Không** tải lên tệp `.env` và thư mục `instance`.
2. Trên Render chọn **New › Blueprint**, rồi chọn kho vừa tạo. Render đọc `render.yaml` và tạo dịch vụ có ổ đĩa lưu dữ liệu.
3. Nhập các biến môi trường:
   - `ANTHROPIC_API_KEY`: khoá API Claude.
   - `ADMIN_USERNAME`, `ADMIN_PASSWORD`, `ADMIN_NAME`: tài khoản giảng viên được tạo tự động ở lần chạy đầu.
4. Đợi triển khai xong. Render cấp link cố định dạng `https://tro-ly-hoc-tap.onrender.com`; có thể gắn tên miền riêng của trường.
5. Đăng nhập, rồi gửi **Link mời sinh viên** ở trang Tổng quan.

Chi phí: Render yêu cầu gói trả phí (khoảng 7 USD/tháng, cộng ổ đĩa 1 GB) để dữ liệu không bị mất khi khởi động lại. Gói miễn phí **không** giữ được cơ sở dữ liệu.

Cách khác, nếu trường có máy chủ: chạy `python app.py run` với biến `TRUST_PROXY=1`, đặt Nginx/IIS có HTTPS phía trước (Nginx thêm `proxy_buffering off;` và `client_max_body_size 60m;`).

### An toàn khi công khai link
- Mật khẩu được băm. Đăng nhập sai 5 lần thì tài khoản bị khoá 10 phút. Có chống giả mạo form (CSRF).
- Chỉ người có **mã lớp** mới vào được học phần. Có thể đổi mã lớp ở trang Học phần nếu mã bị lộ.
- Khoá API Claude chỉ nằm trên máy chủ, sinh viên không thấy.
- Nên đặt giới hạn chi tiêu hằng tháng trong Anthropic Console vì sinh viên dùng trợ lý AI sẽ phát sinh chi phí.

## 5. Sao lưu và chi phí

- **Sao lưu:** dữ liệu nằm trong thư mục `instance/`, gồm `trolyhoctap.db` và `uploads/` chứa tệp gốc và mẫu. Định kỳ chép cả thư mục này.
- **Chi phí AI:** tính theo lượng chữ (`claude-sonnet-5-5`: 2 USD / 1 triệu token đầu vào, 10 USD / 1 triệu token đầu ra).
  - Khi soạn bài giảng, tài liệu nguồn được lưu đệm (prompt caching) giữa các phần nên chỉ tốn nhiều ở lần đầu.
  - Có thể đặt giới hạn chi tiêu hằng tháng trong Anthropic Console.
- **Khi không có khoá API:** hệ thống vẫn chạy. Trợ lý trả về đoạn tài liệu liên quan, và xuất PowerPoint dựng slide theo tiêu đề của bài giảng.

## 6. Cấu trúc mã nguồn

```
app.py            Điểm khởi chạy và lệnh quản trị (run, dev, init, create-teacher)
core.py           Ứng dụng Flask, đăng nhập, phân quyền, học phần, tiện ích chung
views_teacher.py  Phân hệ Giảng viên
views_student.py  Phân hệ Sinh viên
analytics.py      Thống kê kết quả, phân loại lỗi, tiến bộ, tỉ lệ hoàn thành
ai.py             Gọi Claude: prompt cho từng chức năng
db.py             Lược đồ SQLite, kho tri thức (chia đoạn + tìm kiếm toàn văn FTS5)
docs.py           Đọc PDF/DOCX/PPTX, điền mẫu Word/PowerPoint, xuất đề
templates/, static/  Giao diện
```
