"""Phép thử "báo động nhầm" của Layer 2: mô hình học từ ReINTEL có gắn nhãn "không đáng tin" cho tin của báo chính thống không?

    python l2_sanity_rss.py reintel_train.csv rss_archive.sqlite
    python l2_sanity_rss.py reintel_train.csv rss_archive.sqlite --min-year 2020 --drop-undated --min-words 15

Giả định (nêu rõ khi báo cáo): tin trong rss_archive đến từ các báo chính thống nên coi như "đáng tin" (nhãn 0).
Điểm nào bị gắn nhãn 1 nhiều hơn mức nền thì là dấu hiệu lệch miền dữ liệu (bài đăng mạng xã hội -> tin báo chí), không phải bằng chứng báo sai.

Các cột in ra:
  raw>=.5  : tỉ lệ bị gắn nhãn 1 khi dùng xác suất gốc (LR có class_weight=balanced nên xác suất bị đẩy lên)
  cal>=.5  : như trên với xác suất đã hiệu chuẩn (sigmoid, học bằng CV) - phản ánh tỉ lệ nhãn 1 của ReINTEL (~17%)
  >ngưỡng5%: tỉ lệ vượt ngưỡng mà ở đó chỉ 5% bài "đáng tin" của ReINTEL (đo ngoài mẫu học) bị gắn nhầm.
             Báo chí lệch miền nếu con số này lớn hơn nhiều 5%.
Hiệu chuẩn sigmoid là hàm đơn điệu nên không đổi thứ hạng: AUC và cột ">ngưỡng5%" giống nhau cho cả hai loại xác suất.
Hiệu chuẩn chỉ khác ở các ngưỡng cố định như 0.5 và khi cộng điểm L2 với các lớp khác.
Chỉ in số liệu tổng hợp cho ReINTEL; tiêu đề RSS (dữ liệu công khai) được in để soi các trường hợp bị gắn nhãn 1.
"""
import argparse
import re
import sqlite3
import sys
import warnings

import numpy as np
import pandas as pd
from sklearn.calibration import CalibratedClassifierCV
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.linear_model import LogisticRegression
from sklearn.model_selection import StratifiedKFold, cross_val_predict
from sklearn.pipeline import make_pipeline

warnings.filterwarnings("ignore")


def text_model():
    return make_pipeline(TfidfVectorizer(lowercase=True, token_pattern=r"(?u)\b\w+\b", min_df=3, max_features=30000),
                         LogisticRegression(max_iter=1000, class_weight="balanced"))


def parse_time(s):
    if pd.api.types.is_numeric_dtype(s):
        return pd.to_datetime(s, unit="s", errors="coerce")
    return pd.to_datetime(s, errors="coerce")


def load_reintel(a):
    df = pd.read_csv(a.reintel)
    for c in (a.text_col, a.label_col):
        if c not in df.columns:
            sys.exit(f"Không có cột '{c}'. Các cột hiện có: {list(df.columns)}")
    df = df.dropna(subset=[a.text_col, a.label_col]).copy()
    df[a.text_col] = df[a.text_col].astype(str)
    df[a.label_col] = df[a.label_col].astype(int)
    n0 = len(df)
    key = df[a.text_col].str.lower().str.split().str.join(" ")
    nlab = df.groupby(key)[a.label_col].transform("nunique")
    df, key = df[nlab == 1], key[nlab == 1]
    df = df[~key.duplicated()].reset_index(drop=True)
    msg = f"ReINTEL: {n0} -> {len(df)} dòng sau khi bỏ trùng/trùng-khác-nhãn"
    if a.time_col in df.columns and (a.min_year or a.drop_undated):
        ts = parse_time(df[a.time_col])
        keep = np.ones(len(df), dtype=bool)
        if a.min_year:
            keep &= ((ts.dt.year >= a.min_year) | ts.isna()).to_numpy()
        if a.drop_undated:
            keep &= ts.notna().to_numpy()
        msg += f"; lọc ngày (--min-year={a.min_year}, --drop-undated={a.drop_undated}) -> {int(keep.sum())} dòng"
        df = df[keep].reset_index(drop=True)
    print(msg + f"; nhãn 1 = {df[a.label_col].mean():.1%}")
    return df[a.text_col], df[a.label_col].to_numpy()


def load_rss(path, min_words):
    con = sqlite3.connect(path)
    r = pd.read_sql_query("SELECT source, title, summary, link FROM rss_archive", con)
    con.close()
    r["text"] = (r["title"].fillna("") + ". " + r["summary"].fillna("")).str.strip()
    r["n_words"] = r["text"].str.split().str.len()
    n0 = len(r)
    r = r[r["n_words"] >= min_words].reset_index(drop=True)
    print(f"RSS: {n0} tin -> {len(r)} tin có >= {min_words} từ (title + sapo); trung vị {r['n_words'].median():.0f} từ "
          f"(ReINTEL: xem inspect_reintel.py)")
    return r


def row(name, n, raw, cal, t5):
    return (f"{name:<22}{n:>6}{(raw >= 0.5).mean():>10.1%}{(cal >= 0.5).mean():>10.1%}{(raw >= t5).mean():>11.1%}"
            f"{np.median(cal):>10.3f}{np.percentile(cal, 90):>10.3f}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("reintel")
    ap.add_argument("rss_db")
    ap.add_argument("--text-col", default="post_message")
    ap.add_argument("--label-col", default="label")
    ap.add_argument("--time-col", default="timestamp_post")
    ap.add_argument("--min-year", type=int, default=2020, help="bỏ bài ReINTEL có năm đăng nhỏ hơn (mặc định 2020; 0 = không lọc)")
    ap.add_argument("--drop-undated", action="store_true")
    ap.add_argument("--min-words", type=int, default=15)
    ap.add_argument("--show", type=int, default=8, help="số tiêu đề RSS điểm cao nhất để in")
    a = ap.parse_args()

    X, y = load_reintel(a)
    rss = load_rss(a.rss_db, a.min_words)
    if rss.empty:
        sys.exit("Không có tin RSS nào đủ dài.")

    skf = StratifiedKFold(5, shuffle=True, random_state=42)
    print("\nĐang tính điểm ngoài mẫu cho ReINTEL (5-fold)...")
    oof_raw = cross_val_predict(text_model(), X, y, cv=skf, method="predict_proba")[:, 1]
    oof_cal = cross_val_predict(CalibratedClassifierCV(text_model(), method="sigmoid", cv=3), X, y, cv=skf,
                                method="predict_proba")[:, 1]
    t5 = np.percentile(oof_raw[y == 0], 95)
    print(f"Ngưỡng 5%: xác suất gốc >= {t5:.3f} (5% bài 'đáng tin' của ReINTEL vượt ngưỡng này)")

    raw_m = text_model().fit(X, y)
    cal_m = CalibratedClassifierCV(text_model(), method="sigmoid", cv=5).fit(X, y)
    rss["raw"] = raw_m.predict_proba(rss["text"])[:, 1]
    rss["cal"] = cal_m.predict_proba(rss["text"])[:, 1]

    print(f"\n{'Nhóm':<22}{'n':>6}{'raw>=.5':>10}{'cal>=.5':>10}{'>ngưỡng5%':>11}{'cal p50':>10}{'cal p90':>10}")
    print(row("ReINTEL nhãn 0 (OOF)", int((y == 0).sum()), oof_raw[y == 0], oof_cal[y == 0], t5))
    print(row("ReINTEL nhãn 1 (OOF)", int((y == 1).sum()), oof_raw[y == 1], oof_cal[y == 1], t5))
    print("-" * 87)
    for src, g in rss.groupby("source"):
        print(row(src, len(g), g["raw"].to_numpy(), g["cal"].to_numpy(), t5))
    print(row("RSS (tất cả)", len(rss), rss["raw"].to_numpy(), rss["cal"].to_numpy(), t5))

    print(f"\n{a.show} tin RSS có điểm hiệu chuẩn cao nhất (để soi xem vì sao):")
    for _, r in rss.sort_values("cal", ascending=False).head(a.show).iterrows():
        title = re.sub(r"\s+", " ", str(r["title"]))[:90]
        print(f"  {r['cal']:.2f} [{r['source']}] {title}")
    print("\nCách đọc: cột '>ngưỡng5%' của RSS ~5% là không lệch miền rõ rệt; >> 5% nghĩa là L2 báo động nhầm trên báo chí "
          "(nên hạ trọng số hoặc huấn luyện thêm bằng dữ liệu báo chí). Cột này chưa nói mô hình có phát hiện được tin sai trong báo chí hay không.")


if __name__ == "__main__":
    main()
