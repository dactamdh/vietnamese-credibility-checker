"""Cấu hình tập trung: trọng số chuyên gia, ngưỡng, khóa trần, cờ tính năng.

Mọi giá trị có thể ghi đè bằng biến môi trường (xem .env.example).
Trọng số và ngưỡng phải được commit Git TRƯỚC khi chạy Test (tag v1.0-eval-freeze).
"""
import math
import os
from dataclasses import dataclass, field

try:  # đọc file .env ở thư mục chạy lệnh nếu có python-dotenv
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass


def _flag(name: str, default: str = "0") -> bool:
    return os.getenv(name, default).strip().lower() in ("1", "true", "yes", "on")


def _float_or_none(name: str):
    v = os.getenv(name, "").strip()
    if not v:
        return None
    x = float(v)
    return None if math.isnan(x) else x


# ---- Trọng số chuyên gia cố định (mục 4.3 v4) ----
WEIGHTS = {"source": 0.25, "language": 0.20, "factcheck": 0.30, "crosssource": 0.25}

# ---- Thang phân mức ----
LEVEL_HIGH = 0.75      # [0.75, 1.00] CAO
LEVEL_MEDIUM = 0.45    # [0.45, 0.74] TRUNG BÌNH; < 0.45 THẤP

# ---- Khóa trần (mục 4.3 v4) ----
OVERRIDE_CAP = 0.25    # Ưu tiên 1: Override cứng Lớp 3
UNVERIFIED_CAP = 0.74  # Ưu tiên 3: Lớp 3 và Lớp 4 đều không đối chiếu được

# ---- Lớp 3: ngưỡng cosine, chọn trên Dev riêng của Lớp 3 (Tuần 3). None = chưa chọn -> không override ----
TAU_L3 = _float_or_none("TAU_L3")
MOCK_TAU_L3 = 0.85     # chỉ dùng ở chế độ mock để minh họa kịch bản override

# ---- Đầu vào ----
MIN_INPUT_WORDS = 5   # chỉ chặn đầu vào rỗng/vô nghĩa; tít báo, tin 1 dòng vẫn được kiểm tra (chốt 02/12)
L2_MIN_WORDS = 15     # dưới mức này Lớp 2 'không áp dụng'. Chốt 05/12: dưới 15 từ ReINTEL chỉ có khoảng 14 bài
                      # nhãn 1, AUC 0,62-0,74 với CI rộng -> chưa đủ căn cứ áp dụng (l2_report.json, mục length)
# Dải diễn giải P(không đáng tin) của Lớp 2, lấy từ bảng tin cậy mô hình v1 (tập thử 831 bài, tỉ lệ nền 11,7%):
#   P < 0,10 -> thực tế 2% là nhãn 1 ("gần bài đáng tin"); 0,10-0,30 -> 8-17% (quanh mức nền, "không nghiêng rõ");
#   P >= 0,30 -> khoảng 50% ("nhiều nét giống bài không đáng tin"). Chỉ đổi câu chữ giải thích, KHÔNG đổi điểm.
L2_RELIABLE_P = 0.10
L2_FLAG_P = 0.30
# Mô hình Lớp 2 do `python -m backend.train_l2` tạo ra; không lên GitHub (*.joblib trong .gitignore)
L2_MODEL_PATH = os.getenv("L2_MODEL_PATH", os.path.join(os.path.dirname(__file__), "data", "l2_model.joblib"))
# Mạng xã hội đóng (chặn bot, trafilatura không lấy được nội dung) -> từ chối URL, hướng dẫn dán văn bản.
CLOSED_SOCIAL_DOMAINS = ("facebook.com", "fb.com", "fb.watch", "messenger.com", "tiktok.com", "zalo.me",
                         "instagram.com", "threads.net")
CROSS_WINDOW_HOURS = 48

# ---- v4.1: luật rời rạc cho trường hợp Lớp 4 REFUTE (BLOCK_HIGH bật sẵn; MULTI_SOURCE_CAP chờ Dev) ----
# v4 chỉ ghi "trừ điểm mạnh + banner". Tính tay: URL, L1=1.0, L2=0.95, L3 no_match, L4 REFUTE (điểm 0) -> 0.63.
# Không dùng hệ số trừ liên tục: không có tập Dev nào có đủ điểm L1/L2 để chỉnh nó hợp lệ (Tập 3 là Test).
# Chỉ 2 luật cấu trúc; quyết bật/tắt, ghi thành mục v4.1 và commit trước tag v1.0-eval-freeze.
REFUTE_BLOCK_HIGH = _flag("REFUTE_BLOCK_HIGH", "1")   # (a) BẬT từ 01/12 (chốt trước khi đo): có REFUTE thì không bao giờ CAO
REFUTE_MULTI_SOURCE_CAP = _float_or_none("REFUTE_MULTI_SOURCE_CAP")              # (b) vd 0.44
REFUTE_MULTI_SOURCE_MIN = int(os.getenv("REFUTE_MULTI_SOURCE_MIN", "2"))         # số nguồn REFUTE độc lập tối thiểu cho (b)

# ---- Cờ tính năng ----
MOCK_MODE = _flag("MOCK_MODE", "1")
ENABLE_NLI = _flag("ENABLE_NLI", "0")
ENABLE_OCR = _flag("ENABLE_OCR", "0")
ENABLE_SCHEDULER = _flag("ENABLE_SCHEDULER", "0")
CORS_ORIGINS = [o.strip() for o in os.getenv("CORS_ORIGINS", "http://localhost:5173,http://127.0.0.1:5173").split(",") if o.strip()]


@dataclass(frozen=True)
class ScoringConfig:
    """Gói tham số cho scoring.combine(); tách riêng để phân tích độ nhạy ±0.10 và ablation không phải sửa code."""
    weights: dict = field(default_factory=lambda: dict(WEIGHTS))
    level_high: float = LEVEL_HIGH
    level_medium: float = LEVEL_MEDIUM
    override_cap: float = OVERRIDE_CAP
    unverified_cap: float = UNVERIFIED_CAP
    tau_l3: float | None = TAU_L3
    refute_block_high: bool = REFUTE_BLOCK_HIGH
    refute_multi_source_cap: float | None = REFUTE_MULTI_SOURCE_CAP
    refute_multi_source_min: int = REFUTE_MULTI_SOURCE_MIN
