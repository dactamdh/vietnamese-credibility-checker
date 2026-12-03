"""Chuẩn hóa văn bản tiếng Việt và khớp key_entities (mục 4.2 v4, 5 quy tắc).

1. NFC + đồng nhất kiểu đặt dấu thanh cũ/mới ('hòa' == 'hoà'): mỗi âm tiết được quy về "khóa" = chữ không dấu
   thanh (giữ â, ă, ê, ô, ơ, ư, đ) + mã thanh ở cuối, nên vị trí đặt dấu không còn ảnh hưởng.
2. Khớp theo ranh giới từ: so khớp trên chuỗi token (tách bằng \\w+), không bao giờ khớp chuỗi con thô.
3. Thực thể 1 âm tiết giữ nguyên dấu: 'Nga' không khớp 'ngã tư', 'Đức' không khớp 'nước đục'. Chỉ bỏ dấu khi
   thực thể >= 2 âm tiết hoặc đầu vào hoàn toàn không dấu. Luật riêng đ -> d.
4. Cú pháp CSV: ';' = VÀ giữa các nhóm bắt buộc, '|' = HOẶC giữa các alias. Số liệu có đơn vị quy về số:
   '1,5 triệu' = '1.5 triệu' = '1,5tr' = '1.500.000' -> 1500000; '500k' = '500 nghìn' -> 500000; '2 tỷ' -> 2000000000.
   Quy ước: dấu chấm + đúng 3 chữ số là phân nhóm nghìn; dấu phẩy là thập phân ('1,500' hiểu là 1.5).
5. Override chỉ khi MỌI nhóm khớp. Chuỗi key_entities rỗng -> KHÔNG khớp (an toàn: claim chưa biên mục thực thể
   thì không được kích hoạt override chỉ nhờ cosine).

Lưu ý quy tắc 3: tách token không biết "cụm từ", nên 'Mỹ' vẫn khớp token 'mỹ' trong 'mỹ phẩm'. Muốn chặn trường hợp
này, biên mục alias dài hơn ('nước mỹ|hoa kỳ|mỹ') hoặc thêm nhóm VÀ thứ hai. Đây là giới hạn đã biết của cách làm
không dùng NER, ghi vào phân tích lỗi.
"""
import re
import unicodedata
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation

# Dấu thanh (combining) -> mã thanh. Dấu mũ/trăng/móc (â ă ơ ư ê ô) KHÔNG nằm ở đây nên được giữ lại.
TONE_MARKS = {"́": "1", "̀": "2", "̉": "3", "̃": "4", "̣": "5"}
TOKEN_RE = re.compile(r"\d+(?:\.\d+)?|\w+")
# Một "từ" phải chứa ít nhất 1 chữ cái hoặc chữ số: emoji đứng riêng (🔥 ❌), "...", "-" không được tính,
# để không lách được mốc 5 / 15 từ bằng biểu tượng. Frontend (App.jsx countWords) dùng đúng quy tắc này.
WORD_RE = re.compile(r"\S*[^\W_]\S*")

_UNITS = {"tỷ": 10**9, "tỉ": 10**9, "ty": 10**9, "ti": 10**9, "triệu": 10**6, "trieu": 10**6, "tr": 10**6,
          "nghìn": 10**3, "ngàn": 10**3, "nghin": 10**3, "ngan": 10**3, "k": 10**3}
_CURRENCY = ("đồng", "đ", "vnđ", "vnd", "dong")   # dính liền số ('1.500.000đ') -> tách ra, giữ nguyên chữ
_NEEDS_CURRENCY = {"ti"}   # 'ti' trùng 'ti vi': '2 ti vi' là 2 cái TV, chỉ nhận '2 ti đồng' 
# Phần nguyên: '1.500.000' (dấu chấm + đúng 3 chữ số = phân nhóm nghìn) hoặc '1500'.
# Phần thập phân: ',5' luôn là thập phân; '.5' là thập phân khi KHÔNG phải nhóm 3 chữ số ('1.5 triệu' = 1,5 triệu).
_NUM_RE = re.compile(
    r"(?<![\w.,])(\d{1,3}(?:\.\d{3})+(?!\d)|\d+)(?:[.,](\d+))?(?![.,]\d)(?:\s*("
    + "|".join(sorted(_UNITS, key=len, reverse=True)) + r"))?(?:\s*(" + "|".join(sorted(_CURRENCY, key=len, reverse=True))
    + r"))?(?!\w)",
    re.IGNORECASE,
)


def nfc(s: str | None) -> str:
    return unicodedata.normalize("NFC", s or "")


def clean_spaces(s: str) -> str:
    return re.sub(r"\s+", " ", nfc(s)).strip()


def count_words(s: str) -> int:
    return len(WORD_RE.findall(s or ""))


def strip_diacritics(s: str) -> str:
    d = unicodedata.normalize("NFD", s)
    d = "".join(c for c in d if not unicodedata.combining(c))
    return unicodedata.normalize("NFC", d.replace("đ", "d").replace("Đ", "D"))


def tone_key(token: str) -> str:
    """'hòa' và 'hoà' -> 'hoa2'; 'mỹ' -> 'my4'; 'đức' -> 'đưc1'."""
    out, tone = [], ""
    for c in unicodedata.normalize("NFD", token):
        if c in TONE_MARKS:
            tone = TONE_MARKS[c]
        else:
            out.append(c)
    return unicodedata.normalize("NFC", "".join(out)) + tone


def _fmt_number(x: Decimal) -> str:
    if x == x.to_integral_value():
        return str(int(x))
    return format(x.normalize(), "f")


def normalize_numbers(s: str) -> str:
    def repl(m):
        int_part, dec_part, unit, cur = m.group(1), m.group(2), m.group(3), m.group(4)
        if unit and unit.lower() in _NEEDS_CURRENCY and not cur:
            return m.group(0)
        try:
            x = Decimal(int_part.replace(".", "") + ("." + dec_part if dec_part else ""))
        except InvalidOperation:
            return m.group(0)
        if unit:
            x *= _UNITS[unit.lower()]
        return _fmt_number(x) + (" " + cur if cur else "")
    return _NUM_RE.sub(repl, s)


def tokenize(s: str) -> list[str]:
    return TOKEN_RE.findall(normalize_numbers(nfc(s)).lower())


def is_unaccented(s: str) -> bool:
    letters = "".join(ch for ch in nfc(s).lower() if ch.isalpha())
    return bool(letters) and strip_diacritics(letters) == letters


@dataclass(frozen=True)
class PreparedText:
    keyed: str      # " tok1 tok2 ... " dạng khóa có dấu thanh
    stripped: str   # " tok1 tok2 ... " dạng bỏ hết dấu + đ->d
    unaccented: bool


def prepare(text: str) -> PreparedText:
    toks = tokenize(text)
    return PreparedText(" " + " ".join(tone_key(t) for t in toks) + " ",
                        " " + " ".join(strip_diacritics(t) for t in toks) + " ",
                        is_unaccented(text))


def match_alias(alias: str, prepared: PreparedText) -> bool:
    toks = tokenize(alias)
    if not toks:
        return False
    if prepared.unaccented or len(toks) >= 2:
        needle, hay = " " + " ".join(strip_diacritics(t) for t in toks) + " ", prepared.stripped
    else:
        needle, hay = " " + tone_key(toks[0]) + " ", prepared.keyed
    return needle in hay


def parse_key_entities(spec: str | None) -> list[list[str]]:
    groups = []
    for g in (spec or "").split(";"):
        aliases = [a.strip() for a in g.split("|") if a.strip()]
        if aliases:
            groups.append(aliases)
    return groups


@dataclass(frozen=True)
class EntityMatch:
    all_matched: bool
    groups: list[tuple[list[str], str | None]]   # (các alias của nhóm, alias khớp hoặc None)

    def matched_list(self) -> list[str]:
        return [m for _, m in self.groups if m]


def match_key_entities(spec: str | None, text: str | PreparedText) -> EntityMatch:
    prepared = text if isinstance(text, PreparedText) else prepare(text)
    groups = parse_key_entities(spec)
    if not groups:
        return EntityMatch(False, [])
    res = []
    for aliases in groups:
        hit = next((a for a in aliases if match_alias(a, prepared)), None)
        res.append((aliases, hit))
    return EntityMatch(all(h is not None for _, h in res), res)


# ---------------- Căn chỉnh văn bản với bài gốc (nguyên mẫu cho provenance_match, Tuần 4) ----------------
@dataclass(frozen=True)
class Alignment:
    coverage: float            # tỉ lệ token của bài gốc (title + sapo) tìm thấy, đúng thứ tự, trong văn bản đầu vào
    longest_block: int         # đoạn trùng liên tục dài nhất (token) - chặn trường hợp trùng rải rác từ phổ biến
    identical: bool            # True chỉ khi KHÔNG có token nào khác trong vùng khớp (1 chữ 'không' cũng tính là khác)
    diffs: list[tuple[str, str, str]]   # (loại, đoạn bài gốc, đoạn đầu vào): replace / delete / insert


def align_reference(reference: str, text: str, pad: int = 10) -> Alignment:
    """Căn chỉnh theo token (âm tiết) bằng difflib, autojunk=False để không bỏ qua từ phổ biến như 'và', 'của'.

    Khác độ phủ n-gram: 1 chỗ sửa chỉ làm mất 1 token (giảm 1/N) thay vì vỡ n cụm (giảm n/N), nên ngưỡng có thể đặt
    cao mà vẫn giữ được các bản 'chép rồi sửa 1-2 chữ' để tô diff. Ngưỡng coverage/longest_block chốt ở Tuần 4 trên
    cặp tạo từ rss_archive (bản sửa giả lập vs bài báo khác viết lại cùng sự kiện), không dùng Tập 3.

    - So khớp trên tone_key để 'hòa'/'hoà' không thành diff giả; diff vẫn in token gốc.
    - 2 pha: (1) đoạn trùng dài nhất làm mỏ neo -> ước lượng vị trí bài gốc trong văn bản; (2) chỉ căn chỉnh trong cửa
      sổ [vị trí dự kiến - pad, vị trí dự kiến + len + pad], để từ phổ biến ở đoạn mở đầu không bị hút vào làm phồng
      coverage và làm nhiễu diff.
    - Sửa ở đúng mép bài gốc (token đầu/cuối): lấy đúng số token tương ứng sát mép vùng khớp làm vế thay thế.
      Giới hạn đã biết: ở mép không phân biệt được 'thay thế' với 'xóa' + văn bản lạ đứng cạnh.
    """
    from difflib import SequenceMatcher
    a, b = tokenize(reference), tokenize(text)
    if not a or not b:
        return Alignment(0.0, 0, False, [])
    ka, kb = [tone_key(t) for t in a], [tone_key(t) for t in b]
    anchor = SequenceMatcher(None, ka, kb, autojunk=False).find_longest_match(0, len(ka), 0, len(kb))
    if anchor.size == 0:
        return Alignment(0.0, 0, False, [])
    exp_start = anchor.b - anchor.a
    w0, w1 = max(0, exp_start - pad), min(len(kb), exp_start + len(ka) + pad)
    bw, kbw = b[w0:w1], kb[w0:w1]
    sm = SequenceMatcher(None, ka, kbw, autojunk=False)
    blocks = [m for m in sm.get_matching_blocks() if m.size]
    matched = sum(m.size for m in blocks)
    b_lo, b_hi = blocks[0].b, blocks[-1].b + blocks[-1].size
    diffs = []
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag == "equal":
            continue
        if j2 <= b_lo and i2 <= blocks[0].a:            # phần trước vùng khớp
            if i1 == i2:
                continue                                # chỉ là văn bản dẫn trước bài gốc
            k = i2 - i1
            side = bw[max(b_lo - k, 0):b_lo]
            diffs.append(("replace" if side else "delete", " ".join(a[i1:i2]), " ".join(side)))
        elif j1 >= b_hi and i1 >= blocks[-1].a + blocks[-1].size:   # phần sau vùng khớp
            if i1 == i2:
                continue
            k = i2 - i1
            side = bw[b_hi:b_hi + k]
            diffs.append(("replace" if side else "delete", " ".join(a[i1:i2]), " ".join(side)))
        else:
            diffs.append((tag, " ".join(a[i1:i2]), " ".join(bw[j1:j2])))
    return Alignment(round(matched / len(a), 3), max(m.size for m in blocks), matched == len(a) and not diffs, diffs)
