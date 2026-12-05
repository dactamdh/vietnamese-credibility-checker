"""Bộ thu tin RSS cho Lớp 4: đọc danh sách feed từ feeds.csv, thu theo chu kỳ riêng từng feed, lưu vào rss_archive.

Chạy từ thư mục gốc repo:
    python -m backend.rss.collector --once              # thu tất cả feed đang bật một lượt (bỏ qua lịch)
    python -m backend.rss.collector --loop              # chạy liên tục theo lịch (Ctrl+C để dừng)
    python -m backend.rss.collector --summary --days 3  # báo cáo chất lượng từng feed / từng báo

Điểm mới so với test_rss.py (Tuần 1):
- Nhiều feed cho một báo (trang chủ + chuyên mục). Một bài xuất hiện ở nhiều feed chỉ lưu 1 lần (link đã chuẩn hóa),
  bảng item_feeds ghi bài đó đã thấy ở những feed nào -> đo "đóng góp riêng" của từng feed chuyên mục.
- Tải có điều kiện (ETag / Last-Modified): feed chưa đổi thì máy chủ trả 304, không tải lại cả feed.
- Tôn trọng robots.txt và giãn cách 2 giây giữa 2 lần gọi cùng một máy chủ.
- Tỉ lệ tràn: lần thu nào MỌI bài trong feed đều mới (với chính feed đó) thì có thể đã sót bài giữa 2 lần thu
  -> cần thu dày hơn hoặc thêm feed chuyên mục.
- Độ phủ thời gian và độ trễ thu thập theo từng báo (phục vụ chọn t_check cho Tập 3).
"""
import argparse
import csv
import sqlite3
import statistics
import sys
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .feedutil import (HostPacer, Robots, domain_of, entry_record, feed_problem, http_get,
                       normalize_link, parse_feed)

DATA_DIR = Path(__file__).resolve().parents[1] / "data"
DEFAULT_DB = DATA_DIR / "rss_archive.sqlite"
DEFAULT_FEEDS = DATA_DIR / "feeds.csv"
FEED_COLUMNS = ["source", "domain", "feed_url", "lang", "category", "poll_minutes", "active", "note"]

OK, ALL_STORED, NOT_MODIFIED, EMPTY, NO_LINK, ERROR, ROBOTS = (
    "OK", "ALL_STORED", "NOT_MODIFIED", "EMPTY", "NO_LINK", "ERROR", "ROBOTS_BLOCKED")
SUCCESS = (OK, ALL_STORED, NOT_MODIFIED)


@dataclass
class Feed:
    source: str
    domain: str
    feed_url: str
    lang: str = "vi"
    category: str = ""
    poll_minutes: int = 15
    active: bool = True
    note: str = ""


_ON = {"1", "true", "yes", "y", "có", "bật", "x"}
_OFF = {"0", "false", "no", "n", "không", "tắt"}


def load_feeds(path: Path = DEFAULT_FEEDS, include_inactive: bool = False) -> list[Feed]:
    feeds, seen = [], set()
    raw = Path(path).read_bytes()
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:  # Excel lưu kiểu "CSV (Comma delimited)" = mã ANSI tiếng Việt, không phải UTF-8
        text = raw.decode("cp1258", errors="replace")
        print(f"CẢNH BÁO: {path} không phải UTF-8 (có thể do Excel lưu sai kiểu). Hãy lưu lại bằng "
              "'CSV UTF-8 (Comma delimited)' để tiếng Việt không bị lỗi.", file=sys.stderr)
    import io
    with io.StringIO(text, newline="") as f:
        for i, row in enumerate(csv.DictReader(f), start=2):
            url = (row.get("feed_url") or "").strip()
            flag = (row.get("active") or "").strip().lower() or "1"  # để trống = bật
            active = flag in _ON
            if flag not in _ON | _OFF:
                print(f"[feeds.csv dòng {i}] cột active = '{flag}' không hiểu, coi như TẮT (dùng 1 hoặc 0)",
                      file=sys.stderr)
            if not url or (not active and not include_inactive):
                continue
            if url in seen:
                print(f"[feeds.csv dòng {i}] trùng feed_url, bỏ qua: {url}", file=sys.stderr)
                continue
            try:  # một dòng gõ sai chỉ bỏ dòng đó, không làm hỏng cả lượt thu khi đang --loop
                feed = Feed(source=(row.get("source") or "").strip() or domain_of(url),
                            domain=(row.get("domain") or domain_of(url)).strip(),
                            feed_url=url, lang=(row.get("lang") or "vi").strip(),
                            category=(row.get("category") or "").strip(),
                            poll_minutes=int((row.get("poll_minutes") or "15").strip()), active=active,
                            note=(row.get("note") or "").strip())
            except (ValueError, AttributeError) as e:
                print(f"[feeds.csv dòng {i}] dòng bị lỗi ({e}), bỏ qua: {url}", file=sys.stderr)
                continue
            seen.add(url)
            feeds.append(feed)
    return feeds


def _ensure_columns(con, table, cols):
    have = {r[1] for r in con.execute(f"PRAGMA table_info({table})")}
    for name, typ in cols.items():
        if name not in have:
            con.execute(f"ALTER TABLE {table} ADD COLUMN {name} {typ}")


def _migrate(con):
    """Nâng cấp dữ liệu cũ, mỗi bước chạy đúng 1 lần (đánh dấu bằng PRAGMA user_version).

    v1: các dòng thu bằng script Tuần 1 (link_raw IS NULL) được gán lang='vi' và chuẩn hóa link như bộ thu mới,
    để Lớp 4 lọc lang='vi' không bỏ sót và không có 2 bản của cùng một bài (link gốc / link đã bỏ utm_...).
    Không đặt DEFAULT 'vi' trong ALTER: DB nào đã thêm cột lang rồi thì ALTER không chạy lại, NULL vẫn còn.
    """
    if con.execute("PRAGMA user_version").fetchone()[0] >= 1:
        return
    old = con.execute("SELECT id, link FROM rss_archive WHERE link_raw IS NULL").fetchall()
    con.execute("UPDATE rss_archive SET lang='vi' WHERE lang IS NULL")
    changed = dup = 0
    for rid, link in old:
        norm = normalize_link(link)
        if norm == link:
            con.execute("UPDATE rss_archive SET link_raw=? WHERE id=?", (link, rid))
        elif con.execute("SELECT 1 FROM rss_archive WHERE link=?", (norm,)).fetchone():
            dup += 1  # bài đã có bản link chuẩn: giữ nguyên, chỉ ghi link_raw để biết là bản cũ
            con.execute("UPDATE rss_archive SET link_raw=? WHERE id=?", (link, rid))
        else:
            changed += 1
            con.execute("UPDATE rss_archive SET link=?, link_raw=? WHERE id=?", (norm, link, rid))
    con.execute("PRAGMA user_version=1")
    con.commit()
    if old:
        print(f"Nâng cấp DB cũ: {len(old)} bài -> gán lang='vi', chuẩn hóa {changed} link"
              + (f", {dup} bài trùng với bản đã có (giữ nguyên)" if dup else ""), file=sys.stderr)


def init_db(path: Path = DEFAULT_DB) -> sqlite3.Connection:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(path, timeout=30)
    con.execute("PRAGMA journal_mode=WAL")  # cho phép API đọc trong lúc bộ thu đang ghi
    con.executescript("""
        CREATE TABLE IF NOT EXISTS rss_archive(
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            source TEXT, domain TEXT, title TEXT, link TEXT NOT NULL UNIQUE, summary TEXT,
            published_at TEXT, published_raw TEXT, pub_tz_assumed INTEGER DEFAULT 0, updated_at TEXT, fetched_at TEXT);
        CREATE TABLE IF NOT EXISTS item_feeds(
            link TEXT NOT NULL, feed_url TEXT NOT NULL, first_seen TEXT, PRIMARY KEY(link, feed_url));
        CREATE TABLE IF NOT EXISTS feed_state(
            feed_url TEXT PRIMARY KEY, source TEXT, etag TEXT, last_modified TEXT,
            last_attempt_at TEXT, last_ok_at TEXT, last_status TEXT);
        CREATE TABLE IF NOT EXISTS fetch_log(
            id INTEGER PRIMARY KEY AUTOINCREMENT, run_id TEXT, source TEXT, url TEXT, status TEXT, http_status INTEGER,
            n_entries INTEGER, n_usable INTEGER, n_new INTEGER, n_skipped_no_link INTEGER, n_no_published INTEGER,
            error TEXT, fetched_at TEXT);
    """)
    # Tương thích DB của Tuần 1 (test_rss.py): chỉ thêm cột, không xóa dữ liệu
    _ensure_columns(con, "rss_archive", {"lang": "TEXT", "category": "TEXT", "first_feed_url": "TEXT",
                                         "link_raw": "TEXT", "domain": "TEXT", "published_raw": "TEXT",
                                         "pub_tz_assumed": "INTEGER DEFAULT 0", "updated_at": "TEXT"})
    _ensure_columns(con, "fetch_log", {"n_new_in_feed": "INTEGER", "overflow": "INTEGER", "category": "TEXT",
                                       "n_pub_tz_assumed": "INTEGER", "newest_age_min": "REAL"})
    _migrate(con)
    con.execute("CREATE INDEX IF NOT EXISTS idx_rss_pub ON rss_archive(published_at)")
    con.execute("CREATE INDEX IF NOT EXISTS idx_rss_domain ON rss_archive(domain)")
    con.execute("CREATE INDEX IF NOT EXISTS idx_log_url ON fetch_log(url, fetched_at)")
    con.commit()
    return con


def collect_feed(con, feed: Feed, robots: Robots, pacer: HostPacer, now: datetime | None = None) -> dict:
    now = now or datetime.now(timezone.utc)
    now_iso = now.isoformat()
    state = con.execute("SELECT etag, last_modified, last_ok_at FROM feed_state WHERE feed_url=?",
                        (feed.feed_url,)).fetchone()
    etag, last_mod, last_ok = state if state else (None, None, None)
    st = dict(source=feed.source, url=feed.feed_url, category=feed.category, status=None, http=None, n=0, usable=0,
              new=0, new_in_feed=0, skipped=0, no_pub=0, tz=0, newest_age=None, overflow=0, err=None)

    if not robots.allowed(feed.feed_url):
        st.update(status=ROBOTS, err="robots.txt không cho phép thu feed này")
    else:
        pacer.wait(feed.feed_url)
        res = http_get(feed.feed_url, etag=etag, last_modified=last_mod)
        st["http"] = res.get("status")
        if res.get("error"):
            st.update(status=ERROR, err=res["error"])
        elif res["status"] == 304:
            st["status"] = NOT_MODIFIED
        else:
            parsed = parse_feed(res["content"], res.get("headers"))
            problem = feed_problem(parsed, res["status"])
            st["n"] = len(parsed.entries)
            if problem:
                st.update(status=ERROR, err=problem)
            elif not parsed.entries:
                st["status"] = EMPTY
            else:
                ages = []
                for e in parsed.entries:
                    rec = entry_record(e)
                    if rec is None:
                        st["skipped"] += 1
                        continue
                    st["usable"] += 1
                    st["no_pub"] += rec["published_at"] is None
                    st["tz"] += rec["pub_tz_assumed"]
                    if rec["published_at"]:
                        ages.append((now - datetime.fromisoformat(rec["published_at"])).total_seconds() / 60)
                    cur = con.execute(
                        "INSERT OR IGNORE INTO rss_archive(source,domain,title,link,link_raw,summary,published_at,"
                        "published_raw,pub_tz_assumed,updated_at,fetched_at,lang,category,first_feed_url) "
                        "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                        (feed.source, rec["domain"], rec["title"], rec["link"], rec["link_raw"], rec["summary"],
                         rec["published_at"], rec["published_raw"], rec["pub_tz_assumed"], rec["updated_at"],
                         now_iso, feed.lang, feed.category, feed.feed_url))
                    st["new"] += cur.rowcount
                    cur = con.execute("INSERT OR IGNORE INTO item_feeds(link, feed_url, first_seen) VALUES(?,?,?)",
                                      (rec["link"], feed.feed_url, now_iso))
                    st["new_in_feed"] += cur.rowcount
                st["newest_age"] = min(ages) if ages else None
                st["status"] = NO_LINK if st["usable"] == 0 else (OK if st["new"] else ALL_STORED)
                # Tràn: feed đã từng thu thành công mà lần này toàn bài mới với chính nó -> có thể đã sót bài
                st["overflow"] = int(bool(last_ok) and st["usable"] > 0 and st["new_in_feed"] >= st["usable"])
            hdr = {k.lower(): v for k, v in (res.get("headers") or {}).items()}
            if st["status"] in (OK, ALL_STORED):
                etag, last_mod = hdr.get("etag"), hdr.get("last-modified")

    ok = st["status"] in SUCCESS
    con.execute(
        "INSERT INTO feed_state(feed_url, source, etag, last_modified, last_attempt_at, last_ok_at, last_status) "
        "VALUES(?,?,?,?,?,?,?) ON CONFLICT(feed_url) DO UPDATE SET source=excluded.source, etag=excluded.etag, "
        "last_modified=excluded.last_modified, last_attempt_at=excluded.last_attempt_at, "
        "last_ok_at=COALESCE(excluded.last_ok_at, feed_state.last_ok_at), last_status=excluded.last_status",
        (feed.feed_url, feed.source, etag, last_mod, now_iso, now_iso if ok else None, st["status"]))
    con.execute(
        "INSERT INTO fetch_log(run_id,source,url,category,status,http_status,n_entries,n_usable,n_new,n_new_in_feed,"
        "overflow,n_skipped_no_link,n_no_published,n_pub_tz_assumed,newest_age_min,error,fetched_at) "
        "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (now_iso, feed.source, feed.feed_url, feed.category, st["status"], st["http"], st["n"], st["usable"],
         st["new"], st["new_in_feed"], st["overflow"], st["skipped"], st["no_pub"], st["tz"], st["newest_age"],
         st["err"], now_iso))
    con.commit()
    return st


def due_feeds(con, feeds: list[Feed], now: datetime) -> list[Feed]:
    last = dict(con.execute("SELECT feed_url, last_attempt_at FROM feed_state").fetchall())
    out = []
    for f in feeds:
        t = last.get(f.feed_url)
        if t is None or now - datetime.fromisoformat(t) >= timedelta(minutes=f.poll_minutes):
            out.append((t or "", f))
    return [f for _, f in sorted(out, key=lambda x: x[0])]  # feed chờ lâu nhất thu trước


class _Tee:
    """Ghi ra màn hình và đồng thời ra file UTF-8. Tránh dùng '| Out-File' trên Windows: khi xuất qua ống,
    Python mã hóa theo trang mã ANSI (cp1252/cp1258) -> lỗi UnicodeEncodeError với chữ như 'ạ', 'ữ'."""

    def __init__(self, path):
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.f = open(path, "w", encoding="utf-8")
        self.con = sys.stdout

    def write(self, s):
        self.f.write(s)
        try:
            self.con.write(s)
        except UnicodeEncodeError:
            self.con.write(s.encode(self.con.encoding or "ascii", "replace").decode(self.con.encoding or "ascii"))

    def flush(self):
        self.f.flush()
        self.con.flush()


_ROBOTS, _PACER = Robots(), HostPacer()


def run_due(db: Path = DEFAULT_DB, feeds_path: Path = DEFAULT_FEEDS, force: bool = False, quiet: bool = False):
    con = init_db(db)
    try:
        feeds = load_feeds(feeds_path)
        now = datetime.now(timezone.utc)
        todo = feeds if force else due_feeds(con, feeds, now)
        stats = [collect_feed(con, f, _ROBOTS, _PACER) for f in todo]
    finally:
        con.close()
    if stats and not quiet:
        _print_run(stats)
    return stats


def _print_run(stats):
    t = datetime.now().strftime("%d/%m %H:%M")
    new = sum(s["new"] for s in stats)
    bad = [s for s in stats if s["status"] not in SUCCESS]
    over = [s for s in stats if s["overflow"]]
    print(f"[{t}] thu {len(stats)} feed, {new} bài mới"
          + (f", {len(bad)} lỗi" if bad else "") + (f", {len(over)} feed có thể đã sót bài (tràn)" if over else ""))
    for s in bad:
        print(f"    LỖI {s['source']} {s['category'] or ''}: {s['status']} {s['err'] or ''} ({s['url']})")
    for s in over:
        print(f"    TRÀN {s['source']} {s['category'] or ''}: {s['usable']}/{s['usable']} bài đều mới -> nên thu dày hơn")


def _pct(a, b):
    return f"{a / b:.0%}" if b else "-"


def summary(db: Path = DEFAULT_DB, days: float = 3, feeds_path: Path = DEFAULT_FEEDS):
    con = init_db(db)
    now = datetime.now(timezone.utc)
    since = (now - timedelta(days=days)).isoformat()
    feeds = {f.feed_url: f for f in load_feeds(feeds_path, include_inactive=True)} if Path(feeds_path).exists() else {}
    rows = con.execute(
        "SELECT source, url, COALESCE(category,''), COUNT(*), SUM(status IN ('OK','ALL_STORED','NOT_MODIFIED')), "
        "SUM(status='NOT_MODIFIED'), AVG(CASE WHEN status IN ('OK','ALL_STORED') THEN n_usable END), "
        "AVG(CASE WHEN status IN ('OK','ALL_STORED') THEN n_new_in_feed END), SUM(COALESCE(overflow,0)), "
        "SUM(status IN ('OK','ALL_STORED')) FROM fetch_log WHERE fetched_at >= ? GROUP BY url ORDER BY source, url",
        (since,)).fetchall()
    if not rows:
        print("Chưa có nhật ký thu tin trong khoảng thời gian này.")
        return
    # Đóng góp riêng: bài chỉ thấy ở feed này, không thấy ở feed nào khác của cùng báo
    uniq = dict(con.execute("""
        SELECT f.feed_url, SUM(NOT EXISTS (SELECT 1 FROM item_feeds g WHERE g.link = f.link AND g.feed_url <> f.feed_url))
        FROM item_feeds f WHERE f.first_seen >= ? GROUP BY f.feed_url""", (since,)).fetchall())
    seen = dict(con.execute("SELECT feed_url, COUNT(*) FROM item_feeds WHERE first_seen >= ? GROUP BY feed_url",
                            (since,)).fetchall())
    print(f"=== Theo feed ({days:g} ngày gần nhất) ===")
    print(f"{'Báo':<14}{'Chuyên mục':<14}{'Lượt':>5}{'Thành công':>11}{'304':>6}{'Bài/feed':>9}{'Mới/lượt':>9}"
          f"{'Tràn':>7}{'Bài đã thấy':>12}{'Đóng góp riêng':>15}")
    for src, url, cat, runs, ok, nm, avg_n, avg_new, over, ok_parsed in rows:
        cat = cat or (feeds[url].category if url in feeds else "")
        print(f"{src[:13]:<14}{(cat or 'chính')[:13]:<14}{runs:>5}{_pct(ok, runs):>11}{_pct(nm, runs):>6}"
              f"{(avg_n or 0):>9.0f}{(avg_new or 0):>9.1f}{_pct(over, ok_parsed):>7}{seen.get(url, 0):>12}"
              f"{_pct(uniq.get(url, 0), seen.get(url, 0)):>15}")
    print("  Tràn > 0%: có lần mọi bài đều mới -> đã có thể sót bài; giảm poll_minutes hoặc thêm feed chuyên mục.")
    print("  Đóng góp riêng thấp (vd < 5%) ở feed chuyên mục: hầu như trùng feed chính -> có thể tắt.")

    print(f"\n=== Theo báo ===")
    print(f"{'Báo':<14}{'Bài mới':>8}{'Có ngày đăng':>13}{'Giả định +07':>13}{'Độ trễ thu (phút, trung vị)':>29}"
          f"{'Độ phủ giờ':>12}")
    hours = max(int(days * 24), 1)
    for (src,) in con.execute("SELECT DISTINCT source FROM fetch_log WHERE fetched_at >= ? ORDER BY source", (since,)):
        n, pub, tz = con.execute("SELECT COUNT(*), SUM(published_at IS NOT NULL), SUM(pub_tz_assumed) FROM rss_archive "
                                 "WHERE source=? AND fetched_at >= ?", (src, since)).fetchone()
        lags = []
        for p, fa in con.execute("SELECT published_at, fetched_at FROM rss_archive WHERE source=? AND fetched_at >= ? "
                                 "AND published_at IS NOT NULL", (src, since)):
            lag = (datetime.fromisoformat(fa) - datetime.fromisoformat(p)).total_seconds() / 60
            if 0 <= lag <= 3 * 24 * 60:  # bỏ bài cũ được đưa lại vào feed và ngày tương lai
                lags.append(lag)
        ok_hours = {datetime.fromisoformat(t).strftime("%Y%m%d%H") for (t,) in con.execute(
            "SELECT fetched_at FROM fetch_log WHERE source=? AND fetched_at >= ? AND status IN "
            "('OK','ALL_STORED','NOT_MODIFIED')", (src, since))}
        lag_s = f"{statistics.median(lags):.0f}" if lags else "-"
        print(f"{src[:13]:<14}{n:>8}{_pct(pub or 0, n):>13}{_pct(tz or 0, n):>13}{lag_s:>29}"
              f"{_pct(min(len(ok_hours), hours), hours):>12}")
    print("  Độ trễ thu = lúc hệ thống thu được - lúc báo đăng (bài của lần thu đầu tiên bị tính trễ, nên xem sau 1-2 ngày).")
    print("  Độ phủ giờ = tỉ lệ số giờ có ít nhất 1 lần thu thành công. Ca Tập 3 chỉ nên lấy t_check ở giai đoạn phủ đủ.")
    con.close()


def main():
    ap = argparse.ArgumentParser(description="Bộ thu tin RSS cho Lớp 4")
    ap.add_argument("--db", default=str(DEFAULT_DB))
    ap.add_argument("--feeds", default=str(DEFAULT_FEEDS))
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--once", action="store_true", help="thu tất cả feed đang bật một lượt")
    g.add_argument("--loop", action="store_true", help="chạy liên tục theo poll_minutes của từng feed")
    g.add_argument("--summary", action="store_true", help="báo cáo chất lượng thu tin")
    ap.add_argument("--days", type=float, default=3)
    ap.add_argument("--save", default=None, help="kèm --summary: lưu báo cáo ra file UTF-8 (thay cho '| Out-File')")
    a = ap.parse_args()
    if a.summary:
        if a.save:
            old, sys.stdout = sys.stdout, _Tee(a.save)
            try:
                summary(Path(a.db), a.days, Path(a.feeds))
            finally:
                sys.stdout.f.close()
                sys.stdout = old
            print(f"Đã lưu báo cáo -> {a.save}")
        else:
            summary(Path(a.db), a.days, Path(a.feeds))
    elif a.once:
        run_due(Path(a.db), Path(a.feeds), force=True)
    else:
        from apscheduler.schedulers.blocking import BlockingScheduler
        print(f"Bắt đầu thu tin liên tục ({len(load_feeds(Path(a.feeds)))} feed đang bật). Ctrl+C để dừng.")
        print("Lưu ý: máy ngủ/tắt thì không thu được; khoảng trống sẽ hiện ở cột 'Độ phủ giờ' của --summary.")
        run_due(Path(a.db), Path(a.feeds))
        sch = BlockingScheduler(timezone="UTC")
        sch.add_job(run_due, "interval", minutes=1, args=[Path(a.db), Path(a.feeds)], max_instances=1, coalesce=True)
        try:
            sch.start()
        except (KeyboardInterrupt, SystemExit):
            print("Đã dừng.")


if __name__ == "__main__":
    main()
