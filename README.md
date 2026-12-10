# vietnamese-credibility-checker

Hệ thống hỗ trợ đánh giá độ tin cậy thông tin tiếng Việt: 3 cổng nhập (URL, văn bản, OCR có điều kiện), lõi 4 lớp
(Nguồn, Ngôn ngữ, Kiểm chứng, Đối chiếu chéo), trả về điểm + bằng chứng, không phán quyết thật/giả.
Thiết kế: tài liệu chốt v4.

## Trạng thái (Tuần 2, cập nhật 10/12/2026)

| Thành phần | Trạng thái |
|---|---|
| `schemas.py` (hợp đồng JSON mục 5) | Xong |
| `scoring.py` (trọng số động, ngưỡng 70/40, Override L3, khóa nguồn L1, trần TRUNG BÌNH, banner L4; `REFUTE_BLOCK_HIGH=1` bật sẵn, `MULTI_SOURCE_CAP` chờ Dev) | Xong, có test |
| `utils/text_norm.py` (NFC, dấu thanh cũ/mới, ranh giới từ, đ→d, alias `;` `\|`, chuẩn hóa số) | Xong, có test |
| `modules/stance.py` Bậc 1 (luật đầu tiêu đề) | Xong, có test |
| `rss/` (find_rss, collector, backup_db): thu tin có điều kiện, robots.txt, chống trùng, báo cáo chất lượng | Xong, có test; đang thu thật |
| `modules/language.py` + `train_l2.py` (Lớp 2: TF-IDF + LR hiệu chuẩn trên ReINTEL) | Đã chạy thật: AUC 0,865 (20% bài mới nhất); [2c] đã chốt 05/12 (không đưa dấu hiệu trình bày vào mô hình); chờ [5] tin RSS |
| `modules/source.py` + `utils/domain_check.py`, `page_extract.py`, `rdap.py` (Lớp 1: tải trang an toàn, tiêu đề/sapo/tác giả/ngày, nhóm tên miền A/B/D, phát hiện giả dạng, tuổi tên miền qua RDAP) | Xong, có test; đã chạy thử 26 URL thật (07/12); rubric dự thảo; 10/12: link không tồn tại bị chấm THẤP, trang chặn tải tự động nhận tiêu đề + sapo do người dùng dán |
| `modules/factcheck.py`, `crosssource.py` (Lớp 3, 4) | Khung + mô tả việc cần làm (Tuần 3–4) |
| Frontend React (Vite + Tailwind) | Chạy được với mock và chế độ thật (Lớp 1 + 2) |

`MOCK_MODE=1` (mặc định): API trả kịch bản giả lập để dựng giao diện. `MOCK_MODE=0`: gọi các lớp thật; lớp nào
chưa cài trả `status="error"` và bị loại khỏi gộp điểm, request không bị hỏng.

## Chạy backend (Windows PowerShell, từ thư mục gốc repo)

```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r backend\requirements.txt
copy .env.example .env
uvicorn backend.main:app --reload
```
Swagger: http://127.0.0.1:8000/docs — thử `POST /api/v1/analyze` với `mock_scenario` = `auto`, `unverified`,
`high`, `override`, `refute`, `provenance`, `insufficient`.

Kiểm thử: `python -m pytest -q`

## Chạy frontend (cửa sổ terminal thứ 2)

```powershell
cd frontend
npm install
npm run dev
```
Mở http://localhost:5173 (Vite chuyển tiếp `/api` sang cổng 8000).

## Thu tin RSS (Tuần 2)

Danh sách feed nằm ở `backend/data/feeds.csv` (cột `lang`, `category`, `poll_minutes`, `active`). Kho tin: `backend/data/rss_archive.sqlite` (không lên GitHub).

```powershell
# 1. Tìm và chấm feed của các báo (chạy trên máy có mạng vào báo VN)
python -m backend.rss.find_rss dantri.com.vn vtv.vn nhandan.vn --csv backend/data/feeds_candidates.csv
#    -> duyệt file, chép dòng cần bật sang feeds.csv (active=1)
# 2. Thu thử một lượt
python -m backend.rss.collector --once
# 3. Thu liên tục (terminal riêng, để máy không ngủ)
python -m backend.rss.collector --loop
# 4. Báo cáo chất lượng: tỉ lệ thành công, tràn, đóng góp riêng của feed chuyên mục, độ trễ, độ phủ giờ
python -m backend.rss.collector --summary --days 3
#    lưu ra file: thêm --save summary.txt (đừng dùng '| Out-File': lỗi mã hóa tiếng Việt trên Windows)
# 5. Sao lưu kho tin khi đang thu (gửi cho người khác / chuyển máy)
python -m backend.rss.backup_db
```

## Lớp 1: chạy thử nhiều URL (06/12)

```powershell
pip install -r backend\requirements.txt          # có thêm trafilatura
python -m backend.check_urls https://tuoitre.vn/... https://vnexpres.net/abc
python -m backend.check_urls --file backend\data\urls_thu.txt --save backend\data\ketqua_url.txt
```
Mỗi link chạy đúng luồng của API (Lớp 1 + Lớp 2 thật) và in: nhóm tên miền, tiêu đề, sapo lấy từ đâu, tác giả, ngày,
điểm từng lớp, điểm tổng; cuối cùng là bảng tổng kết (tỉ lệ tải được, nguồn sapo, có tác giả/ngày, số link bị khóa nguồn).
Lần chạy đầu tải danh sách máy chủ RDAP của IANA và lưu tuổi tên miền vào `backend/data/rdap_cache.json` (30 ngày),
nên chạy trước danh sách link demo. Không có mạng: thêm `--no-rdap` (hoặc `ENABLE_RDAP=0` trong `.env`).
Danh sách tên miền: `backend/data/domains.csv` (A/B/D; nhóm D bắt buộc có căn cứ ở cột `basis`, `source_ref`).
Bảng tổng kết chia riêng các link không tải được theo lý do (10/12): link không tồn tại · trang chặn tải tự động ·
lỗi tạm thời / tệp PDF · địa chỉ bị từ chối · không phải bài viết (ảnh, video...).

Bổ sung `domains.csv` (10/12): gợi ý nhóm từ dòng giấy phép ở chân trang chủ, ghi ra bản nháp để người duyệt.
```powershell
python -m backend.domain_license --from-results backend\data\ketqua_url.txt --save backend\data\goiy_tenmien.csv
python -m backend.domain_license cafef.vn kenh14.vn
```
Gợi ý: A = giấy phép báo điện tử / báo chí; A? = tạp chí điện tử (nhóm chốt A hay B); B = giấy phép trang thông tin
điện tử tổng hợp; MXH = giấy phép mạng xã hội (diễn đàn, cộng đồng: để chưa phân loại); ? = không thấy giấy phép
hoặc chỉ có số giấy phép mà không rõ loại; bỏ qua = IP / tên miền giả dạng (không tải, không vào bản nháp). Script KHÔNG ghi vào `domains.csv`: mở từng trang chủ đối chiếu, điền
`name`, `basis`, `source_ref` (số giấy phép + ngày xem) rồi mới chép 6 cột đầu sang. Nhóm D chỉ thêm khi có cảnh báo
của tingia.gov.vn hoặc cơ quan công an (ghi link vào `source_ref`).

## Lớp 2: huấn luyện mô hình cách trình bày (Tuần 2)

```powershell
pip install -r backend/requirements.txt
python -m backend.train_l2 D:\do-an\data\reintel_train.csv --rss-db backend\data\rss_archive.sqlite
```

Tạo `backend/data/l2_model.joblib` (không lên GitHub), `backend/data/l2_report.json` (số liệu cho báo cáo)
và `backend/data/l2_ketqua.txt` (toàn bộ phần in ra màn hình, UTF-8).
Mặc định: lọc từ 2020, bỏ bài thiếu ngày, che link + từ khóa dịch bệnh/Trung Quốc, đánh giá 80/20 theo thời gian,
hiệu chuẩn sigmoid, mô hình cuối học lại trên toàn bộ dữ liệu đã lọc. Chạy lại khi đổi máy hoặc đổi phiên bản scikit-learn.
Mô hình chỉ thấy từ ngữ (chữ thường, bỏ emoji/dấu câu). Phần [2c] đo xem dấu hiệu trình bày (IN HOA, '!', emoji,
từ giật gân) có gắn với nhãn trong ReINTEL không; chỉ khi khác biệt AUC có CI không chứa 0 mới cân nhắc `--with-style`.

Chấm thử và xem từ nào kéo điểm lên/xuống (cần mô hình đã huấn luyện):

```powershell
python -m backend.modules.language "đoạn văn cần chấm"
python -m backend.modules.language --file backend\data\l2_cau_thu.txt   # 6 câu thử hư cấu, mỗi kiểu viết một câu
```

## Quy ước đã chốt khi dựng khung (bổ sung cho v4)

- Trạng thái THẤP và CHƯA ĐỦ BẰNG CHỨNG tách riêng; CHƯA ĐỦ BẰNG CHỨNG trả `score = null`.
- Lớp 4 chỉ có `provenance_match`, không có nguồn độc lập thứ 2 → `status = no_match`, `independent_sources_count = 1`,
  vẫn trả evidence bài gốc; với văn bản thuần kết quả là CHƯA ĐỦ BẰNG CHỨNG kèm câu giải thích riêng (Phương án A).
  Lớp 1 KHÔNG chấm tên miền bài gốc (giữ đo ablation sạch; cosine cao không chứng minh văn bản chưa bị sửa).
- Đầu vào văn bản tối thiểu 5 từ (tít báo, tin 1 dòng vẫn kiểm tra được). Dưới 15 từ, Lớp 2 'không áp dụng'
  (chốt 05/12 bằng AUC nhóm bài ngắn của ReINTEL); Lớp 3/4 vẫn chạy.
- URL mạng xã hội đóng (facebook.com, tiktok.com, zalo.me...) bị từ chối ngay ở request, kèm hướng dẫn dán văn bản.
- `key_entities` rỗng → không bao giờ kích hoạt Override.
- `TAU_L3` để trống → Override tắt (mock dùng 0.85 để minh họa).
- Mức được xếp theo điểm nguyên /100 (`overall.score_100`, làm tròn nửa lên từ điểm 3 chữ số), đúng con số giao diện
  hiển thị; ngưỡng trả kèm trong `overall.level_thresholds`, giao diện không giữ bản sao ngưỡng nào.
- Ngữ nghĩa đếm nguồn ở Lớp 4: `independent_sources_count` = số cụm nguồn báo khác nhau tìm thấy (gồm cả bài gốc
  provenance), `is_independent_source` của evidence = có được tính vào con số đó; "xác nhận" chỉ nằm ở
  `supporting_sources_count` (không bao giờ gồm bài provenance).
- Luật v4.1 cho Lớp 4 REFUTE (chỉ luật rời rạc, không dùng hệ số trừ liên tục):
  - `REFUTE_BLOCK_HIGH=1` bật sẵn từ 01/12, chốt trước khi đo (chi phí sai lầm bất đối xứng).
  - `REFUTE_MULTI_SOURCE_CAP=0.39` (phải dưới ngưỡng TRUNG BÌNH 0,40) chỉ bật nếu trên Dev 40 cặp có <= 1 REFUTE sai và rule_v1 không có mẫu bắt sai
    mang tính hệ thống; báo cáo Precision(REFUTE) kèm KTC 95% trên Test 80 cặp.
  - Quyết định ghi thành mục v4.1 và commit trước tag `v1.0-eval-freeze`.
- Provenance (Tuần 4): căn chỉnh token `utils.text_norm.align_reference` (title + sapo vs đầu vào) thay cho cosine;
  `identical` chỉ True khi không có token nào khác; ngưỡng chốt trên cặp tạo từ rss_archive, không dùng Tập 3.
  Giới hạn: rss_archive chỉ có title + sapo nên người dùng chỉ chép phần thân bài sẽ không được nhận diện.

## Nhật ký quyết định v4.1 (dùng cho Chương 3)

| Ngày | Quyết định | Lý do chính |
|---|---|---|
| 01/12 | Bỏ hệ số trừ liên tục khi Lớp 4 REFUTE; `REFUTE_BLOCK_HIGH=1` bật sẵn; `REFUTE_MULTI_SOURCE_CAP` chờ Dev | Không có Dev chứa điểm L1/L2; chi phí sai lầm bất đối xứng |
| 01/12 | Lớp 1 không chấm tên miền bài gốc provenance; provenance đo bằng căn chỉnh token | Chép rồi sửa chữ vẫn có cosine cao; giữ ablation sạch |
| 02/12 | Đầu vào tối thiểu 5 từ; dưới 15 từ Lớp 2 'không áp dụng' | Tít báo/tin 1 dòng là dạng lan truyền phổ biến; Lớp 3/4 hợp với câu ngắn |
| 02/12 | Theo dõi riêng nhóm truy vấn 5–14 từ ở Lớp 4 (Tuần 4) | Câu ngắn chung chung dễ kéo nhầm bài cùng chủ đề thành SUPPORT |
| 02/12 | KHÔNG rút Lớp 2 khỏi điểm khi đã có báo xác nhận; chỉ thêm câu giải thích "có báo xác nhận nhưng giật tít" | Lớp 4 MVP gắn SUPPORT theo chủ đề, Lớp 2 là phanh an toàn với tin xuyên tạc sự kiện có thật; khung CRAAP tính cả cách trình bày |
| 02/12 | Giao diện gọi Lớp 2 là "Cách trình bày" + chú thích; khóa JSON giữ `language` | Tránh đọc điểm Lớp 2 thấp thành "tin sai" |
| 02/12 | Đo Lớp 2 trên 2 nhóm "giật tít + đúng" / "giật tít + sai" ở Tuần 3 (sau khi có mô hình L2); KHÔNG đưa vào Tập 3 | Chống rò rỉ Test; mục tiêu là đo mức tách biệt, không phải "gắn nhầm cờ" |
| 03/12 | Phạm vi: tin mới (Lớp 4, 48h) + tin đồn đã từng kiểm chứng ở mọi thời điểm (kho Lớp 3); sự kiện cũ ngoài kho -> chưa đủ bằng chứng. Mở rộng "lịch sử" bằng kho Lớp 3, không nới cửa sổ Lớp 4. Tuần 4 (tùy chọn): mục "Bài liên quan trước đây" từ rss_archive, KHÔNG tính điểm, trường JSON riêng ngoài `evidences`, luôn chặn `published_at <= t_check` | Không hệ thống nào phủ toàn bộ lịch sử; nới cửa sổ làm bài cũ cùng chủ đề thành SUPPORT nhầm; chặn rò rỉ thời gian khi đánh giá Tập 3 |
| 03/12 | Bản chính chỉ nguồn tiếng Việt; nguồn nước ngoài là mở rộng có điều kiện (Tuần 5–6), hiển thị riêng, chưa tính vào nguồn độc lập. Tuần 2 thêm cột `lang` cho rss_archive; Tuần 4 đo tỉ lệ câu hỏi về sự kiện quốc tế mà Lớp 4 không tìm thấy. Claim tiếng Anh trong Lớp 3 bắt buộc có alias tiếng Việt cho phần sự kiện/số liệu, không chỉ tên riêng | Khó nhất là stance và gộp trùng bài dịch giữa 2 ngôn ngữ; tên riêng Latin giống nhau ở 2 ngôn ngữ nên chỉ khớp tên là chưa đủ chặn override nhầm |
| 05/12 | Lớp 2 v1: TF-IDF + LR hiệu chuẩn sigmoid trên ReINTEL (4.151 bài, 01–09/2020), che link + từ khóa dịch/TQ; giữ `L2_MIN_WORDS = 15` | AUC 0,865 trên 20% bài mới nhất; che chỉ mất 0,012 AUC (trong CI); dưới 15 từ chỉ có khoảng 14 bài nhãn 1 nên không đủ căn cứ áp dụng |
| 05/12 | Diễn giải điểm Lớp 2 theo 3 dải P (< 0,10 / 0,10–0,30 / ≥ 0,30) lấy từ bảng tin cậy; dấu hiệu trình bày ghi "không tính vào điểm"; câu "có báo xác nhận nhưng…" và câu "cách trình bày trung tính" dùng chung `scoring.l2_band()` (thẻ Lớp 2, giả lập, giải thích tổng), không gọi là "giật tít" | Mô hình chữ thường hóa, bỏ emoji nên không thấy kiểu chữ; điểm 82 (P = 0,18) là mức quanh nền ReINTEL, không phải "gần đáng tin" |
| 05/12 | Dấu hiệu trình bày KHÔNG đưa vào mô hình (giữ dạng giải thích) theo tiêu chí đặt trước: [2c] cho AUC 0,867 -> 0,881, chênh +0,014 (CI -0,004 đến +0,032, chứa 0) | '!' (gấp 3,9) và emoji (gấp 1,9) có gắn nhãn nhưng trùng thông tin với từ ngữ khẩu ngữ mô hình đã thấy; IN HOA chỉ gấp 1,3; không đổi tiêu chí sau khi đã xem số |
| 05/12 | Bỏ "khẩn cấp" khỏi từ giật gân; "sốc" không tính khi là thuật ngữ y khoa (sốc phản vệ, sốc nhiệt...) | [2c]: "khẩn cấp" 72 bài, chỉ 8% nhãn 1 (nền 16%), là từ văn bản công vụ; gắn cờ "giật gân" cho nó là sai nghĩa |
| 06/12 | Ngưỡng 70/40 theo khung GVHD đề xuất (buổi họp 06/12); trần "chưa đối chiếu nội dung" = `LEVEL_HIGH − 0,01` (0,69), trần khóa ở THẤP = `LEVEL_MEDIUM − 0,01` (0,39), đều tính từ ngưỡng và kiểm bất biến khi khởi động; xếp mức theo điểm nguyên /100; điểm từng thẻ lớp tô màu theo mức riêng của lớp (`band`) | Đổi ngưỡng mà quên trần thì tin chưa đối chiếu lên được CAO; chạy thử với ngưỡng mới: văn bản bị 2 báo bác bỏ (0,422) chuyển từ THẤP sang TRUNG BÌNH khi luật (b) còn tắt, quyết luật (b) khi làm lại Lớp 4; thẻ Lớp 2 được 70 điểm không còn hiện xanh cạnh câu cảnh báo |
| 06/12 | Lớp 1 v1, rubric dự thảo: A 75 (07/12: 90) · B 60 · chưa phân loại 50; +5 tác giả, +5 ngày đăng; chỉ với tên miền chưa phân loại: tuổi tên miền qua RDAP (< 6 tháng −15, > 2 năm +5, không tra được 0), đuôi giá rẻ −5; http chỉ ghi chú. Không dùng python-whois | IANA không ghi WHOIS/RDAP cho .vn; timeout của python-whois không áp cho bước hỏi IANA; RDAP là nguồn chính thức cho gTLD từ 28/01/2025. Tác giả dễ giả nên chỉ +5. HTTPS không cộng điểm (58% trang lừa đảo đã dùng HTTPS từ 2019) |
| 06/12 | Lớp 1 chỉ CỘNG điểm khi tải được bài (kể cả bài "không tồn tại" trả HTTP 200: chuyển về trang chủ hoặc trang "không tìm thấy"); tên miền bị cảnh báo / giả dạng vẫn bị chấm thấp dù không tải được | Link bịa trên tên miền báo thật không được hưởng điểm nhóm A |
| 06/12 | Luật khóa nguồn (`SOURCE_LOCK=1`, chờ nhóm chốt): tên miền nhóm D có căn cứ, giả dạng rõ báo nhóm A (lệch 1–2 ký tự, khác đuôi ngoài .vn, tên báo ở tên miền con, tên báo + phần chung chung, ký tự giả Latin) hoặc link dạng địa chỉ IP → Lớp 1 = 10, tổng tối đa 0,39 (THẤP). "Chứa tên báo" khác chỉ cảnh báo (25 điểm, không khóa) | Chỉ có Lớp 1 + 2 thì tên miền giả (Lớp 1 = 10) viết chuyên nghiệp (Lớp 2 = 90–95) vẫn ra 46–48 TRUNG BÌNH. Chạy thử luật lệch ký tự: bắt sót dantri-vn.com, báo nhầm vtv.vn và tuoitrethudo.vn, nên so khớp danh sách trước và tách cờ mạnh/yếu |
| 06/12 | Giữ luật CẮT trần 0,69 khi chưa đối chiếu nội dung, không nén dải 40–100 về 40–69 | Nén phạt cả bài chưa chạm trần (60 → 50, 69 → 54) và khó giải thích; cắt giữ nguyên mọi điểm dưới 69, phần phân biệt nguồn nằm ở thẻ Lớp 1 và dòng Cách tính điểm (vd Tuổi Trẻ cộng 90, trang lạ cộng 76, cùng dừng ở 69) |
| 06/12 | Sapo cho Lớp 2: thẻ sapo trên trang → og/meta description (≥ 10 từ, khác tiêu đề, ≥ 20% cặp âm tiết có trong tiêu đề + thân bài) → đoạn mở đầu; bỏ tiền tố "TTO - ", "(Dân trí) - " | trafilatura đã đọc og:description nhưng không đưa sapo trên trang vào thân bài; trang lạ có thể chỉ có khẩu hiệu chung cả site; tiền tố tòa soạn không phải cách viết |
| 07/12 | Điểm gốc nhóm A từ 75 lên 90 (báo nhóm A đủ tác giả + ngày đăng = 100) | Thang hiển thị /100 mà Lớp 1 tối đa 85 dễ hiểu nhầm là "thiếu 15 điểm"; điểm Lớp 1 đo số tiêu chí nguồn đạt được, phần chưa kiểm chứng nội dung đã có trần 0,69. Tác động phụ cần xem lại khi làm Lớp 4: chỉ có L1 + L2 thì bài nhóm A bị Lớp 2 cảnh báo (30) vẫn ra 69 (trước 61); với L4 ở 0,5 và L2 = 70, bài nhóm A lên 74 (CAO). Khoảng cách A–B (30) rộng hơn B–chưa phân loại (10) là có chủ ý: trang tổng hợp không phải cơ quan báo chí |
| 07/12 | Vá sau lần chạy thật 26 link: bị chuyển sang trang `/404` tính là bài không tồn tại; thẻ sapo phải liên quan tới bài (≥ 12% cặp âm tiết có trong tiêu đề + thân bài); tác giả chỉ giữ tên người; Lớp 2 không chấm văn bản không phải tiếng Việt có dấu; bỏ tiền tố tòa soạn có dấu chấm ("VOV.VN - "). Lao Động chặn tải tự động bằng cookie JavaScript: không lách, ghi là giới hạn | Chạy thật: link bịa VnExpress được 85 điểm nguồn; VTC lấy hộp quảng cáo làm sapo; 20/21 trang được +5 tác giả vì tên báo bị tính là tác giả; trang rao bán tên miền tiếng Anh được Lớp 2 chấm 93 |
| 10/12 | Lỗi tải trang chia 5 loại (`FetchError.kind`: dead, blocked, unavailable, unsafe, not_article). **Link không tồn tại** (HTTP 404/410, bị chuyển về trang chủ hoặc trang 404, tên miền không phân giải được trong khi tên miền kiểm tra vẫn phân giải được) → Lớp 1 = 10 điểm + khóa nguồn `dead_link` (mức THẤP), câu giải thích nói rõ link có thể bị bịa (vd do AI), bài đã bị gỡ hoặc gõ sai. **Trang chặn tải tự động** (HTTP 401/403/429/451, trang chờ chống bot, trang chỉ chạy JavaScript) và **lỗi tạm thời** → không chấm, mời người dùng tự mở link rồi dán tiêu đề + sapo: Lớp 1 chấm theo tên miền (không xét tác giả, ngày đăng), Lớp 2 chấm phần dán, kết quả ghi "nội dung do người dùng dán". Link không tồn tại KHÔNG nhận nội dung dán. Giao diện thêm nút Xóa cho ô link và ô văn bản. Văn bản gửi kèm URL chỉ vào phân tích qua đường dán (không gán thẳng `ctx.text`); dán 1 dòng dài thì tiêu đề chỉ lấy câu đầu (≤ 40 từ); link ảnh/video là `not_article` (không mời dán), tệp PDF vẫn mời dán | Demo 09/12: link bịa chỉ ra "Chưa đủ bằng chứng" (xám), không cảnh báo được link do AI bịa; laodong.vn (cookie JavaScript chống bot) không chấm được lớp nào. Không lách cơ chế chặn của báo. Không nhận nội dung dán cho link không tồn tại vì người dùng có thể dán nhầm tin nhắn chuyển tiếp thay cho bài, mở lại đúng lỗ hổng link bịa. Mất mạng không bị tính là link bịa (kiểm tra thêm tên miền đối chứng). Giới hạn: với trang chặn tải, hệ thống không tự phân biệt link thật với link bịa mà dựa vào người dùng mở link |

## Dữ liệu không đưa lên GitHub

ReINTEL (giấy phép chưa rõ), `rss_archive.sqlite`, chỉ mục FAISS, mô hình đã huấn luyện — xem `.gitignore`.
Script kiểm chứng Tuần 1 (`week1-scripts`) chép vào `notebooks/week1/`.
