"""Lớp 1: phân tích tên miền, không gọi mạng (06/12).

Tra danh sách (data/domains.csv, cột domain,name,category,basis,source_ref,added_at):
- A: cơ quan báo chí, đài phát thanh - truyền hình, cổng thông tin chính thức của cơ quan nhà nước.
- B: trang tin tổng hợp, trang của tổ chức có danh tính rõ, không phải cơ quan báo chí.
- D: tên miền bị cơ quan chức năng cảnh báo hoặc đã xác định giả dạng. BẮT BUỘC có căn cứ (cột basis), thiếu thì bỏ dòng.
- Dòng bắt đầu bằng '*.' là luật đuôi, vd '*.gov.vn'.

Phát hiện giả dạng tên miền nhóm A chỉ chạy với tên miền CHƯA có trong danh sách. So khớp chính xác luôn đi trước, nên báo
thật có tên gần giống (vtv.vn / vov.vn, tuoitrethudo.vn / tuoitre.vn) phải nằm trong danh sách để không bị báo nhầm.
Chạy thử 06/12 trên 11 báo của feeds.csv: luật "lệch ký tự" bắt được vnexpres.net nhưng KHÔNG bắt được dantri-vn.com
(lệch 3 ký tự), và báo nhầm vtv.vn (lệch 1 ký tự với vov.vn), tuoitrethudo.vn (chứa 'tuoitre'). Vì vậy:
  mạnh (Lớp 1 = 10 điểm và kích hoạt luật khóa nguồn):
    - lệch 1 ký tự với tên từ 6 ký tự, lệch tối đa 2 ký tự với tên từ 10 ký tự (vnexpres, vn-express);
    - trùng tên nhưng khác đuôi, đuôi giả không phải đuôi Việt Nam (dantri.com so với dantri.com.vn). Nếu cả hai đều là
      đuôi Việt Nam (.vn / .com.vn) thì chỉ là cờ yếu: báo hay giữ cả hai, tên miền cũ thường tự chuyển hướng;
    - tên báo nằm ở tên miền con (vnexpress.net.tin-moi.xyz: tên miền thật là tin-moi.xyz);
    - tên báo + phần thêm chung chung (dantri-vn, vnexpress24h, tuoitre-online);
    - chữ Cyrillic/Hy Lạp giả chữ Latin, quy về chữ Latin thì trùng hoặc lệch 1 ký tự với tên báo;
    - link dùng địa chỉ IP thay cho tên miền.
  yếu (chỉ cảnh báo, Lớp 1 = 25 điểm, không khóa): chứa tên báo (từ 5 ký tự) với phần thêm khác (thanhnienviet).
  ghi chú, trừ ít: đuôi giá rẻ hay bị lạm dụng (Spamhaus: đa số tên miền độc hại mới đăng ký ở nhóm giá rẻ, nhưng .com
  vẫn nhiều nhất về số lượng, nên đây chỉ là tín hiệu yếu).
"""
import csv
import ipaddress
import logging
import os
import unicodedata
from dataclasses import dataclass
from functools import lru_cache
from urllib.parse import urlparse

import tldextract

from .. import config

log = logging.getLogger("domain_check")
_EXTRACT = tldextract.TLDExtract(suffix_list_urls=())   # danh sách hậu tố đóng gói sẵn, không gọi mạng

CATEGORIES = ("A", "B", "D")
# Phần ghép thêm "chung chung" (không mang tên riêng nào). Không đưa 'tv', 'plus' vào vì báo thật có thể dùng (VietnamPlus).
GENERIC_PARTS = {"vn", "news", "online", "today", "info", "tintuc", "tinmoi", "hot", "live", "official", "24h",
                 "net", "com", "org"}
CHEAP_TLDS = {"top", "xyz", "click", "buzz", "cfd", "sbs", "bond", "icu", "cyou", "monster", "rest", "lol", "quest",
              "mom", "tk", "ml", "ga", "cf", "gq"}
# Chữ Cyrillic / Hy Lạp trông giống chữ Latin (đủ cho tên miền chữ thường)
CONFUSABLES = str.maketrans({
    "а": "a", "е": "e", "о": "o", "р": "p", "с": "c", "у": "y", "х": "x", "і": "i", "ј": "j", "ѕ": "s", "ԁ": "d",
    "һ": "h", "ӏ": "l", "к": "k", "м": "m", "т": "t", "в": "b", "н": "h", "ո": "n", "ս": "u",
    "α": "a", "ο": "o", "ρ": "p", "ν": "v", "ι": "i", "κ": "k", "τ": "t", "υ": "u", "χ": "x", "ε": "e",
})


@dataclass(frozen=True)
class Host:
    host: str          # tên máy chủ đầy đủ, chữ thường, dạng Unicode
    registered: str    # tên miền đăng ký (dantri.com.vn); địa chỉ IP thì là chính IP
    label: str         # phần tên (dantri)
    suffix: str        # đuôi (com.vn)
    subdomain: str     # phần đứng trước (www, e, hay vnexpress.net trong vnexpress.net.tin-moi.xyz)
    is_ip: bool = False


@dataclass(frozen=True)
class Entry:
    domain: str
    name: str
    category: str
    basis: str
    source_ref: str = ""


@dataclass(frozen=True)
class Flag:
    kind: str          # typo | other_suffix | subdomain | brand_generic | homoglyph | ip | brand_contained | cheap_tld | idn
    strong: bool       # True -> Lớp 1 = 10 điểm và luật khóa nguồn (scoring.py)
    message: str
    target: Entry | None = None


def _unicode_host(host: str) -> str:
    """'xn--vnxpress-...' -> dạng Unicode để soi ký tự giả; nhãn lỗi giữ nguyên."""
    out = []
    for part in host.split("."):
        if part.startswith("xn--"):
            try:
                part = part.encode("ascii").decode("idna")
            except UnicodeError:
                pass
        out.append(part)
    return ".".join(out)


def parse_host(url_or_host: str) -> Host:
    s = (url_or_host or "").strip()
    host = (urlparse(s).hostname if "://" in s else s.split("/")[0].split(":")[0]) or ""
    host = unicodedata.normalize("NFC", _unicode_host(host.lower().rstrip(".")))
    try:
        ipaddress.ip_address(host)
        return Host(host, host, host, "", "", is_ip=True)
    except ValueError:
        pass
    e = _EXTRACT(host)
    if e.domain and e.suffix:
        return Host(host, f"{e.domain}.{e.suffix}", e.domain, e.suffix, e.subdomain)
    return Host(host, host[4:] if host.startswith("www.") else host, e.domain or host, e.suffix or "", e.subdomain or "")


def _ascii(domain: str) -> str:
    try:
        return domain.encode("idna").decode("ascii")
    except UnicodeError:
        return domain


@lru_cache(maxsize=4)
def _load(path: str, mtime: float) -> tuple[dict, list]:
    exact, suffix_rules = {}, []
    if not os.path.exists(path):
        log.warning("Không có %s: mọi tên miền sẽ là 'chưa phân loại'", path)
        return exact, suffix_rules
    with open(path, encoding="utf-8-sig", newline="") as f:
        for i, row in enumerate(csv.DictReader(f), start=2):
            dom = (row.get("domain") or "").strip().lower()
            cat = (row.get("category") or "").strip().upper()
            if not dom or dom.startswith("#"):
                continue
            if cat not in CATEGORIES:
                log.warning("domains.csv dòng %d: nhóm '%s' không hợp lệ (A/B/D), bỏ qua", i, cat)
                continue
            basis = (row.get("basis") or "").strip()
            if cat == "D" and not basis:
                log.warning("domains.csv dòng %d: %s nhóm D thiếu căn cứ (basis), bỏ qua", i, dom)
                continue
            entry = Entry(dom.lstrip("*."), (row.get("name") or "").strip() or dom, cat, basis,
                          (row.get("source_ref") or "").strip())
            if dom.startswith("*."):
                suffix_rules.append(entry)
            else:
                exact[_ascii(dom[4:] if dom.startswith("www.") else dom)] = entry
    return exact, suffix_rules


def domain_list(path: str | None = None) -> tuple[dict, list]:
    path = path or config.DOMAINS_CSV
    return _load(path, os.path.getmtime(path) if os.path.exists(path) else 0.0)


def lookup(h: Host, path: str | None = None) -> Entry | None:
    """Khớp chính xác tên miền đăng ký (hoặc đúng tên máy chủ), rồi mới tới luật đuôi (*.gov.vn)."""
    if h.is_ip:
        return None
    exact, suffix_rules = domain_list(path)
    for key in (_ascii(h.registered), _ascii(h.host[4:] if h.host.startswith("www.") else h.host)):
        if key in exact:
            return exact[key]
    for rule in suffix_rules:
        if h.host == rule.domain or h.host.endswith("." + rule.domain):
            return rule
    return None


def brands(path: str | None = None) -> list[tuple[str, str, Entry]]:
    """(phần tên, đuôi, dòng) của các tên miền nhóm A, dùng làm mốc phát hiện giả dạng."""
    exact, _ = domain_list(path)
    out = []
    for dom, entry in exact.items():
        if entry.category == "A":
            p = parse_host(dom)
            out.append((p.label, p.suffix, entry))
    return out


def levenshtein(a: str, b: str) -> int:
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        prev = cur
    return prev[-1]


def _typo_limit(n: int) -> int:
    return 2 if n >= 10 else 1 if n >= 6 else 0


def _skeleton(label: str) -> str:
    d = unicodedata.normalize("NFD", label.translate(CONFUSABLES))
    return "".join(c for c in d if not unicodedata.combining(c)).replace("đ", "d")


def _is_vn(suffix: str) -> bool:
    return suffix == "vn" or suffix.endswith(".vn")


def _who(e: Entry) -> str:
    return f"{e.domain} ({e.name})" if e.name and e.name != e.domain else e.domain


def lookalike_flags(h: Host, path: str | None = None) -> list[Flag]:
    """Chỉ gọi cho tên miền KHÔNG có trong danh sách. Trả cờ mạnh trước, mỗi loại tối đa 1 cờ."""
    if h.is_ip:
        return [Flag("ip", True, "Đường link dùng địa chỉ IP thay cho tên miền: báo chí không đăng bài theo cách này, "
                                 "đây là dấu hiệu lừa đảo thường gặp")]
    flags: list[Flag] = []
    label, plain = h.label, h.label.replace("-", "")
    non_ascii = any(ord(c) > 127 for c in label)
    sub_parts = set(h.subdomain.split(".")) if h.subdomain else set()
    for b_label, b_suffix, entry in brands(path):
        if label == b_label and h.suffix != b_suffix:
            if _is_vn(h.suffix) and _is_vn(b_suffix):
                # Báo Việt Nam hay giữ cả .vn lẫn .com.vn (tên miền cũ thường tự chuyển hướng): chưa đủ để kết luận giả dạng
                flags.append(Flag("other_suffix", False, f"Lưu ý: tên miền trùng tên với {_who(entry)} nhưng khác đuôi "
                                  f"(.{h.suffix} thay vì .{b_suffix}); một số báo giữ cả hai đuôi, hãy kiểm tra", entry))
            else:
                flags.append(Flag("other_suffix", True, f"Cảnh báo: tên miền trùng tên với {_who(entry)} nhưng khác "
                                  f"đuôi (.{h.suffix} thay vì .{b_suffix}), dấu hiệu giả dạng", entry))
        elif non_ascii and (sk := _skeleton(label)) != label and (
                sk == b_label or (_typo_limit(len(b_label)) and levenshtein(sk, b_label) <= 1)):
            flags.append(Flag("homoglyph", True, f"Cảnh báo: tên miền dùng ký tự trông giống chữ Latin (hoặc chữ có dấu) "
                              f"để nhái {_who(entry)}", entry))
        elif (lim := _typo_limit(len(b_label))) and 0 < levenshtein(label, b_label) <= lim:
            flags.append(Flag("typo", True, f"Cảnh báo: tên miền {h.registered} gần giống {_who(entry)}, chỉ lệch "
                              f"{levenshtein(label, b_label)} ký tự, dấu hiệu giả dạng", entry))
        elif b_label in sub_parts and len(b_label) >= 3:
            flags.append(Flag("subdomain", True, f"Cảnh báo: tên báo '{b_label}' chỉ nằm ở phần tên miền con; tên miền "
                              f"thật của trang là {h.registered}, không phải {entry.domain}", entry))
        elif len(b_label) >= 5 and b_label in plain and plain != b_label:
            rest = plain.replace(b_label, "", 1)
            if rest in GENERIC_PARTS or rest.isdigit():
                flags.append(Flag("brand_generic", True, f"Cảnh báo: tên miền ghép tên {_who(entry)} với phần chung "
                                  f"chung '{rest}', kiểu đặt tên hay gặp ở trang giả dạng báo", entry))
            else:
                flags.append(Flag("brand_contained", False, f"Lưu ý: tên miền chứa tên '{b_label}' nhưng không phải "
                                  f"{_who(entry)}; hãy kiểm tra đây có đúng là trang của báo đó không", entry))
    if non_ascii and not any(f.kind == "homoglyph" for f in flags):
        flags.append(Flag("idn", False, "Lưu ý: tên miền có ký tự ngoài bảng chữ Latin cơ bản (dạng xn--)"))
    tld = h.suffix.rsplit(".", 1)[-1] if h.suffix else ""
    if tld in CHEAP_TLDS:
        flags.append(Flag("cheap_tld", False, f"Đuôi .{tld} là đuôi giá rẻ hay bị lạm dụng (tín hiệu yếu, chỉ trừ ít điểm)"))
    seen, out = set(), []
    for f in sorted(flags, key=lambda f: not f.strong):
        if f.kind not in seen:
            seen.add(f.kind)
            out.append(f)
    return out
