"""Lớp 1: bóc tiêu đề, sapo, tác giả, ngày đăng, thân bài từ HTML (06/12). Không gọi mạng.

Thử trafilatura 2.4 trên trang dựng mô phỏng cấu trúc VnExpress, Tuổi Trẻ và một trang lạ: trường `description` của nó đã
là og:description / meta description, tiêu đề đã được cắt đuôi tên báo, ngày đăng lấy từ thẻ meta hoặc dòng ngày trên
trang. Nhưng sapo trên trang KHÔNG nằm trong phần thân bài bóc ra, trang thiếu og:description thì mất sapo, và trang lạ có
thể chỉ có mô tả chung của cả site. Vì vậy sapo đưa cho Lớp 2 lấy theo thứ tự (ghi lại nguồn ở `sapo_source`):
  1. 'the_sapo'   - thẻ sapo trên trang: class/id/data-role/itemprop chứa 'sapo' (mạnh), hoặc 'description', 'lead',
                    'summary'... (yếu); dài 10-150 từ; BẮT BUỘC nằm sau thẻ h1 của bài (h1 khớp tiêu đề nhất, không phải
                    h1 bọc logo) và KHÔNG nằm trong khung ảnh / hộp tin liên quan / thẻ <aside> (06/12: chạy thử thấy chú thích
                    ảnh class 'desc' 20+ từ và hộp tin nổi bật class 'sapo' đặt trước tiêu đề đều bị bóc nhầm làm sapo;
                    ngưỡng độ dài không chặn được vì chú thích ảnh báo Việt thường dài 15-30 từ);
  2. 'mo_ta_meta' - og/meta description, chỉ nhận nếu >= 10 từ, khác tiêu đề và >= 20% cặp âm tiết liền nhau có mặt trong
                    tiêu đề + thân bài (chặn khẩu hiệu chung cả site kiểu "Tin tức 24h cập nhật nhanh nhất");
  3. 'doan_dau'   - đoạn mở đầu thân bài (bỏ dòng dưới 6 từ và dòng chú thích ảnh kiểu "... Ảnh: Tên"; gộp tới khi đủ
                    25 từ, tối đa 80 từ).
Tiền tố tên báo / nơi đưa tin ở đầu sapo ("TTO - ", "(Dân trí) - ", "HÀ NỘI - ") bị bỏ: đó là chữ ký tòa soạn, không phải
cách viết, để Lớp 2 không được cộng điểm chỉ vì một trang chép kiểu ghi "(Dân trí) -".
"""
import logging
import re
from dataclasses import dataclass

from .text_norm import clean_spaces, count_words, nfc, strip_diacritics, tokenize, tone_key

log = logging.getLogger("page_extract")

SAPO_STRONG = ("sapo", "chapeau", "standfirst")
SAPO_WEAK = {"description", "desc", "lead", "summary", "excerpt", "intro"}
SAPO_WEAK_TAGS = {"p", "h2", "h3", "div", "span", "strong", "em", "section", "summary"}
AUTHOR_KEYS = ("author", "tac-gia", "tacgia", "byline")
SKIP_TAGS = {"script", "style", "noscript", "head", "meta", "link", "title", "nav", "footer", "form", "button", "select"}
# Sapo không bao giờ nằm trong các khung này; gợi ý trong class/id của chính thẻ hoặc thẻ cha (so chuỗi con: 'tplCaption')
EXCLUDE_TAGS = {"figure", "figcaption", "caption", "aside", "nav", "footer"}
# Không đưa 'sidebar' vào: cột chính bài VnExpress là div.sidebar-1, chứa luôn p.description (sapo thật).
EXCLUDE_HINTS = ("caption", "photo", "image", "img", "video", "related", "relate", "lienquan", "lien-quan")
CAPTION_LINE_RE = re.compile(r"(?:^|[\s(\[])(?:ảnh|nguồn ảnh|video|clip|đồ họa|đồ hoạ)\s*:|ảnh minh h(?:ọa|oạ)", re.I)
# Cho phép dấu chấm nằm giữa chữ ("VOV.VN - ", "(Chinhphu.vn) - ", chạy thật 07/12 bị sót), vẫn chặn dấu chấm cuối câu.
PREFIX_RE = re.compile(r"^\s*(?:\((?:[^()\n.,;:!?]|\.(?=\S)){1,30}\)"
                       r"|[^\s()\-–—.,;:!?](?:[^()\n.,;:!?\-–—]|\.(?=\S)){0,30}?)\s*[-–—]\s+")
TITLE_SEP_RE = re.compile(r"\s+[-|–—]\s+")
MIN_SAPO_WORDS, MAX_SAPO_WORDS = 10, 150
DESC_MIN_OVERLAP = 0.2
# Thẻ sapo cũng phải nói về bài (chạy thật 07/12: vtcnews.vn có hộp quảng bá 'Thêm VTC News làm nguồn ưu tiên...' bị
# bóc làm sapo). Ngưỡng thấp hơn mô tả meta vì thẻ sapo đã có dấu hiệu cấu trúc mạnh.
SAPO_MIN_OVERLAP = 0.12


@dataclass
class Page:
    title: str | None = None
    sapo: str | None = None
    sapo_source: str | None = None
    author: str | None = None
    date: str | None = None          # YYYY-MM-DD
    text: str = ""
    description: str | None = None   # og/meta description gốc (kể cả khi không được nhận làm sapo)
    site_name: str | None = None     # og:site_name / tên trang, dùng để loại tên trang khỏi ô tác giả


def strip_prefix(s: str) -> str:
    """Bỏ 'TTO - ', '(Dân trí) - ', 'HÀ NỘI - ' ở đầu (tối đa 4 từ, không có dấu câu, phía sau còn >= 5 từ)."""
    m = PREFIX_RE.match(s or "")
    if m and count_words(m.group(0)) <= 4 and count_words(s[m.end():]) >= 5:
        return s[m.end():].strip()
    return (s or "").strip()


def _attrs(el) -> str:
    return " ".join(str(el.get(a) or "") for a in ("class", "id", "data-role", "itemprop", "data-type")).lower().strip()


def _text(el) -> str:
    return clean_spaces(el.text_content() or "")


def _elements(tree):
    for el in tree.iter():
        if isinstance(el.tag, str) and el.tag.lower() not in SKIP_TAGS:
            yield el


def _excluded(el) -> bool:
    """Chú thích ảnh, hộp 'tin liên quan', thanh bên: không bao giờ là sapo của bài."""
    if el.tag.lower() in EXCLUDE_TAGS or any(isinstance(a.tag, str) and a.tag.lower() in EXCLUDE_TAGS
                                             for a in el.iterancestors()):
        return True
    parent = el.getparent()
    return any(h in _attrs(node) for node in (el, parent) if node is not None for h in EXCLUDE_HINTS)


def _title_h1(tree, title: str | None):
    """Thẻ h1 của bài: h1 có ít nhất 3 từ, ưu tiên h1 trùng tiêu đề nhiều nhất (bỏ qua h1 chỉ bọc logo)."""
    cands = [h for h in tree.iter("h1") if count_words(_text(h)) >= 3]
    if not cands:
        return None
    if title:
        ref = set(_bigrams(title))
        return max(cands, key=lambda h: sum(b in ref for b in _bigrams(_text(h))))
    return cands[0]


def find_sapo(tree, title: str | None = None, body: str | None = None) -> str | None:
    """Thẻ sapo trên trang: ưu tiên thẻ 'sapo' (mạnh), sau đó thẻ 'description/lead/...' (yếu). Có h1 của bài thì chỉ
    xét thẻ nằm SAU h1 đó (hộp tin nổi bật phía trên cũng có thể mang class 'sapo' của bài khác)."""
    h1 = _title_h1(tree, title)
    seen_h1 = h1 is None
    weak = None
    for el in _elements(tree):
        if el is h1:
            seen_h1 = True
            continue
        if not seen_h1:
            continue
        a = _attrs(el)
        if not a:
            continue
        strong = any(k in a for k in SAPO_STRONG)
        if not strong and not (el.tag.lower() in SAPO_WEAK_TAGS and SAPO_WEAK & set(re.split(r"[\s_\-]+", a))):
            continue
        if _excluded(el):
            continue
        t = strip_prefix(_text(el))
        if MIN_SAPO_WORDS <= count_words(t) <= MAX_SAPO_WORDS:
            if body and _overlap(t, title, body) < SAPO_MIN_OVERLAP:
                continue          # hộp quảng bá, kêu gọi theo dõi... không nói về bài
            if strong:
                return t
            weak = weak or t
    return weak


def _bigrams(s: str) -> list[str]:
    toks = [tone_key(t) for t in tokenize(s or "")]
    return [f"{a} {b}" for a, b in zip(toks, toks[1:])]


def _overlap(s: str, title: str | None, body: str | None) -> float:
    """Tỉ lệ cặp âm tiết liền nhau của s có mặt trong tiêu đề + 3.000 ký tự đầu thân bài."""
    bg = _bigrams(s)
    ref = set(_bigrams(f"{title or ''} . {(body or '')[:3000]}"))
    return sum(b in ref for b in bg) / len(bg) if bg else 0.0


def description_ok(desc: str | None, title: str | None, body: str | None) -> bool:
    """Mô tả meta chỉ được dùng làm sapo khi đủ dài, khác tiêu đề và thật sự nói về bài này."""
    if not desc or count_words(desc) < MIN_SAPO_WORDS:
        return False
    if clean_spaces(desc).lower() == clean_spaces(title or "").lower():
        return False
    return _overlap(desc, title, body) >= DESC_MIN_OVERLAP


def lead_paragraph(text: str | None, target: int = 25, cap: int = 80) -> str | None:
    out, n = [], 0
    for line in (text or "").split("\n"):
        line = strip_prefix(clean_spaces(line))
        w = count_words(line)
        if w < 6 or CAPTION_LINE_RE.search(line):
            continue
        out.append(line)
        n += w
        if n >= target:
            break
    words = " ".join(out).split()
    if not words:
        return None
    return " ".join(words[:cap]) + ("…" if len(words) > cap else "")


def _clean_title(t: str | None) -> str | None:
    """Dự phòng khi trafilatura không có tiêu đề: cắt đuôi ' - Tên báo' / ' | Tên báo' (phần cuối tối đa 4 từ, không có
    chữ số, để không cắt nhầm tít kiểu 'Việt Nam - Thái Lan: 2-1')."""
    t = clean_spaces(t or "")
    seps = list(TITLE_SEP_RE.finditer(t))
    if seps:
        head, tail = t[:seps[-1].start()], t[seps[-1].end():]
        if count_words(tail) <= 4 and not re.search(r"\d", tail) and count_words(head) >= 3:
            t = head
    return t or None


def _meta(tree, *keys) -> str | None:
    for k in keys:
        for el in tree.iter("meta"):
            if (el.get("property") or el.get("name") or "").lower() == k and el.get("content"):
                return clean_spaces(el.get("content"))
    return None


def _find_author(tree) -> str | None:
    for el in _elements(tree):
        a = _attrs(el)
        if a and any(k in a for k in AUTHOR_KEYS):
            t = _text(el)
            if 2 <= count_words(t) <= 8 and len(t) <= 60 and not re.search(r"\d|@|http", t):
                return t
    return None


AUTHOR_NOT_PERSON = {"pv", "ptv", "btv", "ctv", "ban bien tap", "tin tuc", "admin", "phong vien", "nhom phong vien",
                     "toa soan", "bao dien tu", "ttxvn", "vna"}
# "Theo Đức Khương", "Theo TTXVN": chữ "Theo" là ghi nguồn, không phải một phần tên người
THEO_RE = re.compile(r"^theo\s*(?::\s*|\s+)", re.IGNORECASE)   # "Theo X", "Theo: X", "Theo:X"
# Cụm mở đầu là tên cơ quan, không phải tên người ("Đài Tiếng nói Việt Nam", "Báo điện tử Tiền Phong"). GIỮ DẤU khi so:
# bỏ dấu thì bút danh "Bảo Ngọc", "Bảo Anh" thành "bao ..." và bị xóa nhầm.
ORG_PREFIXES = ("báo ", "đài ", "tạp chí ", "trang tin ", "cổng thông tin ", "kênh ", "công ty ")


def _key(s: str) -> str:
    return re.sub(r"[^a-z0-9]", "", strip_diacritics(s or "").lower())


def clean_author(author: str | None, site_label: str = "", site_name: str | None = None) -> str | None:
    """Chỉ giữ tên người. Chạy thật 07/12: trafilatura trả cả tên báo ('VnExpress', 'TUOI TRE ONLINE; XUÂN MAI',
    'PV; VOV VN', 'BAOMOI COM', 'Công ty Cổ phần...'), nên 20/21 trang được '+5 có tác giả' kể cả khi chỉ có tên báo."""
    label = (site_label or "").replace("-", "").lower()
    # Demo 09/12: tingia.gov.vn ghi tác giả "Thông Tin Xấu Độc Việt Nam" = tên trang, không chứa nhãn tên miền
    site_key = _key(site_name) if site_name else ""
    keep = []
    for part in re.split(r"[;|]", author or ""):
        part = THEO_RE.sub("", clean_spaces(part))
        plain = strip_diacritics(part).lower()
        # Tên miền ngắn (bao.vn, vov.vn): chỉ xóa khi cả cụm chỉ gồm tên đó (+ 'vn', 'online'...), vì so chuỗi con hay
        # nguyên từ đều xóa nhầm "Nguyễn Văn Bảo" (có âm tiết "bao")
        site_hit = label and (label in plain.replace(" ", "") if len(label) >= 4
                              else set(plain.split()) <= {label, "vn", "com", "net", "online", "news"})
        if site_key and _key(part) == site_key:
            continue
        if (not part or site_hit or re.search(r"\b(vn|com|net|online|corp|jsc)\b", plain)
                or nfc(part).lower().startswith(ORG_PREFIXES) or plain in AUTHOR_NOT_PERSON):
            continue
        keep.append(part)
    return "; ".join(keep) or None


def _get(doc, key):
    if doc is None:
        return None
    return doc.get(key) if isinstance(doc, dict) else getattr(doc, key, None)


def extract(html: bytes | str, url: str | None = None) -> Page:
    import trafilatura
    from trafilatura.metadata import extract_metadata

    tree = trafilatura.load_html(html)
    if tree is None:
        raise ValueError("Không đọc được HTML của trang")
    doc = trafilatura.bare_extraction(html, url=url, with_metadata=True, include_comments=False, include_tables=False)
    if doc is None:   # không tìm được thân bài: vẫn lấy siêu dữ liệu
        doc = extract_metadata(tree, default_url=url)
    text = (_get(doc, "text") or "").strip()
    h1 = _title_h1(tree, None)     # h1 đầu tiên có >= 3 từ: bỏ qua h1 chỉ bọc logo
    title = (clean_spaces(_get(doc, "title") or "") or _clean_title(_meta(tree, "og:title"))
             or (_text(h1) if h1 is not None else None) or None)
    desc = clean_spaces(_get(doc, "description") or "") or None

    sapo, src = find_sapo(tree, title, text), "the_sapo"
    if not sapo and description_ok(desc, title, text):
        sapo, src = strip_prefix(desc), "mo_ta_meta"
    if not sapo:
        sapo, src = lead_paragraph(text), "doan_dau"
    if not sapo:
        src = None

    author = clean_spaces(_get(doc, "author") or "") or _meta(tree, "author", "article:author") or _find_author(tree)
    if author and (author.startswith("http") or len(author) > 80):
        author = None
    date = _get(doc, "date")
    site_name = clean_spaces(_get(doc, "sitename") or "") or _meta(tree, "og:site_name", "application-name")
    return Page(title=title, sapo=sapo, sapo_source=src, author=author or None,
                date=str(date)[:10] if date else None, text=text, description=desc, site_name=site_name or None)
