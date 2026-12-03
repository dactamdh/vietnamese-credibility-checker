"""Lớp 2 - Phân tích ngôn ngữ và cách trình bày (Tuần 2; PhoBERT song song Tuần 3-4).
Giao diện gọi là "Cách trình bày"; khóa JSON vẫn là `language` theo hợp đồng mục 5 v4.

Việc cần làm (theo kết quả kiểm tra ReINTEL 30/11-01/12):
- Bài dài (URL) -> chỉ chấm Tiêu đề + Sapo (analyzed_scope='title_and_sapo'); văn bản thuần -> full_text.
- Đặc trưng luật: tỉ lệ CHỮ HOA, '!', từ giật tít, từ cảm xúc cực đoan, thiếu số liệu -> đưa vào reasons.
- TF-IDF + LogisticRegression học trên ReINTEL đã lọc (bỏ trùng, --min-year 2020 --drop-undated), CHỈ văn bản.
- Hiệu chuẩn xác suất (CalibratedClassifierCV, sigmoid). scoring chỉ dùng xác suất ĐÃ hiệu chuẩn:
  score = 1 - P(không đáng tin). Không dùng ngưỡng cố định 0.5 trên xác suất gốc.
- Nạp sẵn mô hình khi khởi động (pre-warm), không nạp trong request.
"""
from ..context import AnalysisContext
from ..schemas import LanguageResult


def load() -> None:
    """Nạp mô hình L2 đã huấn luyện (joblib) - gọi 1 lần lúc khởi động."""
    raise NotImplementedError("Lớp 2: Tuần 2")


def analyze(ctx: AnalysisContext) -> LanguageResult:
    raise NotImplementedError("Lớp 2: Tuần 2")
