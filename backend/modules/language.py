"""Lớp 2 - Phân tích ngôn ngữ và cách trình bày.
Giao diện gọi là "Cách trình bày"; khóa JSON vẫn là `language` theo hợp đồng mục 5 v4.

- Điểm: score = 1 - P(không đáng tin), P là xác suất ĐÃ hiệu chuẩn (sigmoid) của TF-IDF + LR học trên ReINTEL
  (bỏ trùng, --min-year 2020 --drop-undated). Mô hình do `python -m backend.train_l2` tạo ra.
- Phạm vi: văn bản thuần -> toàn văn; URL -> chỉ Tiêu đề + Sapo (analyzed_scope='title_and_sapo').
  Dưới L2_MIN_WORDS từ -> not_applicable (văn bản thuần đã chặn sớm ở pipeline; URL chặn ở đây).
- Mô hình mặc định chỉ thấy TỪ NGỮ: TF-IDF chữ thường hóa và bỏ emoji/dấu câu, nên KHÔNG thấy IN HOA, '!' hay emoji.
  Vì vậy câu giải thích nói "cách dùng từ"; 3 mức diễn giải dùng chung scoring.l2_band() (ngưỡng trong config).
- Dấu hiệu trình bày (IN HOA, '!', từ giật gân, kêu gọi chia sẻ, emoji): với mô hình mặc định CHỈ để giải thích, ghi
  rõ "không tính vào điểm". Nếu mô hình được huấn luyện với --with-style (do phần [2c] của train_l2 quyết định bằng
  dữ liệu, trọng số HỌC từ ReINTEL), câu chữ tự đổi: "cách dùng từ và cách trình bày", dấu hiệu "đã tính trong điểm".
- Chuẩn bị văn bản (prepare_l2_text) dùng chung cho huấn luyện và suy luận: sửa ở đây là sửa cả hai.
"""
import logging
import math
import re
from pathlib import Path

from .. import config
from ..context import AnalysisContext
from ..schemas import InputType, LanguageResult, LayerStatus
from ..scoring import l2_band
from ..utils.text_norm import count_words, nfc

log = logging.getLogger("language")

# ---- Chuẩn bị văn bản (dùng chung train/suy luận) ----
URL_RE = re.compile(r"https?://\S+|www\.\S+|(?<!\w)url(?!\w)", re.I)
# Che từ khóa chủ đề để mô hình không học "COVID/Trung Quốc = tin giả" từ ReINTEL 2020 (kết quả Bước C).
TOPIC_TERMS = ["covid-19", "covid 19", "covid19", "covid", "coronavirus", "corona", "lachanvirus\\w*", "ncov",
               "sars-cov-2", "sars", "vi rút", "virus", "vũ hán", "trung quốc", "tq", "cách ly", "khẩu trang",
               "ca nhiễm", "dịch bệnh", "đại dịch", "phong tỏa", "nhiễm bệnh"]
# Không che "hán" đứng riêng (Bước C có): trùng "chữ Hán", "Hán Nôm", "người Hán" trong tin thường.
# Từ khóa mùa dịch còn sót (bệnh nhân, dương tính, f0...) chỉ bổ sung SAU khi xem phần [2b] của train_l2 trên ReINTEL thật.
TOPIC_RE = re.compile(r"(?<!\w)(?:" + "|".join(TOPIC_TERMS) + r")(?!\w)", re.I)
MASKS = ("none", "url", "url_topic")


def prepare_l2_text(text: str | None, mask: str = "url_topic") -> str:
    if mask not in MASKS:
        raise ValueError(f"mask phải là một trong {MASKS}")
    t = nfc(text)
    if mask in ("url", "url_topic"):
        t = URL_RE.sub(" ", t)
    if mask == "url_topic":
        t = TOPIC_RE.sub(" ", t)
    return " ".join(t.split())


# ---- Dấu hiệu trình bày: dùng chung cho lý do hiển thị, chẩn đoán [2c] và đặc trưng --with-style ----
SENSATIONAL = ["sốc", "chấn động", "rúng động", "kinh hoàng", "cực nóng", "nóng hổi", "không thể tin",
               "chưa từng có", "trước khi bị xóa", "lộ clip", "cảnh báo khẩn", "tá hỏa", "ngã ngửa"]
# Không đưa "sự thật", "tiết lộ", "cảnh báo": bài đính chính của báo chính thống dùng rất nhiều (xem stance.py).
# "tá hỏa", "ngã ngửa": từ móc câu cảm xúc điển hình của tít giật gân; [2c] đo tần suất từng từ trên ReINTEL.
# Bỏ "khẩn cấp" (05/12, theo [2c]): 72 bài ReINTEL có từ này nhưng chỉ 8% bị gắn nhãn không đáng tin (nền 16%) -
# đây là từ của văn bản công vụ ("tình trạng khẩn cấp", "công điện khẩn cấp"), không phải dấu hiệu giật gân.
# "sốc" chỉ tính khi KHÔNG phải thuật ngữ y khoa/kỹ thuật (sốc phản vệ, sốc nhiệt, sốc nhiễm khuẩn, sốc điện...).
_NOT_HYPE_AFTER = {"sốc": r"(?!\s+(?:phản vệ|nhiệt|nhiễm|thuốc|điện|tim|chấn thương|mất máu))"}
SENSATIONAL_RE = re.compile(r"(?<!\w)(?:" + "|".join(re.escape(w) + _NOT_HYPE_AFTER.get(w, "") for w in SENSATIONAL)
                            + r")(?!\w)", re.I)
SHARE_RE = re.compile(r"(?<!\w)(?:hãy\s+)?(?:chia sẻ|share|lan tỏa|truyền tay)\s+(?:ngay|gấp|rộng rãi|cho mọi người)(?!\w)",
                      re.I)
EMOJI_RE = re.compile("[\U0001F300-\U0001FAFF\u2600-\u27BF]")


def style_flags(text: str | None) -> dict:
    t = nfc(text)
    letters = [c for c in t if c.isalpha()]
    return {"n_letters": len(letters),
            "upper_ratio": sum(c.isupper() for c in letters) / len(letters) if letters else 0.0,
            "n_excl": t.count("!"),
            "sensational": sorted({m.group(0).lower() for m in SENSATIONAL_RE.finditer(t)}),
            "share": bool(SHARE_RE.search(t)),
            "n_emoji": len(EMOJI_RE.findall(t))}


# Một định nghĩa cho cả giao diện lẫn chẩn đoán: sửa ngưỡng ở đây là sửa cả hai.
CUES = {
    "caps": ("IN HOA >= 30%", lambda f: f["n_letters"] >= 30 and f["upper_ratio"] >= 0.3,
             lambda f: f"nhiều chữ IN HOA ({f['upper_ratio']:.0%} số chữ cái)"),
    "excl": (">= 3 dấu '!'", lambda f: f["n_excl"] >= 3, lambda f: f"nhiều dấu chấm than ({f['n_excl']})"),
    "sensational": ("Từ giật gân", lambda f: bool(f["sensational"]),
                    lambda f: "từ ngữ giật gân " + ", ".join(f"“{h}”" for h in f["sensational"][:4])),
    "share": ("Kêu gọi chia sẻ", lambda f: f["share"], lambda f: "lời kêu gọi chia sẻ"),
    "emoji": (">= 3 emoji", lambda f: f["n_emoji"] >= 3, lambda f: f"nhiều biểu tượng cảm xúc ({f['n_emoji']})"),
}


def fired_cues(text: str | None) -> list[str]:
    f = style_flags(text)
    return [k for k, (_, rule, _) in CUES.items() if rule(f)]


def style_reasons(text: str | None, used_in_model: bool = False) -> list[str]:
    """used_in_model=True khi mô hình đang nạp được huấn luyện với --with-style: dấu hiệu ĐÃ góp vào điểm, theo trọng
    số học từ dữ liệu (có thể kéo lên hoặc kéo xuống), nên không ghi "cần lưu ý" hay "không tính vào điểm"."""
    f = style_flags(text)
    parts = [say(f) for _, rule, say in CUES.values() if rule(f)]
    if not parts:
        return []
    head = ("Dấu hiệu trình bày phát hiện được (đã tính trong điểm, theo trọng số mô hình học từ ReINTEL): "
            if used_in_model else "Dấu hiệu trình bày cần lưu ý (không tính vào điểm): ")
    return [head + "; ".join(parts)]


def style_matrix(texts) -> "np.ndarray":
    """Đặc trưng số cho mô hình --with-style. Cố ý KHÔNG có độ dài: trong ReINTEL bài ngắn hiếm khi bị gắn nhãn
    không đáng tin (do cách gán nhãn), đưa độ dài vào sẽ dạy mô hình "ngắn = đáng tin"."""
    import numpy as np
    rows = []
    for t in texts:
        f = style_flags(t)
        rows.append([f["upper_ratio"] if f["n_letters"] >= 10 else 0.0, math.log1p(f["n_excl"]),
                     math.log1p(f["n_emoji"]), float(len(f["sensational"])), float(f["share"])])
    return np.asarray(rows, dtype=float)


STYLE_FEATURES = ["tỉ lệ IN HOA", "số '!' (log)", "số emoji (log)", "số từ giật gân", "kêu gọi chia sẻ"]


# ---- Mô hình ----
_BUNDLE: dict | None = None
TRAIN_HINT = "python -m backend.train_l2 <đường dẫn reintel_train.csv>"


def load(path: str | Path | None = None) -> dict:
    """Nạp mô hình L2 (joblib) - gọi 1 lần lúc khởi động. Thiếu file -> FileNotFoundError."""
    global _BUNDLE
    p = Path(path or config.L2_MODEL_PATH)
    if not p.exists():
        raise FileNotFoundError(f"Chưa có mô hình Lớp 2 tại {p}. Tạo bằng: {TRAIN_HINT}")
    import joblib
    import sklearn
    bundle = joblib.load(p)
    if bundle.get("sklearn") != sklearn.__version__:
        log.warning("Mô hình L2 tạo bằng scikit-learn %s, máy đang dùng %s: nên huấn luyện lại",
                    bundle.get("sklearn"), sklearn.__version__)
    _BUNDLE = bundle
    return bundle


def unload() -> None:
    global _BUNDLE
    _BUNDLE = None


def predict_proba(texts: list[str]) -> list[float]:
    """P(không đáng tin) đã hiệu chuẩn cho từng văn bản thô."""
    if _BUNDLE is None:
        load()
    prepared = [prepare_l2_text(t, _BUNDLE["mask"]) for t in texts]
    return [float(p) for p in _BUNDLE["model"].predict_proba(prepared)[:, 1]]


BAND_TEXT = {"canh_bao": "có nhiều nét giống các bài đăng bị gắn nhãn không đáng tin",
             "trung_tinh": "không nghiêng rõ về phía đáng tin hay không đáng tin",
             "tin_cay": "gần với các bài đăng được gắn nhãn đáng tin"}


def _band(p: float, with_style: bool = False) -> str:
    """Diễn giải theo bảng tin cậy (xem config): đa số văn bản có P thấp, nên điểm 80-90 là mức BÌNH THƯỜNG;
    tín hiệu đáng chú ý là khi P >= L2_FLAG_P (điểm <= 70). Xếp mức trên điểm đã làm tròn, đúng như scoring."""
    subject = "Cách dùng từ và cách trình bày" if with_style else "Cách dùng từ"
    return f"{subject} {BAND_TEXT[l2_band(round(1.0 - p, 4))]}"


VI_MARKED = set("ăâđêôơưáàảãạấầẩẫậắằẳẵặéèẻẽẹếềểễệíìỉĩịóòỏõọốồổỗộớờởỡợúùủũụứừửữựýỳỷỹỵ")
MIN_VI_SHARE = 0.15


def looks_vietnamese(text: str) -> bool:
    """Chạy thật 07/12: trang rao bán tên miền tiếng Anh (vnexpres.net) được Lớp 2 chấm 93 vì mô hình không biết từ tiếng
    Anh, điểm rơi về mức nền. Tiếng Việt có dấu: thường trên 40% âm tiết mang dấu/chữ riêng; tiếng Anh gần 0%."""
    # NFC trước: chữ tổ hợp (NFD, hay gặp ở HTML cũ / chép từ macOS) tách dấu ra ký tự riêng, tỉ lệ tụt từ 0,75 xuống 0,06
    words = [w for w in re.findall(r"[^\W\d_]+", nfc(text).lower())]
    return bool(words) and sum(any(c in VI_MARKED for c in w) for w in words) / len(words) >= MIN_VI_SHARE


def analyze(ctx: AnalysisContext) -> LanguageResult:
    if ctx.input_type == InputType.url:
        scope = "title_and_sapo"
        text = ". ".join(p.strip() for p in (ctx.title, ctx.sapo) if p and p.strip())
        if not text:
            if ctx.fetch_kind == "dead":
                return LanguageResult(status=LayerStatus.not_applicable, analyzed_scope=scope, reasons=[
                    "Đường link không dẫn tới bài viết nào nên không có nội dung để chấm cách viết"])
            if not (ctx.text or "").strip():  # tải trang thất bại / Lớp 1 chưa chạy: là lỗi, không phải "không áp dụng"
                return LanguageResult(status=LayerStatus.error, analyzed_scope=scope,
                                      reasons=["Chưa lấy được nội dung trang nên chưa chấm được cách viết"])
            return LanguageResult(status=LayerStatus.not_applicable, analyzed_scope=scope,
                                  reasons=["Trang không có tiêu đề và sapo rõ ràng để chấm cách viết"])
    else:
        scope, text = "full_text", ctx.text
    n = count_words(text)
    if n < config.L2_MIN_WORDS:
        where = "Tiêu đề và sapo" if scope == "title_and_sapo" else "Văn bản"
        return LanguageResult(status=LayerStatus.not_applicable, analyzed_scope=scope, reasons=[
            f"{where} có {n} từ, quá ngắn để đánh giá cách viết (cần từ {config.L2_MIN_WORDS} từ)"])
    if not looks_vietnamese(text):
        where = "Tiêu đề và sapo" if scope == "title_and_sapo" else "Văn bản"
        return LanguageResult(status=LayerStatus.not_applicable, analyzed_scope=scope, reasons=[
            f"{where} không phải tiếng Việt có dấu nên Lớp 2 không chấm (mô hình chỉ học trên bài tiếng Việt có dấu)"])
    if _BUNDLE is None:
        try:
            load()
        except FileNotFoundError as e:
            return LanguageResult(status=LayerStatus.error, analyzed_scope=scope, reasons=[str(e)])
    p = predict_proba([text])[0]
    with_style = bool(_BUNDLE.get("with_style"))
    reasons = [_band(p, with_style) + " (so với bài đăng mạng xã hội đã gắn nhãn trong bộ ReINTEL)"]
    reasons += style_reasons(text, used_in_model=with_style)
    if scope == "title_and_sapo":
        reasons.append("Chỉ chấm tiêu đề và sapo, không chấm toàn bài"
                       + {"doan_dau": "; trang không có sapo riêng nên dùng đoạn mở đầu bài",
                          "nguoi_dung_dan": "; tiêu đề và sapo do người dùng dán vì hệ thống không tự đọc được trang"
                          }.get(ctx.sapo_source, ""))
    score = round(1.0 - p, 4)
    return LanguageResult(status=LayerStatus.scored, score=score, band=l2_band(score), reasons=reasons,
                          analyzed_scope=scope)


# ---- Giải thích theo từ: từ nào kéo điểm lên/xuống (dùng để chấm thử, Chương 4 và trả lời "vì sao") ----
def _base_pipelines(model) -> list:
    cals = getattr(model, "calibrated_classifiers_", None)
    if cals is None:
        return [model]
    return [getattr(c, "estimator", None) or getattr(c, "base_estimator") for c in cals]


def _tfidf_and_coef(pipe):
    steps = pipe.named_steps
    vec = steps["tfidfvectorizer"] if "tfidfvectorizer" in steps else steps["featureunion"].transformer_list[0][1]
    return vec, steps["logisticregression"].coef_[0][:len(vec.vocabulary_)]


def explain(text: str, k: int = 6) -> dict:
    """Điểm + các từ/cụm đóng góp nhiều nhất (giá trị TF-IDF x hệ số, trung bình trên 5 mô hình con của bộ hiệu chuẩn).
    Đóng góp tính trên điểm thô TRƯỚC hiệu chuẩn; hiệu chuẩn chỉ co giãn đơn điệu nên thứ tự vẫn đúng."""
    if _BUNDLE is None:
        load()
    prepared = prepare_l2_text(text, _BUNDLE["mask"])
    p = predict_proba([text])[0]
    pipes, contrib = _base_pipelines(_BUNDLE["model"]), {}
    for pipe in pipes:
        vec, coef = _tfidf_and_coef(pipe)
        x = vec.transform([prepared])
        names = vec.get_feature_names_out()
        for j, v in zip(x.indices, x.data):
            contrib[names[j]] = contrib.get(names[j], 0.0) + float(v * coef[j]) / len(pipes)
    items = sorted(contrib.items(), key=lambda kv: kv[1])
    score = round(1.0 - p, 4)
    return {"p": round(p, 4), "score": score, "band": l2_band(score), "n_words": count_words(text),
            "n_terms": len(contrib), "cues": fired_cues(text),
            "keo_ve_khong_dang_tin": [(t, round(c, 3)) for t, c in reversed(items) if c > 0][:k],
            "keo_ve_dang_tin": [(t, round(c, 3)) for t, c in items if c < 0][:k]}


def read_paragraphs(path: str | Path) -> list[str]:
    """Đọc file UTF-8: mỗi đoạn cách nhau 1 dòng trống; dòng bắt đầu bằng '#' là chú thích (in kèm, không chấm)."""
    blocks, cur = [], []
    for line in Path(path).read_text(encoding="utf-8-sig").splitlines() + [""]:
        if line.strip():
            cur.append(line.rstrip())
        elif cur:
            blocks.append("\n".join(cur))
            cur = []
    return blocks


def _main(argv=None) -> None:
    import argparse
    ap = argparse.ArgumentParser(description="Chấm thử Lớp 2 và xem từ nào kéo điểm lên/xuống")
    ap.add_argument("text", nargs="?", help="đoạn văn cần chấm (đặt trong ngoặc kép)")
    ap.add_argument("--file", help="file UTF-8, mỗi đoạn cách nhau 1 dòng trống; dòng '#' là chú thích")
    ap.add_argument("--model", default=None, help="đường dẫn mô hình (mặc định config.L2_MODEL_PATH)")
    a = ap.parse_args(argv)
    if not a.text and not a.file:
        ap.error("cần một đoạn văn hoặc --file")
    b = load(a.model)
    print(f"Mô hình: {b['version']} (mask={b['mask']}, học trên {b.get('n_fit', '?')} bài)\n")
    blocks = read_paragraphs(a.file) if a.file else [a.text]
    i = 0
    for block in blocks:
        notes = [ln[1:].strip() for ln in block.splitlines() if ln.startswith("#")]
        text = "\n".join(ln for ln in block.splitlines() if not ln.startswith("#")).strip()
        if not text:          # khối chỉ có chú thích (vd phần đầu file): không chấm, không đánh số
            continue
        i += 1
        e = explain(text)
        print(f"--- Đoạn {i}" + (f" | {' / '.join(notes)}" if notes else "") + f" ({e['n_words']} từ) ---")
        print(f"    {text[:150]}{'…' if len(text) > 150 else ''}")
        print(f"    Điểm Lớp 2: {e['score'] * 100:.0f}/100 (P = {e['p']:.2f}) -> {BAND_TEXT[e['band']]}")
        if e["n_words"] < config.L2_MIN_WORDS:
            print(f"    (Dưới {config.L2_MIN_WORDS} từ: hệ thống thật sẽ KHÔNG chấm đoạn này; số trên chỉ để tham khảo)")
        print("    Kéo về 'không đáng tin': " + (", ".join(f"{t} (+{c:.2f})" for t, c in e["keo_ve_khong_dang_tin"])
                                                 or "không có từ nào"))
        print("    Kéo về 'đáng tin':       " + (", ".join(f"{t} ({c:.2f})" for t, c in e["keo_ve_dang_tin"])
                                                 or "không có từ nào"))
        print(f"    Mô hình nhận ra {e['n_terms']} từ/cụm; dấu hiệu trình bày (không tính điểm): "
              + (", ".join(CUES[c][0] for c in e["cues"]) or "không có") + "\n")


if __name__ == "__main__":
    _main()
