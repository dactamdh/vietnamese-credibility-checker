"""Tự tìm và chấm các feed RSS/Atom của một báo, xuất sẵn dòng cho feeds.csv.

Chạy từ thư mục gốc repo (cần mạng vào được báo Việt Nam, tức là chạy trên máy bạn):
    python -m backend.rss.find_rss dantri.com.vn
    python -m backend.rss.find_rss dantri.com.vn vtv.vn nhandan.vn --csv backend/data/feeds_candidates.csv

Cách tìm, theo thứ tự:
  1. Thẻ <link rel="alternate" type="application/rss+xml|atom+xml"> trên trang chủ.
  2. Trang danh mục RSS (vd dantri.com.vn/rss): đường link trên trang chủ có chữ "rss", cùng /rss và /rss.html.
     Mọi link dạng feed trên trang danh mục được lấy hết (đây là cách lấy đủ feed chuyên mục).
  3. Các đường dẫn phổ biến: /rss.xml, /feed, /rss/home.rss, /rss/tin-moi-nhat.rss ...
Mỗi feed được tải thử và chấm: số bài, tỉ lệ có ngày đăng, bài mới nhất cách đây bao lâu, có sapo không.
Feed định dạng (ảnh, video, infographic, emagazine...) được đánh dấu "nên bỏ" vì trùng nội dung feed chính.
Mọi dòng xuất ra để active=0: người duyệt chọn feed nào bật, rồi chép sang feeds.csv.
"""
import argparse
import csv
import re
import sys
from datetime import datetime, timezone
from html.parser import HTMLParser
from urllib.parse import urljoin, urlparse

from .feedutil import HostPacer, Robots, domain_of, entry_record, feed_problem, http_get, parse_feed

FEED_PATH = re.compile(r"(\.rss$|\.atom$|/rss/[^/]+\.xml$|/rss\.xml$|/feed/?$|/atom\.xml$|/rss/?$)", re.I)
NOT_FEED = re.compile(r"sitemap", re.I)
COMMON_PATHS = ["/rss.xml", "/feed", "/feed/", "/rss/home.rss", "/rss/tin-moi-nhat.rss", "/rss/trang-chu.rss",
                "/index.rss", "/atom.xml"]
DIR_PATHS = ["/rss", "/rss.html", "/rss.htm"]
MAIN_WORDS = {"home", "trang-chu", "tin-moi-nhat", "tin-moi", "index", "rss", "feed", "atom", "news", "tin-tuc"}
FORMAT_WORDS = ("photo", "video", "infographic", "emagazine", "magazine", "podcast", "interactive", "longform",
                "multimedia", "anh", "dmagazine", "d-buzz", "dt360", "toa-dam", "story")
KIND_VI = {"chinh": "feed chính", "chuyen_muc": "chuyên mục", "dinh_dang": "định dạng (nên bỏ)"}


class _Links(HTMLParser):
    def __init__(self):
        super().__init__()
        self.alternate, self.anchors = [], []

    def handle_starttag(self, tag, attrs):
        a = {k.lower(): (v or "") for k, v in attrs}
        if tag == "link" and "alternate" in a.get("rel", "").lower() and (
                "rss" in a.get("type", "").lower() or "atom" in a.get("type", "").lower()) and a.get("href"):
            self.alternate.append(a["href"])
        elif tag == "a" and a.get("href"):
            self.anchors.append(a["href"])


def _links(content: bytes, base: str) -> tuple[list[str], list[str]]:
    p = _Links()
    try:
        p.feed(content.decode("utf-8", "replace"))
    except Exception:  # HTML lỗi không làm dừng việc tìm
        pass
    return [urljoin(base, h) for h in p.alternate], [urljoin(base, h) for h in p.anchors]


def _same_site(url: str, domain: str) -> bool:
    return domain_of(url) == domain


def slug_of(url: str) -> str:
    last = urlparse(url).path.rstrip("/").rsplit("/", 1)[-1]
    return re.sub(r"\.(rss|xml|atom|html?)$", "", last, flags=re.I).lower()


def kind_of(url: str) -> str:
    s = slug_of(url)
    if s in MAIN_WORDS or urlparse(url).path.strip("/") in ("", "rss", "feed"):
        return "chinh"
    if any(w == s or s.startswith(w + "-") or s.endswith("-" + w) or w in s.split("-") for w in FORMAT_WORDS):
        return "dinh_dang"
    return "chuyen_muc"


def discover(domain: str, robots: Robots, pacer: HostPacer, limit: int = 80, log=print) -> list[str]:
    raw = domain.strip().rstrip("/")
    if raw.lower().startswith(("http://", "https://")):  # cho phép nhập cả URL (dùng khi thử trên máy chủ cục bộ)
        bases, domain = [raw], domain_of(raw)
    else:
        domain = raw.lower()
        domain = domain[4:] if domain.startswith("www.") else domain
        bases = [f"https://{domain}", f"https://www.{domain}"]
    cands: dict[str, None] = {}
    home = None
    for base in bases:
        pacer.wait(base)
        res = http_get(base, accept="text/html,*/*;q=0.5")
        if res.get("status") == 200 and res.get("content"):
            home = res
            break
    dir_pages: dict[str, None] = {}
    if home:
        alt, anchors = _links(home["content"], home["url"])
        for u in alt:
            cands[u] = None
        for u in anchors:
            if not _same_site(u, domain) or NOT_FEED.search(u):
                continue
            path = urlparse(u).path
            if FEED_PATH.search(path) and path.rstrip("/") not in ("/rss",):
                cands[u] = None
            elif "rss" in u.lower():
                dir_pages[u] = None
        root = f"{urlparse(home['url']).scheme}://{urlparse(home['url']).netloc}"
    else:
        log(f"  [{domain}] không mở được trang chủ; chỉ thử các đường dẫn phổ biến")
        root = bases[0] if bases[0].count("/") == 2 else f"https://{domain}"
    for p in DIR_PATHS:
        dir_pages[root + p] = None
    for page in list(dir_pages)[:5]:
        if not robots.allowed(page):
            continue
        pacer.wait(page)
        res = http_get(page, accept="text/html,application/rss+xml,*/*;q=0.5")
        if res.get("status") != 200 or not res.get("content"):
            continue
        if parse_feed(res["content"], res.get("headers")).get("version"):
            cands[res["url"]] = None  # bản thân /rss là một feed
            continue
        alt, anchors = _links(res["content"], res["url"])
        for u in alt + anchors:
            if _same_site(u, domain) and FEED_PATH.search(urlparse(u).path) and not NOT_FEED.search(u) \
                    and urlparse(u).path.rstrip("/") != "/rss":
                cands[u] = None
    for p in COMMON_PATHS:
        cands.setdefault(root + p, None)
    out = list(cands)
    if len(out) > limit:
        log(f"  [{domain}] tìm thấy {len(out)} link, chỉ thử {limit} link đầu (--limit để đổi)")
    return out[:limit]


def evaluate(url: str, robots: Robots, pacer: HostPacer) -> dict:
    r = dict(url=url, ok=False, title="", n=0, dated=0, newest_h=None, summary=0, err=None, kind=kind_of(url),
             slug=slug_of(url))
    if not robots.allowed(url):
        r["err"] = "robots.txt không cho phép"
        return r
    pacer.wait(url)
    res = http_get(url)
    if res.get("error"):
        r["err"] = res["error"]
        return r
    feed = parse_feed(res["content"], res.get("headers"))
    problem = feed_problem(feed, res.get("status"))
    if problem or not feed.entries:
        r["err"] = problem or "feed rỗng"
        return r
    now = datetime.now(timezone.utc)
    ages = []
    for e in feed.entries:
        rec = entry_record(e)
        if rec is None:
            continue
        r["n"] += 1
        r["summary"] += bool(rec["summary"])
        if rec["published_at"]:
            r["dated"] += 1
            ages.append((now - datetime.fromisoformat(rec["published_at"])).total_seconds() / 3600)
    r.update(ok=r["n"] > 0, title=(feed.feed.get("title") or "").strip(), url=res.get("url") or url,
             newest_h=min(ages) if ages else None)
    if r["kind"] == "chinh" and res.get("url") and kind_of(res["url"]) != "chinh":
        r["kind"] = kind_of(res["url"])
    return r


def verdict(r: dict) -> str:
    if not r["ok"]:
        return "hỏng"
    if r["kind"] == "dinh_dang":
        return "nên bỏ (định dạng)"
    if r["dated"] / r["n"] < 0.95:
        return "xem lại (thiếu ngày đăng)"
    if r["newest_h"] is None or r["newest_h"] > 24:
        return "xem lại (cũ > 24 giờ)"
    return "dùng được"


def main():
    ap = argparse.ArgumentParser(description="Tìm và chấm feed RSS của các báo")
    ap.add_argument("domains", nargs="+")
    ap.add_argument("--source", help="tên báo (khi chỉ có 1 tên miền); mặc định lấy tên kênh của feed chính")
    ap.add_argument("--csv", help="ghi các feed tìm được ra file CSV cùng định dạng feeds.csv (active=0)")
    ap.add_argument("--limit", type=int, default=80)
    a = ap.parse_args()
    robots, pacer = Robots(), HostPacer(1.0)
    rows = []
    for d in a.domains:
        print(f"\n=== {d} ===")
        cands = discover(d, robots, pacer, a.limit)
        results = [evaluate(u, robots, pacer) for u in cands]
        good = [r for r in results if r["ok"]]
        dedup, seen_url = [], set()
        for r in good:
            if r["url"] not in seen_url:
                seen_url.add(r["url"])
                dedup.append(r)
        if not dedup:
            print("  Không tìm được feed nào dùng được. Thử mở trang chủ, tìm chữ RSS ở chân trang, "
                  "hoặc xem có sitemap tin tức (news sitemap) không.")
            continue
        main_feed = next((r for r in dedup if r["kind"] == "chinh"), dedup[0])
        source = a.source if (a.source and len(a.domains) == 1) else (main_feed["title"].split(" - ")[-1][:40] or d)
        print(f"{'Đánh giá':<26}{'Loại':<20}{'Bài':>5}{'Có ngày':>9}{'Mới nhất':>10}{'Sapo':>6}  Feed")
        for r in sorted(dedup, key=lambda r: (r["kind"] != "chinh", r["kind"] == "dinh_dang", r["slug"])):
            newest = f"{r['newest_h']:.1f} giờ" if r["newest_h"] is not None else "-"
            print(f"{verdict(r):<26}{KIND_VI[r['kind']]:<20}{r['n']:>5}{r['dated'] / r['n']:>9.0%}{newest:>10}"
                  f"{r['summary'] / r['n']:>6.0%}  {r['url']}")
            rows.append(dict(source=source, domain=domain_of(r["url"]), feed_url=r["url"], lang="vi",
                             category=r["slug"], poll_minutes=15 if r["kind"] == "chinh" else 30, active=0,
                             note=f"{verdict(r)}; {KIND_VI[r['kind']]}; {r['n']} bài; "
                                  f"{r['dated'] / r['n']:.0%} có ngày"))
        bad = [r for r in results if not r["ok"] and r["kind"] != "dinh_dang"]
        print(f"  Đã thử {len(results)} link: {len(dedup)} feed dùng được, {len(bad)} link không phải feed/lỗi.")
    if a.csv and rows:
        with open(a.csv, "w", encoding="utf-8-sig", newline="") as f:
            w = csv.DictWriter(f, fieldnames=["source", "domain", "feed_url", "lang", "category", "poll_minutes",
                                              "active", "note"])
            w.writeheader()
            w.writerows(rows)
        print(f"\nĐã ghi {len(rows)} dòng vào {a.csv} (active=0). Duyệt rồi chép dòng cần bật sang feeds.csv.")
    return 0 if rows else 1


if __name__ == "__main__":
    sys.exit(main())
