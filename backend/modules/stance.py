"""Lọc thái độ Lớp 4 (mục 4.1 v4).

Bậc 1 (bắt buộc, đã cài): luật vị trí trong tiêu đề. Từ khóa bác bỏ phải ở ĐẦU tiêu đề, hoặc theo mẫu đuôi
'... là tin đồn thất thiệt', để không bắt nhầm các bài nói chung về luật chống tin giả.
Bậc 2 (thí nghiệm, ENABLE_NLI): mDeBERTa-XNLI trên Top 2-3 bài RSS. Chưa cài - Tuần 3.

Danh sách mẫu dưới đây là đúng danh sách trong v4. Mọi thay đổi phải quyết trên Dev 40 cặp và commit trước
tag v1.0-eval-freeze (ví dụ ứng viên quan sát được trên RSS thật: 'bác tin ...').
"""
import re
import unicodedata

from ..schemas import Stance

REFUTE_PREFIXES = ["bác bỏ", "không có chuyện", "sự thật về", "đính chính"]
REFUTE_SUFFIXES = ["là tin đồn thất thiệt"]

# Bỏ nhãn định dạng đầu tiêu đề ('[Video]', 'Clip:', 'Infographic -') rồi bỏ dấu câu/ngoặc kép đầu dòng.
_TAG = re.compile(r"^\s*(?:\[[^\]]{1,20}\]|\([^)]{1,20}\)|(?:video|clip|infographic|ảnh|podcast|emagazine)\s*[:|\-–—])\s*")
_LEAD = re.compile(r"^[\s\"'“”‘’«»\-–—:|]+")
_PREFIX_RE = re.compile(r"^(?:" + "|".join(map(re.escape, REFUTE_PREFIXES)) + r")(?!\w)")
_SUFFIX_RE = re.compile(r"(?:" + "|".join(map(re.escape, REFUTE_SUFFIXES)) + r")[\s\W]*$")


def rule_v1(title: str) -> Stance | None:
    """Trả về Stance.REFUTE nếu tiêu đề khớp mẫu bác bỏ; None nếu luật không kết luận được (để lớp gọi quyết định
    SUPPORT/NEUTRAL theo độ tương đồng)."""
    t = unicodedata.normalize("NFC", title or "").lower()
    t = _LEAD.sub("", _TAG.sub("", t)).strip()
    if _PREFIX_RE.search(t) or _SUFFIX_RE.search(t):
        return Stance.REFUTE
    return None


def nli(premise: str, hypothesis: str) -> Stance:
    raise NotImplementedError("Bậc 2 mDeBERTa-XNLI: Tuần 3, chỉ bật khi ENABLE_NLI=1")
