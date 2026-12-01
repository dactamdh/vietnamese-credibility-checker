"""Gộp điểm 4 lớp (mục 4.3 v4).

Thứ tự áp dụng:
  0. Tập lớp khả dụng A = các lớp status == 'scored'. Lớp not_applicable / no_match / error bị bỏ, trọng số chuẩn hóa lại.
  1. Chỉ có Lớp 2 (hoặc không có lớp nào) -> CHƯA ĐỦ BẰNG CHỨNG, score = null.
  2. Score_raw = Σ w'_i × s_i.
  3. Ưu tiên 1 - Override cứng CHỈ Lớp 3: verdict 'SAI' AND cosine >= tau_L3 AND key_entities_matched -> min(score, 0.25).
  4. Ưu tiên 3 - Lớp 3 và Lớp 4 đều không 'scored' -> min(score, 0.74) + content_unverified.
  5. Lớp 4 có REFUTE -> contradiction_banner; các luật v4.1 (mặc định tắt) chạy ở đây.
  6. Phân mức theo điểm đã làm tròn 3 chữ số (để số hiển thị và mức luôn khớp nhau).
"""
from .config import ScoringConfig
from .schemas import Layers, LayerStatus, Overall, TrustLevel

LAYER_KEYS = ("source", "language", "factcheck", "crosssource")
LABEL_VI = {
    TrustLevel.HIGH: "Độ tin cậy cao",
    TrustLevel.MEDIUM: "Độ tin cậy trung bình",
    TrustLevel.LOW: "Độ tin cậy thấp",
    TrustLevel.INSUFFICIENT_EVIDENCE: "Chưa đủ bằng chứng",
}
UNVERIFIED_BADGE_VI = "Chưa đối chiếu được nội dung"
FALSE_VERDICTS = {"SAI"}


def level_of(score: float, cfg: ScoringConfig) -> TrustLevel:
    if score >= cfg.level_high:
        return TrustLevel.HIGH
    if score >= cfg.level_medium:
        return TrustLevel.MEDIUM
    return TrustLevel.LOW


def _override(layers: Layers, cfg: ScoringConfig) -> bool:
    fc = layers.factcheck
    return (fc.status == LayerStatus.scored
            and (fc.verdict or "").strip().upper() in FALSE_VERDICTS
            and cfg.tau_l3 is not None and fc.top_cosine is not None and fc.top_cosine >= cfg.tau_l3
            and fc.key_entities_matched is True)


def combine(layers: Layers, cfg: ScoringConfig | None = None) -> Overall:
    cfg = cfg or ScoringConfig()
    avail = [k for k in LAYER_KEYS if getattr(layers, k).status == LayerStatus.scored]
    wsum = sum(cfg.weights[k] for k in avail)
    applied = {k: (round(cfg.weights[k] / wsum, 3) if k in avail and wsum > 0 else 0.0) for k in LAYER_KEYS}

    if not avail or set(avail) == {"language"}:
        if layers.crosssource.provenance_matched:
            msg = ("Đoạn văn bản trùng khớp rất cao với 01 bài báo gốc (xác định nguồn gốc), nhưng hệ thống chưa tìm thấy "
                   "nguồn báo chí độc lập thứ 2 hoặc dữ liệu kiểm chứng để đối chiếu chéo. Hãy mở bài gốc bên dưới để "
                   "kiểm tra nội dung có bị chỉnh sửa câu chữ, con số hay không.")
        else:
            msg = ("Chỉ phân tích được văn phong; không có nguồn đăng tải, chưa tìm thấy nhận định kiểm chứng hay bài báo "
                   "độc lập nào để đối chiếu. Phần phân tích ngôn ngữ bên dưới chỉ để tham khảo.")
        return Overall(
            score=None, score_raw=None, trust_level=TrustLevel.INSUFFICIENT_EVIDENCE,
            trust_label_vi=LABEL_VI[TrustLevel.INSUFFICIENT_EVIDENCE], applied_weights=applied,
            summary_explanation=msg,
        )

    raw = sum(cfg.weights[k] * getattr(layers, k).score for k in avail) / wsum
    score, caps = raw, []

    override = _override(layers, cfg)
    if override:
        score = min(score, cfg.override_cap)
        caps.append("override_L3")

    unverified = layers.factcheck.status != LayerStatus.scored and layers.crosssource.status != LayerStatus.scored
    if unverified and score > cfg.unverified_cap:
        score = cfg.unverified_cap
        caps.append("unverified_cap")

    cs = layers.crosssource
    contradiction = cs.status == LayerStatus.scored and cs.refuting_sources_count > 0
    if contradiction:
        if cfg.refute_block_high and score > cfg.unverified_cap:
            score = cfg.unverified_cap
            caps.append("v4.1_refute_block_high")
        if (cfg.refute_multi_source_cap is not None and cs.refuting_sources_count >= cfg.refute_multi_source_min
                and cs.supporting_sources_count == 0 and score > cfg.refute_multi_source_cap):
            score = cfg.refute_multi_source_cap
            caps.append("v4.1_refute_multi_source_cap")

    score = round(score, 3)
    level = level_of(score, cfg)
    return Overall(
        score=score, score_raw=round(raw, 3), trust_level=level, trust_label_vi=LABEL_VI[level],
        content_unverified=unverified, unverified_badge_vi=UNVERIFIED_BADGE_VI if unverified else None,
        override_triggered=override, contradiction_banner=contradiction, applied_weights=applied, caps_applied=caps,
        summary_explanation=_explain(layers, level, override, unverified, contradiction),
    )


def _explain(layers: Layers, level: TrustLevel, override: bool, unverified: bool, contradiction: bool) -> str:
    """Ghép câu mẫu có cấu trúc (không dùng mô hình sinh văn bản)."""
    parts = []
    if override:
        fc = layers.factcheck
        cid = next((e.claim_id for e in fc.evidences if e.claim_id), None)
        parts.append("Nội dung trùng khớp với một nhận định đã được kiểm chứng là SAI"
                     + (f" (mã {cid})" if cid else "") + ", khớp đủ các thực thể và số liệu then chốt.")
    if contradiction:
        n = layers.crosssource.refuting_sources_count
        parts.append(f"Có {n} nguồn báo chí chính thống độc lập đưa tin bác bỏ hoặc đính chính nội dung này.")
    if unverified:
        src, lang = layers.source, layers.language
        if (src.status == LayerStatus.scored and src.score >= 0.7
                and lang.status == LayerStatus.scored and lang.score >= 0.7):
            parts.append("Nguồn tin có thẩm quyền và văn phong trung tính, nhưng hệ thống chưa tìm thấy nguồn báo chí "
                         "độc lập thứ 2 hoặc dữ liệu kiểm chứng để đối chiếu nội dung này.")
        else:
            parts.append("Hệ thống chưa tìm thấy dữ liệu kiểm chứng hoặc nguồn báo chí độc lập để đối chiếu nội dung này, "
                         "nên mức đánh giá không vượt quá TRUNG BÌNH.")
    if not parts:
        cs = layers.crosssource
        if cs.status == LayerStatus.scored and cs.supporting_sources_count > 0:
            parts.append(f"Có {cs.supporting_sources_count} nguồn báo chí độc lập đưa tin tương đồng trong 48 giờ qua.")
        parts.append({TrustLevel.HIGH: "Các tín hiệu nguồn, văn phong và đối chiếu nhìn chung nhất quán.",
                      TrustLevel.MEDIUM: "Các tín hiệu chưa nhất quán; nên đọc kỹ phần chi tiết từng lớp.",
                      TrustLevel.LOW: "Nhiều tín hiệu cho thấy nội dung đáng ngờ; nên kiểm tra thêm từ nguồn chính thống."}[level])
    return " ".join(parts)
