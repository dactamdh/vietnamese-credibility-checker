"""Đo RAM và độ trễ khi nạp các model của hệ thống (chạy trên máy 16 GB).

Cách dùng:
    python measure_ram.py                 # chỉ e5-small
    python measure_ram.py --nli           # thêm mDeBERTa-XNLI
    python measure_ram.py --nli --phobert # thêm cả PhoBERT
Mở Task Manager song song để đối chiếu tổng RAM toàn máy.
"""
import argparse
import statistics
import time

import psutil

E5 = "intfloat/multilingual-e5-small"
NLI = "MoritzLaurer/mDeBERTa-v3-base-xnli-multilingual-nli-2mil7"
PHOBERT = "vinai/phobert-base"

proc = psutil.Process()


def rss_mb():
    return proc.memory_info().rss / 1024 / 1024


def p(values, q):
    values = sorted(values)
    k = max(0, min(len(values) - 1, int(round(q * (len(values) - 1)))))
    return values[k]


def timeit(fn, runs):
    times = []
    for _ in range(runs):
        t = time.perf_counter()
        fn()
        times.append((time.perf_counter() - t) * 1000)
    return times


def report(name, times):
    print(f"  {name}: p50={statistics.median(times):.0f} ms | p95={p(times, 0.95):.0f} ms | max={max(times):.0f} ms")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--nli", action="store_true")
    ap.add_argument("--phobert", action="store_true")
    ap.add_argument("--runs", type=int, default=30)
    args = ap.parse_args()

    print(f"RAM tiến trình ban đầu: {rss_mb():.0f} MB | RAM trống toàn máy: {psutil.virtual_memory().available/1024**3:.1f} GB")

    # --- e5-small ---
    from sentence_transformers import SentenceTransformer

    t = time.perf_counter()
    e5 = SentenceTransformer(E5, device="cpu")
    print(f"\n[e5-small] nạp xong sau {time.perf_counter()-t:.1f}s | RAM tiến trình: {rss_mb():.0f} MB")
    query = "query: Thông tin chuyển khoản 1,5 triệu đồng cho mọi người dân là tin giả, cần chia sẻ gấp để mọi người biết."
    passages = [f"passage: Bài báo số {i} nói về một sự kiện thời sự trong nước vừa diễn ra sáng nay tại thành phố." for i in range(200)]
    e5.encode([query])  # khởi động nóng
    report("mã hóa 1 truy vấn", timeit(lambda: e5.encode([query]), args.runs))
    t = time.perf_counter()
    e5.encode(passages, batch_size=32)
    print(f"  mã hóa 200 đoạn (giống 1 lượt lập chỉ mục RSS): {time.perf_counter()-t:.1f}s")
    print(f"  RAM tiến trình sau khi chạy: {rss_mb():.0f} MB")

    # --- NLI ---
    if args.nli:
        import torch
        from transformers import AutoModelForSequenceClassification, AutoTokenizer

        t = time.perf_counter()
        tok = AutoTokenizer.from_pretrained(NLI)
        nli = AutoModelForSequenceClassification.from_pretrained(NLI).eval()
        print(f"\n[mDeBERTa-XNLI] nạp xong sau {time.perf_counter()-t:.1f}s | RAM tiến trình: {rss_mb():.0f} MB")
        premise = "Bác bỏ tin đồn mọi người dân sắp được nhận 1,5 triệu đồng tiền hỗ trợ"
        hypothesis = "Mọi người dân sắp được nhận 1,5 triệu đồng tiền hỗ trợ"

        def run_pairs():
            # mô phỏng Top 3 bài RSS khớp nhất
            batch = tok([premise] * 3, [hypothesis] * 3, return_tensors="pt", padding=True, truncation=True, max_length=256)
            with torch.no_grad():
                nli(**batch)

        run_pairs()
        report("NLI cho 3 cặp (Top 3 bài RSS)", timeit(run_pairs, max(10, args.runs // 2)))
        print(f"  RAM tiến trình sau khi chạy: {rss_mb():.0f} MB")

    # --- PhoBERT (chỉ đo RAM nạp + suy luận 1 câu) ---
    if args.phobert:
        import torch
        from transformers import AutoModel, AutoTokenizer

        t = time.perf_counter()
        ptok = AutoTokenizer.from_pretrained(PHOBERT)
        pho = AutoModel.from_pretrained(PHOBERT).eval()
        print(f"\n[PhoBERT-base] nạp xong sau {time.perf_counter()-t:.1f}s | RAM tiến trình: {rss_mb():.0f} MB")
        enc = ptok(["Tiêu đề và sapo của bài báo cần được chấm điểm ngôn ngữ"], return_tensors="pt", truncation=True, max_length=256)

        def run_pho():
            with torch.no_grad():
                pho(**enc)

        run_pho()
        report("PhoBERT 1 câu", timeit(run_pho, args.runs))
        print("  (chưa tách từ bằng VnCoreNLP; con số chỉ để ước lượng RAM/độ trễ)")

    print(f"\nTỔNG RAM tiến trình cuối cùng: {rss_mb():.0f} MB")
    print("Ghi lại: RAM toàn máy trong Task Manager + các số p95 ở trên vào bảng Tuần 1.")


if __name__ == "__main__":
    main()
