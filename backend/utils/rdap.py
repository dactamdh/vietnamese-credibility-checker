"""Tra ngày đăng ký tên miền qua RDAP (06/12), thay cho python-whois.

Vì sao không dùng python-whois:
- .vn: IANA không ghi máy chủ WHOIS hay RDAP nào cho .vn. python-whois 0.9.6 không có mục riêng cho .vn nên đi hỏi IANA
  và nhận về rỗng: tuổi tên miền .vn không tra tự động được. Lớp 1 ghi rõ lý do và cho 0 điểm ở tiêu chí này.
- Tham số timeout của python-whois không áp cho bước hỏi IANA (đặt cứng 10 giây trong mã thư viện).
- Đuôi quốc tế: từ 28/01/2025 RDAP là nguồn chính thức cho tên miền gTLD (ICANN); nhiều registry đã tắt WHOIS cổng 43.

Cách làm: tệp bootstrap của IANA (BOOTSTRAP_URL) cho biết máy chủ RDAP của từng đuôi; tải 1 lần, lưu
config.RDAP_DIR/rdap_dns.json, làm mới sau 30 ngày. Kết quả tra lưu config.RDAP_DIR/rdap_cache.json 30 ngày (lỗi mạng
không lưu, lần sau tra lại). Chạy trước danh sách URL demo (python -m backend.check_urls) để hôm họp không phải chờ mạng.
"""
import json
import logging
import os
import threading
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone

import requests

from .. import config

log = logging.getLogger("rdap")
BOOTSTRAP_URL = "https://data.iana.org/rdap/dns.json"
TIMEOUT = (3, 4)            # (kết nối, đọc) giây
CACHE_DAYS = 30
USER_AGENT = "Mozilla/5.0 (compatible; VNCredibilityResearchBot/0.2; graduation project, USSH)"
_lock = threading.Lock()
_services: dict[str, str] | None = None


@dataclass(frozen=True)
class Age:
    registered_on: date | None
    status: str          # ok | vn | no_rdap | not_found | no_date | error | disabled
    detail: str = ""


def _get_json(url: str) -> dict:
    """Điểm gọi mạng duy nhất của module (kiểm thử thay hàm này)."""
    r = requests.get(url, timeout=TIMEOUT,
                     headers={"Accept": "application/rdap+json, application/json", "User-Agent": USER_AGENT})
    if r.status_code == 404:
        raise LookupError("404")
    r.raise_for_status()
    return r.json()


def _path(name: str) -> str:
    os.makedirs(config.RDAP_DIR, exist_ok=True)
    return os.path.join(config.RDAP_DIR, name)


def _fresh(path: str, days: int = CACHE_DAYS) -> bool:
    return os.path.exists(path) and (datetime.now().timestamp() - os.path.getmtime(path)) < days * 86400


def _bootstrap() -> dict[str, str]:
    """{đuôi: địa chỉ gốc RDAP} từ tệp bootstrap của IANA."""
    global _services
    if _services is not None:
        return _services
    path = _path("rdap_dns.json")
    if _fresh(path):
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    else:
        data = _get_json(BOOTSTRAP_URL)
        try:
            with open(path, "w", encoding="utf-8") as f:
                json.dump(data, f)
        except OSError as e:
            log.warning("Không lưu được %s: %s", path, e)
    out = {}
    for tlds, urls in data.get("services", []):
        base = next((u for u in urls if u.startswith("https://")), urls[0] if urls else None)
        for t in tlds:
            if base:
                out[t.lower()] = base
    _services = out
    return out


def _cache_load() -> dict:
    try:
        with open(_path("rdap_cache.json"), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def _cache_get(domain: str) -> Age | None:
    item = _cache_load().get(domain)
    if not item:
        return None
    checked = datetime.fromisoformat(item["checked_at"])
    if datetime.now(timezone.utc) - checked > timedelta(days=CACHE_DAYS):
        return None
    d = item.get("registered_on")
    return Age(date.fromisoformat(d) if d else None, item["status"], "bộ nhớ đệm")


def _cache_put(domain: str, age: Age) -> None:
    with _lock:
        cache = _cache_load()
        cache[domain] = {"registered_on": age.registered_on.isoformat() if age.registered_on else None,
                         "status": age.status, "checked_at": datetime.now(timezone.utc).isoformat()}
        try:
            with open(_path("rdap_cache.json"), "w", encoding="utf-8") as f:
                json.dump(cache, f, ensure_ascii=False, indent=0)
        except OSError as e:
            log.warning("Không lưu được bộ nhớ đệm RDAP: %s", e)


def registration_date(data: dict) -> date | None:
    for ev in data.get("events", []) or []:
        if str(ev.get("eventAction", "")).lower() == "registration" and ev.get("eventDate"):
            try:
                return date.fromisoformat(str(ev["eventDate"])[:10])
            except ValueError:
                return None
    return None


def lookup(registered: str) -> Age:
    """Ngày đăng ký của tên miền đăng ký (vd 'tin-moi.xyz'). Không bao giờ ném lỗi."""
    registered = (registered or "").lower().strip(".")
    tld = registered.rsplit(".", 1)[-1]
    if tld == "vn":
        return Age(None, "vn")
    if not config.ENABLE_RDAP:
        return Age(None, "disabled")
    cached = _cache_get(registered)
    if cached:
        return cached
    try:
        base = _bootstrap().get(tld)
    except Exception as e:  # noqa: BLE001 - mạng lỗi thì bỏ tiêu chí tuổi, không làm hỏng Lớp 1
        return Age(None, "error", f"không tải được danh sách máy chủ RDAP ({type(e).__name__})")
    if not base:
        return Age(None, "no_rdap")
    try:
        data = _get_json(base.rstrip("/") + "/domain/" + registered)
    except LookupError:
        age = Age(None, "not_found")
    except Exception as e:  # noqa: BLE001
        return Age(None, "error", type(e).__name__)
    else:
        d = registration_date(data)
        age = Age(d, "ok" if d else "no_date")
    _cache_put(registered, age)
    return age
