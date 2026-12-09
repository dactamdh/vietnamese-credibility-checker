"""Lớp 1 - Nguồn (06/12).

fetch(): tải trang an toàn rồi bóc tiêu đề, sapo, tác giả, ngày đăng (utils/page_extract.py).
  - Chỉ http/https; tự đi theo chuyển hướng (tối đa 5 lần) và kiểm tra TỪNG địa chỉ: tên miền phải phân giải ra IP công
    khai, chặn 127.0.0.1, 192.168.x.x... để không ai dùng hệ thống tải trang trong mạng nội bộ; hạn cứng
    config.FETCH_MAX_SECONDS giây, tối đa config.FETCH_MAX_BYTES; chỉ nhận trang HTML.
  - Lỗi viết sẵn cho người đọc (404, chặn truy cập, tên miền không tồn tại...). Bài không tồn tại mà báo trả HTTP 200
    (chuyển về trang chủ, hoặc trang "không tìm thấy") cũng tính là không tải được: xem soft_404().
analyze(): chấm nguồn theo rubric DỰ THẢO (chuyên gia đặt, chưa học từ dữ liệu; xem lại sau khi chạy thử 30 URL):
  nhóm A 90 · B 60 · chưa phân loại 50 (07/12: A từ 75 lên 90 để báo nhóm A đủ tác giả + ngày đăng chạm đúng 100;
  điểm Lớp 1 đo nguồn đạt bao nhiêu tiêu chí Lớp 1 kiểm được, không đo nội dung đúng sai - việc đó do trần 69 lo)
  + 5 có tên tác giả, + 5 có ngày đăng (tác giả dễ giả nên chỉ +5)
  chỉ với tên miền chưa phân loại: tuổi tên miền (RDAP) dưới 6 tháng -15, trên 2 năm +5, không tra được 0;
    đuôi giá rẻ -5
  nhóm D / giả dạng rõ / địa chỉ IP: 10 điểm cố định + luật khóa nguồn (scoring.py, tối đa 39 = THẤP)
  chỉ "chứa tên báo" (nghi giả dạng): 25 điểm cố định, cảnh báo, không khóa
  http: chỉ ghi chú (APWG: 58% trang lừa đảo đã dùng HTTPS từ quý 1/2019, có HTTPS không chứng minh điều gì)
Nguyên tắc: Lớp 1 chỉ CỘNG điểm khi tải được bài (link bịa trên tên miền báo thật trả 404, không được hưởng điểm nhóm
A); tên miền bị cảnh báo / giả dạng thì vẫn bị chấm thấp dù không tải được trang.
10/12 - phân loại lỗi tải trang (FetchError.kind), vì "không tải được" gồm 2 chuyện ngược nhau:
  dead        đã XÁC NHẬN không có bài: HTTP 404/410, chuyển về trang chủ / trang 404, tên miền không tồn tại (trong khi
              mạng vẫn chạy). Đây là một PHÁT HIỆN chứ không phải thiếu dữ liệu: link bịa (vd do AI tạo ra) rơi vào đây
              -> 10 điểm + khóa nguồn (mức THẤP), giải thích rõ cho người dùng.
  blocked     trang có thể tồn tại nhưng chặn tải tự động (HTTP 401/403/429/451, trang chờ chống bot, trang chỉ chạy bằng
              JavaScript như laodong.vn). Hệ thống KHÔNG lách cơ chế chặn; người dùng tự mở link bằng trình duyệt rồi dán
              tiêu đề + sapo (use_pasted) -> Lớp 1 chấm theo tên miền (không xét tác giả, ngày đăng), Lớp 2 chấm nội dung dán.
  unavailable lỗi tạm thời / không đọc được: quá thời gian, máy chủ lỗi 5xx, mất mạng, không phải trang HTML. Như blocked.
  unsafe      địa chỉ bị từ chối vì an toàn (IP nội bộ, giao thức lạ): không tải, không nhận nội dung dán.
  not_article đường link trỏ tới ảnh, video, âm thanh... không phải bài viết: không nhận nội dung dán. Riêng tệp PDF
              (báo cáo, văn bản) tính là unavailable để người dùng dán tiêu đề + đoạn đầu.
"""
import ipaddress
import os
import re
import socket
import threading
from dataclasses import dataclass
from datetime import date
from urllib.parse import urljoin, urlparse

import requests

from .. import config
from ..context import AnalysisContext
from ..schemas import LayerStatus, SourceResult
from ..utils import domain_check, page_extract, rdap
from ..utils.text_norm import count_words

USER_AGENT = rdap.USER_AGENT
HEADERS = {"User-Agent": USER_AGENT, "Accept": "text/html,application/xhtml+xml;q=0.9,*/*;q=0.5",
           "Accept-Language": "vi,en;q=0.5"}
MAX_REDIRECTS = 5
CONNECT_TIMEOUT, READ_TIMEOUT = 4, 8

BASE = {"A": 90, "B": 60, "unknown": 50}
AUTHOR_PTS, DATE_PTS = 5, 5
AGE_NEW_DAYS, AGE_OLD_DAYS, AGE_NEW_PTS, AGE_OLD_PTS = 180, 730, -15, 5
CHEAP_TLD_PTS = -5
LOCKED_SCORE, CONTAINED_SCORE = 10, 25
BAND = {"A": "tin_cay", "B": "trung_tinh", "unknown": "trung_tinh"}
LOCK_CALC = {"warned_domain": "tên miền thuộc nhóm D", "impersonation": "tên miền giả dạng báo trong danh sách",
             "ip_address": "link dùng địa chỉ IP", "dead_link": "đường link không dẫn tới bài viết nào"}


FETCH_KINDS = ("dead", "blocked", "unavailable", "unsafe", "not_article")
PASTE_OK = ("blocked", "unavailable")      # các trường hợp được dán nội dung thay cho trang (xem use_pasted)
PASTED = "nguoi_dung_dan"                  # giá trị sapo_source khi tiêu đề + sapo do người dùng dán
PASTED_SAPO_MAX_WORDS = 150                # như MAX_SAPO_WORDS của page_extract
PASTED_TITLE_MAX_WORDS = 40                # dán cả đoạn trên 1 dòng: tiêu đề chỉ lấy câu đầu, tối đa 40 từ
PASTED_TITLE_MIN_WORDS = 5                 # câu đầu ngắn hơn thế không phải tiêu đề (vd dòng bắt đầu bằng "TP. HCM")


ABBREV_MIXED = {"ThS", "Ths", "Tp", "Bs", "Ts", "Gs"}     # viết tắt không viết hoa toàn bộ


def _sentence_end(word: str) -> bool:
    """Từ kết thúc câu. Không tính chữ viết tắt có dấu chấm: viết hoa toàn bộ và ngắn ('TP.', 'TS.', 'PGS.', 'Q.'),
    viết tắt quen dùng ('ThS.', 'Tp.'), hoặc có dấu chấm ở giữa ('T.Ư.'). Từ thường ('tới.') và số ('1.') vẫn là hết câu.
    Đánh đổi chấp nhận được: câu kết thúc bằng chữ viết hoa ngắn ('...tại VN.') không bị cắt ở đó, tiêu đề dài hơn một
    chút (vẫn tối đa 40 từ)."""
    if not word.endswith((".", "?", "!", ":")):
        return False
    if not word.endswith("."):
        return True
    core = word.rstrip(".")
    abbrev = "." in core or core in ABBREV_MIXED or (core.isalpha() and core.isupper() and len(core) <= 4)
    return not abbrev
DEAD_LINK_NOTE = ("Đường link không dẫn tới bài viết nào: có thể link bị bịa (ví dụ do AI tạo ra), bài đã bị gỡ, hoặc "
                  "link bị gõ sai")


class FetchError(Exception):
    """Lý do không tải được trang, viết sẵn cho người đọc. final_url = địa chỉ cuối cùng đã tới (sau chuyển hướng).
    kind: 'dead' | 'blocked' | 'unavailable' | 'unsafe' | 'not_article' (xem đầu file); 'dns' chỉ dùng nội bộ trong
    _download."""

    def __init__(self, message: str, final_url: str | None = None, kind: str = "unavailable"):
        super().__init__(message)
        self.final_url = final_url
        self.kind = kind


@dataclass
class Raw:
    status: int
    headers: dict
    content: bytes
    url: str


# ---------------- Tải trang ----------------
# Lỗi DNS tạm thời (máy chủ tên miền không trả lời kịp): không được kết luận tên miền không tồn tại.
TEMP_DNS_ERRNO = {getattr(socket, "EAI_AGAIN", -3), 11002}     # 11002 = WSATRY_AGAIN trên Windows
# Tên miền chắc chắn tồn tại, dùng để phân biệt "tên miền không tồn tại" với "máy đang mất mạng"
DNS_PROBE_HOSTS = ("vnnic.vn", "google.com")


def _resolve(host: str) -> list[str]:
    try:
        return sorted({ai[4][0] for ai in socket.getaddrinfo(host, None)})
    except UnicodeError:
        raise FetchError(f"Tên miền {host} không hợp lệ", kind="dead") from None
    except socket.gaierror as e:
        kind = "unavailable" if e.errno in TEMP_DNS_ERRNO else "dns"
        raise FetchError(f"Máy chủ tên miền không trả lời cho {host}; thử lại sau", kind=kind) from None


def _dns_works() -> bool:
    for h in DNS_PROBE_HOSTS:
        try:
            if _resolve(h):
                return True
        except FetchError:
            continue
    return False


def _dns_verdict(host: str) -> FetchError:
    """Không phân giải được tên miền: chỉ kết luận 'không tồn tại' khi tên miền kiểm tra vẫn phân giải được. Máy demo mất
    mạng thì mọi tên miền đều lỗi, không được đổ cho đường link là link bịa."""
    if _dns_works():
        return FetchError(f"Tên miền {host} không tồn tại hoặc không có trang web (không phân giải được, trong khi mạng "
                          "vẫn hoạt động bình thường)", kind="dead")
    return FetchError(f"Không phân giải được tên miền {host} và cả tên miền kiểm tra: máy có thể đang mất mạng",
                      kind="unavailable")


def is_public(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    """Chỉ nhận IP công khai. Dùng `is_global` thay cho tổ hợp is_private/is_loopback/is_link_local/is_reserved vì chặt
    hơn: tổ hợp đó để lọt 100.64.0.0/10 (dải nội bộ của nhà mạng) và địa chỉ multicast. IPv6 dạng '::ffff:127.0.0.1' được
    quy về IPv4 trước khi xét, vì Python cũ không tự quy đổi."""
    if ip.version == 6 and ip.ipv4_mapped:
        ip = ip.ipv4_mapped
    return ip.is_global and not ip.is_multicast


def _check_public(host: str) -> None:
    """Kiểm tra MỌI IP mà tên miền phân giải ra. Giới hạn đã biết: requests phân giải lại lần nữa khi kết nối, nên tên miền
    đổi IP ngay giữa 2 lần (DNS rebinding) vẫn có thể lọt; chấp nhận cho bản chạy trên máy cá nhân, ghi vào hạn chế."""
    try:
        ips = [ipaddress.ip_address(host)]
    except ValueError:
        ips = [ipaddress.ip_address(a.split("%")[0]) for a in _resolve(host)]
    if not all(is_public(ip) for ip in ips):
        raise FetchError("Đường link trỏ vào địa chỉ nội bộ; hệ thống không tải các địa chỉ này", kind="unsafe")


def _hop(url: str) -> Raw:
    """Một lượt HTTP, KHÔNG tự đi theo chuyển hướng (để kiểm tra từng địa chỉ). Kiểm thử thay hàm này."""
    with requests.get(url, headers=HEADERS, timeout=(CONNECT_TIMEOUT, READ_TIMEOUT), stream=True,
                      allow_redirects=False) as r:
        buf = bytearray()
        if not r.is_redirect:
            for chunk in r.iter_content(65536):
                buf.extend(chunk)
                if len(buf) > config.FETCH_MAX_BYTES:
                    raise FetchError(f"Trang quá lớn (trên {config.FETCH_MAX_BYTES // 1_000_000} MB)")
        return Raw(r.status_code, {k.lower(): v for k, v in r.headers.items()}, bytes(buf), url)


def _download(url: str) -> Raw:
    cur = url
    for _ in range(MAX_REDIRECTS + 1):
        p = urlparse(cur)
        try:
            if p.scheme not in ("http", "https") or not p.hostname:
                raise FetchError("Trang chuyển hướng tới địa chỉ không phải trang web (http/https)", kind="unsafe")
            _check_public(p.hostname)
            raw = _hop(cur)
        except FetchError as e:
            if e.kind == "dns":
                e = _dns_verdict(p.hostname)
            e.final_url = cur
            raise e from None
        except requests.Timeout:
            raise FetchError("Trang không phản hồi kịp (quá thời gian chờ)", cur) from None
        except requests.exceptions.SSLError:
            raise FetchError("Chứng chỉ bảo mật (HTTPS) của trang không hợp lệ", cur) from None
        except requests.RequestException as e:
            raise FetchError(f"Lỗi kết nối tới trang ({type(e).__name__})", cur) from None
        if raw.status in (301, 302, 303, 307, 308) and raw.headers.get("location"):
            cur = urljoin(cur, raw.headers["location"])
            continue
        return raw
    raise FetchError("Trang chuyển hướng quá nhiều lần", cur)


def _download_with_deadline(url: str) -> Raw:
    box: dict = {}

    def run():
        try:
            box["raw"] = _download(url)
        except Exception as e:  # noqa: BLE001 - chuyển lỗi sang luồng chính
            box["err"] = e

    t = threading.Thread(target=run, daemon=True)
    t.start()
    t.join(config.FETCH_MAX_SECONDS)
    if t.is_alive():
        raise FetchError(f"Trang tải quá {config.FETCH_MAX_SECONDS} giây", url)
    if "err" in box:
        raise box["err"]
    return box["raw"]


def _check_response(raw: Raw) -> None:
    if raw.status in (404, 410):
        raise FetchError(f"Trang không tồn tại (HTTP {raw.status})", raw.url, kind="dead")
    if raw.status in (401, 403, 429, 451):
        raise FetchError(f"Trang chặn truy cập tự động (HTTP {raw.status})", raw.url, kind="blocked")
    if raw.status >= 400:
        raise FetchError(f"Máy chủ của trang trả lỗi HTTP {raw.status}", raw.url)
    ctype = raw.headers.get("content-type", "").lower()
    head = raw.content.lstrip()[:300].lower()
    if ctype and "html" not in ctype and not head.startswith((b"<!doctype html", b"<html")):
        kind = ctype.split(";")[0].strip()
        if kind == "application/pdf" or head.startswith(b"%pdf"):
            raise FetchError("Đường link là tệp PDF; hệ thống chưa đọc được tệp PDF", raw.url)   # dán được
        raise FetchError(f"Đường link không phải bài viết (loại nội dung: {kind})", raw.url, kind="not_article")


# Trang chờ chống bot / trang chỉ chạy bằng JavaScript: HTTP 200 nhưng không có bài để đọc
CHALLENGE_TITLE = re.compile(r"just a moment|attention required|checking your browser|enable javascript|"
                             r"bật javascript|ddos-guard|access denied", re.I)
MIN_READABLE_WORDS = 30
SOFT_404_TITLE = re.compile(r"\b404\b|không tìm thấy trang|trang không tồn tại|bài viết không tồn tại|page not found|"
                            r"not found", re.I)


SOFT_404_PATH = re.compile(r"/(?:404|not[-_]?found|page[-_]?not[-_]?found|error|loi)(?:\.\w{2,5})?/?$", re.I)


def soft_404(orig_url: str, final_url: str, title: str | None) -> str | None:
    """Nhiều báo trả bài không tồn tại bằng HTTP 200: chuyển về trang chủ, hoặc trang 'không tìm thấy'. Không chặn thì link
    bịa trên tên miền báo thật vẫn được 90 điểm nhóm A. Tiêu đề chỉ xét khi ngắn (<= 8 từ) để không bắt nhầm tít thật
    kiểu 'Cảnh sát vẫn không tìm thấy nghi phạm'."""
    if urlparse(orig_url).path not in ("", "/") and urlparse(final_url).path in ("", "/"):
        return "Link bài viết bị chuyển về trang chủ của báo"
    # chạy thật 07/12: vnexpress.net chuyển bài không tồn tại sang /404.html, tiêu đề vẫn là tên báo
    if SOFT_404_PATH.search(urlparse(final_url).path):
        return "Link bài viết bị chuyển sang trang báo lỗi 404"
    if title and count_words(title) <= 8 and SOFT_404_TITLE.search(title):
        return f"Trang hiện thông báo không tìm thấy bài (tiêu đề: “{title}”)"
    return None


def fetch(ctx: AnalysisContext) -> None:
    """Điền ctx.final_url, text, title, sapo, sapo_source, author, publish_date. Lỗi -> FetchError (đã ghi final_url)."""
    try:
        raw = _download_with_deadline(ctx.url)
        _check_response(raw)
    except FetchError as e:
        ctx.final_url = e.final_url or ctx.url
        raise
    ctx.final_url = raw.url
    _dump(raw)
    page = page_extract.extract(raw.content, raw.url)
    why = soft_404(ctx.url, raw.url, page.title)
    if why:
        raise FetchError(why, raw.url, kind="dead")
    # Không chỉ xét "không có tiêu đề và thân bài": trang dựng bằng JavaScript thường vẫn có <title> là tên báo.
    if (page.title and CHALLENGE_TITLE.search(page.title)) or (
            not page.sapo and count_words(page.text) < MIN_READABLE_WORDS):
        raise FetchError("Trang không có nội dung đọc được (có thể cần JavaScript hoặc chặn tải tự động)", raw.url,
                         kind="blocked")
    ctx.text, ctx.title, ctx.sapo, ctx.sapo_source = page.text, page.title, page.sapo, page.sapo_source
    ctx.author = page_extract.clean_author(page.author, domain_check.parse_host(raw.url).label,
                                             page.site_name)
    ctx.publish_date = page.date


def use_pasted(ctx: AnalysisContext, pasted: str) -> None:
    """Trang chặn tải tự động / tạm không đọc được (PASTE_OK): người dùng tự mở link bằng trình duyệt rồi dán tiêu đề
    (dòng đầu) và sapo (các dòng sau, cắt ở PASTED_SAPO_MAX_WORDS từ). Lớp 1 chấm theo tên miền, Lớp 2 chấm phần dán;
    kết quả ghi rõ nội dung do người dùng dán. Không dùng cho link 'dead': link không tồn tại thì không có bài để dán, và
    nhận nội dung dán ở đây sẽ mở lại đúng lỗ hổng link bịa (người dùng dán tin nhắn chuyển tiếp thay cho bài)."""
    lines = [ln.strip() for ln in (pasted or "").splitlines() if ln.strip()]
    if not lines:
        return
    first = lines[0].split()
    if len(first) > PASTED_TITLE_MAX_WORDS:
        # dán cả đoạn trên 1 dòng (không xuống dòng): tiêu đề = câu đầu (tối đa 40 từ), phần còn lại dồn sang sapo
        cut = next((i + 1 for i, w in enumerate(first[:PASTED_TITLE_MAX_WORDS])
                    if i + 1 >= PASTED_TITLE_MIN_WORDS and _sentence_end(w)), PASTED_TITLE_MAX_WORDS)
        lines = [" ".join(first[:cut]), " ".join(first[cut:])] + lines[1:]
    ctx.title = lines[0]
    rest = " ".join(lines[1:]).split()
    ctx.sapo = " ".join(rest[:PASTED_SAPO_MAX_WORDS]) or None
    ctx.text = "\n".join(lines)
    ctx.sapo_source = PASTED


def _dump(raw: Raw) -> None:
    """Đặt biến môi trường L1_DUMP_DIR (hoặc check_urls --dump) để lưu HTML đã tải, xem vì sao một trang bóc sai."""
    d = os.getenv("L1_DUMP_DIR")
    if d:
        os.makedirs(d, exist_ok=True)
        name = re.sub(r"[^\w.-]+", "_", urlparse(raw.url).netloc + urlparse(raw.url).path)[:120]
        with open(os.path.join(d, name + ".html"), "wb") as f:
            f.write(raw.content)


def describe_error(e: Exception) -> str:
    if isinstance(e, FetchError):
        return str(e)
    return f"Không đọc được nội dung trang ({type(e).__name__})"


# ---------------- Chấm nguồn ----------------
def _fmt_date(d: str | date) -> str:
    """'2026-12-05' -> '05/12/2026'. Ngày thiếu ('2026-12', '2026') giữ nguyên, không được làm hỏng cả Lớp 1."""
    try:
        d = date.fromisoformat(str(d)[:10])
    except ValueError:
        return str(d)
    return f"{d.day:02d}/{d.month:02d}/{d.year}"


def _group_line(h: domain_check.Host, entry: domain_check.Entry | None) -> str | None:
    if h.is_ip:
        return None
    if entry is None:
        return f"Tên miền {h.registered} chưa có trong danh sách nguồn đã phân loại"
    if entry.category == "A":
        return f"Tên miền {h.registered} thuộc nhóm A (cơ quan báo chí, cổng thông tin chính thức): {entry.name}"
    if entry.category == "B":
        return f"Tên miền {h.registered} thuộc nhóm B: {entry.name} ({entry.basis})"
    ref = f"; căn cứ: {entry.source_ref}" if entry.source_ref else ""
    return f"Tên miền {h.registered} nằm trong danh sách cảnh báo (nhóm D): {entry.basis}{ref}"


def _age_part(h: domain_check.Host, today: date) -> tuple[str, int]:
    age = rdap.lookup(h.registered)
    tld = h.suffix.rsplit(".", 1)[-1] if h.suffix else ""
    if age.status == "ok":
        days = (today - age.registered_on).days
        when = _fmt_date(age.registered_on)
        if days < AGE_NEW_DAYS:
            return (f"Tên miền mới đăng ký ngày {when} (chưa tới 6 tháng): tên miền mới là dấu hiệu cần thận trọng",
                    AGE_NEW_PTS)
        if days > AGE_OLD_DAYS:
            return f"Tên miền đã đăng ký từ {when} (hơn 2 năm)", AGE_OLD_PTS
        return f"Tên miền đăng ký ngày {when} (từ 6 tháng đến 2 năm)", 0
    reason = {
        "vn": "IANA không ghi dịch vụ tra cứu WHOIS/RDAP nào cho tên miền .vn",
        "disabled": "đã tắt tra cứu (ENABLE_RDAP=0)",
        "no_rdap": f"đuôi .{tld} không có dịch vụ tra cứu RDAP",
        "not_found": "máy chủ RDAP không có thông tin tên miền này",
        "no_date": "máy chủ RDAP không ghi ngày đăng ký",
    }.get(age.status, f"tra cứu RDAP lỗi: {age.detail}")
    return f"Không tra được ngày đăng ký tên miền ({reason}); tiêu chí tuổi tên miền không tính", 0


def analyze(ctx: AnalysisContext, today: date | None = None) -> SourceResult:
    today = today or date.today()
    h = domain_check.parse_host(ctx.final_url or ctx.url)
    ctx.domain = h.registered
    entry = domain_check.lookup(h)
    group = entry.category if entry else "unknown"
    flags = [] if entry else domain_check.lookalike_flags(h)
    strong = [f for f in flags if f.strong]
    contained = any(f.kind == "brand_contained" for f in flags)
    lock = ("warned_domain" if group == "D" else "ip_address" if any(f.kind == "ip" for f in strong)
            else "impersonation" if strong else None)
    page_ok = ctx.fetch_error is None
    fetch_status = "ok" if page_ok else (ctx.fetch_kind if ctx.fetch_kind in FETCH_KINDS else "unavailable")
    pasted = not page_ok and ctx.sapo_source == PASTED

    reasons = [r for r in [_group_line(h, entry)] if r] + [f.message for f in flags]
    orig = domain_check.parse_host(ctx.url)
    if orig.registered != h.registered:
        reasons.append(f"Link chuyển hướng từ {orig.registered} sang {h.registered}; Lớp 1 chấm tên miền đích")
    if not page_ok:
        reasons.append(f"Không tải được trang: {ctx.fetch_error}")
        if fetch_status == "dead":
            # Link không tồn tại là một phát hiện (10/12): khóa ở THẤP. Tên miền bị cảnh báo / giả dạng vẫn ưu tiên.
            reasons.append(DEAD_LINK_NOTE)
            lock = lock or "dead_link"
        elif pasted:
            reasons.append("Tiêu đề và sapo do người dùng dán sau khi tự mở link (trang chặn tải tự động hoặc tạm không "
                           "đọc được); hệ thống chưa tự xác minh được bài viết nên Lớp 1 chỉ chấm theo tên miền, không xét "
                           "tác giả và ngày đăng")
        elif lock is None and not contained:
            reasons.append("Lớp 1 chỉ cộng điểm nguồn khi tải được bài viết, để link bịa trên tên miền thật không được "
                           "hưởng điểm của tên miền đó")
            return SourceResult(status=LayerStatus.error, reasons=reasons, domain_group=group,
                                fetch_status=fetch_status)

    if lock:
        score, band = LOCKED_SCORE, "canh_bao"
        calc = f"{LOCK_CALC[lock]} → {LOCKED_SCORE} điểm" + (
            "; mức đánh giá tổng bị khóa ở THẤP" if config.SOURCE_LOCK else "")
    elif contained:
        score, band = CONTAINED_SCORE, "canh_bao"
        calc = f"nghi giả dạng (tên miền chứa tên báo) → {CONTAINED_SCORE} điểm"
    else:
        parts = [(f"nhóm {group}" if group != "unknown" else "chưa phân loại", BASE[group])]
        if page_ok:     # nội dung dán: không đọc được trang nên không xét tác giả / ngày đăng (lý do đã ghi ở trên)
            if ctx.author:
                reasons.append(f"Có tên tác giả: {ctx.author}")
                parts.append(("có tác giả", AUTHOR_PTS))
            else:
                reasons.append("Không tìm thấy tên tác giả trên trang")
            if ctx.publish_date:
                reasons.append(f"Có ngày đăng: {_fmt_date(ctx.publish_date)}")
                parts.append(("có ngày đăng", DATE_PTS))
            else:
                reasons.append("Không tìm thấy ngày đăng trên trang")
        if group == "unknown":
            line, pts = _age_part(h, today)
            reasons.append(line)
            if pts:
                parts.append(("tên miền mới" if pts < 0 else "tên miền lâu năm", pts))
            if any(f.kind == "cheap_tld" for f in flags):
                parts.append(("đuôi giá rẻ", CHEAP_TLD_PTS))
        score = max(0, min(100, sum(p for _, p in parts)))
        band = BAND[group]
        calc = (f"{parts[0][1]} ({parts[0][0]})"
                + "".join(f" {'+' if p >= 0 else '−'} {abs(p)} ({name})" for name, p in parts[1:]) + f" = {score}")
    if urlparse(ctx.final_url or ctx.url).scheme == "http":
        reasons.append("Trang dùng http (không mã hóa): chỉ ghi chú, không tính điểm")
    reasons.append(f"Cách tính điểm nguồn (dự thảo): {calc}")
    return SourceResult(status=LayerStatus.scored, score=round(score / 100, 2), band=band, domain_group=group,
                        source_lock_reason=lock, fetch_status=fetch_status, reasons=reasons)
