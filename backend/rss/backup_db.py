"""Sao lưu an toàn kho tin RSS, chạy được cả khi bộ thu đang --loop.

Không chép tay file rss_archive.sqlite trong lúc bộ thu đang chạy: DB ở chế độ WAL,
tin mới nằm trong file -wal đi kèm, chép thiếu sẽ mất tin hoặc hỏng file.

    python -m backend.rss.backup_db                 # -> backend/data/rss_backup_YYYYMMDD_HHMM.sqlite
    python -m backend.rss.backup_db --out D:\\tam\\rss.sqlite
"""
import argparse
import sqlite3
from datetime import datetime
from pathlib import Path

from .collector import DEFAULT_DB


def backup(src: Path, out: Path) -> dict:
    out.parent.mkdir(parents=True, exist_ok=True)
    s = sqlite3.connect(f"file:{src}?mode=ro", uri=True)
    d = sqlite3.connect(out)
    try:
        s.backup(d)  # API sao lưu của SQLite: nhất quán dù đang có tiến trình khác ghi
        d.execute("PRAGMA journal_mode=DELETE")  # bản sao là 1 file duy nhất, gửi đi cho tiện
        n = d.execute("SELECT COUNT(*), MIN(fetched_at), MAX(fetched_at) FROM rss_archive").fetchone()
    finally:
        s.close()
        d.close()
    return {"so_bai": n[0], "tu": n[1], "den": n[2]}


def main():
    ap = argparse.ArgumentParser(description="Sao lưu kho tin RSS")
    ap.add_argument("--db", default=str(DEFAULT_DB))
    ap.add_argument("--out", default=None)
    a = ap.parse_args()
    out = Path(a.out) if a.out else Path(a.db).with_name(f"rss_backup_{datetime.now():%Y%m%d_%H%M}.sqlite")
    r = backup(Path(a.db), out)
    span = f" (thu từ {r['tu'][:16]} đến {r['den'][:16]} giờ UTC)" if r["so_bai"] else " (kho đang trống)"
    print(f"Đã sao lưu {r['so_bai']} bài{span} -> {out}")


if __name__ == "__main__":
    main()
