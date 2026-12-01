
import argparse
import html
import re
import sqlite3
import statistics
import threading
import time
import unicodedata
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from urllib.parse import urlparse

import feedparser
import requests
import tldextract

FEEDS = {
    "VnExpress": "https://vnexpress.net/rss/tin-moi-nhat.rss",
    "Tuổi Trẻ": "https://tuoitre.vn/home.rss",
    "Thanh Niên": "https://thanhnien.vn/rss/home.rss",
    "Dân Trí": "https://dantri.com.vn/rss/home.rss",
    "VietnamPlus": "https://www.vietnamplus.vn/rss/home.rss",
    "VietNamNet": "https://vietnamnet.vn/home.rss",
    "Chính phủ": "https://baochinhphu.vn/home.rss",
}
USER_AGENT = "Mozilla/5.0 (compatible; StudentResearchBot/0.1; academic project)"

# Giới hạn khi tải một nguồn (giây / byte)
CONNECT_TIMEOUT = 5   # chờ kết nối
READ_TIMEOUT = 15     # chờ mỗi lần nhận dữ liệu
MAX_SECONDS = 30      # hạn tổng cho cả lần tải
MAX_BYTES = 5_000_000

ICT = timezone(timedelta(hours=7))
# Chỉ coi là thẻ HTML khi sau dấu < là chữ cái hoặc /chữ cái (không cắt nhầm "a < b ... c > d")
TAG = re.compile(r"<!--.*?-->|</?[A-Za-z][^<>]*>", re.S)

# Các mẫu nhận diện múi giờ và định dạng ngày của báo Việt Nam
TZ_MARK = re.compile(
    r"(?:(?:GMT|UTC)\s*[+-]\d{1,2}(?::?\d{2})?|[+-]\d{2}:?\d{2}|Z|GMT|UTC|UT|ICT|[ECMP][SD]T)\s*$",
    re.I,
)
GMT_OFFSET = re.compile(r"\b(?:GMT|UTC)\s*([+-])\s*(\d{1,2})(?::?(\d{2}))?\b", re.I)
COLON_TZ = re.compile(r"([+-]\d{2}):(\d{2})\s*$")
# Kiểu .NET/US (Tuổi Trẻ, Báo Chính phủ): "11/29/2026 10:03:00 PM" hoặc "11/29/2026 9:47 PM"
US_12H_DATE = re.compile(
    r"^(\d{1,2})/(\d{1,2})/(\d{4})\s+(\d{1,2}):(\d{2})(?::(\d{2}))?\s*(AM|PM)(?:\s+(.*))?$",
    re.I,
)
# Kiểu 24h có dấu gạch chéo: "29/11/2026 22:03:00" hoặc "29/11/2026 22:03"
SLASH_24H_DATE = re.compile(
    r"^(\d{1,2})/(\d{1,2})/(\d{4})\s+(\d{1,2}):(\d{2})(?::(\d{2}))?(?:\s+(.*))?$"
)

_EXTRACT = tldextract.TLDExtract(suffix_list_urls=())  # dùng danh sách có sẵn, không gọi mạng

# Trạng thái của một lượt thu tin từ một nguồn
ERROR, EMPTY, NO_LINK, ALL_STORED, OK = "ERROR", "EMPTY", "NO_LINK", "ALL_STORED", "OK"
LABEL = {
    ERROR: "LỖI NGUỒN",
    EMPTY: "NGUỒN RỖNG",
    NO_LINK: "TOÀN TIN THIẾU LINK",
    ALL_STORED: "ĐỦ (không có tin mới)",
    OK: "OK (có tin mới)",
}


def clean(text):
    """Bỏ thẻ HTML và giải mã ký tự. Lặp 2 lần để xử lý nội dung mã hóa kép (&amp;lt;img&amp;gt;)."""
    text = unicodedata.normalize("NFC", text or "")
    for _ in range(2):
        text = html.unescape(text)
        text = TAG.sub(" ", text)
    return re.sub(r"\s+", " ", text).strip()


def norm_title(t):
    t = unicodedata.normalize("NFC", t).lower()
    return re.sub(r"[^\w\s]", "", t).strip()


def _parse_tz_tail(tail):
    """Đọc múi giờ ở đuôi chuỗi ngày (nếu có); trả về (tzinfo, assumed_flag)."""
    tail_s = (tail or "").strip()
    if not tail_s:
        return ICT, 1
    if tail_s.upper() in ("Z", "UTC", "GMT", "UT"):
        return timezone.utc, 0
    if tail_s.upper() == "ICT":
        return ICT, 0
    m = re.match(r"^(?:(?:GMT|UTC)\s*)?([+-])\s*(\d{1,2})(?::?(\d{2}))?$", tail_s, re.I)
    if m:
        sign = 1 if m.group(1) == "+" else -1
        hrs = int(m.group(2))
        mins = int(m.group(3) or 0)
        return timezone(sign * timedelta(hours=hrs, minutes=mins)), 0
    return ICT, 1


def parse_dt(struct, raw):
    """Trả về (chuỗi ISO UTC hoặc None, cờ 1 nếu phải giả định múi giờ +07:00)."""
    raw_s = (raw or "").strip()

    # 1. Nếu feedparser đã đọc thành công struct
    if struct:
        dt = datetime(*struct[:6])
        if raw_s and not TZ_MARK.search(raw_s):
            return dt.replace(tzinfo=ICT).astimezone(timezone.utc).isoformat(), 1
        return dt.replace(tzinfo=timezone.utc).isoformat(), 0

    if not raw_s:
        return None, 0

    # 2. Định dạng .NET/US 12h AM/PM (gặp ở Tuổi Trẻ & Báo Chính phủ: "11/29/2026 10:03:00 PM")
    m = US_12H_DATE.match(raw_s)
    if m:
        p1, p2, y = int(m.group(1)), int(m.group(2)), int(m.group(3))
        h, mi, se = int(m.group(4)), int(m.group(5)), int(m.group(6) or 0)
        ampm = m.group(7).upper()
        # Mặc định M/D/YYYY (chuẩn .NET en-US); chỉ đảo sang D/M/YYYY nếu p1 > 12
        mo, d = (p2, p1) if p1 > 12 else (p1, p2)
        if ampm == "PM" and h != 12:
            h += 12
        elif ampm == "AM" and h == 12:
            h = 0
        tz, assumed = _parse_tz_tail(m.group(8))
        try:
            dt = datetime(y, mo, d, h, mi, se, tzinfo=tz)
            return dt.astimezone(timezone.utc).isoformat(), assumed
        except ValueError:
            pass

    # 3. Fallback RFC-822 biến thể ("GMT+7", "UTC+07:00", "+07:00")
    fixed = GMT_OFFSET.sub(
        lambda x: f"{x.group(1)}{int(x.group(2)):02d}{x.group(3) or '00'}",
        raw_s,
    )
    fixed = COLON_TZ.sub(r"\1\2", fixed)
    try:
        dt = parsedate_to_datetime(fixed)
        if dt.tzinfo is None:
            return dt.replace(tzinfo=ICT).astimezone(timezone.utc).isoformat(), 1
        return dt.astimezone(timezone.utc).isoformat(), 0
    except Exception:
        pass

    # 4. Định dạng 24h có dấu gạch chéo ("29/11/2026 22:03:00")
    m = SLASH_24H_DATE.match(raw_s)
    if m:
        p1, p2, y = int(m.group(1)), int(m.group(2)), int(m.group(3))
        h, mi, se = int(m.group(4)), int(m.group(5)), int(m.group(6) or 0)
        # Mặc định D/M/YYYY (kiểu Việt Nam); đảo sang M/D/YYYY nếu p2 > 12
        d, mo = (p2, p1) if p2 > 12 else (p1, p2)
        tz, assumed = _parse_tz_tail(m.group(7))
        try:
            dt = datetime(y, mo, d, h, mi, se, tzinfo=tz)
            return dt.astimezone(timezone.utc).isoformat(), assumed
        except ValueError:
            pass

    # 5. Fallback ISO 8601
    try:
        dt = datetime.fromisoformat(raw_s.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            return dt.replace(tzinfo=ICT).astimezone(timezone.utc).isoformat(), 1
        return dt.astimezone(timezone.utc).isoformat(), 0
    except Exception:
        return None, 0


def domain_of(link):
    if not link:
        return ""
    ext = _EXTRACT(link)
    if ext.domain and ext.suffix:
        return f"{ext.domain}.{ext.suffix}".lower()
    return (urlparse(link).hostname or "").lower().removeprefix("www.")


def ensure_columns(con, table, cols):
    have = {r[1] for r in con.execute(f"PRAGMA table_info({table})")}
    added = []
    for name, typ in cols.items():
        if name not in have:
            con.execute(f"ALTER TABLE {table} ADD COLUMN {name} {typ}")
            added.append(name)
    return added


def init_db(path):
    con = sqlite3.connect(path)
    con.execute(
        """CREATE TABLE IF NOT EXISTS rss_archive(
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            source TEXT, domain TEXT, title TEXT, link TEXT NOT NULL UNIQUE, summary TEXT,
            published_at TEXT, published_raw TEXT, pub_tz_assumed INTEGER DEFAULT 0,
            updated_at TEXT, fetched_at TEXT)"""
    )
    con.execute(
        """CREATE TABLE IF NOT EXISTS fetch_log(
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            run_id TEXT, source TEXT, url TEXT, status TEXT, http_status INTEGER,
            n_entries INTEGER, n_usable INTEGER, n_new INTEGER,
            n_skipped_no_link INTEGER, n_no_published INTEGER, n_pub_tz_assumed INTEGER,
            newest_age_min REAL, error TEXT, fetched_at TEXT)"""
    )
    added = ensure_columns(con, "rss_archive", {
        "updated_at": "TEXT", "domain": "TEXT", "published_raw": "TEXT", "pub_tz_assumed": "INTEGER DEFAULT 0"
    })
    ensure_columns(con, "fetch_log", {"n_pub_tz_assumed": "INTEGER", "newest_age_min": "REAL"})
    if "updated_at" in added:
        print("CẢNH BÁO: DB cũ. Các dòng cũ có thể có published_at lấy từ ngày sửa và có thể trùng tin thiếu link. "
              "Nếu đây chỉ là dữ liệu thử, hãy xóa file DB và chạy lại.")
    elif "domain" in added:
        print("CẢNH BÁO: DB tạo bằng bản script trước. Ngày ISO không múi giờ ở các dòng cũ có thể lệch 7 giờ. "
              "Nếu đây chỉ là dữ liệu thử, hãy xóa file DB và chạy lại.")
    for rid, link in con.execute(
        "SELECT id, link FROM rss_archive WHERE domain IS NULL AND link IS NOT NULL"
    ).fetchall():
        con.execute("UPDATE rss_archive SET domain=? WHERE id=?", (domain_of(link), rid))
    con.execute("CREATE INDEX IF NOT EXISTS idx_rss_pub ON rss_archive(published_at)")
    con.execute("CREATE INDEX IF NOT EXISTS idx_rss_domain ON rss_archive(domain)")
    con.commit()
    return con


def _download(url):
    deadline = time.monotonic() + MAX_SECONDS
    try:
        with requests.get(
            url,
            headers={"User-Agent": USER_AGENT, "Accept": "application/rss+xml, application/xml, text/xml, */*"},
            timeout=(CONNECT_TIMEOUT, READ_TIMEOUT),
            stream=True,
        ) as r:
            if r.status_code >= 400:
                return None, r.status_code, None, f"HTTP {r.status_code}"
            buf = bytearray()
            for chunk in r.iter_content(65536):
                if time.monotonic() > deadline:
                    return None, r.status_code, None, f"Tải quá {MAX_SECONDS} giây"
                buf.extend(chunk)
                if len(buf) > MAX_BYTES:
                    return None, r.status_code, None, "Phản hồi quá lớn (> 5 MB)"
            return bytes(buf), r.status_code, r.headers.get("content-type"), None
    except requests.Timeout:
        return None, None, None, "Hết thời gian chờ (timeout)"
    except requests.RequestException as e:
        return None, None, None, f"{type(e).__name__}: {str(e)[:100]}"
    except Exception as e:
        return None, None, None, f"{type(e).__name__}: {str(e)[:100]}"


def http_get(url):
    """Tải nguồn với hạn cứng MAX_SECONDS (kể cả khi máy chủ nhả dữ liệu từng chút một).
    Trả về (bytes|None, mã HTTP, content-type, lỗi)."""
    box = {}
    worker = threading.Thread(target=lambda: box.update(res=_download(url)), daemon=True)
    worker.start()
    worker.join(MAX_SECONDS)
    if worker.is_alive():
        return None, None, None, f"Tải quá {MAX_SECONDS} giây"
    return box["res"]


def classify(feed, http, err):
    """Trả về (trạng thái hoặc None, mô tả lỗi). None nghĩa là có tin, trạng thái xét sau khi lưu."""
    if err:
        return ERROR, err
    if http is not None and http >= 400:
        return ERROR, f"HTTP {http}"
    exc = feed.get("bozo_exception")
    benign = isinstance(exc, feedparser.CharacterEncodingOverride)
    if not feed.entries and feed.get("bozo") and exc is not None and not benign:
        return ERROR, type(exc).__name__ + ": " + str(exc)[:120].replace("\n", " ")
    if not feed.entries and not feed.get("version"):
        return ERROR, "Phản hồi không phải RSS/Atom (có thể sai link RSS, trả về trang HTML)"
    if not feed.entries:
        return EMPTY, None
    return None, None


def fetch_one(con, name, url, run_id):
    now = datetime.fromisoformat(run_id)
    content, http, ctype, err = http_get(url)
    feed = None
    if content is not None:
        feed = feedparser.parse(content, response_headers={"content-type": ctype} if ctype else None)
        status, err = classify(feed, http, err)
    else:
        status = ERROR
    entries = feed.entries if feed is not None else []
    stat = dict(name=name, url=url, http=http, n=len(entries), usable=0, new=0, skipped=0, no_pub=0,
                tz_assumed=0, lens=[], titles=[], ages=[], err=err)
    if status is None:
        for e in entries:
            link = (e.get("link") or "").strip()
            if not link:
                stat["skipped"] += 1
                continue
            title = clean(e.get("title"))
            summary = clean(e.get("summary") or e.get("description"))
            pub, upd = e.get("published_parsed"), e.get("updated_parsed")
            pub_raw, upd_raw = e.get("published"), e.get("updated")
            if pub and upd and tuple(pub[:6]) == tuple(upd[:6]):
                upd, upd_raw = None, None  # feedparser chép pubDate sang updated: không phải ngày sửa thật
            elif pub_raw and upd_raw and pub_raw.strip() == upd_raw.strip():
                upd, upd_raw = None, None
            pub_iso, assumed = parse_dt(pub, pub_raw)
            upd_iso, _ = parse_dt(upd, upd_raw)
            if pub_iso and upd_iso and pub_iso == upd_iso:
                upd_iso = None
            stat["usable"] += 1
            stat["no_pub"] += pub_iso is None
            stat["tz_assumed"] += assumed
            if pub_iso:
                stat["ages"].append((now - datetime.fromisoformat(pub_iso)).total_seconds() / 60)
            stat["lens"].append(len(summary.split()))
            stat["titles"].append(norm_title(title))
            cur = con.execute(
                "INSERT OR IGNORE INTO rss_archive(source,domain,title,link,summary,published_at,published_raw,"
                "pub_tz_assumed,updated_at,fetched_at) VALUES(?,?,?,?,?,?,?,?,?,?)",
                (name, domain_of(link), title, link, summary[:600], pub_iso, pub_raw, assumed,
                 upd_iso, run_id),
            )
            stat["new"] += cur.rowcount
        if stat["usable"] == 0:
            status = NO_LINK
        elif stat["new"] == 0:
            status = ALL_STORED
        else:
            status = OK
    stat["status"] = status
    stat["newest_age"] = min(stat["ages"]) if stat["ages"] else None
    con.execute(
        "INSERT INTO fetch_log(run_id,source,url,status,http_status,n_entries,n_usable,n_new,"
        "n_skipped_no_link,n_no_published,n_pub_tz_assumed,newest_age_min,error,fetched_at) "
        "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (run_id, name, url, status, http, stat["n"], stat["usable"], stat["new"], stat["skipped"],
         stat["no_pub"], stat["tz_assumed"], stat["newest_age"], err, run_id),
    )
    con.commit()
    return stat


def run(args):
    con = init_db(args.db)
    run_id = datetime.now(timezone.utc).isoformat()
    stats = [fetch_one(con, n, u, run_id) for n, u in FEEDS.items()]

    print(f"\nLượt thu tin {run_id}")
    print(f"{'Báo':<13}{'Trạng thái':<24}{'HTTP':>5}{'Số tin':>7}{'Dùng được':>10}{'Mới lưu':>8}"
          f"{'Thiếu link':>11}{'Thiếu ngày':>11}{'Gán +07':>8}{'Mới nhất (phút)':>16}{'Sapo TB':>8}")
    for s in stats:
        avg = statistics.mean(s["lens"]) if s["lens"] else 0
        age = f"{s['newest_age']:.0f}" if s["newest_age"] is not None else "-"
        print(f"{s['name']:<13}{LABEL[s['status']]:<24}{str(s['http'] or '-'):>5}{s['n']:>7}{s['usable']:>10}"
              f"{s['new']:>8}{s['skipped']:>11}{s['no_pub']:>11}{s['tz_assumed']:>8}{age:>16}{avg:>8.0f}")
    for s in stats:
        if s["status"] == ERROR:
            print(f"  [{s['name']}] lỗi: {s['err']} -> kiểm tra URL RSS hoặc thử lại sau")
        if s["tz_assumed"]:
            print(f"  [{s['name']}] {s['tz_assumed']} tin có ngày không ghi múi giờ, đã coi là giờ +07:00 "
                  f"(cờ pub_tz_assumed=1; xem cột published_raw)")
        a = s["newest_age"]
        if a is not None and a < -15:
            print(f"  [{s['name']}] CẢNH BÁO: có ngày đăng ở tương lai ({-a:.0f} phút) -> nghi lệch múi giờ")
        elif a is not None and a > 360:
            print(f"  [{s['name']}] CẢNH BÁO: bài mới nhất đã {a/60:.1f} giờ trước -> nghi lệch múi giờ "
                  f"hoặc nguồn ít cập nhật; kiểm tra published_raw")

    seen = {}
    for s in stats:
        for t in s["titles"]:
            if t:
                seen.setdefault(t, set()).add(s["name"])
    dup = sum(1 for v in seen.values() if len(v) > 1)
    ok = sum(s["status"] in (OK, ALL_STORED) for s in stats)
    total = con.execute("SELECT COUNT(*) FROM rss_archive").fetchone()[0]
    print(f"\nNguồn đọc thành công: {ok}/{len(stats)} | Tiêu đề trùng giữa các báo trong lượt này: {dup}")
    print(f"Tổng số bản ghi trong {args.db}: {total}")
    print("Chạy lại vài lần mỗi ngày, rồi dùng --summary để lấy số liệu độ ổn định của từng nguồn.")


def summary(args):
    con = init_db(args.db)
    rows = con.execute(
        """SELECT source, COUNT(*) runs,
                  SUM(status='OK'), SUM(status='ALL_STORED'), SUM(status='EMPTY'),
                  SUM(status='NO_LINK'), SUM(status='ERROR'),
                  SUM(n_new), SUM(n_skipped_no_link)
           FROM fetch_log GROUP BY source ORDER BY source"""
    ).fetchall()
    if not rows:
        print("Chưa có nhật ký. Hãy chạy script ít nhất một lượt.")
        return
    print(f"{'Báo':<13}{'Số lượt':>8}{'OK':>5}{'Đủ':>5}{'Rỗng':>6}{'Thiếu link':>11}{'Lỗi':>5}"
          f"{'Tỉ lệ thành công':>18}{'Tin mới':>9}{'Bỏ (thiếu link)':>16}")
    for src, runs, ok, stored, empty, nolink, err, new, skipped in rows:
        rate = (ok + stored) / runs
        print(f"{src:<13}{runs:>8}{ok:>5}{stored:>5}{empty:>6}{nolink:>11}{err:>5}{rate:>18.0%}{new:>9}{skipped:>16}")
    print("\nChất lượng ngày tháng trong rss_archive:")
    for src, n, pub, upd, tz in con.execute(
        "SELECT source, COUNT(*), SUM(published_at IS NOT NULL), SUM(updated_at IS NOT NULL), "
        "SUM(pub_tz_assumed) FROM rss_archive GROUP BY source ORDER BY source"
    ):
        print(f"  {src:<13} {n:>5} tin | có ngày đăng: {pub/n:.0%} | có ngày sửa riêng: {upd/n:.0%} "
              f"| ngày phải giả định múi giờ: {(tz or 0)/n:.0%}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default="rss_archive.sqlite")
    ap.add_argument("--summary", action="store_true", help="tổng hợp nhật ký các lượt đã chạy")
    args = ap.parse_args()
    (summary if args.summary else run)(args)


if __name__ == "__main__":
    main()
