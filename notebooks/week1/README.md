# Bộ script Bước C (Tuần 1)

Cài đặt (nên dùng môi trường ảo):
    python -m venv .venv
    .venv\Scripts\activate          (Windows)   |   source .venv/bin/activate  (macOS/Linux)
    pip install -r requirements-week1.txt

Thứ tự gợi ý
1. test_rss.py            Đọc RSS các báo, báo cáo chất lượng, tạo rss_archive.sqlite. Chạy ngay hôm nay,
                          rồi chạy lại vài lần mỗi ngày để dữ liệu tích lũy (sau này thay bằng scheduler).
                          Sửa FEEDS nếu báo nào báo lỗi (mở trang /rss của báo để lấy link đúng).
2. measure_ram.py         Đo RAM/độ trễ trên máy 16 GB:  python measure_ram.py --nli --phobert
                          Lần đầu sẽ tải model từ Hugging Face (vài GB). Mở Task Manager song song.
3. factcheck_pilot.py     Thử Google Fact Check API với 20 claim (xem hướng dẫn ở đầu file).
                          API key đặt bằng biến môi trường FACTCHECK_API_KEY, KHÔNG commit lên GitHub.
4. inspect_reintel.py     Soi ReINTEL khi đã có file:  python inspect_reintel.py ten_file.csv

Lưu ý
- measure_ram.py chưa được chạy thử trong môi trường soạn thảo (cần tải model), 3 script còn lại đã chạy thử bằng dữ liệu giả.
- Thêm vào .gitignore: .venv/, factcheck_cache/, *.sqlite, dữ liệu ReINTEL, file chứa key.
- Top từ của inspect_reintel là âm tiết (chưa tách từ), ví dụ "cách" và "ly" tách rời.
