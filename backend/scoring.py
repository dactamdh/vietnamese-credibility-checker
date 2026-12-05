"""Gộp điểm 4 lớp (mục 4.3 v4).

Thứ tự áp dụng:
  0. Tập lớp khả dụng A = các lớp status == 'scored'. Lớp not_applicable / no_match / error bị bỏ, trọng số chuẩn hóa lại.
  1. Chỉ có Lớp 2 (hoặc không có lớp nào) -> CHƯA ĐỦ BẰNG CHỨNG, score = null.
  2. Score_raw = Σ w'_i × s_i.
  3. Ưu tiên 1 - Override cứng CHỈ Lớp 3: verdict 'SAI' AND cosine >= tau_L3 AND key_entities_matched -> min(score, 0.25).
  4. Ưu tiên 3 - Lớp 3 và Lớp 4 đều không 'scored' -> min(score, 0.74) + content_unverified.
  5. Lớp 4 có REFUTE -> contradiction_banner; luật v4.1: REFUTE_BLOCK_HIGH (bật sẵn) và
     REFUTE_MULTI_SOURCE_CAP (tắt, chờ Dev) chạy ở đây.
  6. Phân mức theo điểm đã làm tròn 3 chữ số (để số hiển thị và mức luôn khớp nhau).
"""
from . import config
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
        msg = _insufficient_message(layers, avail)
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


def l2_band(score: float) -> str:
    """Mức diễn giải điểm Lớp 2: 'canh_bao' | 'trung_tinh' | 'tin_cay'. MỘT định nghĩa cho cả thẻ Lớp 2
    (modules/language.py), bản giả lập (mocks.py) và câu giải thích tổng bên dưới, để ba chỗ không bao giờ nói khác nhau.
    So sánh theo phần vạn (điểm đã làm tròn 4 chữ số) để không lệch ở đúng biên do sai số số thực."""
    bp = round(score * 10000)
    if bp <= round((1 - config.L2_FLAG_P) * 10000):       # P >= 0,30 <=> điểm <= 0,70
        return "canh_bao"
    if bp <= round((1 - config.L2_RELIABLE_P) * 10000):   # P >= 0,10 <=> điểm <= 0,90
        return "trung_tinh"
    return "tin_cay"


LAYER_VI = {"source": "Lớp 1 (Nguồn)", "language": "Lớp 2 (Cách trình bày)", "factcheck": "Lớp 3 (Kiểm chứng)",
            "crosssource": "Lớp 4 (Đối chiếu chéo)"}


def _insufficient_message(layers: Layers, avail: list[str]) -> str:
    """Câu giải thích cho CHƯA ĐỦ BẰNG CHỨNG, dựa đúng vào trạng thái từng lớp (không nói 'phân tích được văn phong'
    khi chính Lớp 2 cũng lỗi; không nói 'không có nguồn đăng tải' khi đầu vào là URL nhưng Lớp 1 lỗi)."""
    status = {k: getattr(layers, k).status for k in LAYER_KEYS}
    if layers.crosssource.provenance_matched:
        return ("Đoạn văn bản trùng khớp rất cao với 01 bài báo gốc (xác định nguồn gốc), nhưng hệ thống chưa tìm thấy "
                "nguồn báo chí độc lập thứ 2 hoặc dữ liệu kiểm chứng để đối chiếu chéo. Hãy mở bài gốc bên dưới để "
                "kiểm tra nội dung có bị chỉnh sửa câu chữ, con số hay không.")
    if not avail:
        broken = [LAYER_VI[k] for k in LAYER_KEYS if status[k] == LayerStatus.error]
        if broken:
            return ("Chưa phân tích được lớp nào cho đầu vào này: " + ", ".join(broken) + " đang lỗi hoặc chưa được "
                    "cài đặt. Hệ thống không đưa ra đánh giá độ tin cậy trong trường hợp này.")
        gaps = []
        if status["language"] == LayerStatus.not_applicable:
            gaps.append("văn bản quá ngắn để đánh giá cách viết")
        if status["source"] == LayerStatus.not_applicable:
            gaps.append("không có nguồn đăng tải để đánh giá")
        gaps.append("chưa tìm thấy nhận định kiểm chứng hay bài báo độc lập nào đưa tin tương tự để đối chiếu")
        return ("Chưa đủ căn cứ để đánh giá: " + "; ".join(gaps) + ". Có thể thử lại sau khi có thêm báo đưa tin, "
                "hoặc dán đường link bài gốc nếu có.")
    src = ("đầu vào là văn bản nên không có nguồn đăng tải để đánh giá" if status["source"] == LayerStatus.not_applicable
           else "chưa đánh giá được nguồn đăng tải")
    if LayerStatus.error in (status["factcheck"], status["crosssource"]):
        content = "chưa đối chiếu được nội dung vì lớp kiểm chứng hoặc đối chiếu chéo đang lỗi hay chưa được cài đặt"
    else:
        content = "chưa tìm thấy nhận định kiểm chứng hay bài báo độc lập nào để đối chiếu"
    return (f"Chỉ chấm được Lớp 2 (Cách trình bày); {src}; {content}. Điểm Lớp 2 bên dưới chỉ để tham khảo, "
            "không cho biết nội dung đúng hay sai.")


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
                and lang.status == LayerStatus.scored and l2_band(lang.score) != "canh_bao"):
            parts.append("Nguồn tin có thẩm quyền và cách trình bày trung tính, nhưng hệ thống chưa tìm thấy nguồn báo chí "
                         "độc lập thứ 2 hoặc dữ liệu kiểm chứng để đối chiếu nội dung này.")
        else:
            parts.append("Hệ thống chưa tìm thấy dữ liệu kiểm chứng hoặc nguồn báo chí độc lập để đối chiếu nội dung này, "
                         "nên mức đánh giá không vượt quá TRUNG BÌNH.")
    if not parts:
        cs, lang = layers.crosssource, layers.language
        corroborated = cs.status == LayerStatus.scored and cs.supporting_sources_count > 0
        flagged = lang.status == LayerStatus.scored and l2_band(lang.score) == "canh_bao"
        if corroborated and flagged and level != TrustLevel.HIGH:
            # Chốt 02/12: KHÔNG rút Lớp 2 khỏi điểm khi đã có báo xác nhận (Lớp 4 MVP chưa đủ chắc về stance), nhưng
            # phải giải thích rõ vì sao tin có báo xác nhận vẫn chỉ ở mức này.
            # Sửa 05/12: không gọi là "giật tít" (mô hình mặc định không thấy IN HOA/emoji). Nói theo tên lớp để câu này
            # đúng cả khi mô hình chỉ dùng từ ngữ lẫn khi bật --with-style; chi tiết nằm trên thẻ Lớp 2.
            return (f"Có {cs.supporting_sources_count} nguồn báo chí độc lập đưa tin về nội dung tương tự, nhưng Lớp 2 "
                    "(Cách trình bày) chấm bài này ở mức có nhiều nét giống các bài đăng bị gắn nhãn không đáng tin nên "
                    "mức đánh giá bị kéo xuống. Hãy đọc tin từ các nguồn báo được liệt kê ở phần Đối chiếu chéo.")
        if corroborated:
            parts.append(f"Có {cs.supporting_sources_count} nguồn báo chí độc lập đưa tin tương đồng trong 48 giờ qua.")
        parts.append({TrustLevel.HIGH: "Các tín hiệu về nguồn, cách trình bày và đối chiếu nhìn chung nhất quán.",
                      TrustLevel.MEDIUM: "Các tín hiệu chưa nhất quán; nên đọc kỹ phần chi tiết từng lớp.",
                      TrustLevel.LOW: "Nhiều tín hiệu cho thấy nội dung đáng ngờ; nên kiểm tra thêm từ nguồn chính thống."}[level])
    return " ".join(parts)
