"""Kịch bản giả lập (MOCK_MODE=1) để dựng giao diện và kiểm thử luồng end-to-end trước khi có mô hình thật.

Mỗi kịch bản minh họa một nhánh của scoring.py. Mọi evidence đều ghi rõ '(giả lập)'.
Chọn qua query param: POST /api/v1/analyze?mock_scenario=refute
"""
from urllib.parse import urlparse

from .modules import language as _l2
from .scoring import l2_band
from .schemas import (CrossSourceResult, Evidence, ExtractedMetadata, FactcheckResult, InputType, LanguageResult,
                      Layers, LayerStatus, SourceResult, Stance)

S, NA, NM = LayerStatus.scored, LayerStatus.not_applicable, LayerStatus.no_match
# Khóa (auto, high...) là mã định danh dùng trong URL/API nên giữ ASCII không dấu; người dùng chỉ thấy nhãn tiếng Việt.
# Mỗi kịch bản chỉ dùng cho loại đầu vào mà nó có nghĩa: giao diện chỉ hiện kịch bản hợp lệ với tab đang mở,
# backend từ chối tổ hợp không hợp lệ (vd 'provenance' với URL).
SCENARIOS = {
    "auto": {"nhan": "Tự động", "ap_dung": ["url", "text"]},
    "unverified": {"nhan": "Chưa đối chiếu được nội dung", "ap_dung": ["url"]},
    "high": {"nhan": "Độ tin cậy cao", "ap_dung": ["url", "text"]},
    "override": {"nhan": "Khớp tin đã bị xác minh là sai", "ap_dung": ["url", "text"]},
    "refute": {"nhan": "Có báo chính thống bác bỏ", "ap_dung": ["url", "text"]},
    "provenance": {"nhan": "Chép gần nguyên văn 1 bài báo", "ap_dung": ["text"]},
    "impersonation": {"nhan": "Tên miền giả dạng báo chính thống", "ap_dung": ["url"]},
    "insufficient": {"nhan": "Chưa đủ bằng chứng", "ap_dung": ["text"]},
}


def input_kind(input_type: InputType) -> str:
    return "url" if input_type == InputType.url else "text"


MOCK_NOTE = "(giả lập)"


def _source(is_url: bool, score: float = 0.9, impersonation: bool = False) -> SourceResult:
    if not is_url:
        return SourceResult(status=NA, reasons=["Đầu vào là văn bản, không có nguồn đăng tải để đánh giá"])
    if impersonation:   # minh họa luật khóa nguồn (06/12)
        return SourceResult(status=S, score=0.1, band="canh_bao", domain_group="unknown",
                            source_lock_reason="impersonation", reasons=[
            f"Cảnh báo: tên miền chỉ lệch 1 ký tự so với tên miền của một báo trong danh sách, dấu hiệu giả dạng {MOCK_NOTE}",
            f"Tên miền mới đăng ký chưa tới 6 tháng {MOCK_NOTE}"])
    if score < 0.5:   # lý do phải khớp với điểm: điểm thấp thì không được ghi "uy tín"
        return SourceResult(status=S, score=score, band="trung_tinh", domain_group="unknown", reasons=[
            f"Tên miền chưa có trong danh sách nguồn uy tín {MOCK_NOTE}",
            f"Không tìm thấy tên tác giả hoặc tòa soạn {MOCK_NOTE}"])
    return SourceResult(status=S, score=score, band="tin_cay", domain_group="A", reasons=[
        f"Tên miền thuộc danh sách cơ quan báo chí uy tín {MOCK_NOTE}", f"Có tên tác giả và tòa soạn {MOCK_NOTE}"])


def _language(is_url: bool, score: float = 0.92, sensational: bool = False) -> LanguageResult:
    # Câu chữ sinh từ CÙNG hàm với mô hình thật (language._band -> scoring.l2_band), nên bản demo không thể nói khác
    # bản chạy thật kể cả khi ngưỡng trong config đổi sau này. Mặc định 0,92 (P = 0,08) rơi vào mức "gần bài đáng tin".
    reasons = [f"{_l2._band(1 - score)} {MOCK_NOTE}"]
    if sensational:
        reasons.append(f"Dấu hiệu trình bày cần lưu ý (không tính vào điểm): từ ngữ giật gân “sốc”; "
                       f"nhiều dấu chấm than (4) {MOCK_NOTE}")
    return LanguageResult(status=S, score=score, band=l2_band(score), reasons=reasons,
                          analyzed_scope="title_and_sapo" if is_url else "full_text")


def _fc_nomatch() -> FactcheckResult:
    return FactcheckResult(status=NM, reasons=["Không tìm thấy nhận định tương đồng vượt ngưỡng trong kho kiểm chứng"])


def _cs_nomatch(reason: str = "Chưa tìm thấy nguồn báo chí độc lập khác đưa tin về sự kiện này trong 48 giờ qua",
                evidences=None, provenance=False) -> CrossSourceResult:
    return CrossSourceResult(status=NM, reasons=[reason], evidences=evidences or [], provenance_matched=provenance)


def _art(title, src, url, stance, sim, published="2026-12-01T08:30:00+07:00", indep=True):
    return Evidence(title=f"{title} {MOCK_NOTE}", source_name=src, url=url, published_at=published,
                    similarity=sim, stance=stance, is_independent_source=indep)


def _tag(layers: Layers) -> Layers:
    """Gắn '(giả lập)' vào MỌI lý do của lớp có tham gia (kể cả 'không tìm thấy'), để không lý do nào trông như
    kết quả tra cứu thật. Lớp not_applicable giữ nguyên vì đó là hành vi thật của hệ thống."""
    for k in ("source", "language", "factcheck", "crosssource"):
        layer = getattr(layers, k)
        if layer.status != NA:
            layer.reasons = [r if MOCK_NOTE in r else f"{r} {MOCK_NOTE}" for r in layer.reasons]
    return layers


def build(scenario: str, input_type: InputType, url: str | None = None) -> tuple[Layers, ExtractedMetadata | None]:
    layers, meta = _build(scenario, input_type, url)
    return _tag(layers), meta


def _build(scenario: str, input_type: InputType, url: str | None) -> tuple[Layers, ExtractedMetadata | None]:
    is_url = input_type == InputType.url
    if scenario == "auto":
        scenario = "unverified" if is_url else "insufficient"
    host = (urlparse(url).hostname or "").lower() if url else ""
    domain = (host[4:] if host.startswith("www.") else host) or "example.vn"
    meta = ExtractedMetadata(title=f"Tiêu đề bài viết {MOCK_NOTE}", domain=domain,
                             publish_date="2026-12-01", word_count=420) if is_url else None

    if scenario in ("unverified", "insufficient"):
        layers = Layers(source=_source(is_url), language=_language(is_url), factcheck=_fc_nomatch(),
                        crosssource=_cs_nomatch())
    elif scenario == "high":
        arts = [_art("Chính phủ thông qua đề án hỗ trợ nhà ở xã hội", s, f"https://{d}/bai-mock", Stance.SUPPORT, sim)
                for s, d, sim in (("Tuổi Trẻ", "tuoitre.vn", 0.89), ("Thanh Niên", "thanhnien.vn", 0.86),
                                  ("VietnamPlus", "vietnamplus.vn", 0.84))]
        layers = Layers(source=_source(is_url), language=_language(is_url), factcheck=_fc_nomatch(),
                        crosssource=CrossSourceResult(status=S, score=0.9, band="tin_cay", independent_sources_count=3,
                                                      supporting_sources_count=3, evidences=arts,
                                                      reasons=["3 nguồn báo độc lập đưa tin tương đồng trong 48 giờ qua"]))
    elif scenario == "override":
        ev = Evidence(claim_id="FC-0042", verdict="SAI", similarity=0.91, source_name="Báo Chính phủ",
                      url="https://baochinhphu.vn/bai-mock",
                      title=f"Thông tin áp thuế 15% với chuyển khoản cá nhân là sai sự thật {MOCK_NOTE}",
                      matched_entities=["bộ tài chính", "15%", "chuyển khoản"])
        layers = Layers(source=_source(is_url, 0.4), language=_language(is_url, 0.35, sensational=True),
                        factcheck=FactcheckResult(status=S, score=0.05, band="canh_bao", top_cosine=0.91, verdict="SAI",
                                                  key_entities_matched=True, evidences=[ev],
                                                  reasons=["Khớp nhận định đã bị kiểm chứng là SAI, đủ thực thể và số liệu"]),
                        crosssource=_cs_nomatch())
    elif scenario == "refute":
        arts = [_art("Bác bỏ thông tin cấm xe máy từ 2027", s, f"https://{d}/bai-mock", Stance.REFUTE, sim)
                for s, d, sim in (("VnExpress", "vnexpress.net", 0.83), ("Dân Trí", "dantri.com.vn", 0.80))]
        layers = Layers(source=_source(is_url, 1.0), language=_language(is_url, 0.95), factcheck=_fc_nomatch(),
                        crosssource=CrossSourceResult(status=S, score=0.0, band="canh_bao", independent_sources_count=2,
                                                      refuting_sources_count=2, evidences=arts,
                                                      reasons=["2 nguồn báo chính thống độc lập đưa tin bác bỏ"]))
    elif scenario == "impersonation":
        layers = Layers(source=_source(is_url, impersonation=True), language=_language(is_url), factcheck=_fc_nomatch(),
                        crosssource=_cs_nomatch())
    elif scenario == "provenance":
        ev = [_art("Giá vàng hôm nay tăng mạnh", "VnExpress", "https://vnexpress.net/bai-mock", Stance.provenance_match,
                   0.98, indep=True)]
        cs = _cs_nomatch("Văn bản trùng gần nguyên văn 1 bài báo (xác định nguồn gốc), chưa có nguồn độc lập thứ 2",
                         ev, provenance=True)
        cs.independent_sources_count = 1   # v4 mục 1.2: provenance_match đếm là 1 nguồn, cần >= 2 mới là đối chiếu mạnh
        layers = Layers(source=_source(is_url), language=_language(is_url), factcheck=_fc_nomatch(), crosssource=cs)
    else:
        raise ValueError(f"Kịch bản không tồn tại: {scenario}")
    return layers, meta
