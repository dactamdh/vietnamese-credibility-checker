import importlib

import pytest
from fastapi.testclient import TestClient

TEXT = ("Mạng xã hội lan truyền thông tin Bộ Tài chính sẽ áp thuế 15% với mọi giao dịch chuyển khoản cá nhân "
        "từ ngày 1/1/2027, người dân cần rút tiền ngay")


@pytest.fixture()
def client(monkeypatch):
    monkeypatch.setenv("MOCK_MODE", "1")
    from backend import config, main
    importlib.reload(config)
    return TestClient(main.app)


def post(client, body, scenario=None):
    return client.post("/api/v1/analyze" + (f"?mock_scenario={scenario}" if scenario else ""), json=body)


def test_health(client):
    r = client.get("/api/v1/health").json()
    assert r["status"] == "ok" and r["mock_mode"] is True and "refute" in r["mock_scenarios"]


def test_text_too_short_rejected(client):
    r = post(client, {"input_type": "text", "text": "quá ngắn"})
    assert r.status_code == 422 and "5 từ" in r.text


def test_bad_url_rejected(client):
    assert post(client, {"input_type": "url", "url": "vnexpress.net"}).status_code == 422


def test_unknown_scenario_rejected(client):
    assert post(client, {"input_type": "text", "text": TEXT}, "khong-co").status_code == 422


@pytest.mark.parametrize("body,scenario,level", [
    ({"input_type": "url", "url": "https://example.vn/a"}, None, "MEDIUM"),
    ({"input_type": "text", "text": TEXT}, None, "INSUFFICIENT_EVIDENCE"),
    ({"input_type": "url", "url": "https://example.vn/a"}, "high", "HIGH"),
    ({"input_type": "text", "text": TEXT}, "override", "LOW"),
    ({"input_type": "url", "url": "https://example.vn/a"}, "refute", "MEDIUM"),
    ({"input_type": "text", "text": TEXT}, "refute", "MEDIUM"),    # 0,422: TRUNG BÌNH từ khi đổi ngưỡng 70/40 (06/12)
    ({"input_type": "url", "url": "https://example.vn/a"}, "impersonation", "LOW"),
    ({"input_type": "text", "text": TEXT}, "provenance", "INSUFFICIENT_EVIDENCE"),
])
def test_scenarios(client, body, scenario, level):
    r = post(client, body, scenario)
    assert r.status_code == 200, r.text
    j = r.json()
    assert j["overall"]["trust_level"] == level and j["mock_mode"] is True
    assert j["timing_ms"]["total_ms"] >= 0 and j["request_id"].startswith("req_")
    if body["input_type"] == "text":
        assert j["layers"]["source"]["status"] == "not_applicable"


def test_real_mode_unimplemented_layers_degrade_gracefully(client, monkeypatch):
    from backend import config
    monkeypatch.setattr(config, "MOCK_MODE", False)
    j = post(client, {"input_type": "url", "url": "https://example.vn/a"}).json()
    assert {j["layers"][k]["status"] for k in j["layers"]} == {"error"}
    assert j["overall"]["trust_level"] == "INSUFFICIENT_EVIDENCE" and j["mock_mode"] is False


@pytest.mark.parametrize("u", ["https://www.facebook.com/share/p/abc", "https://m.facebook.com/x", "https://vt.tiktok.com/x",
                               "https://zalo.me/x", "https://fb.watch/abc"])
def test_closed_social_urls_rejected(client, u):
    r = post(client, {"input_type": "url", "url": u})
    assert r.status_code == 422 and "Dán văn bản" in r.text


def test_provenance_explanation_not_contradictory(client):
    j = post(client, {"input_type": "text", "text": TEXT}, "provenance").json()
    assert j["layers"]["crosssource"]["independent_sources_count"] == 1
    assert "trùng khớp rất cao với 01 bài báo gốc" in j["overall"]["summary_explanation"]
    assert "bài báo độc lập nào" not in j["overall"]["summary_explanation"]


def test_real_mode_explanation_matches_layer_status(client, monkeypatch):
    from backend import config
    monkeypatch.setattr(config, "MOCK_MODE", False)
    j = post(client, {"input_type": "url", "url": "https://www.dantri.com.vn/a"}).json()
    msg = j["overall"]["summary_explanation"]
    assert "văn phong" not in msg and "chưa được cài đặt" not in msg
    assert msg.startswith("Không tải được trang") and "không cộng điểm nguồn" in msg
    assert j["extracted_metadata"]["domain"] == "dantri.com.vn" and j["extracted_metadata"]["title"] is None
    # tải trang lỗi (conftest chặn mạng): tên miền nhóm A nhưng KHÔNG được cộng điểm nguồn
    assert j["layers"]["source"]["status"] == "error"
    assert any("Không tải được trang" in r for r in j["layers"]["source"]["reasons"])


def test_health_scenarios_have_vietnamese_labels(client):
    sc = client.get("/api/v1/health").json()["mock_scenarios"]
    assert all(set(v) == {"nhan", "ap_dung"} for v in sc.values())


EXPECTED = {("auto", "url"): "MEDIUM", ("auto", "text"): "INSUFFICIENT_EVIDENCE", ("unverified", "url"): "MEDIUM",
            ("high", "url"): "HIGH", ("high", "text"): "HIGH", ("override", "url"): "LOW", ("override", "text"): "LOW",
            ("refute", "url"): "MEDIUM", ("refute", "text"): "MEDIUM", ("provenance", "text"): "INSUFFICIENT_EVIDENCE",
            ("insufficient", "text"): "INSUFFICIENT_EVIDENCE", ("impersonation", "url"): "LOW"}


def test_every_described_scenario_matches_its_level(client):
    """Nhãn kịch bản phải khớp mức hệ thống trả về, cho mọi tổ hợp kịch bản x loại đầu vào."""
    from backend.mocks import SCENARIOS
    combos = {(k, kind) for k, v in SCENARIOS.items() for kind in v["ap_dung"]}
    assert combos == set(EXPECTED)
    bodies = {"url": {"input_type": "url", "url": "https://example.vn/a"}, "text": {"input_type": "text", "text": TEXT}}
    for (k, kind), level in EXPECTED.items():
        assert post(client, bodies[kind], k).json()["overall"]["trust_level"] == level, (k, kind)


@pytest.mark.parametrize("scenario", ["provenance", "insufficient"])
def test_text_only_scenarios_rejected_for_url(client, scenario):
    r = post(client, {"input_type": "url", "url": "https://example.vn/a"}, scenario)
    assert r.status_code == 422 and "không dùng cho loại đầu vào này" in r.text


def test_mock_reasons_always_marked_and_domain_from_url(client):
    from backend.mocks import MOCK_NOTE
    j = post(client, {"input_type": "url", "url": "https://www.dantri.com.vn/the-gioi/a.htm"}).json()
    assert j["extracted_metadata"]["domain"] == "dantri.com.vn"
    for k, layer in j["layers"].items():
        if layer["status"] != "not_applicable":
            assert all(MOCK_NOTE in r for r in layer["reasons"]), k


SHORT = "Michael Caine, diễn viên phim Batman, qua đời ở tuổi 93"   # 11 từ, kiểu tít báo


def test_short_text_accepted_language_steps_aside(client):
    j = post(client, {"input_type": "text", "text": SHORT}).json()
    assert j["layers"]["language"]["status"] == "not_applicable"
    assert "quá ngắn" in j["layers"]["language"]["reasons"][0]
    assert j["overall"]["trust_level"] == "INSUFFICIENT_EVIDENCE"
    assert "quá ngắn để đánh giá cách viết" in j["overall"]["summary_explanation"]


def test_short_text_can_still_be_high_via_cross_source(client):
    j = post(client, {"input_type": "text", "text": SHORT}, "high").json()
    assert j["overall"]["trust_level"] == "HIGH"
    assert j["overall"]["applied_weights"] == {"source": 0.0, "language": 0.0, "factcheck": 0.0, "crosssource": 1.0}


def test_low_source_score_has_matching_reasons(client):
    j = post(client, {"input_type": "url", "url": "https://example.vn/a"}, "override").json()
    assert not any("uy tín" in r and "chưa" not in r for r in j["layers"]["source"]["reasons"])


def test_short_text_provenance_keeps_provenance_message(client):
    j = post(client, {"input_type": "text", "text": SHORT}, "provenance").json()
    assert "bài báo gốc" in j["overall"]["summary_explanation"]


def test_real_mode_short_text_does_not_call_language_model(client, monkeypatch):
    from backend import config
    from backend.modules import language
    monkeypatch.setattr(config, "MOCK_MODE", False)
    called = []
    monkeypatch.setattr(language, "analyze", lambda ctx: called.append(1))
    j = post(client, {"input_type": "text", "text": SHORT}).json()
    assert called == [] and j["layers"]["language"]["status"] == "not_applicable"


HTML = ("<html><head><title>Bộ Y tế bác tin lô vắc xin gây phản ứng nặng - Báo Mẫu</title>"
        "<meta property='article:published_time' content='2026-12-05T08:00:00+07:00'></head><body>"
        "<h1>Bộ Y tế bác tin lô vắc xin gây phản ứng nặng</h1><div class='author'>Thu Hằng</div>"
        "<h2 class='detail-sapo'>TTO - Chiều 5/12, Bộ Y tế khẳng định thông tin lô vắc xin gây phản ứng nặng lan truyền "
        "trên mạng là sai sự thật.</h2><article>" + "<p>Đại diện Bộ Y tế cho biết chưa ghi nhận ca phản ứng nặng nào liên "
        "quan đến lô vắc xin này sau khi kiểm tra tại các địa phương.</p>" * 5 + "</article></body></html>").encode()


def test_real_mode_url_runs_layer1_end_to_end(client, monkeypatch):
    """06/12: URL báo nhóm A -> Lớp 1 chấm thật (90 + 5 + 5), metadata có tác giả và nguồn sapo; chỉ có Lớp 1 (+ Lớp 2
    nếu có mô hình) nên mức tổng bị khóa ở TRUNG BÌNH (tối đa 69)."""
    from backend import config
    from backend.modules import source
    monkeypatch.setattr(config, "MOCK_MODE", False)
    monkeypatch.setattr(source, "_resolve", lambda host: ["93.184.216.34"])
    monkeypatch.setattr(source, "_hop", lambda url: source.Raw(200, {"content-type": "text/html"}, HTML, url))
    j = post(client, {"input_type": "url", "url": "https://tuoitre.vn/bai-mau.htm"}).json()
    l1, m, o = j["layers"]["source"], j["extracted_metadata"], j["overall"]
    assert l1["status"] == "scored" and l1["score"] == 1.0 and l1["band"] == "tin_cay" and l1["domain_group"] == "A"
    assert m["author"] == "Thu Hằng" and m["sapo_source"] == "the_sapo" and m["sapo"].startswith("Chiều 5/12")
    assert o["trust_level"] == "MEDIUM" and o["score_100"] <= 69 and o["content_unverified"]
    assert o["level_thresholds"] == {"high": 70, "medium": 40}


def test_real_mode_impersonating_domain_is_low_even_if_unreachable(client, monkeypatch):
    from backend import config
    monkeypatch.setattr(config, "MOCK_MODE", False)
    j = post(client, {"input_type": "url", "url": "https://vnexpres.net/thoi-su/bai-mau.html"}).json()
    o = j["overall"]
    assert j["layers"]["source"]["source_lock_reason"] == "impersonation"
    assert o["trust_level"] == "LOW" and o["source_lock_triggered"] and "giả dạng" in o["summary_explanation"]


def test_short_text_real_mode_says_why(client, monkeypatch):
    """Ca demo 09/12: văn bản 9 từ, Lớp 3/4 chưa có -> nêu cả lý do 'quá ngắn' lẫn 'chưa triển khai'."""
    from backend import config
    monkeypatch.setattr(config, "MOCK_MODE", False)
    msg = post(client, {"input_type": "text", "text": "Phạm Nhật Vượng là người giàu nhất Việt Nam"}).json()[
        "overall"]["summary_explanation"]
    assert "văn bản quá ngắn" in msg and "chưa triển khai hoặc đang lỗi" in msg and "chưa được cài đặt" not in msg


# ---------------- Link không tồn tại / trang chặn tải tự động (10/12) ----------------
PASTED = ("El Nino rất mạnh trong 3 tháng tới, dự báo xu thế bão và áp thấp nhiệt đới\n"
          "Trung tâm Dự báo khí tượng thủy văn quốc gia cho biết El Nino có thể đạt cường độ mạnh trong 3 tháng tới.")


def _http(monkeypatch, status=200, body=b""):
    from backend import config
    from backend.modules import source
    monkeypatch.setattr(config, "MOCK_MODE", False)
    monkeypatch.setattr(source, "_resolve", lambda host: ["93.184.216.34"])
    monkeypatch.setattr(source, "_hop", lambda url: source.Raw(status, {"content-type": "text/html"}, body, url))


def test_real_mode_dead_link_is_low_with_clear_message(client, monkeypatch):
    _http(monkeypatch, 404)
    j = post(client, {"input_type": "url", "url": "https://vnexpress.net/bai-do-ai-bia-123.html"}).json()
    l1, l2, o = j["layers"]["source"], j["layers"]["language"], j["overall"]
    assert l1["source_lock_reason"] == "dead_link" and l1["fetch_status"] == "dead" and l1["score"] == 0.1
    assert l2["status"] == "not_applicable" and "không dẫn tới bài viết" in l2["reasons"][0]
    assert o["trust_level"] == "LOW" and o["score_100"] == 10 and o["source_lock_triggered"]
    assert o["summary_explanation"].startswith("Không tìm thấy bài viết tại đường link này: trang không tồn tại (HTTP 404).")
    assert "AI" in o["summary_explanation"]


def test_real_mode_blocked_page_asks_for_paste_then_scores(client, monkeypatch):
    _http(monkeypatch, 403)
    url = "https://laodong.vn/moi-truong/el-nino-rat-manh-1803716.ldo"
    j = post(client, {"input_type": "url", "url": url}).json()
    assert j["overall"]["trust_level"] == "INSUFFICIENT_EVIDENCE" and j["layers"]["source"]["fetch_status"] == "blocked"
    assert "dán tiêu đề và sapo" in j["overall"]["summary_explanation"]
    j = post(client, {"input_type": "url", "url": url, "text": PASTED}).json()
    l1, m, o = j["layers"]["source"], j["extracted_metadata"], j["overall"]
    assert l1["status"] == "scored" and l1["score"] == 0.9 and l1["fetch_status"] == "blocked"
    assert m["sapo_source"] == "nguoi_dung_dan" and m["title"].startswith("El Nino rất mạnh")
    assert o["trust_level"] == "MEDIUM" and o["score_100"] <= 69


def test_pasted_text_never_rescues_a_dead_link(client, monkeypatch):
    """Link không tồn tại: không nhận nội dung dán (người dùng có thể dán nhầm tin nhắn chuyển tiếp thay cho bài)."""
    _http(monkeypatch, 404)
    j = post(client, {"input_type": "url", "url": "https://vnexpress.net/bai-bia.html", "text": PASTED}).json()
    assert j["layers"]["source"]["source_lock_reason"] == "dead_link" and j["overall"]["trust_level"] == "LOW"
    assert j["extracted_metadata"]["sapo_source"] is None


def test_pasted_text_ignored_when_page_loads(client, monkeypatch):
    _http(monkeypatch, 200, HTML)
    j = post(client, {"input_type": "url", "url": "https://tuoitre.vn/bai-mau.htm", "text": PASTED}).json()
    assert j["extracted_metadata"]["sapo_source"] == "the_sapo" and j["layers"]["source"]["fetch_status"] == "ok"


def test_url_with_too_short_paste_rejected(client):
    r = post(client, {"input_type": "url", "url": "https://laodong.vn/a.ldo", "text": "ba từ thôi"})
    assert r.status_code == 422 and "tối thiểu" in r.text



@pytest.mark.parametrize("status,ip,l2_status", [(404, "93.184.216.34", "not_applicable"), (200, "10.0.0.5", "error")])
def test_refused_paste_does_not_leak_into_context(client, monkeypatch, status, ip, l2_status):
    """Link 404 / IP nội bộ kèm văn bản dán: đoạn dán bị bỏ hẳn, không lọt vào word_count hay Lớp 2 (sau này Lớp 3/4)."""
    _http(monkeypatch, status)
    from backend.modules import source
    monkeypatch.setattr(source, "_resolve", lambda host: [ip])
    j = post(client, {"input_type": "url", "url": "https://vnexpress.net/bai-bia.html", "text": PASTED}).json()
    m, l2 = j["extracted_metadata"], j["layers"]["language"]
    assert m["word_count"] is None and m["sapo_source"] is None and m["title"] is None
    assert l2["status"] == l2_status
    if l2_status == "error":
        assert l2["reasons"][0].startswith("Chưa lấy được nội dung trang")
