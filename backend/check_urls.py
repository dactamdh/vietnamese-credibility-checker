"""Chạy thử nhiều URL qua đúng luồng của API (Lớp 1 + Lớp 2 thật), in kết quả từng link và bảng tổng kết (06/12).

Chạy từ thư mục gốc repo, đã bật .venv:
    python -m backend.check_urls https://vnexpress.net/... https://tuoitre.vn/...
    python -m backend.check_urls --file backend/data/urls_thu.txt --save backend/data/ketqua_url.txt
Tệp URL: mỗi dòng 1 link; dòng bắt đầu bằng '#' là ghi chú, được in ra làm tiêu đề nhóm.
--save ghi file UTF-8 (đừng dùng '| Out-File' trên Windows: lỗi mã hóa tiếng Việt).
Lần chạy đầu cũng làm đầy bộ nhớ đệm RDAP (tuổi tên miền), nên hôm demo không phải chờ tra cứu.
"""
import argparse
import sys
from collections import Counter

from . import config, pipeline
from .schemas import AnalyzeRequest, LayerStatus

SAPO_VI = {"the_sapo": "thẻ sapo", "mo_ta_meta": "mô tả meta", "doan_dau": "đoạn đầu bài", None: "không có"}
GROUP_VI = {"A": "nhóm A", "B": "nhóm B", "D": "nhóm D", "unknown": "chưa phân loại", None: "?"}
LEVEL_VI = {"HIGH": "Cao", "MEDIUM": "Trung bình", "LOW": "Thấp", "INSUFFICIENT_EVIDENCE": "Chưa đủ bằng chứng"}
# Kết quả tải trang (10/12, modules/source.py): để đếm riêng link không tồn tại với trang chặn tải tự động
FETCH_VI = {"dead": "link không tồn tại", "blocked": "trang chặn tải tự động", "unavailable": "lỗi tạm thời / tệp PDF",
            "unsafe": "địa chỉ bị từ chối", "not_article": "không phải bài viết (ảnh, video...)"}


def _cut(s: str | None, n: int = 120) -> str:
    s = (s or "").strip()
    return s if len(s) <= n else s[: n - 1] + "…"


def _layer(layer) -> str:
    if layer.status != LayerStatus.scored:
        return f"{layer.status.value} · {layer.reasons[0] if layer.reasons else ''}"
    return f"{round(layer.score * 100)}/100 ({layer.band or '-'})"


def check(urls: list[str], say=print) -> Counter:
    config.MOCK_MODE = False
    st: Counter = Counter()
    times: list[int] = []
    n = 0
    for item in urls:
        if item.startswith("#"):
            say("")
            say(item)
            continue
        n += 1
        say(f"\n[{n}] {item}")
        try:
            req = AnalyzeRequest(input_type="url", url=item)
        except ValueError as e:
            msg = e.errors()[0]["msg"] if hasattr(e, "errors") else str(e)
            say(f"    Bị từ chối ngay ở đầu vào: {msg.removeprefix('Value error, ')}")
            st["tu_choi"] += 1
            continue
        r = pipeline.run(req)
        l1, l2, m, o = r.layers.source, r.layers.language, r.extracted_metadata, r.overall
        loaded = bool(m and (m.title or m.word_count))
        times.append(r.timing_ms.fetch_ms)
        st["tai_duoc" if loaded else "khong_tai"] += 1
        if l1.fetch_status in FETCH_VI:
            st[f"trang_{l1.fetch_status}"] += 1
        st[f"nhom_{l1.domain_group or '?'}"] += 1
        if l1.source_lock_reason:
            st["khoa_nguon"] += 1
        st[f"muc_{o.trust_level.value}"] += 1
        say(f"    Tên miền : {m.domain if m else '?'} · {GROUP_VI[l1.domain_group]} · tải {r.timing_ms.fetch_ms} ms"
            + (f" · chuyển hướng tới {m.final_url}" if m and m.final_url else ""))
        if loaded:
            st[f"sapo_{m.sapo_source}"] += 1
            st["co_tac_gia"] += bool(m.author)
            st["co_ngay"] += bool(m.publish_date)
            say(f"    Tiêu đề  : {_cut(m.title)}")
            say(f"    Sapo     : [{SAPO_VI.get(m.sapo_source, m.sapo_source)}] {_cut(m.sapo)}")
            say(f"    Tác giả  : {m.author or '—'} · Ngày đăng: {m.publish_date or '—'} · {m.word_count or 0} từ")
        say(f"    Lớp 1    : {_layer(l1)}")
        for reason in l1.reasons:
            if reason.startswith(("Cảnh báo", "Lưu ý", "Không tải", "Link chuyển hướng", "Cách tính")):
                say(f"               {reason}")
        say(f"    Lớp 2    : {_layer(l2)}")
        shown = "—" if o.score_100 is None else f"{o.score_100}/100"
        raw = f" (trước khóa trần {round(o.score_raw * 100)})" if o.score_raw is not None and o.caps_applied else ""
        say(f"    Tổng     : {shown}{raw} · {LEVEL_VI[o.trust_level.value]}"
            + (f" · khóa: {', '.join(o.caps_applied)}" if o.caps_applied else ""))
    ok = st["tai_duoc"]
    say(f"\n==== Tổng kết {n} link ====")
    say(f"Tải được trang: {ok}/{n} · không tải được: {st['khong_tai']} · bị từ chối ở đầu vào: {st['tu_choi']}")
    if st["khong_tai"]:
        say("Không tải được, chia theo lý do: " + " · ".join(f"{v} {st['trang_' + k]}" for k, v in FETCH_VI.items()))
    if ok:
        say("Nguồn sapo: " + " · ".join(f"{SAPO_VI[k]} {st['sapo_' + str(k)]}" for k in SAPO_VI))
        say(f"Có tác giả: {st['co_tac_gia']}/{ok} · có ngày đăng: {st['co_ngay']}/{ok}")
    say("Nhóm tên miền: " + " · ".join(f"{GROUP_VI[g]} {st['nhom_' + g]}" for g in ("A", "B", "D", "unknown"))
        + f" · khóa nguồn {st['khoa_nguon']}")
    say("Mức tổng: " + " · ".join(f"{v} {st['muc_' + k]}" for k, v in LEVEL_VI.items()))
    if times:
        say(f"Thời gian tải: trung bình {sum(times) // len(times)} ms, chậm nhất {max(times)} ms")
    return st


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("urls", nargs="*")
    ap.add_argument("--file", help="tệp danh sách URL (UTF-8), mỗi dòng 1 link")
    ap.add_argument("--save", help="ghi kết quả ra file UTF-8")
    ap.add_argument("--no-rdap", action="store_true", help="không tra tuổi tên miền (khi không có mạng)")
    ap.add_argument("--dump", help="lưu HTML đã tải của từng link vào thư mục này (để xem vì sao bóc sai)")
    a = ap.parse_args(argv)
    # Màn hình Windows / xuất qua ống dùng trang mã ANSI: ký tự không mã hóa được thay bằng '?' thay vì làm gãy cả lượt.
    # File --save luôn ghi UTF-8 đầy đủ.
    try:
        sys.stdout.reconfigure(errors="replace")
    except (AttributeError, ValueError):
        pass
    urls = list(a.urls)
    if a.file:
        with open(a.file, encoding="utf-8-sig") as f:
            urls += [ln.strip() for ln in f if ln.strip()]
    if not urls:
        ap.error("cần ít nhất 1 URL hoặc --file")
    if a.no_rdap:
        config.ENABLE_RDAP = False
    if a.dump:
        import os
        os.environ["L1_DUMP_DIR"] = a.dump
    lines: list[str] = []

    def say(s: str = "") -> None:
        print(s)
        lines.append(s)
    check(urls, say)
    if a.save:
        with open(a.save, "w", encoding="utf-8") as f:
            f.write("\n".join(lines) + "\n")
        print(f"\nĐã ghi {a.save}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
