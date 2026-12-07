"""Lớp 1 (06/12): tên miền, giả dạng, tải trang an toàn, bóc sapo, RDAP, rubric. Không gọi mạng (xem conftest.py)."""
from datetime import date

import pytest

from backend import config
from backend.context import AnalysisContext
from backend.modules import source
from backend.schemas import InputType, LayerStatus
from backend.utils import domain_check as dc
from backend.utils import page_extract, rdap

TODAY = date(2026, 12, 6)
TITLE = "Bộ Y tế bác tin lô vắc xin gây phản ứng nặng"
SAPO = "Chiều 5/12, Bộ Y tế khẳng định thông tin lô vắc xin gây phản ứng nặng lan truyền trên mạng là sai sự thật."
BODY = "".join(f"<p>Đoạn thân bài thứ {i} nói về việc kiểm tra thông tin lô vắc xin, có số liệu cụ thể và trích lời đại "
               f"diện Bộ Y tế tại cuộc họp báo chiều qua ở Hà Nội.</p>" for i in range(1, 6))


def page(sapo_html=f'<p class="description">{SAPO}</p>', head="", author='<div class="author-info"><a>Thu Hằng</a></div>',
         date_meta='<meta property="article:published_time" content="2026-12-05T14:30:00+07:00">'):
    return (f"<html><head><title>{TITLE} - Báo Mẫu</title>{date_meta}{head}</head><body><h1>{TITLE}</h1>{author}"
            f"{sapo_html}<article>{BODY}</article></body></html>").encode("utf-8")


# ---------------- Tên miền và giả dạng ----------------
@pytest.mark.parametrize("url,group,strong,weak", [
    ("https://vnexpress.net/a", "A", set(), set()),
    ("https://e.vnexpress.net/a", "A", set(), set()),
    ("https://moh.gov.vn/a", "A", set(), set()),                      # luật đuôi *.gov.vn
    ("https://baomoi.com/a", "B", set(), set()),
    ("https://vtv.vn/", "A", set(), set()),                           # lệch 1 ký tự với vov.vn nhưng có trong danh sách
    ("https://tuoitrethudo.vn/", "A", set(), set()),                  # chứa 'tuoitre' nhưng có trong danh sách
    ("https://vnexpres.net/a", None, {"typo"}, set()),
    ("https://vn-express.net/a", None, {"typo"}, set()),
    ("https://dantri-vn.com/a", None, {"brand_generic"}, set()),      # lệch 3 ký tự: luật lệch ký tự không bắt được
    ("https://suckhoedoisong24h.net/a", None, {"brand_generic"}, set()),
    ("https://dantri.com/a", None, {"other_suffix"}, set()),
    ("https://vnexpress.net.tin-moi.xyz/a", None, {"subdomain"}, {"cheap_tld"}),
    ("https://vnеxpress.net/a", None, {"homoglyph"}, set()),          # chữ 'е' Cyrillic
    ("http://203.0.113.5/tin", None, {"ip"}, set()),
    ("https://thanhnienviet.vn/", None, set(), {"brand_contained"}),
    ("https://dantri.vn/", None, set(), {"other_suffix"}),            # .vn / .com.vn: báo hay giữ cả hai
    ("https://kenh14.vn/", None, set(), set()),
    ("https://abc.xyz/", None, set(), {"cheap_tld"}),
])
def test_domain_groups_and_lookalikes(url, group, strong, weak):
    h = dc.parse_host(url)
    entry = dc.lookup(h)
    assert (entry.category if entry else None) == group
    flags = [] if entry else dc.lookalike_flags(h)
    assert {f.kind for f in flags if f.strong} == strong
    assert {f.kind for f in flags if not f.strong} == weak


def test_short_brand_names_never_typo_matched(tmp_path, monkeypatch):
    """Tên 3 ký tự (vov, vtv, vtc, nld) lệch 1 ký tự là chuyện thường giữa các báo thật: không dùng luật lệch ký tự."""
    csv = tmp_path / "d.csv"
    csv.write_text("domain,name,category,basis,source_ref,added_at\nvov.vn,VOV,A,Đài quốc gia,,\n", encoding="utf-8")
    monkeypatch.setattr(config, "DOMAINS_CSV", str(csv))
    assert dc.lookalike_flags(dc.parse_host("https://vtv.vn/")) == []


def test_group_d_requires_basis(tmp_path, monkeypatch):
    csv = tmp_path / "d.csv"
    csv.write_text("domain,name,category,basis,source_ref,added_at\n"
                   "tin-gia-a.com,Trang A,D,Bị cảnh báo đưa tin giả,Công văn số 1,2026-12-06\n"
                   "tin-gia-b.com,Trang B,D,,,2026-12-06\n", encoding="utf-8")
    monkeypatch.setattr(config, "DOMAINS_CSV", str(csv))
    assert dc.lookup(dc.parse_host("https://tin-gia-a.com/x")).category == "D"
    assert dc.lookup(dc.parse_host("https://tin-gia-b.com/x")) is None     # thiếu căn cứ: không được gắn nhóm D


# ---------------- Bóc trang ----------------
def test_extract_prefers_on_page_sapo_and_strips_masthead():
    p = page_extract.extract(page(sapo_html=f'<h2 class="detail-sapo">TTO - {SAPO}</h2>'), "https://x.vn/a")
    assert p.title == TITLE and p.sapo == SAPO and p.sapo_source == "the_sapo"
    assert p.author == "Thu Hằng" and p.date == "2026-12-05"


CAPTION = "Người dân xếp hàng chờ tiêm vắc xin tại trạm y tế phường Bến Nghé, quận 1, sáng 5/12. Ảnh: Ngọc Thắng"
TEASER = "<p class='sapo'>Giá vàng hôm nay tăng mạnh lên mức cao nhất trong ba tháng qua, người dân đổ xô đi mua vàng.</p>"


@pytest.mark.parametrize("body,source_ok", [
    # chú thích ảnh dài 20 từ (ngưỡng độ dài không chặn được), class 'desc' trong khung ảnh; trang không có sapo
    (f"<h1>{TITLE}</h1><div class='PhotoCMS_Caption'><p class='desc'>{CAPTION}</p></div><article>{BODY}</article>",
     "doan_dau"),
    (f"<h1>{TITLE}</h1><figure><p class='description'>{CAPTION}</p></figure><p class='description'>{SAPO}</p>"
     f"<article>{BODY}</article>", "the_sapo"),                         # chú thích trong <figure> đứng trước sapo thật
    (f"<div class='box-hot'>{TEASER}</div><h1>{TITLE}</h1><h2 class='detail-sapo'>{SAPO}</h2><article>{BODY}</article>",
     "the_sapo"),                                                       # hộp tin nổi bật class 'sapo' đặt trước tiêu đề
    (f"<h1 class='logo'><a href='/'><img alt='Báo'></a></h1><div class='menu'>{TEASER}</div><h1>{TITLE}</h1>"
     f"<h2 class='sapo'>{SAPO}</h2><article>{BODY}</article>", "the_sapo"),   # h1 bọc logo đứng đầu trang
    (f"<div class='sidebar-1'><h1 class='title-detail'>{TITLE}</h1><p class='description'>{SAPO}</p>"
     f"<article class='fck_detail'>{BODY}</article></div>", "the_sapo"),      # kiểu VnExpress: cột chính tên sidebar-1
    (f"<h1>{TITLE}</h1><article><p>{CAPTION}</p>{BODY}</article>", "doan_dau"),  # đoạn đầu bài là chú thích '... Ảnh: X'
])
def test_sapo_never_taken_from_captions_or_teasers(body, source_ok):
    p = page_extract.extract(f"<html><head><title>{TITLE}</title></head><body>{body}</body></html>".encode(), "https://x.vn")
    assert p.sapo_source == source_ok
    assert p.sapo == SAPO if source_ok == "the_sapo" else p.sapo.startswith("Đoạn thân bài")


def test_extract_uses_meta_description_only_when_it_matches_the_article():
    good = page_extract.extract(page(sapo_html="", head=f'<meta property="og:description" content="(Dân trí) - {SAPO}">'))
    assert good.sapo == SAPO and good.sapo_source == "mo_ta_meta"
    slogan = ('<meta name="description" content="Tin tức 24h cập nhật nhanh nhất, nóng nhất, hấp dẫn nhất mỗi ngày '
              'cho bạn đọc cả nước">')
    bad = page_extract.extract(page(sapo_html="", head=slogan))
    assert bad.sapo_source == "doan_dau" and bad.sapo.startswith("Đoạn thân bài thứ 1")


@pytest.mark.parametrize("s,out", [
    ("TTO - Chiều 5-12, Bộ Y tế cho biết sẽ họp", "Chiều 5-12, Bộ Y tế cho biết sẽ họp"),
    ("(Dân trí) - Bộ Y tế cho biết ngày mai sẽ họp", "Bộ Y tế cho biết ngày mai sẽ họp"),
    ("Chiều 5-12, Bộ Y tế cho biết sẽ họp", "Chiều 5-12, Bộ Y tế cho biết sẽ họp"),
    ("Covid-19 - căn bệnh đang lây lan nhanh trên khắp thế giới", "Covid-19 - căn bệnh đang lây lan nhanh trên khắp thế giới"),
])
def test_strip_masthead_prefix(s, out):
    assert page_extract.strip_prefix(s) == out


# ---------------- Tải trang an toàn ----------------
def _raw(status=200, body=b"", ctype="text/html; charset=utf-8", location=None, url=""):
    headers = {"content-type": ctype}
    if location:
        headers["location"] = location
    return source.Raw(status, headers, body, url)


def test_fetch_fills_context(monkeypatch):
    monkeypatch.setattr(source, "_resolve", lambda host: ["93.184.216.34"])
    monkeypatch.setattr(source, "_hop", lambda url: _raw(body=page(), url=url))
    ctx = AnalysisContext(input_type=InputType.url, url="https://tuoitre.vn/a.htm")
    source.fetch(ctx)
    assert ctx.title == TITLE and ctx.sapo == SAPO and ctx.sapo_source == "the_sapo" and ctx.author == "Thu Hằng"


@pytest.mark.parametrize("ip", ["127.0.0.1", "10.0.0.5", "172.16.5.4", "192.168.1.10", "169.254.169.254", "0.0.0.0",
                                "100.64.0.1", "224.0.0.1", "::1", "fe80::1", "fc00::1", "::ffff:127.0.0.1"])
def test_fetch_refuses_internal_addresses(monkeypatch, ip):
    monkeypatch.setattr(source, "_resolve", lambda host: [ip])
    with pytest.raises(source.FetchError, match="nội bộ"):
        source._download("https://trang-la.com/a")


def test_redirect_to_internal_address_is_checked_at_every_hop(monkeypatch):
    monkeypatch.setattr(source, "_resolve", lambda host: ["93.184.216.34"])
    monkeypatch.setattr(source, "_hop", lambda url: _raw(302, location="http://10.0.0.5/admin", url=url))
    with pytest.raises(source.FetchError, match="nội bộ") as e:
        source._download("https://bit.ly/x")
    assert e.value.final_url == "http://10.0.0.5/admin"


@pytest.mark.parametrize("orig,final,title,hit", [
    ("https://vnexpress.net/bai-bia-123.html", "https://vnexpress.net/", "VnExpress - Báo tiếng Việt", True),
    ("https://tuoitre.vn/bai-bia.htm", "https://tuoitre.vn/bai-bia.htm", "404 - Không tìm thấy trang", True),
    ("https://tuoitre.vn/a.htm", "https://tuoitre.vn/a.htm", "Cảnh sát vẫn không tìm thấy nghi phạm", False),
    ("https://vnexpress.net/", "https://vnexpress.net/", "VnExpress - Báo tiếng Việt", False),
])
def test_soft_404(orig, final, title, hit):
    assert bool(source.soft_404(orig, final, title)) is hit


def test_fetch_rejects_article_redirected_to_homepage(monkeypatch):
    monkeypatch.setattr(source, "_resolve", lambda host: ["93.184.216.34"])
    monkeypatch.setattr(source, "_hop", lambda url: _raw(302, location="/", url=url) if url.endswith(".html")
                        else _raw(body=page(), url=url))
    ctx = AnalysisContext(input_type=InputType.url, url="https://vnexpress.net/bai-bia-123.html")
    with pytest.raises(source.FetchError, match="trang chủ"):
        source.fetch(ctx)
    assert ctx.title is None and ctx.final_url == "https://vnexpress.net/"


@pytest.mark.parametrize("raw,word", [(_raw(404), "không tồn tại"), (_raw(403), "chặn truy cập"),
                                      (_raw(200, b"%PDF-1.7", "application/pdf"), "không phải trang web")])
def test_bad_responses_have_readable_errors(raw, word):
    with pytest.raises(source.FetchError, match=word):
        source._check_response(raw)


# ---------------- RDAP ----------------
def test_rdap_vn_is_not_queried():
    assert rdap.lookup("trang-la.vn").status == "vn"


def test_rdap_parses_registration_and_caches(monkeypatch):
    calls = []

    def fake(url):
        calls.append(url)
        if url == rdap.BOOTSTRAP_URL:
            return {"services": [[["xyz"], ["https://rdap.example/xyz/"]]]}
        return {"events": [{"eventAction": "registration", "eventDate": "2026-10-01T03:00:00Z"}]}
    monkeypatch.setattr(rdap, "_get_json", fake)
    assert rdap.lookup("tin-moi.xyz") == rdap.Age(date(2026, 10, 1), "ok")
    assert calls[-1] == "https://rdap.example/xyz/domain/tin-moi.xyz"
    n = len(calls)
    assert rdap.lookup("tin-moi.xyz").registered_on == date(2026, 10, 1) and len(calls) == n   # lần 2: bộ nhớ đệm


def test_rdap_network_error_is_not_cached(monkeypatch):
    assert rdap.lookup("tin-moi.xyz").status == "error"          # conftest chặn mạng
    monkeypatch.setattr(rdap, "_get_json", lambda url: (
        {"services": [[["xyz"], ["https://rdap.example/xyz/"]]]} if url == rdap.BOOTSTRAP_URL else {"events": []}))
    assert rdap.lookup("tin-moi.xyz").status == "no_date"


# ---------------- Chấm điểm nguồn ----------------
def ctx_for(url, author="Thu Hằng", published="2026-12-05", error=None, final=None):
    return AnalysisContext(input_type=InputType.url, url=url, author=author, publish_date=published, fetch_error=error,
                           final_url=final)


def test_group_a_with_author_and_date():
    r = source.analyze(ctx_for("https://tuoitre.vn/a.htm"), TODAY)
    assert r.status == LayerStatus.scored and r.score == 0.85 and r.band == "tin_cay" and r.domain_group == "A"
    assert r.source_lock_reason is None
    assert r.reasons[-1] == "Cách tính điểm nguồn (dự thảo): 75 (nhóm A) + 5 (có tác giả) + 5 (có ngày đăng) = 85"


def test_real_domain_but_page_missing_gets_no_credit():
    """Link bịa trên tên miền báo thật (404) không được hưởng 75 điểm nhóm A."""
    r = source.analyze(ctx_for("https://vnexpress.net/bai-khong-co.html", error="Trang không tồn tại (HTTP 404)"), TODAY)
    assert r.status == LayerStatus.error and r.score is None
    assert any("chỉ cộng điểm nguồn khi tải được bài viết" in x for x in r.reasons)


def test_unknown_domain_uses_rdap_age_and_cheap_tld(monkeypatch):
    monkeypatch.setattr(rdap, "lookup", lambda d: rdap.Age(date(2026, 10, 1), "ok"))
    r = source.analyze(ctx_for("https://tin-moi.xyz/a"), TODAY)
    assert r.score == 0.40 and r.band == "trung_tinh" and r.source_lock_reason is None   # 50+5+5-15-5
    assert any("mới đăng ký ngày 01/10/2026" in x for x in r.reasons)


def test_unknown_vn_domain_explains_missing_age():
    r = source.analyze(ctx_for("https://trang-la.vn/a"), TODAY)
    assert r.score == 0.60 and any("IANA không ghi dịch vụ tra cứu" in x for x in r.reasons)


@pytest.mark.parametrize("url,lock", [("https://vnexpres.net/a", "impersonation"), ("http://203.0.113.5/a", "ip_address"),
                                      ("https://vnexpress.net.tin-moi.xyz/a", "impersonation")])
def test_impersonation_is_scored_even_when_page_cannot_load(url, lock):
    r = source.analyze(ctx_for(url, error="Không tìm thấy tên miền"), TODAY)
    assert r.status == LayerStatus.scored and r.score == 0.10 and r.band == "canh_bao" and r.source_lock_reason == lock


def test_redirect_target_is_what_gets_scored():
    r = source.analyze(ctx_for("https://bit.ly/abc", final="https://vnexpres.net/a"), TODAY)
    assert r.source_lock_reason == "impersonation"
    assert any("chuyển hướng từ bit.ly sang vnexpres.net" in x for x in r.reasons)


def test_contained_brand_warns_without_lock():
    r = source.analyze(ctx_for("https://thanhnienviet.vn/a"), TODAY)
    assert r.score == 0.25 and r.source_lock_reason is None and any(x.startswith("Lưu ý") for x in r.reasons)


def test_http_is_noted_not_scored():
    r = source.analyze(ctx_for("http://tuoitre.vn/a"), TODAY)
    assert r.score == 0.85 and any("http (không mã hóa)" in x for x in r.reasons)


# ---------------- Vá trước khi chạy thử 30 URL (06/12) ----------------
@pytest.mark.parametrize("d,shown", [("2026-12-05", "05/12/2026"), ("2026-12", "2026-12"), ("2026", "2026")])
def test_partial_publish_date_does_not_break_layer1(d, shown):
    r = source.analyze(ctx_for("https://tuoitre.vn/a.htm", published=d), TODAY)
    assert r.status == LayerStatus.scored and f"Có ngày đăng: {shown}" in r.reasons


@pytest.mark.parametrize("html", [
    b"<html><head><title>Bao Mau - Tin tuc</title></head><body><div id='root'></div><script>app()</script></body></html>",
    b"<html><head><title>Just a moment...</title></head><body><p>Checking your browser before accessing.</p></body></html>",
])
def test_unreadable_200_page_gets_no_source_credit(monkeypatch, html):
    """Trang chỉ chạy bằng JavaScript (vẫn có <title>) hoặc trang chờ chống bot: HTTP 200 nhưng không có bài để đọc."""
    monkeypatch.setattr(source, "_resolve", lambda host: ["93.184.216.34"])
    monkeypatch.setattr(source, "_hop", lambda url: _raw(body=html, url=url))
    ctx = AnalysisContext(input_type=InputType.url, url="https://tuoitre.vn/a.htm")
    with pytest.raises(source.FetchError, match="không có nội dung đọc được"):
        source.fetch(ctx)


def test_vtc_news_current_domain_is_listed():
    assert dc.lookup(dc.parse_host("https://vtcnews.vn/bai-a.html")).category == "A"


# ---------------- Vá sau lần chạy thật 26 link (07/12) ----------------
def test_redirect_to_404_page_is_soft_404():
    assert source.soft_404("https://vnexpress.net/bai-khong-ton-tai-1.html", "https://vnexpress.net/404.html",
                           "VnExpress - Báo tiếng Việt nhiều người xem nhất")
    assert not source.soft_404("https://vnexpress.net/a.html", "https://vnexpress.net/a.html", "Giá vàng tăng mạnh")


def test_promo_box_is_not_taken_as_sapo():
    promo = "<h2 class='sapo-google'>Thêm VTC News làm nguồn ưu tiên để thấy tin tức mới thường xuyên hơn trên Google.</h2>"
    p = page_extract.extract(page(sapo_html=promo + f"<h2 class='detail-sapo'>{SAPO}</h2>"), "https://vtcnews.vn/a")
    assert p.sapo == SAPO


@pytest.mark.parametrize("raw,label,out", [
    ("VnExpress", "vnexpress", None), ("TUOI TRE ONLINE; XUÂN MAI", "tuoitre", "XUÂN MAI"),
    ("Thanhnien Vn; NGUYÊN MINH", "thanhnien", "NGUYÊN MINH"), ("Dân trí; Thảo Phương", "dantri", "Thảo Phương"),
    ("PV; VOV VN", "vov", None), ("Baochinhphu Vn; Ban biên tập", "baochinhphu", None),
    ("Thanh Hà; VCCorp vn", "kenh14", "Thanh Hà"), ("BAOMOI COM", "baomoi", None),
    ("Công ty Cổ phần Thế Giới Di Động; Hải Minh", "thegioididong", "Hải Minh"), ("Lê Bảo", "suckhoedoisong", "Lê Bảo"),
])
def test_author_keeps_only_people(raw, label, out):
    assert page_extract.clean_author(raw, label) == out


@pytest.mark.parametrize("s,out", [
    ("VOV.VN - Hồi 19h ngày 6/12, vị trí tâm áp thấp nhiệt đới", "Hồi 19h ngày 6/12, vị trí tâm áp thấp nhiệt đới"),
    ("(Chinhphu.vn) - Một loạt chính sách mới có hiệu lực từ tháng 12", "Một loạt chính sách mới có hiệu lực từ tháng 12"),
    ("TP. HCM - Chiều nay mưa lớn gây ngập nhiều tuyến đường", "TP. HCM - Chiều nay mưa lớn gây ngập nhiều tuyến đường"),
])
def test_strip_masthead_with_domain_name(s, out):
    assert page_extract.strip_prefix(s) == out


@pytest.mark.parametrize("raw,label,out", [
    ("Nguyễn Văn Bảo", "bao", "Nguyễn Văn Bảo"),            # tên miền ngắn: không xóa nhầm tên người
    ("VOV; Thu Hà", "vov", "Thu Hà"),
    ("Đài Tiếng nói Việt Nam; Minh Châu", "vov", "Minh Châu"),
    ("Báo điện tử Tiền Phong; Trường An", "tienphong", "Trường An"),
    ("Bảo Ngọc", "tuoitre", "Bảo Ngọc"),                  # bút danh "Bảo ..." không phải tên cơ quan
    ("BẢO ANH; ĐÀI TIẾNG NÓI VIỆT NAM", "vov", "BẢO ANH"),
])
def test_author_short_labels_and_org_names(raw, label, out):
    assert page_extract.clean_author(raw, label) == out
