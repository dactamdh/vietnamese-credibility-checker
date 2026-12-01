"""Lớp 4 - Đối chiếu chéo (Tuần 4).

Việc cần làm:
- Đọc chỉ mục FAISS 48h do scheduler.py dựng sẵn (cửa sổ [t_check - 48h, t_check]).
- Chống tự khớp: URL đầu vào -> loại bài trùng URL và mọi bài cùng domain.
- Gom cụm bài đăng lại (Jaccard n-gram hoặc cosine rất cao giữa các bài RSS) -> independent_sources_count.
- Đầu vào text/ocr_text khớp gần nguyên văn 1 bài -> stance 'provenance_match', đếm là 1 nguồn, provenance_matched=True.
  QUY ƯỚC (chốt khi dựng khung): nếu sau khi trừ provenance_match không còn nguồn độc lập nào -> status 'no_match'
  (để luật khóa trần TRUNG BÌNH áp dụng), vẫn trả evidence provenance_match để giao diện hiển thị nguồn gốc.
- Stance: stance.rule_v1(title) -> REFUTE; còn lại SUPPORT/NEUTRAL theo độ tương đồng; ENABLE_NLI -> stance.nli().
- Đếm supporting_sources_count / refuting_sources_count theo nguồn độc lập.
"""
from ..context import AnalysisContext
from ..schemas import CrossSourceResult


def analyze(ctx: AnalysisContext) -> CrossSourceResult:
    raise NotImplementedError("Lớp 4: Tuần 4")
