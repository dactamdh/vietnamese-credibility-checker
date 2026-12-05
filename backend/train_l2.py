"""Huấn luyện mô hình Lớp 2 (TF-IDF + LogisticRegression, hiệu chuẩn sigmoid) trên ReINTEL.

Chạy từ thư mục gốc repo:
    python -m backend.train_l2 D:\\do-an\\data\\reintel_train.csv
    python -m backend.train_l2 reintel_train.csv --rss-db backend\\data\\rss_archive.sqlite   # thêm kiểm tra trên tin RSS

Kết quả:
    backend/data/l2_model.joblib    mô hình (KHÔNG lên GitHub)
    backend/data/l2_report.json     số liệu để đưa vào báo cáo
In ra: [1] làm sạch  [2] so sánh cách che văn bản  [2b] từ mô hình dựa vào  [2c] dấu hiệu trình bày  [3] hiệu chuẩn  [4] AUC theo độ dài (chốt L2_MIN_WORDS)
              [5] kiểm tra trên tin RSS (nếu có --rss-db)  [6] mô hình cuối.
Chỉ in số liệu tổng hợp, không in nguyên văn bài ReINTEL.

Quy trình đánh giá: chia theo thời gian (80% bài cũ để học, 20% bài mới nhất để thử) - giống Bước C.
Mô hình cuối mặc định học lại trên TOÀN BỘ dữ liệu đã lọc (--final-fit all); số liệu báo cáo lấy từ phép thử 80/20.
"""
import argparse
import json
import sqlite3
import sys
import warnings
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.calibration import CalibratedClassifierCV
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import brier_score_loss, roc_auc_score
from sklearn.model_selection import StratifiedKFold, cross_val_predict
from sklearn.pipeline import make_pipeline, make_union
from sklearn.preprocessing import FunctionTransformer, StandardScaler

from . import config
from .modules.language import CUES, MASKS, STYLE_FEATURES, prepare_l2_text, style_flags, style_matrix
from .utils.text_norm import count_words

warnings.filterwarnings("ignore")
VERSION = "tfidf_lr_sigmoid_v1"  # --with-style -> hậu tố "+style"
BUCKETS = [(0, 10), (10, 15), (15, 30), (30, 60), (60, None)]
CANDIDATES = [5, 10, 15, 20, 30]
TOP_K = 25
# Từ khóa mùa dịch CHƯA nằm trong TOPIC_TERMS: soi xem mô hình url_topic có còn dựa vào chúng không.
# Mỗi mục tối đa 2 token (= ngram_range của base_model), nếu dài hơn thì không bao giờ có trong từ điển.
# "khai báo y tế" -> "khai báo"; "chỉ thị 16" -> "thị 16" (cụm 2 từ đặc trưng nhất mà vectorizer thật sự sinh ra).
PANDEMIC_PROBE = ["bệnh nhân", "dương tính", "âm tính", "xét nghiệm", "giãn cách", "vắc xin", "vaccine", "tiêm chủng",
                  "f0", "f1", "ổ dịch", "test nhanh", "khai báo", "thị 16", "mắc bệnh", "lây nhiễm"]
PROBE_TOP = 300  # coi là "mô hình đang dựa vào" nếu nằm trong 300 đặc trưng có |hệ số| lớn nhất


def base_model(with_style: bool = False):
    """TF-IDF (chữ thường, bỏ emoji/dấu câu) + LR. with_style: ghép thêm 5 đặc trưng dấu hiệu trình bày
    (style_matrix), trọng số HỌC từ dữ liệu như mọi đặc trưng khác."""
    tfidf = TfidfVectorizer(lowercase=True, token_pattern=r"(?u)\b\w+\b", min_df=3, max_features=30000,
                            ngram_range=(1, 2), sublinear_tf=True)
    lr = LogisticRegression(max_iter=2000, class_weight="balanced", C=1.0)
    if not with_style:
        return make_pipeline(tfidf, lr)
    return make_pipeline(make_union(tfidf, make_pipeline(FunctionTransformer(style_matrix), StandardScaler())), lr)


def calibrated_model(with_style: bool = False):
    return CalibratedClassifierCV(base_model(with_style), method="sigmoid", cv=5)


class _Tee:
    """Ghi ra màn hình và đồng thời ra file UTF-8. Tránh dùng '| Out-File' trên Windows: khi xuất qua ống,
    Python mã hóa theo trang mã ANSI (cp1252/cp1258) -> lỗi UnicodeEncodeError với chữ như 'ạ', 'ữ'."""

    def __init__(self, path):
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.f = open(path, "w", encoding="utf-8")
        self.con = sys.stdout

    def write(self, s):
        self.f.write(s)
        try:
            self.con.write(s)
        except UnicodeEncodeError:
            self.con.write(s.encode(self.con.encoding or "ascii", "replace").decode(self.con.encoding or "ascii"))

    def flush(self):
        self.f.flush()
        self.con.flush()


# ---------- số liệu ----------
def ece(y, p, bins=10):
    """Expected Calibration Error: chênh lệch trung bình giữa xác suất dự đoán và tỉ lệ thật, theo 10 khoảng."""
    edges = np.linspace(0, 1, bins + 1)
    idx = np.clip(np.digitize(p, edges[1:-1]), 0, bins - 1)
    return float(sum(abs(p[idx == b].mean() - y[idx == b].mean()) * (idx == b).mean()
                     for b in range(bins) if (idx == b).any()))


def reliability(y, p, bins=10):
    edges = np.linspace(0, 1, bins + 1)
    idx = np.clip(np.digitize(p, edges[1:-1]), 0, bins - 1)
    return [{"khoang": f"{edges[b]:.1f}-{edges[b + 1]:.1f}", "n": int((idx == b).sum()),
             "p_tb": round(float(p[idx == b].mean()), 3), "ti_le_that": round(float(y[idx == b].mean()), 3)}
            for b in range(bins) if (idx == b).any()]


def auc_ci(y, p, n_boot=1000, seed=0):
    """AUC + khoảng tin cậy 95% bootstrap; None nếu nhóm chỉ có 1 nhãn."""
    if len(set(y)) < 2:
        return None
    rng = np.random.default_rng(seed)
    vals = []
    for _ in range(n_boot):
        i = rng.integers(0, len(y), len(y))
        if len(set(y[i])) == 2:
            vals.append(roc_auc_score(y[i], p[i]))
    return {"auc": round(float(roc_auc_score(y, p)), 3),
            "ci_low": round(float(np.percentile(vals, 2.5)), 3), "ci_high": round(float(np.percentile(vals, 97.5)), 3)}


def auc_diff_ci(y, p_base, p_new, n_boot=1000, seed=0):
    """Chênh lệch AUC (mới - gốc) trên CÙNG tập thử, bootstrap ghép cặp. CI không chứa 0 mới coi là khác thật."""
    rng = np.random.default_rng(seed)
    d = []
    for _ in range(n_boot):
        i = rng.integers(0, len(y), len(y))
        if len(set(y[i])) == 2:
            d.append(roc_auc_score(y[i], p_new[i]) - roc_auc_score(y[i], p_base[i]))
    a0, a1 = roc_auc_score(y, p_base), roc_auc_score(y, p_new)
    return {"auc_goc": round(float(a0), 3), "auc_moi": round(float(a1), 3), "chenh": round(float(a1 - a0), 3),
            "ci_low": round(float(np.percentile(d, 2.5)), 3), "ci_high": round(float(np.percentile(d, 97.5)), 3)}


def style_section(text, y, X, tr, te, p_text, n_boot, log):
    """[2c] Dấu hiệu trình bày có gắn với nhãn 'không đáng tin' trong ReINTEL không, và có giúp mô hình không."""
    # Bảng tần suất tính trên văn bản GỐC (đúng như phần lý do trên giao diện); mô hình --with-style thì tính
    # style_matrix trên văn bản ĐÃ CHE link/từ khóa chủ đề (X). Hai cách chỉ lệch nhỏ ở tỉ lệ IN HOA khi bài có
    # "COVID", "TQ"... viết hoa; đối chiếu tay thấy xê dịch nhỏ là do điểm này.
    flags = [style_flags(s) for s in text]
    out = {"cues": {}, "words": {}}
    log("\n[2c] Dấu hiệu trình bày trên ReINTEL (toàn bộ bài đã lọc; định nghĩa giống hệt phần lý do trên giao diện,"
        " tính trên văn bản gốc; mô hình --with-style tính trên văn bản đã che link/chủ đề):")
    log(f"    {'Dấu hiệu':<18}{'Số bài có':>10}{'Nhãn 1 khi có':>15}{'Nhãn 1 khi không':>18}{'Gấp':>7}")
    for key, (label, rule, _) in CUES.items():
        fired = np.array([rule(f) for f in flags])
        n = int(fired.sum())
        r_on = float(y[fired].mean()) if n else None
        r_off = float(y[~fired].mean())
        out["cues"][key] = {"nhan": label, "n": n, "ti_le_khi_co": None if r_on is None else round(r_on, 3),
                            "ti_le_khi_khong": round(r_off, 3), "it_mau": n < 30}
        log(f"    {label:<18}{n:>10}" + (f"{r_on:>15.1%}{r_off:>18.1%}{r_on / max(r_off, 1e-9):>7.1f}" if n else "")
            + ("   (ít mẫu, chỉ tham khảo)" if 0 < n < 30 else ""))
    hits = {}
    for f, yi in zip(flags, y):
        for w in f["sensational"]:
            hits.setdefault(w, []).append(int(yi))
    out["words"] = {w: {"n": len(v), "ti_le_nhan_1": round(float(np.mean(v)), 3)}
                    for w, v in sorted(hits.items(), key=lambda kv: -len(kv[1]))}
    if hits:
        log("    Từ giật gân gặp nhiều nhất: " + ", ".join(f"{w} (n={d['n']}, nhãn 1 {d['ti_le_nhan_1']:.0%})"
                                                         for w, d in list(out["words"].items())[:8]))
    m = base_model(with_style=True).fit(X.iloc[tr], y[tr])
    coef = m.named_steps["logisticregression"].coef_[0][-len(STYLE_FEATURES):]
    out["he_so"] = {k: round(float(c), 3) for k, c in zip(STYLE_FEATURES, coef)}
    out["so_sanh"] = auc_diff_ci(y[te], p_text, m.predict_proba(X.iloc[te])[:, 1], n_boot)
    c = out["so_sanh"]
    log("    Hệ số khi cho mô hình tự học (đã chuẩn hóa; dương = nghiêng về 'không đáng tin', âm = về 'đáng tin'): "
        + ", ".join(f"{k} {v:+.2f}" for k, v in out["he_so"].items()))
    log(f"    Thêm dấu hiệu vào mô hình (học 80% cũ, thử 20% mới): AUC {c['auc_goc']:.3f} -> {c['auc_moi']:.3f}, "
        f"chênh {c['chenh']:+.3f} (95% CI {c['ci_low']:+.3f} đến {c['ci_high']:+.3f})")
    if c["ci_low"] > 0:
        out["ket_luan"] = "giup"
        log("    -> Tăng có ý nghĩa: có thể huấn luyện lại với --with-style. Xem dấu hệ số trước khi quyết định.")
    elif c["ci_high"] < 0:
        out["ket_luan"] = "hai"
        log("    -> Làm mô hình kém đi: giữ dấu hiệu ở dạng giải thích, không tính điểm.")
    else:
        out["ket_luan"] = "khong_ro"
        log("    -> Không khác biệt rõ: giữ dấu hiệu ở dạng giải thích, không tính điểm (đơn giản hơn, kết quả như nhau).")
    return out


def at_threshold(y, p, t=0.5):
    pred = p >= t
    tp, fp = int((pred & (y == 1)).sum()), int((pred & (y == 0)).sum())
    fn, tn = int((~pred & (y == 1)).sum()), int((~pred & (y == 0)).sum())
    return {"nguong": t, "precision": round(tp / max(tp + fp, 1), 3), "recall": round(tp / max(tp + fn, 1), 3),
            "fpr": round(fp / max(fp + tn, 1), 3)}


def top_features(model, k=TOP_K):
    """Các từ/cụm 2 từ có hệ số LR lớn nhất về phía 'không đáng tin' (dương) và 'đáng tin' (âm)."""
    vec, lr = model.named_steps["tfidfvectorizer"], model.named_steps["logisticregression"]
    names, coef = vec.get_feature_names_out(), lr.coef_[0]
    order = np.argsort(-coef)
    return {"khong_dang_tin": [(names[i], round(float(coef[i]), 3)) for i in order[:k]],
            "dang_tin": [(names[i], round(float(coef[i]), 3)) for i in order[::-1][:k]]}


def probe_terms(model, terms=PANDEMIC_PROBE, top=PROBE_TOP):
    vec, lr = model.named_steps["tfidfvectorizer"], model.named_steps["logisticregression"]
    tok, n_max = vec.build_tokenizer(), vec.ngram_range[1]
    too_long = [t for t in terms if len(tok(t.lower())) > n_max]
    if too_long:  # chặn lỗi soi hụt khi ai đó sửa danh sách sau này
        raise ValueError(f"Mục dò dài hơn {n_max} token, không thể có trong từ điển TF-IDF: {too_long}")
    vocab, coef = vec.vocabulary_, lr.coef_[0]
    rank = np.empty(len(coef), dtype=int)
    rank[np.argsort(-np.abs(coef))] = np.arange(1, len(coef) + 1)
    out = []
    for t in terms:
        i = vocab.get(t.lower())
        out.append({"tu": t, "co_trong_tu_dien": i is not None,
                    "he_so": round(float(coef[i]), 3) if i is not None else None,
                    "hang_theo_do_lon": int(rank[i]) if i is not None else None,
                    "dang_dua_vao": bool(i is not None and rank[i] <= top)})
    return out


# ---------- dữ liệu ----------
def parse_time(s):
    if pd.api.types.is_numeric_dtype(s):
        return pd.to_datetime(s, unit="s", errors="coerce")
    return pd.to_datetime(s, errors="coerce")


def load_reintel(path, text_col, label_col, time_col, min_year, drop_undated, log):
    df = pd.read_csv(path)
    for c in (text_col, label_col, time_col):
        if c not in df.columns:
            sys.exit(f"Không có cột '{c}'. Các cột hiện có: {list(df.columns)}")
    df = df.dropna(subset=[text_col, label_col]).copy()
    df[text_col] = df[text_col].astype(str)
    df[label_col] = df[label_col].astype(int)
    if sorted(df[label_col].unique()) != [0, 1]:
        sys.exit(f"Nhãn không phải 0/1: {sorted(df[label_col].unique())}")
    n0 = len(df)
    key = df[text_col].str.lower().str.split().str.join(" ")
    nlab = df.groupby(key)[label_col].transform("nunique")
    n_conf = int(((nlab > 1) & ~key.duplicated()).sum())
    df = df[nlab == 1]
    df = df[~key[df.index].duplicated()].reset_index(drop=True)
    n1 = len(df)
    ts = parse_time(df[time_col])
    keep = np.ones(len(df), dtype=bool)
    if min_year:
        keep &= ((ts.dt.year >= min_year) | ts.isna()).to_numpy()
    if drop_undated:
        keep &= ts.notna().to_numpy()
    df, ts = df[keep].reset_index(drop=True), ts[keep].reset_index(drop=True)
    y = df[label_col].to_numpy()
    info = {"dong_goc": n0, "sau_bo_trung": n1, "trung_khac_nhan": n_conf, "sau_loc": len(df),
            "ti_le_nhan_1": round(float(y.mean()), 3), "min_year": min_year, "drop_undated": drop_undated}
    log(f"[1] Làm sạch: {n0} dòng -> bỏ trùng còn {n1} (loại {n_conf} nội dung trùng khác nhãn) "
        f"-> lọc năm/ngày còn {len(df)} dòng. Nhãn 1 (không đáng tin) = {y.mean():.1%}")
    return df[text_col], y, ts, info


def temporal_split(ts, frac=0.8):
    order = ts.dropna().sort_values(kind="stable").index.to_numpy()
    cut = int(len(order) * frac)
    return order[:cut], order[cut:]


# ---------- RSS ----------
def rss_check(db, model, mask, log, limit=5000):
    con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    rows = con.execute("SELECT source, title, summary FROM rss_archive WHERE COALESCE(lang,'vi')='vi' "
                       "AND title IS NOT NULL ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
    con.close()
    items = [(s, f"{t}. {sm or ''}".strip()) for s, t, sm in rows]
    items = [(s, x) for s, x in items if count_words(x) >= config.L2_MIN_WORDS]
    if not items:
        log("\n[5] Kho RSS chưa có bài đủ dài để kiểm tra.")
        return None
    p = model.predict_proba([prepare_l2_text(x, mask) for _, x in items])[:, 1]
    by_src = {}
    for (s, _), pi in zip(items, p):
        by_src.setdefault(s, []).append(pi)
    out = {"n": len(items), "ti_le_p_tu_0_5": round(float((p >= 0.5).mean()), 4),
           "ti_le_p_tu_0_7": round(float((p >= 0.7).mean()), 4),
           "trung_vi_p": round(float(np.median(p)), 3),
           "theo_bao": {s: {"n": len(v), "ti_le_p_tu_0_5": round(float(np.mean(np.array(v) >= 0.5)), 4)}
                        for s, v in sorted(by_src.items())}}
    log(f"\n[5] Tin RSS (tiêu đề + sapo, {len(items)} bài, giả định báo chính thống = đáng tin): "
        f"P >= 0.5 ở {out['ti_le_p_tu_0_5']:.1%}, P >= 0.7 ở {out['ti_le_p_tu_0_7']:.1%}, trung vị P = {out['trung_vi_p']}")
    log("    Đây là tỉ lệ 'báo động nhầm' gần đúng khi chuyển từ bài mạng xã hội sang văn phong báo chí.")
    for s, v in out["theo_bao"].items():
        log(f"    {s[:20]:<20} n={v['n']:>5}  P>=0.5: {v['ti_le_p_tu_0_5']:.1%}")
    top = np.argsort(-p)[:10]
    log("    10 tiêu đề bị chấm P cao nhất (để xem mô hình nhầm vì đâu):")
    for i in top:
        log(f"      P={p[i]:.2f}  [{items[i][0]}] {items[i][1][:110]}")
    return out


# ---------- chính ----------
def main(argv=None):
    ap = argparse.ArgumentParser(description="Huấn luyện mô hình Lớp 2 trên ReINTEL")
    ap.add_argument("path")
    ap.add_argument("--text-col", default="post_message")
    ap.add_argument("--label-col", default="label")
    ap.add_argument("--time-col", default="timestamp_post")
    ap.add_argument("--min-year", type=int, default=2020)
    ap.add_argument("--keep-undated", action="store_true", help="giữ bài không có ngày (mặc định: bỏ)")
    ap.add_argument("--mask", choices=MASKS, default="url_topic",
                    help="cách che văn bản cho mô hình cuối (mặc định url_topic: bỏ link + từ khóa dịch bệnh/TQ)")
    ap.add_argument("--final-fit", choices=("all", "train"), default="all",
                    help="mô hình cuối học trên toàn bộ (all) hay chỉ phần 80%% bài cũ (train)")
    ap.add_argument("--with-style", action="store_true",
                    help="mô hình cuối ghép thêm 5 dấu hiệu trình bày (chỉ dùng khi [2c] cho thấy có ích)")
    ap.add_argument("--rss-db", default=None, help="kho RSS để đo tỉ lệ báo động nhầm trên tin báo chí")
    ap.add_argument("--out", default=config.L2_MODEL_PATH)
    ap.add_argument("--bootstrap", type=int, default=1000)
    ap.add_argument("--log", default=None, help="file ghi lại toàn bộ kết quả (mặc định: l2_ketqua.txt cạnh mô hình)")
    a = ap.parse_args(argv)
    log_path = Path(a.log) if a.log else Path(a.out).with_name("l2_ketqua.txt")
    old_stdout, sys.stdout = sys.stdout, _Tee(log_path)
    try:
        return _run(a, log_path)
    finally:
        sys.stdout.f.close()
        sys.stdout = old_stdout


def _run(a, log_path):
    log = print

    text, y, ts, data_info = load_reintel(a.path, a.text_col, a.label_col, a.time_col, a.min_year,
                                          not a.keep_undated, log)
    words = text.map(count_words).to_numpy()
    prepared = {m: text.map(lambda s, m=m: prepare_l2_text(s, m)) for m in MASKS}
    tr, te = temporal_split(ts)
    if len(set(y[te])) < 2 or len(set(y[tr])) < 2:
        sys.exit("Tập thử hoặc tập học chỉ có một nhãn - không đánh giá được.")
    log(f"    Chia theo thời gian: học {len(tr)} bài ({ts[tr].min():%Y-%m-%d} -> {ts[tr].max():%Y-%m-%d}), "
        f"thử {len(te)} bài ({ts[te].min():%Y-%m-%d} -> {ts[te].max():%Y-%m-%d}); "
        f"nhãn 1: học {y[tr].mean():.1%} | thử {y[te].mean():.1%}")
    report = {"version": VERSION, "trained_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
              "data": data_info, "split": {"train": int(len(tr)), "test": int(len(te)),
                                           "test_from": f"{ts[te].min():%Y-%m-%d}", "test_to": f"{ts[te].max():%Y-%m-%d}"}}

    # [2] So sánh cách che
    log("\n[2] So sánh cách che văn bản (học 80% cũ, thử 20% mới; AUC 0.5 = đoán mò):")
    report["mask_compare"], fitted = {}, {}
    for m in MASKS:
        mdl = fitted[m] = base_model().fit(prepared[m].iloc[tr], y[tr])
        r = auc_ci(y[te], mdl.predict_proba(prepared[m].iloc[te])[:, 1], a.bootstrap)
        report["mask_compare"][m] = r
        log(f"    {m:<10} AUC = {r['auc']:.3f}  (95% CI {r['ci_low']:.3f}-{r['ci_high']:.3f})"
            + ("   <- dùng cho mô hình cuối" if m == a.mask else ""))
    log("    none -> url_topic tụt nhiều = mô hình dựa vào link/chủ đề; url_topic là lựa chọn an toàn khi áp lên tin 2026.")

    # [2b] Mô hình đang dựa vào từ nào (hệ số LR trên phần 80% bài cũ)
    report["top_features"] = {m: top_features(fitted[m]) for m in MASKS}
    report["pandemic_probe"] = probe_terms(fitted[a.mask])
    log(f"\n[2b] {TOP_K} từ/cụm đẩy mạnh nhất về phía 'không đáng tin' (hệ số LR, học trên 80% bài cũ):")
    log(f"    {'none':<34}{a.mask}")
    for (t1, c1), (t2, c2) in zip(report["top_features"]["none"]["khong_dang_tin"],
                                  report["top_features"][a.mask]["khong_dang_tin"]):
        log(f"    {t1[:24]:<24}{c1:>7.2f}   {t2[:24]:<24}{c2:>7.2f}")
    log(f"    Phía 'đáng tin' ({a.mask}): " + ", ".join(t for t, _ in report["top_features"][a.mask]["dang_tin"][:15]))
    leaked = [r for r in report["pandemic_probe"] if r["dang_dua_vao"]]
    log(f"    Từ khóa mùa dịch chưa che mà mô hình {a.mask} vẫn dựa vào (top {PROBE_TOP} theo |hệ số|): "
        + (", ".join(f"{r['tu']} ({r['he_so']:+.2f}, hạng {r['hang_theo_do_lon']})" for r in leaked) or "không có"))
    log("    Có từ lọt -> cân nhắc thêm vào TOPIC_TERMS (language.py) rồi chạy lại. Hệ số cho biết mô hình dựa vào từ nào,"
        " không phải từ đó gây ra tin giả.")

    # [2c] Dấu hiệu trình bày (IN HOA, '!', emoji...): mô hình TF-IDF không nhìn thấy chúng
    X = prepared[a.mask]
    report["style"] = style_section(text, y, X, tr, te, fitted[a.mask].predict_proba(X.iloc[te])[:, 1],
                                    a.bootstrap, log)

    # [3] Hiệu chuẩn
    ws = a.with_style
    raw = base_model(ws).fit(X.iloc[tr], y[tr]).predict_proba(X.iloc[te])[:, 1]
    cal_model = calibrated_model(ws).fit(X.iloc[tr], y[tr])
    cal = cal_model.predict_proba(X.iloc[te])[:, 1]
    yt = y[te]
    report["calibration"] = {
        "auc_raw": round(float(roc_auc_score(yt, raw)), 3), "auc_cal": round(float(roc_auc_score(yt, cal)), 3),
        "brier_raw": round(float(brier_score_loss(yt, raw)), 4), "brier_cal": round(float(brier_score_loss(yt, cal)), 4),
        "ece_raw": round(ece(yt, raw), 4), "ece_cal": round(ece(yt, cal), 4),
        "at_0_5_raw": at_threshold(yt, raw), "at_0_5_cal": at_threshold(yt, cal),
        "reliability_cal": reliability(yt, cal)}
    c = report["calibration"]
    log(f"\n[3] Hiệu chuẩn trên tập thử ({len(te)} bài):")
    log(f"    {'':<12}{'AUC':>7}{'Brier':>8}{'ECE':>8}{'Prec@0.5':>10}{'Rec@0.5':>9}{'FPR@0.5':>9}")
    for k in ("raw", "cal"):
        t = c[f"at_0_5_{k}"]
        log(f"    {'Gốc' if k == 'raw' else 'Hiệu chuẩn':<12}{c[f'auc_{k}']:>7.3f}{c[f'brier_{k}']:>8.4f}{c[f'ece_{k}']:>8.4f}"
            f"{t['precision']:>10.3f}{t['recall']:>9.3f}{t['fpr']:>9.3f}")
    log("    Brier/ECE càng nhỏ càng tốt. Hiệu chuẩn không đổi AUC nhiều; nó sửa ý nghĩa của con số P.")
    log("    Bảng tin cậy (xác suất hiệu chuẩn): khoảng | n | P trung bình | tỉ lệ nhãn 1 thật")
    for r in c["reliability_cal"]:
        log(f"      {r['khoang']}  n={r['n']:>4}  P={r['p_tb']:.3f}  thật={r['ti_le_that']:.3f}")

    # [4] AUC theo độ dài: dự đoán ngoài fold (5-fold) trên toàn bộ dữ liệu để đủ mẫu cho nhóm ngắn
    oof = cross_val_predict(base_model(ws), X, y, cv=StratifiedKFold(5, shuffle=True, random_state=42),
                            method="predict_proba")[:, 1]
    report["length"] = {"phuong_phap": "5-fold phân tầng ngẫu nhiên trên toàn bộ dữ liệu đã lọc (đủ mẫu cho nhóm ngắn); "
                                       "cột đối chiếu: tập thử 20% mới nhất của phép chia theo thời gian",
                        "buckets": [], "below": {}}
    log("\n[4] AUC theo số từ (số từ đếm như pipeline):")
    log("    Cột chính: 5-fold ngẫu nhiên trên toàn bộ dữ liệu, để nhóm ngắn đủ mẫu. Bài cùng thời điểm có thể nằm ở cả"
        " phần học lẫn phần thử nên AUC này thường cao hơn thực tế một chút;")
    log("    cột 'Theo thời gian' (tập thử 20% mới nhất) cho biết chênh lệch đó, nhưng ít mẫu hơn nên CI rộng hơn.")
    log(f"    {'Nhóm':<10}{'n':>6}{'Nhãn 1':>8}{'AUC 5-fold':>11}{'95% CI':>15}   {'Theo thời gian (n)':<20}")
    w_te = words[te]
    for lo, hi in BUCKETS:
        m = (words >= lo) & ((words < hi) if hi else True)
        r = auc_ci(y[m], oof[m], a.bootstrap) if m.sum() >= 30 else None
        mt = (w_te >= lo) & ((w_te < hi) if hi else True)
        rt = auc_ci(yt[mt], raw[mt], a.bootstrap) if mt.sum() >= 30 else None
        name = f"{lo}-{hi - 1}" if hi else f">={lo}"
        report["length"]["buckets"].append({"nhom": name, "n": int(m.sum()),
                                            "ti_le_nhan_1": round(float(y[m].mean()), 3) if m.any() else None, **(r or {}),
                                            "n_thoi_gian": int(mt.sum()),
                                            "auc_thoi_gian": rt})
        log(f"    {name:<10}{int(m.sum()):>6}{(y[m].mean() if m.any() else float('nan')):>8.1%}"
            + (f"{r['auc']:>11.3f}{r['ci_low']:>8.3f}-{r['ci_high']:.3f}" if r else "   (quá ít mẫu/1 nhãn)".ljust(30))
            + (f"   {rt['auc']:.3f} ({int(mt.sum())})" if rt else f"   ít mẫu ({int(mt.sum())})"))
    for t in CANDIDATES:
        lo_m, hi_m = words < t, words >= t
        report["length"]["below"][t] = {"n_duoi": int(lo_m.sum()), "auc_duoi": auc_ci(y[lo_m], oof[lo_m], a.bootstrap)
                                        if lo_m.sum() >= 30 else None,
                                        "n_tu": int(hi_m.sum()), "auc_tu": auc_ci(y[hi_m], oof[hi_m], a.bootstrap)}
    # Gợi ý: đi từ nhóm dài nhất về nhóm ngắn, dừng ở nhóm đầu tiên chưa đạt; ngưỡng = cận dưới nhóm đạt cuối cùng.
    suggest = None
    for (lo, _), b in zip(reversed(BUCKETS), reversed(report["length"]["buckets"])):
        if "auc" not in b or b["auc"] < 0.75 or b["ci_low"] < 0.65:
            break
        suggest = lo
    suggest = max(suggest if suggest is not None else BUCKETS[-1][0], config.MIN_INPUT_WORDS)
    report["length"]["goi_y_L2_MIN_WORDS"] = suggest
    log("    Ngưỡng T | n dưới T | AUC dưới T (CI)        | AUC từ T trở lên")
    for t in CANDIDATES:
        b = report["length"]["below"][t]
        d = b["auc_duoi"]
        log(f"    {t:>8} | {b['n_duoi']:>8} | " + (f"{d['auc']:.3f} ({d['ci_low']:.3f}-{d['ci_high']:.3f})" if d
                                                  else "ít mẫu".ljust(21)) + f" | {b['auc_tu']['auc']:.3f}")
    log(f"    Gợi ý L2_MIN_WORDS = {suggest} (nhóm ngắn nhất mà nó và mọi nhóm dài hơn đều đạt AUC >= 0.75, cận dưới CI >= 0.65)."
        f" Đang dùng {config.L2_MIN_WORDS}. Quyết định cuối do người xem bảng, ghi vào nhật ký v4.1.")

    # [6] Mô hình cuối (in sau [5] để [5] dùng đúng mô hình sẽ triển khai)
    if a.final_fit == "all":
        final = calibrated_model(ws).fit(X, y)
    else:
        final = cal_model
    if a.rss_db:
        report["rss"] = rss_check(a.rss_db, final, a.mask, log)
    import joblib
    import sklearn
    out = Path(a.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    bundle = {"model": final, "mask": a.mask, "version": VERSION + ("+style" if ws else ""), "with_style": ws,
              "sklearn": sklearn.__version__,
              "final_fit": a.final_fit, "n_fit": int(len(y) if a.final_fit == "all" else len(tr)),
              "trained_at": report["trained_at"], "metrics": report["calibration"] | {"length": report["length"]}}
    joblib.dump(bundle, out)
    rep_path = out.with_name("l2_report.json")
    report["model"] = {k: v for k, v in bundle.items() if k not in ("model", "metrics")}
    rep_path.write_text(json.dumps(report, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    log(f"\n[6] Mô hình cuối: {bundle['version']}, mask={a.mask}, học trên {bundle['n_fit']} bài ({a.final_fit}) -> {out}")
    log(f"    Báo cáo số liệu -> {rep_path}")
    log(f"    Toàn bộ phần in ra màn hình -> {log_path}")
    log("    Lưu ý: P được hiệu chuẩn theo tỉ lệ nhãn của ReINTEL; tỉ lệ tin không đáng tin ngoài đời khác, "
        "nên P là mức 'cách dùng từ giống bài bị gắn nhãn', không phải xác suất bài đó sai.")
    return report


if __name__ == "__main__":
    main()
