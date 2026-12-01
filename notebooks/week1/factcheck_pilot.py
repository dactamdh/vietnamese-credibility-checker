"""Thử Google Fact Check Tools API với ~20 claim tiếng Việt, rồi tính tỉ lệ có kết quả liên quan.

Chuẩn bị:
    1. Tạo API key (Google Cloud Console -> bật "Fact Check Tools API" -> tạo API key, nên giới hạn key cho API này).
    2. Đặt biến môi trường, KHÔNG ghi key vào code hay đẩy lên GitHub:
         Windows (PowerShell):  $env:FACTCHECK_API_KEY="khoa_cua_ban"
         macOS/Linux:           export FACTCHECK_API_KEY="khoa_cua_ban"
Cách dùng:
    python factcheck_pilot.py run claims.txt --out results.csv   # mỗi dòng claims.txt là 1 claim/từ khóa
    (mở results.csv, điền cột 'relevant' = 1 nếu kết quả đúng cùng sự việc, 0 nếu không)
    python factcheck_pilot.py score results.csv --threshold 0.30
Kết quả gọi API được lưu trong thư mục factcheck_cache/ để tái lập thực nghiệm (kèm thời điểm gọi).
Endpoint/tham số theo trí nhớ: hãy đối chiếu với tài liệu chính thức của Fact Check Tools API trước khi dùng.
"""
import argparse
import csv
import hashlib
import json
import math
import os
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import requests

ENDPOINT = "https://factchecktools.googleapis.com/v1alpha1/claims:search"
CACHE = Path("factcheck_cache")
FIELDS = ["query_id", "query", "n_results", "rank", "claim_text", "claimant", "publisher",
          "review_url", "textual_rating", "review_date", "relevant"]


def search(query, key, lang="vi", page_size=10):
    CACHE.mkdir(exist_ok=True)
    f = CACHE / (hashlib.sha1(f"{lang}|{query}".encode("utf-8")).hexdigest() + ".json")
    if f.exists():
        return json.loads(f.read_text(encoding="utf-8"))["response"]
    try:
        r = requests.get(
            ENDPOINT,
            params={"query": query, "languageCode": "en", "pageSize": page_size},
            headers={"X-Goog-Api-Key": key},  # key đi qua header để không lộ trong URL/log
            timeout=20,
        )
    except requests.RequestException as e:
        sys.exit(f"Lỗi mạng: {type(e).__name__}")
    if r.status_code != 200:
        sys.exit(f"API trả mã {r.status_code}: {r.text[:300]}")
    data = r.json()
    f.write_text(json.dumps({"query": query, "lang": lang,
                             "fetched_at": datetime.now(timezone.utc).isoformat(),
                             "response": data}, ensure_ascii=False, indent=1), encoding="utf-8")
    time.sleep(1)  # nhẹ tay với hạn mức
    return data


def cmd_run(args):
    key = os.environ.get("FACTCHECK_API_KEY")
    if not key:
        sys.exit("Chưa đặt biến môi trường FACTCHECK_API_KEY.")
    queries = [l.strip() for l in Path(args.claims).read_text(encoding="utf-8").splitlines() if l.strip()]
    with open(args.out, "w", newline="", encoding="utf-8-sig") as fh:
        w = csv.DictWriter(fh, fieldnames=FIELDS)
        w.writeheader()
        for qi, q in enumerate(queries, 1):
            claims = search(q, key, args.lang).get("claims", [])
            if not claims:
                w.writerow({"query_id": qi, "query": q, "n_results": 0})
                continue
            for rank, c in enumerate(claims, 1):
                rev = (c.get("claimReview") or [{}])[0]
                w.writerow({
                    "query_id": qi, "query": q, "n_results": len(claims), "rank": rank,
                    "claim_text": c.get("text"), "claimant": c.get("claimant"),
                    "publisher": (rev.get("publisher") or {}).get("name"),
                    "review_url": rev.get("url"), "textual_rating": rev.get("textualRating"),
                    "review_date": rev.get("reviewDate"), "relevant": "",
                })
    print(f"Đã ghi {args.out}. Mở file, điền cột 'relevant' (1/0) rồi chạy lệnh 'score'.")


def wilson(k, n, z=1.96):
    if n == 0:
        return 0.0, 0.0
    p = k / n
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return max(0.0, c - h), min(1.0, c + h)


def cmd_score(args):
    rows = list(csv.DictReader(open(args.results, encoding="utf-8-sig")))
    queries = {}
    for r in rows:
        q = queries.setdefault(r["query_id"], {"has_result": False, "hit": False, "unlabeled": False})
        if int(r["n_results"] or 0) > 0:
            q["has_result"] = True
            if r["relevant"].strip() == "1":
                q["hit"] = True
            elif r["relevant"].strip() not in ("0", "1"):
                q["unlabeled"] = True
    n = len(queries)
    if n == 0:
        sys.exit("File kết quả trống hoặc sai định dạng.")
    cov = sum(q["has_result"] for q in queries.values())
    hit = sum(q["hit"] for q in queries.values())
    unl = sum(q["unlabeled"] and not q["hit"] for q in queries.values())
    lo, hi = wilson(hit, n)
    print(f"Số claim thử: {n}")
    print(f"Có ít nhất 1 kết quả (độ phủ thô): {cov}/{n} = {cov/n:.0%}")
    print(f"Có kết quả LIÊN QUAN (đã gán 1): {hit}/{n} = {hit/n:.0%}  (khoảng tin cậy 95% Wilson: {lo:.0%} - {hi:.0%})")
    if unl:
        print(f"Cảnh báo: {unl} claim còn dòng chưa điền cột 'relevant' -> kết quả có thể thấp hơn thực tế.")
    verdict = "ĐẠT ngưỡng -> cân nhắc dùng làm nguồn phụ" if hit / n >= args.threshold else "DƯỚI ngưỡng -> bỏ, dựa vào kho tự xây"
    print(f"Ngưỡng đã chốt trước {args.threshold:.0%}: {verdict}")
    print("Lưu ý: với ~20 claim, khoảng tin cậy rất rộng; chỉ dùng như một phép thử nhanh.")


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("claims")
    r.add_argument("--out", default="results.csv")
    r.add_argument("--lang", default="vi")
    r.set_defaults(fn=cmd_run)
    s = sub.add_parser("score")
    s.add_argument("results")
    s.add_argument("--threshold", type=float, default=0.30)
    s.set_defaults(fn=cmd_score)
    a = ap.parse_args()
    a.fn(a)


if __name__ == "__main__":
    main()
