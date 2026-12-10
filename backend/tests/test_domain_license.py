
import pytest

from backend import domain_license as dl
from backend.modules import source


@pytest.mark.parametrize("snippet,group", [
    ("Giấy phép hoạt động báo điện tử số 123/GP-BTTTT do Bộ Thông tin và Truyền thông cấp", "A"),
    ("Báo điện tử Mẫu. Giấy phép số 45/GP-BVHTTDL ngày 1/7/2026", "A"),
    ("Giấy phép số 45/GP-BVHTTDL ngày 1/7/2026", "?"),     # chỉ có số, không có chữ "báo": để người duyệt xem
    ("Tạp chí điện tử Mẫu. Giấy phép số 9/GP-BTTTT", "A?"),
    ("Giấy phép thiết lập trang thông tin điện tử tổng hợp số 2215/GP-TTĐT do Sở TTTT Hà Nội cấp", "B"),
    ("Giấy phép kinh doanh số 0101234567", "?"),
    ("Giấy phép thiết lập mạng xã hội số 363/GP-BTTTT do Bộ Thông tin và Truyền thông cấp", "MXH"),
    ("Diễn đàn Mẫu - Mạng xã hội. Giấy phép số 12/GP-BTTTT", "MXH"),
    ("Giấy phép số 548/GP-BTTTT", "?"),                   # chỉ có số giấy phép: không đủ để gợi ý A
])
def test_classify(snippet, group):
    assert dl.classify(snippet) == group


def test_find_license_takes_footer_and_skips_scripts():
    html = ("<html><body><p>Bài viết về giấy phép lái xe hạng B2 sắp thay đổi</p><script>var gp='giấy phép';</script>"
            "<footer>Cơ quan chủ quản: Bộ Mẫu. Giấy phép hoạt động báo điện tử số 123/GP-BTTTT.</footer></body></html>")
    snippet = dl.find_license(html)
    assert "123/GP-BTTTT" in snippet and dl.classify(snippet) == "A"


def test_suggest_known_domain_is_not_refetched():
    assert dl.suggest("https://tuoitre.vn/a.htm").group == "đã có"


def test_suggest_fetches_homepage(monkeypatch):
    html = "<html><body><footer>Giấy phép thiết lập trang thông tin điện tử tổng hợp số 7/GP-TTĐT</footer></body></html>"
    monkeypatch.setattr(source, "_resolve", lambda host: ["93.184.216.34"])
    monkeypatch.setattr(source, "_hop", lambda url: source.Raw(200, {"content-type": "text/html"}, html.encode(), url))
    s = dl.suggest("trang-tong-hop.vn")
    assert s.group == "B" and "7/GP-TTĐT" in s.evidence


def test_domains_from_check_urls_results(tmp_path):
    f = tmp_path / "ketqua.txt"
    f.write_text("    Tên miền : cafef.vn · chưa phân loại · tải 497 ms\n    Tên miền : tuoitre.vn · nhóm A · tải 1 ms\n"
                 "    Tên miền : cafef.vn · chưa phân loại · tải 3 ms\n", encoding="utf-8")
    assert dl.domains_from_results(str(f)) == ["cafef.vn"]



@pytest.mark.parametrize("domain", ["vnexpres.net", "203.0.113.5"])
def test_suspicious_domains_are_skipped_without_fetching(monkeypatch, domain):
    """Tên miền thử nghiệm nhóm 3 trong ketqua_url.txt: không tải trang chủ, không vào bản nháp."""
    monkeypatch.setattr(source, "_hop", lambda url: pytest.fail("không được tải trang của tên miền đáng ngờ"))
    assert dl.suggest(domain).group == "bỏ qua"



def test_file_accepts_any_link_and_dedupes(tmp_path, monkeypatch):
    f = tmp_path / "ungvien.txt"
    f.write_text("https://cafef.vn/bai-a-123.chn\ncafef.vn\nhttps://www.cafef.vn/\n# ghi chú\ntuoitre.vn\n", encoding="utf-8")
    seen = []
    monkeypatch.setattr(dl, "suggest", lambda d: seen.append(d) or dl.Suggestion(d, "?", "x"))
    dl.main(["--file", str(f)])
    assert seen == ["cafef.vn", "tuoitre.vn"]
