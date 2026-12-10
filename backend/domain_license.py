
import argparse
import csv
import re
import sys
from dataclasses import dataclass
from datetime import date

from .modules import source
from .utils import domain_check
from .utils.text_norm import clean_spaces, strip_diacritics

LICENSE_RE = re.compile(r"giấy phép|giay phep|gpxb|/gp-", re.I)
SNIPPET_CHARS = 220


@dataclass
class Suggestion:
    domain: str
    group: str          # 'A' | 'A?' | 'B' | 'MXH' | '?' | 'đã có' | 'bỏ qua' | 'lỗi'
    evidence: str       # câu giấy phép tìm thấy, hoặc lý do không tìm được
    name: str = ""


def classify(snippet: str) -> str:
    """Gợi ý nhóm từ câu giấy phép. So trên chữ bỏ dấu, viết thường."""
    t = strip_diacritics(snippet).lower()
    # Mạng xã hội trước tiên: giấy phép mạng xã hội cũng mang ký hiệu /GP-BTTTT (vd "Giấy phép thiết lập mạng xã hội
    # số 363/GP-BTTTT"), xét A trước sẽ gợi ý nhầm diễn đàn thành báo chí.
    if "mang xa hoi" in t:
        return "MXH"
    if "thong tin dien tu tong hop" in t or re.search(r"gp-(ttdt|stttt|tttt)", t):
        return "B"
    if "tap chi" in t:
        return "A?"
    # Nhóm A cần CHỮ nói rõ là báo chí; chỉ có ký hiệu /GP-BTTTT thì chưa đủ (còn dùng cho mạng xã hội, trò chơi...)
    if re.search(r"bao dien tu|bao chi|hoat dong bao", t):
        return "A"
    return "?"


def find_license(html: bytes | str) -> str | None:
    """Câu có chữ 'giấy phép' gần cuối trang nhất (chân trang), cắt gọn SNIPPET_CHARS ký tự."""
    import trafilatura   # load_html tự dò bảng mã (trang thiếu khai báo charset vẫn đọc đúng tiếng Việt)
    tree = trafilatura.load_html(html)
    if tree is None:
        return None
    for bad in tree.xpath("//script|//style|//noscript"):
        bad.drop_tree()
    text = clean_spaces(tree.text_content())
    hits = list(LICENSE_RE.finditer(text))
    if not hits:
        return None
    m = hits[-1]
    start = max(0, m.start() - 40)
    return text[start:start + SNIPPET_CHARS].strip()


def suggest(domain: str) -> Suggestion:
    h = domain_check.parse_host(domain)
    entry = domain_check.lookup(h)
    if entry:
        return Suggestion(h.registered, "đã có", f"đã nằm trong domains.csv, nhóm {entry.category}", entry.name)
    strong = [f for f in domain_check.lookalike_flags(h) if f.strong]
    if strong:   # IP / giả dạng báo: không tải trang của tên miền đáng ngờ, không đưa vào bản nháp
        return Suggestion(h.registered, "bỏ qua", strong[0].message)
    try:
        raw = source._download_with_deadline(f"https://{h.registered}/")
        source._check_response(raw)
    except source.FetchError as e:
        return Suggestion(h.registered, "lỗi", f"không tải được trang chủ: {e}")
    snippet = find_license(raw.content)
    if not snippet:
        return Suggestion(h.registered, "?", "không thấy dòng giấy phép trên trang chủ: tự mở trang để xem")
    return Suggestion(h.registered, classify(snippet), snippet)


def domains_from_results(path: str) -> list[str]:
    """Tên miền 'chưa phân loại' trong file kết quả của check_urls --save (dòng 'Tên miền : x · chưa phân loại')."""
    out = []
    with open(path, encoding="utf-8-sig") as f:
        for line in f:
            m = re.search(r"Tên miền\s*:\s*(\S+)\s*·\s*chưa phân loại", line)
            if m and m.group(1) not in out:
                out.append(m.group(1))
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("domains", nargs="*")
    ap.add_argument("--file", help="tệp ứng viên: mỗi dòng 1 tên miền, link trang chủ hoặc link bài (dòng # là ghi chú)")
    ap.add_argument("--from-results", help="file kết quả của check_urls --save: lấy các tên miền chưa phân loại")
    ap.add_argument("--save", help="ghi bản nháp CSV (UTF-8) để người duyệt, KHÔNG ghi đè domains.csv")
    a = ap.parse_args(argv)
    try:
        sys.stdout.reconfigure(errors="replace")
    except (AttributeError, ValueError):
        pass
    domains = list(a.domains)
    if a.file:
        with open(a.file, encoding="utf-8-sig") as f:
            domains += [ln.strip() for ln in f if ln.strip() and not ln.startswith("#")]
    if a.from_results:
        domains += domains_from_results(a.from_results)
    if not domains:
        ap.error("cần ít nhất 1 tên miền, --file hoặc --from-results")
    rows = []
    # Mỗi dòng có thể là tên miền, link trang chủ hay link bài bất kỳ: quy về tên miền gốc rồi mới bỏ trùng
    hosts = (domain_check.parse_host(x) for x in domains)
    for d in dict.fromkeys(h.registered for h in hosts if h.host):
        s = suggest(d)
        print(f"{s.domain:28} gợi ý: {s.group:6} | {s.evidence}")
        rows.append(s)
    if a.save:
        today = date.today().isoformat()
        with open(a.save, "w", encoding="utf-8-sig", newline="") as f:
            w = csv.writer(f)
            w.writerow(["domain", "name", "category", "basis", "source_ref", "added_at", "goi_y", "bang_chung"])
            for s in rows:
                if s.group in ("đã có", "bỏ qua"):
                    continue
                cat = s.group if s.group in ("A", "B") else ""
                w.writerow([s.domain, s.name, cat, "", "", today, s.group, s.evidence])
        print(f"\nĐã ghi bản nháp {a.save}: mở từng trang chủ để đối chiếu, điền name/basis/source_ref, rồi mới chép "
              "các dòng đã duyệt (6 cột đầu) vào backend/data/domains.csv")
    return 0


if __name__ == "__main__":
    sys.exit(main())
