"""Kịch bản giả lập (MOCK_MODE=1) để dựng giao diện và kiểm thử luồng end-to-end trước khi có mô hình thật.

Mỗi kịch bản minh họa một nhánh của scoring.py. Mọi evidence đều ghi rõ '(giả lập)'.
Chọn qua query param: POST /api/v1/analyze?mock_scenario=refute
"""
from .schemas import (CrossSourceResult, Evidence, ExtractedMetadata, FactcheckResult, InputType, LanguageResult,
                      Layers, LayerStatus, SourceResult, Stance)

S, NA, NM = LayerStatus.scored, LayerStatus.not_applicable, LayerStatus.no_match
# Khóa (auto, high...) là mã định danh dùng trong URL/API nên giữ ASCII không dấu; người dùng chỉ thấy nhãn tiếng Việt.
SCENARIOS = {
    "auto": {"nhan": "Tự động", "mo_ta": "URL: có nguồn và văn phong nhưng chưa đối chiếu được nội dung. Văn bản: chỉ có Lớp 2."},
    "unverified": {"nhan": "Chưa đối chiếu được nội dung",
                   "mo_ta": "Có nguồn uy tín và văn phong trung tính, nhưng chưa có dữ liệu kiểm chứng hay báo độc lập, nên không vượt quá mức TRUNG BÌNH."},
    "high": {"nhan": "Độ tin cậy cao", "mo_ta": "3 báo độc lập cùng đưa tin tương đồng trong 48 giờ qua."},
    "override": {"nhan": "Khớp nhận định đã bị bác bỏ",
                 "mo_ta": "Khớp một nhận định đã kiểm chứng là SAI, đủ cả 3 điều kiện, nên điểm bị khóa ở mức THẤP."},
    "refute": {"nhan": "Có báo chính thống bác bỏ",
               "mo_ta": "2 báo chính thống đưa tin bác bỏ: hiện cảnh báo đỏ. Với URL, điểm vẫn ở mức TRUNG BÌNH theo v4 (lỗ hổng chờ luật v4.1)."},
    "provenance": {"nhan": "Chép nguyên văn 1 bài báo",
                   "mo_ta": "Văn bản trùng gần nguyên văn 1 bài báo gốc, chưa có nguồn độc lập thứ 2."},
    "insufficient": {"nhan": "Chưa đủ bằng chứng", "mo_ta": "Chỉ phân tích được văn phong (Lớp 2)."},
}
MOCK_NOTE = "(giả lập)"


def _source(is_url: bool, score: float = 0.9) -> SourceResult:
    if not is_url:
        return SourceResult(status=NA, reasons=["Đầu vào là văn bản, không có nguồn đăng tải để đánh giá"])
    return SourceResult(status=S, score=score, reasons=[
        f"Tên miền thuộc danh sách cơ quan báo chí uy tín {MOCK_NOTE}", f"Có tên tác giả và tòa soạn {MOCK_NOTE}"])


def _language(is_url: bool, score: float = 0.85, sensational: bool = False) -> LanguageResult:
    reasons = ([f"Tiêu đề có từ giật tít và nhiều dấu chấm than {MOCK_NOTE}"] if sensational else
               [f"Văn phong trung tính, không phát hiện dấu hiệu giật tít hay kích động cảm xúc {MOCK_NOTE}"])
    return LanguageResult(status=S, score=score, reasons=reasons,
                          analyzed_scope="title_and_sapo" if is_url else "full_text")


def _fc_nomatch() -> FactcheckResult:
    return FactcheckResult(status=NM, reasons=["Không tìm thấy nhận định tương đồng vượt ngưỡng trong kho kiểm chứng"])


def _cs_nomatch(reason: str = "Chưa tìm thấy nguồn báo chí độc lập khác đưa tin về sự kiện này trong 48 giờ qua",
                evidences=None, provenance=False) -> CrossSourceResult:
    return CrossSourceResult(status=NM, reasons=[reason], evidences=evidences or [], provenance_matched=provenance)


def _art(title, src, url, stance, sim, published="2026-12-01T08:30:00+07:00", indep=True):
    return Evidence(title=f"{title} {MOCK_NOTE}", source_name=src, url=url, published_at=published,
                    similarity=sim, stance=stance, is_independent_source=indep)


def build(scenario: str, input_type: InputType) -> tuple[Layers, ExtractedMetadata | None]:
    is_url = input_type == InputType.url
    if scenario == "auto":
        scenario = "unverified" if is_url else "insufficient"
    meta = ExtractedMetadata(title=f"Tiêu đề bài viết {MOCK_NOTE}", domain="example.vn",
                             publish_date="2026-12-01", word_count=420) if is_url else None

    if scenario in ("unverified", "insufficient"):
        layers = Layers(source=_source(is_url), language=_language(is_url), factcheck=_fc_nomatch(),
                        crosssource=_cs_nomatch())
    elif scenario == "high":
        arts = [_art("Chính phủ thông qua đề án hỗ trợ nhà ở xã hội", s, f"https://{d}/bai-mock", Stance.SUPPORT, sim)
                for s, d, sim in (("Tuổi Trẻ", "tuoitre.vn", 0.89), ("Thanh Niên", "thanhnien.vn", 0.86),
                                  ("VietnamPlus", "vietnamplus.vn", 0.84))]
        layers = Layers(source=_source(is_url), language=_language(is_url), factcheck=_fc_nomatch(),
                        crosssource=CrossSourceResult(status=S, score=0.9, independent_sources_count=3,
                                                      supporting_sources_count=3, evidences=arts,
                                                      reasons=["3 nguồn báo độc lập đưa tin tương đồng trong 48 giờ qua"]))
    elif scenario == "override":
        ev = Evidence(claim_id="FC-0042", verdict="SAI", similarity=0.91, source_name="Báo Chính phủ",
                      url="https://baochinhphu.vn/bai-mock",
                      title=f"Thông tin áp thuế 15% với chuyển khoản cá nhân là sai sự thật {MOCK_NOTE}",
                      matched_entities=["bộ tài chính", "15%", "chuyển khoản"])
        layers = Layers(source=_source(is_url, 0.4), language=_language(is_url, 0.35, sensational=True),
                        factcheck=FactcheckResult(status=S, score=0.05, top_cosine=0.91, verdict="SAI",
                                                  key_entities_matched=True, evidences=[ev],
                                                  reasons=["Khớp nhận định đã bị kiểm chứng là SAI, đủ thực thể và số liệu"]),
                        crosssource=_cs_nomatch())
    elif scenario == "refute":
        arts = [_art("Bác bỏ thông tin cấm xe máy từ 2027", s, f"https://{d}/bai-mock", Stance.REFUTE, sim)
                for s, d, sim in (("VnExpress", "vnexpress.net", 0.83), ("Dân Trí", "dantri.com.vn", 0.80))]
        layers = Layers(source=_source(is_url, 1.0), language=_language(is_url, 0.95), factcheck=_fc_nomatch(),
                        crosssource=CrossSourceResult(status=S, score=0.0, independent_sources_count=2,
                                                      refuting_sources_count=2, evidences=arts,
                                                      reasons=["2 nguồn báo chính thống độc lập đưa tin bác bỏ"]))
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
