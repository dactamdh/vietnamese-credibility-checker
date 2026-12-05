import pytest

from backend.config import ScoringConfig
from backend.schemas import (CrossSourceResult, FactcheckResult, LanguageResult, Layers, LayerStatus, SourceResult,
                             TrustLevel)
from backend.scoring import combine

S, NA, NM = LayerStatus.scored, LayerStatus.not_applicable, LayerStatus.no_match
CFG = ScoringConfig(tau_l3=0.85)


def L(src=None, lang=None, fc=None, cs=None):
    return Layers(
        source=SourceResult(status=S, score=src) if src is not None else SourceResult(status=NA),
        language=LanguageResult(status=S, score=lang) if lang is not None else LanguageResult(status=NM),
        factcheck=fc or FactcheckResult(status=NM),
        crosssource=cs or CrossSourceResult(status=NM),
    )


def test_spec_example_weights():
    """Ví dụ trong mục 5 v4: chỉ L1 + L2 -> trọng số 0.556 / 0.444, khóa trần TRUNG BÌNH."""
    o = combine(L(src=1.0, lang=1.0), CFG)
    assert o.applied_weights == {"source": 0.556, "language": 0.444, "factcheck": 0.0, "crosssource": 0.0}
    assert o.score == 0.74 and o.trust_level == TrustLevel.MEDIUM and o.content_unverified
    assert o.caps_applied == ["unverified_cap"]


def test_only_language_is_insufficient_not_low():
    o = combine(L(lang=0.1), CFG)
    assert o.trust_level == TrustLevel.INSUFFICIENT_EVIDENCE and o.score is None


def test_nothing_available_is_insufficient():
    o = combine(L(), CFG)
    assert o.trust_level == TrustLevel.INSUFFICIENT_EVIDENCE


def test_high_needs_content_verification():
    cs = CrossSourceResult(status=S, score=0.9, independent_sources_count=3, supporting_sources_count=3)
    o = combine(L(src=0.9, lang=0.85, cs=cs), CFG)
    assert o.score == pytest.approx((0.25 * 0.9 + 0.2 * 0.85 + 0.25 * 0.9) / 0.7, abs=1e-3)
    assert o.trust_level == TrustLevel.HIGH and not o.content_unverified


def test_override_requires_all_three_conditions():
    good = dict(status=S, score=0.05, verdict="SAI", top_cosine=0.91, key_entities_matched=True)
    o = combine(L(src=1.0, lang=1.0, fc=FactcheckResult(**good)), CFG)
    assert o.override_triggered and o.score <= 0.25 and o.trust_level == TrustLevel.LOW
    for bad in ({"verdict": "ĐÚNG"}, {"top_cosine": 0.80}, {"key_entities_matched": False}):
        o = combine(L(src=1.0, lang=1.0, fc=FactcheckResult(**{**good, **bad, "score": 0.9})), CFG)
        assert not o.override_triggered


def test_override_disabled_when_tau_not_chosen():
    fc = FactcheckResult(status=S, score=0.9, verdict="SAI", top_cosine=0.99, key_entities_matched=True)
    assert not combine(L(src=1.0, lang=1.0, fc=fc), ScoringConfig(tau_l3=None)).override_triggered


def refute_cs(n=2):
    return CrossSourceResult(status=S, score=0.0, independent_sources_count=n, refuting_sources_count=n)


def test_refute_url_case_v4_stays_medium():
    """Tính tay ở thảo luận 01/12: URL, L1=1.0, L2=0.95, L3 no_match, L4 REFUTE -> 0.629 TRUNG BÌNH (lỗ hổng v4)."""
    o = combine(L(src=1.0, lang=0.95, cs=refute_cs()), CFG)
    assert o.score == pytest.approx(0.629, abs=1e-3) and o.trust_level == TrustLevel.MEDIUM
    assert o.contradiction_banner and not o.content_unverified


def test_refute_text_case_is_low():
    o = combine(L(lang=0.95, cs=refute_cs()), CFG)
    assert o.score == pytest.approx(0.422, abs=1e-3) and o.trust_level == TrustLevel.LOW


def test_v41_knobs():
    base = dict(src=1.0, lang=0.95)
    o = combine(L(**base, cs=refute_cs(2)), ScoringConfig(tau_l3=0.85, refute_multi_source_cap=0.44))
    assert o.score == 0.44 and o.trust_level == TrustLevel.LOW
    o = combine(L(**base, cs=refute_cs(1)), ScoringConfig(tau_l3=0.85, refute_multi_source_cap=0.44))
    assert o.trust_level == TrustLevel.MEDIUM          # 1 nguồn REFUTE chưa đủ cho luật (b)
    cs = CrossSourceResult(status=S, score=0.8, independent_sources_count=4, supporting_sources_count=3,
                           refuting_sources_count=1)
    o = combine(L(src=1.0, lang=1.0, cs=cs), ScoringConfig(tau_l3=0.85, refute_block_high=True))
    assert o.trust_level == TrustLevel.MEDIUM and "v4.1_refute_block_high" in o.caps_applied


def test_sensitivity_weights_do_not_need_to_sum_to_one():
    cs = CrossSourceResult(status=S, score=0.5, supporting_sources_count=1)
    w = {"source": 0.35, "language": 0.20, "factcheck": 0.30, "crosssource": 0.25}
    o = combine(L(src=1.0, lang=0.5, cs=cs), ScoringConfig(weights=w, tau_l3=0.85))
    assert o.score == pytest.approx((0.35 + 0.1 + 0.125) / 0.8, abs=1e-3)


def test_level_matches_rounded_score():
    cs = CrossSourceResult(status=S, score=0.7496, supporting_sources_count=2)
    o = combine(L(lang=0.7496, cs=cs), CFG)
    assert o.score == 0.75 and o.trust_level == TrustLevel.HIGH


def test_block_high_on_by_default():
    cs = CrossSourceResult(status=S, score=0.8, independent_sources_count=4, supporting_sources_count=3,
                           refuting_sources_count=1)
    o = combine(L(src=1.0, lang=1.0, cs=cs), ScoringConfig(tau_l3=0.85))
    assert o.trust_level == TrustLevel.MEDIUM and o.score == 0.74 and o.contradiction_banner


def test_insufficient_message_reflects_status():
    url_l1_error = Layers(source=SourceResult(status=LayerStatus.error), language=LanguageResult(status=S, score=0.8),
                          factcheck=FactcheckResult(status=NM), crosssource=CrossSourceResult(status=NM))
    msg = combine(url_l1_error, CFG).summary_explanation
    assert "chưa đánh giá được nguồn đăng tải" in msg and "không có nguồn đăng tải" not in msg
    text_only = combine(L(lang=0.8), CFG).summary_explanation
    assert "đầu vào là văn bản" in text_only


def test_corroborated_but_sensational_explained_not_rescued():
    """Chốt 02/12: không rút Lớp 2 khỏi điểm khi có báo xác nhận; chỉ giải thích rõ."""
    cs = CrossSourceResult(status=S, score=0.9, independent_sources_count=3, supporting_sources_count=3)
    o = combine(L(lang=0.15, cs=cs), CFG)
    assert o.score == pytest.approx(0.567, abs=1e-3) and o.trust_level == TrustLevel.MEDIUM
    assert "Lớp 2 (Cách trình bày)" in o.summary_explanation and "3 nguồn" in o.summary_explanation
    assert "giật tít" not in o.summary_explanation   # mô hình L2 không thấy kiểu chữ, không được gọi là giật tít


def test_l2_flag_threshold_shared_with_layer_card():
    """Câu 'có báo xác nhận nhưng...' dùng đúng ngưỡng của thẻ Lớp 2 (P >= L2_FLAG_P <=> điểm <= 0,70)."""
    from backend import config
    cs = CrossSourceResult(status=S, score=0.9, independent_sources_count=3, supporting_sources_count=3)
    edge = combine(L(src=0.3, lang=round(1 - config.L2_FLAG_P, 4), cs=cs), CFG)    # nguồn yếu -> TRUNG BÌNH
    above = combine(L(src=0.3, lang=round(1 - config.L2_FLAG_P + 0.05, 4), cs=cs), CFG)
    assert edge.trust_level == above.trust_level == TrustLevel.MEDIUM
    assert "nhiều nét giống" in edge.summary_explanation and "nhiều nét giống" not in above.summary_explanation


def test_l2_band_boundaries():
    from backend.scoring import l2_band
    assert [l2_band(x) for x in (0.95, 0.9001, 0.9, 0.82, 0.7001, 0.7, 0.35)] == [
        "tin_cay", "tin_cay", "trung_tinh", "trung_tinh", "trung_tinh", "canh_bao", "canh_bao"]


def test_unverified_neutral_wording_uses_same_boundary():
    """Điểm Lớp 2 đúng 0,70: thẻ Lớp 2 cảnh báo, nên câu tổng KHÔNG được khen 'cách trình bày trung tính'."""
    edge = combine(L(src=0.9, lang=0.7), CFG).summary_explanation
    above = combine(L(src=0.9, lang=0.7001), CFG).summary_explanation
    assert "trung tính" not in edge and "trung tính" in above
