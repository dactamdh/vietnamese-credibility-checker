"""Tiện ích đọc RSS dùng chung cho bộ thu tin và find_rss (kế thừa phần đã kiểm chứng ở week1-scripts/test_rss.py).

Quy ước dữ liệu (giữ nguyên từ Tuần 1):
- published_at: chỉ lấy ngày ĐĂNG do nguồn cung cấp, đổi sang UTC; không có thì NULL. published_raw giữ chuỗi gốc.
- Ngày không ghi múi giờ được coi là giờ Việt Nam (+07:00) và đánh dấu pub_tz_assumed = 1.
- feedparser chép pubDate (RSS 2.0) sang 'updated': updated trùng ngày đăng thì coi như không có ngày sửa riêng.
- domain: tên miền gốc của link bài (thethao.vnexpress.net -> vnexpress.net), dùng cho Lớp 4 loại bài cùng tên miền.
"""
import html
import re
import threading
import time
import unicodedata
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse
from urllib.robotparser import RobotFileParser

import feedparser
import requests
import tldextract

USER_AGENT = "Mozilla/5.0 (compatible; VNCredibilityResearchBot/0.2; graduation project, USSH)"
ROBOTS_AGENT = "VNCredibilityResearchBot"
CONNECT_TIMEOUT, READ_TIMEOUT, MAX_SECONDS, MAX_BYTES = 5, 15, 30, 5_000_000
ICT = timezone(timedelta(hours=7))

TAG = re.compile(r"<!--.*?-->|</?[A-Za-z][^<>]*>", re.S)
TZ_MARK = re.compile(r"(?:[+-]\d{2}:?\d{2}|Z|GMT|UTC|UT|[ECMP][SD]T)\s*$", re.I)
# Tham số theo dõi quảng cáo/chia sẻ: bỏ khi chuẩn hóa link để một bài không bị lưu 2 lần
TRACKING_PARAMS = re.compile(r"^(utm_\w+|fbclid|gclid|zarsrc|zarsource|gidzl|cmpid|_ga)$", re.I)
_EXTRACT = tldextract.TLDExtract(suffix_list_urls=())  # danh sách hậu tố có sẵn, không gọi mạng


def clean(text: str | None) -> str:
    """Bỏ thẻ HTML, giải mã ký tự (2 lượt cho nội dung mã hóa kép), NFC, gộp khoảng trắng."""
    text = unicodedata.normalize("NFC", text or "")
    for _ in range(2):
        text = html.unescape(text)
        text = TAG.sub(" ", text)
    return re.sub(r"\s+", " ", text).strip()


def parse_dt(struct, raw) -> tuple[str | None, int]:
    """(chuỗi ISO UTC | None, 1 nếu phải giả định múi giờ +07:00)."""
    if not struct:
        return None, 0
    dt = datetime(*struct[:6])
    if raw and not TZ_MARK.search(str(raw).strip()):
        return dt.replace(tzinfo=ICT).astimezone(timezone.utc).isoformat(), 1
    return dt.replace(tzinfo=timezone.utc).isoformat(), 0


def domain_of(link: str) -> str:
    ext = _EXTRACT(link)
    if ext.domain and ext.suffix:
        return f"{ext.domain}.{ext.suffix}".lower()
    host = (urlparse(link).hostname or "").lower()
    return host[4:] if host.startswith("www.") else host


def normalize_link(link: str) -> str:
    """Chuẩn hóa để chống trùng: bỏ #..., bỏ tham số theo dõi, tên máy chủ viết thường; giữ tham số còn lại."""
    p = urlparse(link.strip())
    if not p.scheme or not p.netloc:
        return link.strip()
    query = [(k, v) for k, v in parse_qsl(p.query, keep_blank_values=True) if not TRACKING_PARAMS.match(k)]
    return urlunparse((p.scheme.lower(), p.netloc.lower(), p.path or "/", p.params, urlencode(query), ""))


def _download(url, headers):
    try:
        with requests.get(url, headers=headers, timeout=(CONNECT_TIMEOUT, READ_TIMEOUT), stream=True,
                          allow_redirects=True) as r:
            buf = bytearray()
            for chunk in r.iter_content(65536):
                buf.extend(chunk)
                if len(buf) > MAX_BYTES:
                    return dict(error="Phản hồi quá lớn (> 5 MB)", status=r.status_code)
            return dict(content=bytes(buf), status=r.status_code, headers=dict(r.headers), url=r.url)
    except requests.Timeout:
        return dict(error="Hết thời gian chờ (timeout)")
    except Exception as e:  # lỗi trong luồng tải không được làm treo cả lượt
        return dict(error=f"{type(e).__name__}: {str(e)[:120]}")


def http_get(url: str, etag: str | None = None, last_modified: str | None = None, accept: str | None = None) -> dict:
    """Tải với hạn cứng MAX_SECONDS. Gửi If-None-Match / If-Modified-Since nếu có (HTTP 304 = feed chưa đổi).
    Trả về dict: content, status, headers, url (sau chuyển hướng) hoặc error."""
    headers = {"User-Agent": USER_AGENT,
               "Accept": accept or "application/rss+xml, application/atom+xml, application/xml, text/xml, */*;q=0.5"}
    if etag:
        headers["If-None-Match"] = etag
    if last_modified:
        headers["If-Modified-Since"] = last_modified
    box = {}
    worker = threading.Thread(target=lambda: box.update(res=_download(url, headers)), daemon=True)
    worker.start()
    worker.join(MAX_SECONDS)
    if worker.is_alive():
        return dict(error=f"Tải quá {MAX_SECONDS} giây")
    return box["res"]


class Robots:
    """robots.txt theo từng máy chủ, nhớ trong 24 giờ. Không đọc được robots.txt (lỗi mạng, 4xx) thì coi là cho phép."""

    def __init__(self, ttl_hours: float = 24):
        self.ttl = ttl_hours * 3600
        self.cache: dict[str, tuple[float, RobotFileParser | None]] = {}

    def allowed(self, url: str) -> bool:
        p = urlparse(url)
        base = f"{p.scheme}://{p.netloc}"
        hit = self.cache.get(base)
        if not hit or time.time() - hit[0] > self.ttl:
            res = http_get(base + "/robots.txt", accept="text/plain, */*")
            rp = None
            if res.get("status") == 200 and res.get("content") is not None:
                rp = RobotFileParser()
                rp.parse(res["content"].decode("utf-8", "replace").splitlines())
            hit = self.cache[base] = (time.time(), rp)
        rp = hit[1]
        return True if rp is None else rp.can_fetch(ROBOTS_AGENT, url)


class HostPacer:
    """Giãn cách tối thiểu giữa 2 lần gọi cùng một máy chủ (lịch sự với báo)."""

    def __init__(self, gap_seconds: float = 2.0):
        self.gap, self.last = gap_seconds, {}

    def wait(self, url: str):
        host = urlparse(url).netloc
        delta = time.monotonic() - self.last.get(host, -1e9)
        if delta < self.gap:
            time.sleep(self.gap - delta)
        self.last[host] = time.monotonic()


def parse_feed(content: bytes, headers: dict | None):
    ctype = (headers or {}).get("Content-Type") or (headers or {}).get("content-type")
    return feedparser.parse(content, response_headers={"content-type": ctype} if ctype else None)


def feed_problem(feed, status: int | None) -> str | None:
    """None = feed dùng được; ngược lại là mô tả lỗi."""
    if status is not None and status >= 400:
        return f"HTTP {status}"
    exc = feed.get("bozo_exception")
    benign = isinstance(exc, feedparser.CharacterEncodingOverride)
    if not feed.entries and feed.get("bozo") and exc is not None and not benign:
        return type(exc).__name__ + ": " + str(exc)[:120].replace("\n", " ")
    if not feed.entries and not feed.get("version"):
        return "Không phải RSS/Atom (có thể là trang HTML)"
    return None


def entry_record(e) -> dict | None:
    """Chuyển một mục feed thành bản ghi; None nếu thiếu link."""
    link = (e.get("link") or "").strip()
    if not link:
        return None
    pub, upd = e.get("published_parsed"), e.get("updated_parsed")
    if pub and upd and tuple(pub[:6]) == tuple(upd[:6]):
        upd = None
    pub_iso, assumed = parse_dt(pub, e.get("published"))
    upd_iso, _ = parse_dt(upd, e.get("updated"))
    return dict(link=normalize_link(link), link_raw=link, domain=domain_of(link), title=clean(e.get("title")),
                summary=clean(e.get("summary") or e.get("description"))[:600], published_at=pub_iso,
                published_raw=e.get("published"), pub_tz_assumed=assumed, updated_at=upd_iso)
