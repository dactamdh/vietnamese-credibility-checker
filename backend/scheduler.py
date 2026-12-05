"""Thu tin RSS chạy nền cùng API (chỉ khi ENABLE_SCHEDULER=1).

Cách khuyên dùng khi phát triển: chạy bộ thu tin RIÊNG ở một terminal để API khởi động lại (--reload) không làm
gián đoạn việc thu:  python -m backend.rss.collector --loop
Bật ENABLE_SCHEDULER=1 chỉ khi muốn một tiến trình duy nhất (vd lúc demo). Không bật cả hai cùng lúc.
"""
import logging

log = logging.getLogger("scheduler")
_scheduler = None


def start() -> None:
    global _scheduler
    if _scheduler is not None:
        return
    from apscheduler.schedulers.background import BackgroundScheduler

    from .rss.collector import run_due
    _scheduler = BackgroundScheduler(timezone="UTC")
    _scheduler.add_job(run_due, "interval", minutes=1, kwargs={"quiet": False}, max_instances=1, coalesce=True)
    _scheduler.start()
    log.info("Đã bật thu tin RSS chạy nền (kiểm tra feed đến hạn mỗi phút)")


def stop() -> None:
    global _scheduler
    if _scheduler is not None:
        _scheduler.shutdown(wait=False)
        _scheduler = None
