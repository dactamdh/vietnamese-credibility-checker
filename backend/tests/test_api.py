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
    assert r.status_code == 422 and "15 từ" in r.text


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
    assert "văn phong" not in msg and "Lớp 2 (Ngôn ngữ)" in msg
    assert j["extracted_metadata"] == {"title": None, "domain": "dantri.com.vn", "publish_date": None, "word_count": None}
    assert j["layers"]["source"]["reasons"][0].startswith("Chưa cài đặt")


def test_health_scenarios_have_vietnamese_labels(client):
    sc = client.get("/api/v1/health").json()["mock_scenarios"]
    assert all(set(v) == {"nhan", "mo_ta"} for v in sc.values())
