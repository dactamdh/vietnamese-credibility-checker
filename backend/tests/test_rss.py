"""Kiểm thử bộ thu tin và find_rss trên một máy chủ RSS giả lập chạy cục bộ (không cần mạng)."""
import threading
from datetime import datetime, timedelta, timezone
from email.utils import format_datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from backend.rss import collector, find_rss
from backend.rss.feedutil import HostPacer, Robots, normalize_link, parse_dt

NOW = datetime.now(timezone.utc)


def rss(items, title="Báo Giả - Tin mới"):
    body = "".join(
        f"<item><title>{t}</title><link>{link}</link><description>Sapo &lt;b&gt;{t}&lt;/b&gt;</description>"
        f"<pubDate>{format_datetime(NOW - timedelta(minutes=m))}</pubDate></item>" for t, link, m in items)
    return f'<?xml version="1.0" encoding="utf-8"?><rss version="2.0"><channel><title>{title}</title>{body}</channel></rss>'


class Site:
    """Nội dung máy chủ giả, thay đổi được giữa các lượt thu."""
    def __init__(self):
        self.pages, self.robots, self.etags, self.hits = {}, None, {}, []


def make_handler(site):
    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):
            self.site_hit = site.hits.append(self.path)
            if self.path == "/robots.txt":
                if site.robots is None:
                    self.send_response(404); self.end_headers(); return
                body, ctype = site.robots, "text/plain"
            elif self.path in site.pages:
                body, ctype = site.pages[self.path]
            else:
                self.send_response(404); self.end_headers(); return
            etag = f'"{abs(hash(body))}"'
            if self.headers.get("If-None-Match") == etag:
                self.send_response(304); self.end_headers(); return
            data = body.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.send_header("ETag", etag)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
    return H


@pytest.fixture()
def server():
    site = Site()
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(site))
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    site.base = f"http://127.0.0.1:{httpd.server_port}"
    yield site
    httpd.shutdown()


def feeds_csv(tmp_path, rows):
    p = tmp_path / "feeds.csv"
    p.write_text("source,domain,feed_url,lang,category,poll_minutes,active,note\n" + "".join(
        f"{r['source']},127.0.0.1,{r['url']},vi,{r['cat']},{r.get('poll', 15)},{r.get('active', 1)},\n" for r in rows),
        encoding="utf-8")
    return p


def test_normalize_link_and_dates():
    assert normalize_link("https://VnExpress.net/a.html?utm_source=fb&id=3#top") == "https://vnexpress.net/a.html?id=3"
    assert normalize_link("https://x.vn/a?zarsrc=31&utm_medium=x") == "https://x.vn/a"
    iso, assumed = parse_dt((2026, 12, 4, 9, 0, 0), "2026-12-04T09:00:00")
    assert assumed == 1 and iso.startswith("2026-12-04T02:00")  # không ghi múi giờ -> coi là +07


def test_collect_dedup_notmodified_overflow_and_summary(server, tmp_path, capsys):
    b = server.base
    a1, a2, a3 = (f"{b}/bai-{i}.html" for i in (1, 2, 3))
    server.pages["/home.rss"] = (rss([("Tin 1", a1 + "?utm_source=rss", 5), ("Tin 2", a2, 30)]), "application/rss+xml")
    server.pages["/thoi-su.rss"] = (rss([("Tin 2", a2, 30), ("Tin 3", a3, 60)]), "application/rss+xml")
    fp = feeds_csv(tmp_path, [dict(source="Báo Giả", url=f"{b}/home.rss", cat="trang-chu"),
                              dict(source="Báo Giả", url=f"{b}/thoi-su.rss", cat="thoi-su"),
                              dict(source="Tắt", url=f"{b}/off.rss", cat="x", active=0)])
    db = tmp_path / "rss.sqlite"
    assert [f.feed_url for f in collector.load_feeds(fp)] == [f"{b}/home.rss", f"{b}/thoi-su.rss"]

    s1 = collector.run_due(db, fp, force=True, quiet=True)
    assert [s["status"] for s in s1] == ["OK", "OK"] and [s["new"] for s in s1] == [2, 1]   # Tin 2 chỉ lưu 1 lần
    assert all(s["overflow"] == 0 for s in s1)                                            # lần đầu không tính tràn

    s2 = collector.run_due(db, fp, force=True, quiet=True)                                # feed không đổi -> 304
    assert [s["status"] for s in s2] == ["NOT_MODIFIED", "NOT_MODIFIED"]

    a4, a5 = f"{b}/bai-4.html", f"{b}/bai-5.html"
    server.pages["/home.rss"] = (rss([("Tin 4", a4, 1), ("Tin 5", a5, 2)]), "application/rss+xml")  # toàn bài mới
    s3 = collector.run_due(db, fp, force=True, quiet=True)
    assert s3[0]["status"] == "OK" and s3[0]["overflow"] == 1                             # có thể đã sót bài

    assert collector.run_due(db, fp, quiet=True) == []                                    # chưa đến hạn 15 phút

    con = collector.init_db(db)
    links = [r[0] for r in con.execute("SELECT link FROM rss_archive ORDER BY id")]
    assert links == [a1, a2, a3, a4, a5]                                                  # link đã bỏ utm_source
    assert con.execute("SELECT COUNT(*) FROM item_feeds WHERE link=?", (a2,)).fetchone()[0] == 2
    con.close()

    collector.summary(db, days=1, feeds_path=fp)
    out = capsys.readouterr().out
    assert "Theo feed" in out and "thoi-su" in out and "Theo báo" in out
    # feed thời sự: thấy 2 bài, 1 bài chỉ có ở nó (Tin 3) -> đóng góp riêng 50%
    row = next(line for line in out.splitlines() if line.startswith("Báo Giả") and "thoi-su" in line)
    assert row.rstrip().endswith("50%")


def test_robots_blocked_and_bad_feed(server, tmp_path):
    b = server.base
    server.robots = "User-agent: *\nDisallow: /blocked\n"
    server.pages["/blocked.rss"] = (rss([("X", f"{b}/x.html", 1)]), "application/rss+xml")
    server.pages["/page.html"] = ("<html><body>không phải feed</body></html>", "text/html")
    fp = feeds_csv(tmp_path, [dict(source="A", url=f"{b}/blocked.rss", cat="a"),
                              dict(source="B", url=f"{b}/page.html", cat="b")])
    st = collector.run_due(tmp_path / "r.sqlite", fp, force=True, quiet=True)
    assert [s["status"] for s in st] == ["ROBOTS_BLOCKED", "ERROR"]
    assert "/blocked.rss" not in server.hits                                              # không hề tải feed bị cấm


def test_find_rss_discovers_directory_and_classifies(server):
    b = server.base
    server.pages["/"] = (f'<html><head><link rel="alternate" type="application/rss+xml" href="/rss/home.rss"></head>'
                         f'<body><a href="/rss">RSS</a><a href="https://othersite.vn/rss/x.rss">ngoài</a></body></html>',
                         "text/html")
    server.pages["/rss"] = ('<html><body><a href="/rss/home.rss">Trang chủ</a><a href="/rss/thoi-su.rss">Thời sự</a>'
                            '<a href="/rss/photo-news.rss">Photo</a><a href="/sitemap.xml">sitemap</a></body></html>',
                            "text/html")
    for path, t in (("/rss/home.rss", "Tin 1"), ("/rss/thoi-su.rss", "Tin 2"), ("/rss/photo-news.rss", "Ảnh")):
        server.pages[path] = (rss([(t, f"{b}/{t}.html", 3)]), "application/rss+xml")
    robots, pacer = Robots(), HostPacer(0)
    cands = find_rss.discover(b, robots, pacer, log=lambda *a: None)
    assert f"{b}/rss/thoi-su.rss" in cands and f"{b}/rss/photo-news.rss" in cands
    assert not any("othersite" in c or "sitemap" in c for c in cands)
    res = {r["slug"]: r for r in (find_rss.evaluate(u, robots, pacer) for u in cands) if r["ok"]}
    assert res["home"]["kind"] == "chinh" and res["thoi-su"]["kind"] == "chuyen_muc"
    assert res["photo-news"]["kind"] == "dinh_dang" and find_rss.verdict(res["photo-news"]).startswith("nên bỏ")
    assert find_rss.verdict(res["thoi-su"]) == "dùng được"


def test_load_feeds_skips_bad_row(tmp_path):
    from backend.rss.collector import load_feeds
    p = tmp_path / "feeds.csv"
    p.write_text(
        "source,domain,feed_url,lang,category,poll_minutes,active,note\n"
        "A,a.vn,https://a.vn/rss,vi,,15,1,\n"
        "B,b.vn,https://b.vn/rss,vi,,ba mươi,1,\n"   # poll_minutes gõ sai
        "C,c.vn,https://c.vn/rss\n",                  # thiếu cột cuối
        encoding="utf-8-sig")
    urls = [f.feed_url for f in load_feeds(p)]
    assert urls == ["https://a.vn/rss", "https://c.vn/rss"]


def test_backup_db_while_open(tmp_path):
    import sqlite3
    from backend.rss.backup_db import backup
    from backend.rss.collector import init_db
    src = tmp_path / "rss.sqlite"
    con = init_db(src)  # giữ kết nối mở như khi bộ thu đang chạy
    cols = [r[1] for r in con.execute("PRAGMA table_info(rss_archive)")]
    assert "fetched_at" in cols
    r = backup(src, tmp_path / "out" / "copy.sqlite")
    con.close()
    assert r["so_bai"] == 0
    assert sqlite3.connect(tmp_path / "out" / "copy.sqlite").execute("PRAGMA journal_mode").fetchone()[0] == "delete"


def test_load_feeds_active_case_insensitive(tmp_path, capsys):
    from backend.rss.collector import load_feeds
    p = tmp_path / "feeds.csv"
    p.write_text(
        "source,domain,feed_url,lang,category,poll_minutes,active,note\n"
        "A,a.vn,https://a.vn/1,vi,,15,TRUE,\n"
        "A,a.vn,https://a.vn/2,vi,,15,Có,\n"
        "A,a.vn,https://a.vn/3,vi,,15, Yes ,\n"
        "A,a.vn,https://a.vn/4,vi,,15,,\n"         # để trống = bật
        "A,a.vn,https://a.vn/5,vi,,15,FALSE,\n"
        "A,a.vn,https://a.vn/6,vi,,15,bat,\n",     # không hiểu -> tắt + cảnh báo
        encoding="utf-8-sig")
    urls = [f.feed_url[-1] for f in load_feeds(p)]
    assert urls == ["1", "2", "3", "4"]
    assert "dòng 7" in capsys.readouterr().err


def test_migrate_week1_db(tmp_path):
    import sqlite3
    from backend.rss.collector import init_db
    db = tmp_path / "week1.sqlite"
    c = sqlite3.connect(db)  # đúng lược đồ của week1-scripts/test_rss.py
    c.execute("""CREATE TABLE rss_archive(id INTEGER PRIMARY KEY AUTOINCREMENT,
        source TEXT, domain TEXT, title TEXT, link TEXT NOT NULL UNIQUE, summary TEXT,
        published_at TEXT, published_raw TEXT, pub_tz_assumed INTEGER DEFAULT 0, updated_at TEXT, fetched_at TEXT)""")
    c.executemany("INSERT INTO rss_archive(source, link) VALUES(?, ?)", [
        ("A", "https://a.vn/bai-1.html"),
        ("A", "https://a.vn/bai-2.html?utm_source=rss"),
        ("A", "https://a.vn/bai-3.html?utm_source=rss"),
        ("A", "https://a.vn/bai-3.html"),  # bản chuẩn đã có sẵn
    ])
    c.commit(); c.close()

    con = init_db(db)
    rows = con.execute("SELECT link, link_raw, lang FROM rss_archive ORDER BY id").fetchall()
    assert [r[2] for r in rows] == ["vi"] * 4
    assert rows[1][:2] == ("https://a.vn/bai-2.html", "https://a.vn/bai-2.html?utm_source=rss")
    assert rows[2][0] == "https://a.vn/bai-3.html?utm_source=rss"  # trùng -> giữ nguyên
    assert con.execute("PRAGMA user_version").fetchone()[0] == 1
    con.execute("INSERT INTO rss_archive(source, link) VALUES('B', 'https://b.vn/x')")  # dòng sau nâng cấp
    con.commit(); con.close()
    con = init_db(db)  # lần mở sau không chạy lại bước nâng cấp
    assert con.execute("SELECT lang FROM rss_archive WHERE link='https://b.vn/x'").fetchone()[0] is None
    con.close()
