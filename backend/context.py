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
    sapo_source: str | None = None     # 'the_sapo' | 'mo_ta_meta' | 'doan_dau' (xem modules/source.py)
    final_url: str | None = None       # địa chỉ cuối cùng sau chuyển hướng (Lớp 1 chấm tên miền của địa chỉ này)
    fetch_error: str | None = None     # lý do không tải được trang; Lớp 1 vẫn chấm phần không cần nội dung trang
    fetch_kind: str | None = None      # 'dead' | 'blocked' | 'unavailable' | 'unsafe' (modules/source.py)
    t_check: datetime = field(default_factory=lambda: datetime.now(timezone.utc))  # mốc cửa sổ 48h; Tập 3 đặt t_check riêng
