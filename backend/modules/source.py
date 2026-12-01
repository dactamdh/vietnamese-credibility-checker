"""Lớp 1 - Nguồn (Tuần 2).

Việc cần làm:
- fetch(): trafilatura tải + bóc tiêu đề, sapo, toàn văn, tác giả, ngày đăng. Đo thời gian vào fetch_ms.
  Link MXH đóng (facebook.com, tiktok.com, zalo.me...) -> báo lỗi thân thiện, gợi ý dán văn bản.
- analyze(): tldextract lấy domain.suffix (suffix_list_urls=() để chạy offline); tra data/domains.csv (đóng băng
  cuối Tuần 2); python-whois với timeout 2-3s, lỗi/.vn không trả dữ liệu -> bỏ tiêu chí tuổi tên miền, ghi lý do.
- Trả SourceResult(status='scored', score=..., reasons=[...]). Đầu vào text/ocr_text: pipeline tự gắn not_applicable.
"""
from ..context import AnalysisContext
from ..schemas import SourceResult


def fetch(ctx: AnalysisContext) -> None:
    """Điền ctx.text, ctx.title, ctx.sapo, ctx.domain, ctx.publish_date, ctx.author từ ctx.url."""
    raise NotImplementedError("Lớp 1 fetch (trafilatura): Tuần 2")


def analyze(ctx: AnalysisContext) -> SourceResult:
    raise NotImplementedError("Lớp 1 analyze (domains.csv + whois): Tuần 2")
