import pytest

from backend.config import ScoringConfig
from backend.schemas import (CrossSourceResult, FactcheckResult, LanguageResult, Layers, LayerStatus, SourceResult,
                             TrustLevel)
from backend.scoring import combine

S, NA, NM = LayerStatus.scored, LayerStatus.not_applicable, LayerStatus.no_match
CFG = ScoringConfig(tau_l3=0.85)


def L(src=None, lang=None, fc=None, cs=None, group=None, lock=None):
    return Layers(
        source=(SourceResult(status=S, score=src, domain_group=group, source_lock_reason=lock) if src is not None
                else SourceResult(status=NA)),
        language=LanguageResult(status=S, score=lang) if lang is not None else LanguageResult(status=NM),
        factcheck=fc or FactcheckResult(status=NM),
        crosssource=cs or CrossSourceResult(status=NM),
    )


def test_spec_example_weights():
    """Ví dụ trong mục 5 v4: chỉ L1 + L2 -> trọng số 0.556 / 0.444, khóa trần TRUNG BÌNH."""
    o = combine(L(src=1.0, lang=1.0), CFG)
    assert o.applied_weights == {"source": 0.556, "language": 0.444, "factcheck": 0.0, "crosssource": 0.0}
    assert o.score == 0.69 and o.score_100 == 69 and o.trust_level == TrustLevel.MEDIUM and o.content_unverified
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


def test_refute_text_case_medium_until_rule_b():
    """Đổi ngưỡng 70/40 (06/12): văn bản bị 2 báo bác bỏ nhưng viết gọn gàng = 0,422, trước là THẤP (mốc 45), nay là
    TRUNG BÌNH kèm banner đỏ. Ghi lại có chủ đích: luật (b) REFUTE_MULTI_SOURCE_CAP quyết khi làm lại Lớp 4."""
    o = combine(L(lang=0.95, cs=refute_cs()), CFG)
    assert o.score == pytest.approx(0.422, abs=1e-3) and o.trust_level == TrustLevel.MEDIUM and o.contradiction_banner
    o = combine(L(lang=0.95, cs=refute_cs()), ScoringConfig(tau_l3=0.85, refute_multi_source_cap=0.39))
    assert o.score == 0.39 and o.trust_level == TrustLevel.LOW


def test_v41_knobs():
    base = dict(src=1.0, lang=0.95)
    o = combine(L(**base, cs=refute_cs(2)), ScoringConfig(tau_l3=0.85, refute_multi_source_cap=0.39))
    assert o.score == 0.39 and o.trust_level == TrustLevel.LOW
    o = combine(L(**base, cs=refute_cs(1)), ScoringConfig(tau_l3=0.85, refute_multi_source_cap=0.39))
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


@pytest.mark.parametrize("x,pts,level", [(0.695, 70, TrustLevel.HIGH), (0.6944, 69, TrustLevel.MEDIUM),
                                         (0.395, 40, TrustLevel.MEDIUM), (0.3944, 39, TrustLevel.LOW)])
def test_level_follows_displayed_points(x, pts, level):
    """Mức xếp theo điểm nguyên /100 mà giao diện hiển thị: không bao giờ có '70 điểm' mà nhãn TRUNG BÌNH."""
    cs = CrossSourceResult(status=S, score=x, supporting_sources_count=2)
    o = combine(L(lang=x, cs=cs), CFG)
    assert o.score_100 == pts and o.trust_level == level
    assert o.level_thresholds == {"high": 70, "medium": 40}


def test_block_high_on_by_default():
    cs = CrossSourceResult(status=S, score=0.8, independent_sources_count=4, supporting_sources_count=3,
                           refuting_sources_count=1)
    o = combine(L(src=1.0, lang=1.0, cs=cs), ScoringConfig(tau_l3=0.85))
    assert o.trust_level == TrustLevel.MEDIUM and o.score == 0.69 and o.contradiction_banner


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
    edge = combine(L(src=0.9, lang=0.7, group="A"), CFG).summary_explanation
    above = combine(L(src=0.9, lang=0.7001, group="A"), CFG).summary_explanation
    assert "trung tính" not in edge and "trung tính" in above


def test_authoritative_wording_only_for_group_a():
    """Tên miền lạ có tác giả, ngày đăng, tuổi lâu năm có thể chạm 0,70 theo rubric Lớp 1 nhưng không được gọi là
    'có thẩm quyền' (trước 06/12 câu này dựa vào src.score >= 0.7)."""
    assert "thẩm quyền" not in combine(L(src=0.7, lang=0.95, group="unknown"), CFG).summary_explanation
    assert "thẩm quyền" in combine(L(src=0.85, lang=0.95, group="A"), CFG).summary_explanation


def test_cap_invariants_checked_at_startup():
    ScoringConfig(level_high=0.75, level_medium=0.45)                      # trần 0,69 / 0,39 vẫn hợp lệ
    with pytest.raises(ValueError, match="CAO"):
        ScoringConfig(unverified_cap=0.70)                                 # tin chưa đối chiếu sẽ lên được CAO
    with pytest.raises(ValueError, match="refute_multi_source_cap"):
        ScoringConfig(refute_multi_source_cap=0.44)                        # 44 >= 40: không còn là 'khóa ở THẤP'
    with pytest.raises(ValueError, match="source_lock_cap"):
        ScoringConfig(level_medium=0.30, level_high=0.70)


@pytest.mark.parametrize("reason,word", [("impersonation", "giả dạng"), ("warned_domain", "nhóm D"),
                                         ("ip_address", "địa chỉ IP")])
def test_source_lock_caps_at_low(reason, word):
    """Lớp 1 = 10, Lớp 2 = 95: không khóa thì ra 48 (TRUNG BÌNH); khóa nguồn thì tối đa 39 (THẤP)."""
    o = combine(L(src=0.1, lang=0.95, lock=reason), CFG)
    assert o.score == 0.39 and o.trust_level == TrustLevel.LOW and o.source_lock_triggered
    assert "source_lock" in o.caps_applied and word in o.summary_explanation
    assert "không vượt quá TRUNG BÌNH" not in o.summary_explanation        # không nói 2 câu mâu thuẫn
    off = combine(L(src=0.1, lang=0.95, lock=reason), ScoringConfig(tau_l3=0.85, source_lock=False))
    assert off.score_100 == 48 and off.trust_level == TrustLevel.MEDIUM and not off.source_lock_triggered



def test_group_a_at_100_side_effects_recorded():
    """07/12, nhóm A lên 90 (tối đa 100). Ghi lại 2 tác động phụ để xem lại khi làm Lớp 4: chỉ có L1 + L2 thì bài nhóm A
    bị Lớp 2 cảnh báo (30) vẫn ra 69 (trước là 61); có L4 bác bỏ thì 63, vẫn TRUNG BÌNH kèm banner đỏ."""
    o = combine(L(src=1.0, lang=0.30, group="A"), CFG)
    assert o.score_raw == pytest.approx(0.689, abs=1e-3) and o.trust_level == TrustLevel.MEDIUM
    assert "thẩm quyền" not in o.summary_explanation        # Lớp 2 cảnh báo: không được nói "trình bày trung tính"



@pytest.mark.parametrize("lock_on", [True, False])
def test_dead_link_message_does_not_depend_on_lock_setting(lock_on):
    layers = Layers(source=SourceResult(status=S, score=0.1, band="canh_bao", source_lock_reason="dead_link",
                                        fetch_status="dead", reasons=["Không tải được trang: Trang không tồn tại (HTTP 404)"]),
                    language=LanguageResult(status=NA), factcheck=FactcheckResult(status=NM),
                    crosssource=CrossSourceResult(status=NM))
    o = combine(layers, ScoringConfig(tau_l3=0.85, source_lock=lock_on))
    assert o.trust_level == TrustLevel.LOW and o.score_100 == 10
    assert o.summary_explanation.startswith("Không tìm thấy bài viết tại đường link này: trang không tồn tại (HTTP 404).")



def test_marked_summary_matches_plain_text():
    """10/12: summary_marked = cùng câu, có **...** quanh kết luận / việc nên làm; summary_explanation không có dấu."""
    from backend.scoring import plain
    for layers in (L(src=1.0, lang=0.95, group="A"), L(src=0.1, lang=0.9, lock="impersonation"), L(lang=0.8), L()):
        o = combine(layers, CFG)
        assert "**" in o.summary_marked and "**" not in o.summary_explanation
        assert plain(o.summary_marked) == o.summary_explanation
