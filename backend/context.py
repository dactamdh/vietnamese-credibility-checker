"""Ngữ cảnh một lượt phân tích, truyền qua 4 lớp."""
from dataclasses import dataclass, field
from datetime import datetime, timezone

from .schemas import InputType


@dataclass
class AnalysisContext:
    input_type: InputType
    url: str | None = None
    text: str = ""                 # toàn văn (URL: trafilatura; text/ocr_text: người dùng nhập, đã NFC)
    title: str | None = None
    sapo: str | None = None
    domain: str | None = None      # tldextract domain.suffix
    publish_date: str | None = None
    author: str | None = None
    t_check: datetime = field(default_factory=lambda: datetime.now(timezone.utc))  # mốc cửa sổ 48h; Tập 3 đặt t_check riêng
