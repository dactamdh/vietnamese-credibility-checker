"""Chẩn đoán vì sao bài mới nhất của một nguồn RSS cũ hơn so với trên web, hoặc vì sao thiếu ngày đăng.

    python diagnose_feed.py --url https://vnexpress.net/rss/tin-moi-nhat.rss
    python diagnose_feed.py --url https://vnexpress.net/rss/tin-moi-nhat.rss --find "Phú Quốc"
    python diagnose_feed.py --db rss_archive.sqlite                 # xem trong DB đã thu
    python diagnose_feed.py --db rss_archive.sqlite --find "Phú Quốc"

Chế độ --url tải feed 3 lần: (A) giống script thu tin, (B) giả trình duyệt, (C) giả trình duyệt + chống cache.
Nếu A cũ hơn B/C thì máy chủ/CDN đang trả bản cache cũ cho "bot". Nếu cả A, B, C đều cũ thì chính feed đó cũ.
"""
import argparse
import hashlib
import sqlite3
import time
import unicodedata
from datetime import datetime, timedelta, timezone

import feedparser
import requests

BOT_UA = "Mozilla/5.0 (compatible; StudentResearchBot/0.1; academic project)"
BROWSER_UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
              "Chrome/120.0.0.0 Safari/537.36")
SHOW_HEADERS = ["Date", "Last-Modified", "Age", "Cache-Control", "Expires", "ETag", "X-Cache", "CF-Cache-Status", "Via"]
ICT = timezone(timedelta(hours=7))


def nfc(s):
    return unicodedata.normalize("NFC", s or "").lower()


def fmt(dt):
    return f"{dt.astimezone(timezone.utc):%d/%m %H:%M} UTC = {dt.astimezone(ICT):%d/%m %H:%M} giờ VN"


def show_url(label, url, ua, find):
    r = requests.get(url, headers={"User-Agent": ua}, timeout=(5, 20))
    feed = feedparser.parse(r.content)
    now = datetime.now(timezone.utc)
    print(f"\n=== {label} === HTTP {r.status_code} | {len(r.content)} byte | {len(feed.entries)} tin | "
          f"bây giờ: {fmt(now)}")
    for h in SHOW_HEADERS:
        if h in r.headers:
            print(f"  {h}: {r.headers[h]}")
    print(f"  pubDate của kênh (feed tự khai): {feed.feed.get('published')!r}")
    if not feed.entries:
        return
    first = feed.entries[0]
    print("  Trường ngày của tin đầu tiên:", {k: first[k] for k in first if any(w in k for w in ("date", "publish", "updated", "time"))
                                              and not k.endswith("_parsed")})
    dated = []
    for e in feed.entries:
        p = e.get("published_parsed")
        if p:
            dated.append((datetime(*p[:6], tzinfo=timezone.utc), e))
    print(f"  Có ngày đăng đọc được: {len(dated)}/{len(feed.entries)}")
    print("  3 tin đầu theo thứ tự trong feed:")
    for e in feed.entries[:3]:
        print(f"    {e.get('published')!r:<40} {e.get('title', '')[:70]}")
    if dated:
        dated.sort(key=lambda x: x[0], reverse=True)
        print("  3 tin MỚI NHẤT theo ngày đăng:")
        for dt, e in dated[:3]:
            print(f"    {fmt(dt)} (cách đây {(now - dt).total_seconds() / 3600:.1f} giờ) | raw={e.get('published')!r}")
        print(f"  Tin CŨ NHẤT: {fmt(dated[-1][0])}")
    if find:
        hits = [e for e in feed.entries if nfc(find) in nfc(e.get("title"))]
        print(f"  Tìm '{find}' trong tiêu đề: {len(hits)} tin")
        for e in hits[:5]:
            print(f"    {e.get('published')!r} | {e.get('title', '')[:80]}")


def compare(url):
    """Tải feed bằng nhiều bộ header khác nhau, in 1 dòng/biến thể để thấy yếu tố nào làm máy chủ trả bản cũ."""
    vi = "vi-VN,vi;q=0.9,en;q=0.5"
    reader = {"User-Agent": BOT_UA, "Accept": "application/rss+xml, application/xml;q=0.9, text/xml;q=0.8, */*;q=0.5",
              "Accept-Language": vi}
    chrome = {"User-Agent": BROWSER_UA, "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
              "Accept-Language": vi, "Accept-Encoding": "gzip, deflate", "Upgrade-Insecure-Requests": "1",
              "Sec-Fetch-Dest": "document", "Sec-Fetch-Mode": "navigate", "Sec-Fetch-Site": "none", "Sec-Fetch-User": "?1"}
    variants = [("A. UA script", {"User-Agent": BOT_UA}), ("B. UA Chrome", {"User-Agent": BROWSER_UA}),
                ("D. header kiểu RSS reader", reader), ("E. D + no-cache", {**reader, "Cache-Control": "no-cache", "Pragma": "no-cache"}),
                ("F. đủ header như Chrome", chrome)]
    now = datetime.now(timezone.utc)
    print(f"Bây giờ: {fmt(now)}")
    print(f"{'Biến thể':<28}{'HTTP':>5}{'Byte':>8}{'Mã nội dung':>13}  {'Kênh tự khai':<14}{'Tin mới nhất':<14}{'Cách đây':>9}")
    for label, h in variants:
        try:
            r = requests.get(url, headers=h, timeout=(5, 20))
        except requests.RequestException as e:
            print(f"{label:<28} lỗi: {type(e).__name__}")
            continue
        feed = feedparser.parse(r.content)
        ts = [datetime(*e["published_parsed"][:6], tzinfo=timezone.utc) for e in feed.entries if e.get("published_parsed")]
        newest = max(ts) if ts else None
        chan = feed.feed.get("published_parsed")
        chan_s = datetime(*chan[:6], tzinfo=timezone.utc).astimezone(ICT).strftime("%d/%m %H:%M") if chan else "-"
        new_s = newest.astimezone(ICT).strftime("%d/%m %H:%M") if newest else "-"
        age = f"{(now - newest).total_seconds() / 3600:.1f} giờ" if newest else "-"
        print(f"{label:<28}{r.status_code:>5}{len(r.content):>8}{hashlib.sha1(r.content).hexdigest()[:8]:>13}  "
              f"{chan_s:<14}{new_s:<14}{age:>9}")
        time.sleep(1)
    print("Giờ hiển thị là giờ VN. Cùng 'Mã nội dung' nghĩa là nhận đúng cùng một bản.")


def show_db(path, find):
    con = sqlite3.connect(path)
    now = datetime.now(timezone.utc)
    print(f"Bây giờ: {fmt(now)}")
    for src, n, nopub in con.execute("SELECT source, COUNT(*), SUM(published_at IS NULL) FROM rss_archive GROUP BY source"):
        print(f"\n[{src}] {n} tin, {nopub or 0} tin chưa có published_at")
        newest = con.execute("SELECT published_at, published_raw, title FROM rss_archive WHERE source=? AND published_at "
                             "IS NOT NULL ORDER BY published_at DESC LIMIT 1", (src,)).fetchone()
        if newest:
            dt = datetime.fromisoformat(newest[0])
            print(f"  Mới nhất: {fmt(dt)} (cách đây {(now - dt).total_seconds() / 3600:.1f} giờ) | raw={newest[1]!r} | {newest[2][:60]}")
        if nopub:
            for (raw,) in con.execute("SELECT DISTINCT published_raw FROM rss_archive WHERE source=? AND published_at IS NULL "
                                      "LIMIT 3", (src,)):
                print(f"  Mẫu ngày gốc không đọc được: {raw!r}" if raw else
                      "  Feed không có trường ngày đăng chuẩn (dùng --url để xem các trường ngày khác)")
    if find:
        print(f"\nTìm '{find}' trong tiêu đề:")
        for src, raw, pub, title in con.execute("SELECT source, published_raw, published_at, title FROM rss_archive"):
            if nfc(find) in nfc(title):
                print(f"  [{src}] pub={pub} raw={raw!r} | {title[:70]}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--url")
    ap.add_argument("--db")
    ap.add_argument("--find", help="từ khóa trong tiêu đề, dùng bài đang thấy trên web để đối chiếu")
    ap.add_argument("--compare", action="store_true", help="với --url: so sánh nhiều bộ header, mỗi biến thể 1 dòng")
    a = ap.parse_args()
    if not a.url and not a.db:
        ap.error("cần --url hoặc --db")
    if a.url and a.compare:
        compare(a.url)
    elif a.url:
        sep = "&" if "?" in a.url else "?"
        show_url("A. UA của script thu tin", a.url, BOT_UA, a.find)
        show_url("B. UA trình duyệt", a.url, BROWSER_UA, a.find)
        show_url("C. UA trình duyệt + chống cache", f"{a.url}{sep}_={int(datetime.now().timestamp())}", BROWSER_UA, a.find)
    if a.db:
        show_db(a.db, a.find)


if __name__ == "__main__":
    main()
