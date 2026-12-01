"""Thu thập RSS nền (Tuần 2): APScheduler -> rss_archive (lưu vĩnh viễn) + dựng lại chỉ mục FAISS 48h.

Tái sử dụng logic đã kiểm chứng ở week1-scripts/test_rss.py: timeout cứng, NFC + làm sạch HTML, ngày không có múi giờ
coi là +07:00 (gắn cờ), bỏ tin thiếu link, UNIQUE(link). Ghi fetch_log để theo dõi nguồn cũ/lỗi (vd VnExpress trả bản cũ).
Chỉ chạy khi ENABLE_SCHEDULER=1; không chạy trong luồng request.
"""
import logging

log = logging.getLogger("scheduler")
_scheduler = None


def start() -> None:
    global _scheduler
    log.warning("scheduler.start(): chưa cài (Tuần 2) - bỏ qua")


def stop() -> None:
    if _scheduler is not None:
        _scheduler.shutdown(wait=False)
