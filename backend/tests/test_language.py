"""Lớp 2: chuẩn bị văn bản, luật giải thích, huấn luyện trên dữ liệu giả lập kiểu ReINTEL, suy luận."""
import json
import sqlite3

import numpy as np
import pandas as pd
import pytest

from backend import config
from backend.context import AnalysisContext
from backend.modules import language
from backend.schemas import InputType, LayerStatus
from backend.utils.text_norm import count_words

NEUTRAL = ("bộ y tế cho biết số liệu được cập nhật theo báo cáo chính thức của địa phương trong ngày hôm qua "
           "người dân có thể tra cứu thông tin trên cổng điện tử của cơ quan chức năng").split()
FAKE = ("sốc thật sự khẩn cấp mọi người chia sẻ ngay trước khi bị xóa không thể tin nổi tin nóng hổi "
        "nghe nói bên đó đang giấu bà con đâu đâu cũng đồn").split()


def make_reintel(n=700, seed=0):
    rng = np.random.default_rng(seed)
    rows = []
    for i in range(n):
        label = int(rng.random() < 0.3)
        vocab = FAKE if label else NEUTRAL
        k = int(rng.integers(5, 60))
        words = list(rng.choice(vocab, k)) + list(rng.choice(NEUTRAL + FAKE, max(1, k // 4)))
        if rng.random() < 0.2:
            words.append("covid")
        ts = int(pd.Timestamp("2019-06-01").timestamp() + rng.integers(0, 3 * 365 * 86400))
        rows.append({"id": i, "post_message": " ".join(words) + f" {i}", "label": label,
                     "timestamp_post": ts if rng.random() > 0.03 else None})
    return pd.DataFrame(rows)


@pytest.fixture(scope="module")
def trained(tmp_path_factory):
    d = tmp_path_factory.mktemp("l2")
    csv = d / "reintel_train.csv"
    make_reintel().to_csv(csv, index=False)
    db = d / "rss.sqlite"
    con = sqlite3.connect(db)
    con.execute("CREATE TABLE rss_archive(id INTEGER PRIMARY KEY, source TEXT, title TEXT, summary TEXT, lang TEXT)")
    con.executemany("INSERT INTO rss_archive(source, title, summary, lang) VALUES(?,?,?,?)",
                    [("Báo A", " ".join(NEUTRAL[:10]), " ".join(NEUTRAL[10:]), "vi")] * 40)
    con.commit()
    con.close()
    model = d / "l2_model.joblib"
    from backend.train_l2 import main
    report = main([str(csv), "--out", str(model), "--rss-db", str(db), "--bootstrap", "50"])
    yield model, report
    language.unload()


def test_prepare_masks():
    t = "Xem tại https://x.vn/a COVID-19 lan ở Trung Quốc url"
    assert "https" not in language.prepare_l2_text(t, "url")
    assert "COVID" in language.prepare_l2_text(t, "url")
    masked = language.prepare_l2_text(t, "url_topic")
    assert "COVID" not in masked and "Trung Quốc" not in masked and "url" not in masked
    assert language.prepare_l2_text(t, "none").endswith("url")
    kept = language.prepare_l2_text("Lớp học chữ Hán Nôm cho người Hán", "url_topic")
    assert kept.count("Hán") == 2   # chỉ che "Vũ Hán", không che "Hán" đứng riêng
    with pytest.raises(ValueError):
        language.prepare_l2_text(t, "abc")


def test_style_reasons():
    t = "SỐC!!! TIN KHẨN CẤP CHẤN ĐỘNG CẢ NƯỚC, HÃY CHIA SẺ NGAY 😱😱😱"
    r = language.style_reasons(t)
    assert len(r) == 1 and r[0].startswith("Dấu hiệu trình bày cần lưu ý (không tính vào điểm)")
    for part in ("IN HOA", "chấm than", "giật gân", "kêu gọi chia sẻ", "biểu tượng cảm xúc"):
        assert part in r[0]
    assert set(language.fired_cues(t)) == set(language.CUES)
    assert language.style_reasons("Sự thật về tin đồn tăng giá xăng: Bộ Công Thương đã đính chính.") == []
    assert language.fired_cues("CON TRAI TÁ HỎA PHÁT HIỆN BÀ CHI GẦN 800 TRIỆU ĐỂ XEM PHIM NGẮN AI") == ["caps", "sensational"]


def test_style_matrix_has_no_length_feature():
    short, long = "SỐC 🔥🔥🔥", "SỐC 🔥🔥🔥 " + "a " * 200
    m = language.style_matrix([short, long])
    assert m.shape == (2, len(language.STYLE_FEATURES))
    assert m[0][1:].tolist() == m[1][1:].tolist()       # chỉ tỉ lệ IN HOA khác, không có cột độ dài


def test_band_wording_follows_config():
    assert "gần với các bài đăng được gắn nhãn đáng tin" in language._band(config.L2_RELIABLE_P - 0.01)
    assert "không nghiêng rõ" in language._band(config.L2_RELIABLE_P)
    assert "không nghiêng rõ" in language._band(0.18)     # điểm 82: quanh mức nền ReINTEL, không phải "gần đáng tin"
    assert "nhiều nét giống" in language._band(config.L2_FLAG_P)
    assert language._band(0.05, with_style=True).startswith("Cách dùng từ và cách trình bày")


def test_style_reasons_when_cues_are_in_model():
    t = "SỐC!!! TIN KHẨN CẤP CHẤN ĐỘNG CẢ NƯỚC, HÃY CHIA SẺ NGAY 😱😱😱"
    r = language.style_reasons(t, used_in_model=True)[0]
    assert "đã tính trong điểm" in r and "không tính vào điểm" not in r and "cần lưu ý" not in r


@pytest.mark.parametrize("scenario", ["unverified", "high", "override", "refute", "provenance", "insufficient"])
def test_mock_language_wording_matches_real_bands(scenario):
    """Bản giả lập phải nói đúng câu mà mô hình thật nói với cùng điểm số."""
    from backend import mocks
    for it in (InputType.url, InputType.text):
        if mocks.input_kind(it) not in mocks.SCENARIOS[scenario]["ap_dung"]:
            continue
        lang = mocks.build(scenario, it, "https://dantri.com.vn/a" if it == InputType.url else None)[0].language
        if lang.status == LayerStatus.scored:
            assert lang.reasons[0].startswith(language._band(1 - lang.score)), (scenario, it)


def test_training_report(trained):
    model, report = trained
    assert model.exists() and model.with_name("l2_report.json").exists()
    assert report["data"]["sau_loc"] < report["data"]["dong_goc"]          # đã bỏ bài trước 2020 / thiếu ngày
    assert set(report["mask_compare"]) == {"none", "url", "url_topic"}
    assert report["calibration"]["auc_cal"] > 0.9                         # dữ liệu giả lập tách bạch
    assert report["length"]["goi_y_L2_MIN_WORDS"] >= config.MIN_INPUT_WORDS
    assert report["rss"]["n"] == 40
    tf = report["top_features"]["url_topic"]
    assert len(tf["khong_dang_tin"]) == 25 and "covid" not in dict(tf["khong_dang_tin"])
    assert set(report["top_features"]) == {"none", "url", "url_topic"}
    assert {r["tu"] for r in report["pandemic_probe"]} >= {"dương tính", "f0"}
    assert all("auc_thoi_gian" in b for b in report["length"]["buckets"])
    st = report["style"]
    assert set(st["cues"]) == set(language.CUES) and st["ket_luan"] in ("giup", "hai", "khong_ro")
    assert set(st["he_so"]) == set(language.STYLE_FEATURES) and "chenh" in st["so_sanh"]
    assert st["words"]["sốc"]["n"] > 0
    saved = json.loads(model.with_name("l2_report.json").read_text(encoding="utf-8"))
    assert saved["model"]["mask"] == "url_topic"


def test_analyze_text_and_url(trained):
    model, _ = trained
    language.load(model)
    fake = AnalysisContext(input_type=InputType.text, text=" ".join(FAKE * 2))
    real = AnalysisContext(input_type=InputType.text, text=" ".join(NEUTRAL))
    rf, rr = language.analyze(fake), language.analyze(real)
    assert rf.status == rr.status == LayerStatus.scored
    assert rf.score < 0.5 < rr.score
    assert rf.analyzed_scope == "full_text"
    url = AnalysisContext(input_type=InputType.url, url="https://a.vn/x", title=" ".join(NEUTRAL[:12]),
                          sapo=" ".join(NEUTRAL[12:]))
    ru = language.analyze(url)
    assert ru.status == LayerStatus.scored and ru.analyzed_scope == "title_and_sapo"
    assert any("tiêu đề và sapo" in x for x in ru.reasons)
    short = AnalysisContext(input_type=InputType.url, url="https://a.vn/x", title="Tin ngắn")
    assert language.analyze(short).status == LayerStatus.not_applicable
    none = AnalysisContext(input_type=InputType.url, url="https://a.vn/x")   # tải trang thất bại
    assert language.analyze(none).status == LayerStatus.error
    no_meta = AnalysisContext(input_type=InputType.url, url="https://a.vn/x", text=" ".join(NEUTRAL))
    assert language.analyze(no_meta).status == LayerStatus.not_applicable


def test_missing_model_is_error(tmp_path, monkeypatch):
    language.unload()
    monkeypatch.setattr(config, "L2_MODEL_PATH", str(tmp_path / "khong_co.joblib"))
    r = language.analyze(AnalysisContext(input_type=InputType.text, text=" ".join(NEUTRAL)))
    assert r.status == LayerStatus.error and "train_l2" in r.reasons[0]


def test_probe_rejects_terms_longer_than_ngram():
    from backend.train_l2 import PANDEMIC_PROBE, base_model, probe_terms
    texts = ["khai báo y tế bắt buộc", "tin bình thường hôm nay"] * 5
    m = base_model().set_params(tfidfvectorizer__min_df=1).fit(texts, [1, 0] * 5)
    assert len(probe_terms(m)) == len(PANDEMIC_PROBE)          # danh sách hiện tại hợp lệ
    assert probe_terms(m, ["khai báo"])[0]["co_trong_tu_dien"]
    with pytest.raises(ValueError, match="khai báo y tế"):
        probe_terms(m, ["khai báo y tế"])


def test_with_style_model_roundtrip(tmp_path):
    """--with-style: mô hình ghép dấu hiệu trình bày được lưu, nạp lại và chấm được qua language.predict_proba."""
    csv = tmp_path / "r.csv"
    make_reintel(400, seed=5).to_csv(csv, index=False)
    from backend.train_l2 import main
    model = tmp_path / "m.joblib"
    main([str(csv), "--out", str(model), "--bootstrap", "20", "--with-style"])
    b = language.load(model)
    try:
        assert b["with_style"] and b["version"].endswith("+style")
        p_fake, p_real = language.predict_proba([" ".join(FAKE * 2), " ".join(NEUTRAL)])
        assert p_fake > p_real
        r = language.analyze(AnalysisContext(input_type=InputType.text, text="SỐC!!! " + " ".join(FAKE) + " 😱😱😱"))
        assert r.reasons[0].startswith("Cách dùng từ và cách trình bày")
        assert any("đã tính trong điểm" in x for x in r.reasons)
        assert not any("không tính vào điểm" in x for x in r.reasons)
    finally:
        language.unload()


def test_sensational_excludes_official_and_medical_terms():
    for t in ("Bệnh nhân bị sốc phản vệ sau tiêm", "Nắng nóng gây sốc nhiệt", "Bộ Y tế ban bố tình trạng khẩn cấp"):
        assert language.style_flags(t)["sensational"] == [], t
    assert language.style_flags("SỐC: danh sách thực phẩm")["sensational"] == ["sốc"]


def test_explain_matches_analyze(trained):
    model, _ = trained
    language.load(model)
    text = " ".join(FAKE * 2)
    e = language.explain(text)
    r = language.analyze(AnalysisContext(input_type=InputType.text, text=text))
    assert e["score"] == r.score and e["band"] == "canh_bao"
    up = {t for t, _ in e["keo_ve_khong_dang_tin"]}
    assert up and up <= set(" ".join(FAKE).split()) | {f"{a} {b}" for a, b in zip(FAKE, FAKE[1:])}
    assert all(c > 0 for _, c in e["keo_ve_khong_dang_tin"]) and all(c < 0 for _, c in e["keo_ve_dang_tin"])


def test_probe_file_and_cli(trained, capsys):
    from pathlib import Path
    model, _ = trained
    f = Path(__file__).resolve().parents[1] / "data" / "l2_cau_thu.txt"
    texts = ["\n".join(ln for ln in b.splitlines() if not ln.startswith("#")).strip()
             for b in language.read_paragraphs(f)]
    texts = [t for t in texts if t]
    assert len(texts) == 6 and all(count_words(t) >= config.L2_MIN_WORDS for t in texts)
    language._main(["--file", str(f), "--model", str(model)])
    out = capsys.readouterr().out
    assert out.count("Điểm Lớp 2:") == 6 and "--- Đoạn 6 |" in out



def test_english_text_is_not_scored_by_layer2():
    from backend.modules.language import looks_vietnamese
    assert not looks_vietnamese("Find information, resources and relevant links for vnexpres.net. This domain may be for sale.")
    assert looks_vietnamese("Chiều 5/12, Bộ Y tế khẳng định thông tin lan truyền trên mạng là sai sự thật.")



def test_vietnamese_check_handles_decomposed_unicode():
    import unicodedata
    from backend.modules.language import looks_vietnamese
    s = "Chiều 5/12, Bộ Y tế khẳng định thông tin lan truyền trên mạng là sai sự thật."
    assert looks_vietnamese(unicodedata.normalize("NFD", s))
