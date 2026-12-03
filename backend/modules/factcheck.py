"""Lớp 3 - Kiểm chứng (Tuần 4; tau_L3 chọn trên Dev Tuần 3).

Việc cần làm:
- Kho data/factcheck_db.csv (300-500 claim; cột: id, claim_goc, key_entities, ket_luan, nguon, url, ngay).
  Nguồn hạt giống: 50-100 tin đồn đã bị bác bỏ tự gom (Google Fact Check API pilot 0/20 -> không dùng lúc chạy).
- intfloat/multilingual-e5-small: claim -> 'passage: ' + claim_goc; đầu vào -> 'query: ' + văn bản. FAISS IndexFlatIP
  trên vector đã chuẩn hóa (cosine). Dựng chỉ mục lúc khởi động.
- Top-K; nếu cosine cao nhất < tau_L3 -> status 'no_match'.
- key_entities: utils.text_norm.match_key_entities(row.key_entities, văn bản đầu vào).
- Trả FactcheckResult với top_cosine, verdict, key_entities_matched (3 điều kiện Override do scoring.py quyết).
- Claim tiếng Anh (nếu gom từ Google Fact Check, chốt 03/12): key_entities BẮT BUỘC có ít nhất 1 nhóm không phải tên
  riêng (sự kiện/số liệu) kèm alias tiếng Việt. Tên riêng Latin ('Jensen Huang', 'Nvidia') giống nhau ở 2 ngôn ngữ nên
  chỉ khớp tên sẽ để override bắn nhầm sang tin KHÁC về cùng người. Cosine cross-lingual thường thấp hơn đơn ngữ:
  Dev chọn tau_L3 phải có cặp cross-lingual, hoặc chọn tau riêng cho claim tiếng Anh.
"""
from ..context import AnalysisContext
from ..schemas import FactcheckResult


def load() -> None:
    raise NotImplementedError("Lớp 3: Tuần 4")


def analyze(ctx: AnalysisContext, tau_l3: float | None) -> FactcheckResult:
    raise NotImplementedError("Lớp 3: Tuần 4")
