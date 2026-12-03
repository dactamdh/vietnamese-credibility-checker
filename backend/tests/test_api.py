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
    ({"input_type": "text", "text": TEXT}, "refute", "LOW"),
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
    assert "văn phong" not in msg and "Lớp 2 (Cách trình bày)" in msg
    assert j["extracted_metadata"] == {"title": None, "domain": "dantri.com.vn", "publish_date": None, "word_count": None}
    assert j["layers"]["source"]["reasons"][0].startswith("Chưa cài đặt")


def test_health_scenarios_have_vietnamese_labels(client):
    sc = client.get("/api/v1/health").json()["mock_scenarios"]
    assert all(set(v) == {"nhan", "ap_dung"} for v in sc.values())


EXPECTED = {("auto", "url"): "MEDIUM", ("auto", "text"): "INSUFFICIENT_EVIDENCE", ("unverified", "url"): "MEDIUM",
            ("high", "url"): "HIGH", ("high", "text"): "HIGH", ("override", "url"): "LOW", ("override", "text"): "LOW",
            ("refute", "url"): "MEDIUM", ("refute", "text"): "LOW", ("provenance", "text"): "INSUFFICIENT_EVIDENCE",
            ("insufficient", "text"): "INSUFFICIENT_EVIDENCE"}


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
