"""Hợp đồng dữ liệu POST /api/v1/analyze (mục 5 v4), cài bằng Pydantic v2.

Bổ sung so với ví dụ JSON trong v4 (đều là trường thêm, không đổi trường cũ):
- overall.score_raw, overall.caps_applied: để Chương 5 truy vết vì sao điểm bị khóa trần.
- factcheck.top_cosine / verdict / key_entities_matched: 3 điều kiện của Override cứng.
- crosssource.supporting_sources_count / refuting_sources_count: phục vụ banner và luật v4.1.
- mock_mode: giao diện hiện cảnh báo "dữ liệu giả lập" để không demo nhầm kết quả mock.
- overall.score = null khi CHƯA ĐỦ BẰNG CHỨNG (THẤP và CHƯA ĐỦ BẰNG CHỨNG là 2 trạng thái tách biệt).
"""
from enum import Enum
from typing import Literal, Optional
from urllib.parse import urlparse

from pydantic import BaseModel, Field, model_validator

from . import config
from .utils.text_norm import count_words, nfc


class InputType(str, Enum):
    url = "url"
    text = "text"
    ocr_text = "ocr_text"


class LayerStatus(str, Enum):
    scored = "scored"
    not_applicable = "not_applicable"
    no_match = "no_match"
    error = "error"


class TrustLevel(str, Enum):
    HIGH = "HIGH"
    MEDIUM = "MEDIUM"
    LOW = "LOW"
    INSUFFICIENT_EVIDENCE = "INSUFFICIENT_EVIDENCE"


class Stance(str, Enum):
    SUPPORT = "SUPPORT"
    REFUTE = "REFUTE"
    NEUTRAL = "NEUTRAL"
    provenance_match = "provenance_match"


# ---------------- Request ----------------
class AnalyzeRequest(BaseModel):
    input_type: InputType
    url: Optional[str] = None
    text: Optional[str] = None

    @model_validator(mode="after")
    def _check(self):
        if self.input_type == InputType.url:
            if not self.url:
                raise ValueError("input_type='url' cần trường url")
            p = urlparse(self.url.strip())
            if p.scheme not in ("http", "https") or not p.netloc:
                raise ValueError("url phải bắt đầu bằng http:// hoặc https://")
            host = (p.hostname or "").lower()
            if any(host == d or host.endswith("." + d) for d in config.CLOSED_SOCIAL_DOMAINS):
                raise ValueError("Hệ thống không đọc được bài đăng trên mạng xã hội đóng (Facebook, TikTok, Zalo...). "
                                 "Hãy sao chép nội dung bài đăng và dùng ô 'Dán văn bản'.")
            self.url = self.url.strip()
            # 10/12: văn bản đi kèm URL = tiêu đề + sapo người dùng dán khi trang chặn tải tự động (source.use_pasted)
            if self.text is not None:
                self.text = nfc(self.text).strip() or None
            if self.text is not None and count_words(self.text) < config.MIN_INPUT_WORDS:
                raise ValueError(f"Nội dung dán kèm đường link cần tối thiểu {config.MIN_INPUT_WORDS} từ")
        else:
            if not self.text or not self.text.strip():
                raise ValueError(f"input_type='{self.input_type.value}' cần trường text")
            self.text = nfc(self.text).strip()
            n = count_words(self.text)
            if n < config.MIN_INPUT_WORDS:
                raise ValueError(f"Văn bản cần tối thiểu {config.MIN_INPUT_WORDS} từ (hiện có {n})")
        return self


# ---------------- Layers ----------------
class Evidence(BaseModel):
    title: Optional[str] = None
    source_name: Optional[str] = None
    url: Optional[str] = None
    published_at: Optional[str] = None
    similarity: Optional[float] = None
    stance: Optional[Stance] = None
    is_independent_source: Optional[bool] = None
    claim_id: Optional[str] = None
    verdict: Optional[str] = None
    matched_entities: Optional[list[str]] = None
    note: Optional[str] = None


Band = Literal["tin_cay", "trung_tinh", "canh_bao"]


class LayerResult(BaseModel):
    status: LayerStatus
    score: Optional[float] = Field(default=None, ge=0.0, le=1.0)
    # Mức diễn giải RIÊNG của lớp (06/12), giao diện tô màu điểm từng thẻ theo trường này chứ không theo ngưỡng điểm
    # tổng: Lớp 2 theo 3 dải xác suất (scoring.l2_band), Lớp 1 theo nhóm tên miền. None = không tô màu.
    band: Optional[Band] = None
    reasons: list[str] = Field(default_factory=list)
    evidences: list[Evidence] = Field(default_factory=list)

    @model_validator(mode="after")
    def _score_matches_status(self):
        if self.status == LayerStatus.scored and self.score is None:
            raise ValueError("status='scored' bắt buộc có score")
        if self.status != LayerStatus.scored and self.score is not None:
            raise ValueError(f"status='{self.status.value}' không được có score")
        if self.status != LayerStatus.scored and self.band is not None:
            raise ValueError(f"status='{self.status.value}' không được có band")
        return self


class SourceResult(LayerResult):
    # Lý do kích hoạt luật khóa nguồn (scoring.py): None = không khóa. 'dead_link' (10/12): đường link không tồn tại.
    source_lock_reason: Optional[Literal["warned_domain", "impersonation", "ip_address", "dead_link"]] = None
    domain_group: Optional[Literal["A", "B", "D", "unknown"]] = None
    # Kết quả tải trang (10/12): 'ok' | 'dead' (đã xác nhận không có bài) | 'blocked' (trang chặn tải tự động) |
    # 'unavailable' (lỗi tạm thời, tệp PDF) | 'unsafe' (địa chỉ bị từ chối). None = đầu vào không phải URL.
    # 'not_article' = ảnh, video, âm thanh... (tệp PDF tính là 'unavailable' để dán được).
    fetch_status: Optional[Literal["ok", "dead", "blocked", "unavailable", "unsafe", "not_article"]] = None


class LanguageResult(LayerResult):
    analyzed_scope: Literal["full_text", "title_and_sapo"] = "full_text"


class FactcheckResult(LayerResult):
    top_cosine: Optional[float] = None
    verdict: Optional[str] = None             # "SAI" | "ĐÚNG" | "GÂY HIỂU NHẦM" ... theo factcheck_db.csv
    key_entities_matched: Optional[bool] = None


class CrossSourceResult(LayerResult):
    stance_method: Literal["rule_v1", "rule_plus_nli"] = "rule_v1"
    independent_sources_count: int = 0
    supporting_sources_count: int = 0
    refuting_sources_count: int = 0
    provenance_matched: bool = False


class Layers(BaseModel):
    source: SourceResult
    language: LanguageResult
    factcheck: FactcheckResult
    crosssource: CrossSourceResult


# ---------------- Response ----------------
class ExtractedMetadata(BaseModel):
    title: Optional[str] = None
    domain: Optional[str] = None
    publish_date: Optional[str] = None
    word_count: Optional[int] = None
    author: Optional[str] = None
    sapo: Optional[str] = None          # đúng đoạn sapo đã đưa cho Lớp 2 (cùng tiêu đề)
    # Sapo đưa cho Lớp 2 lấy từ đâu: 'the_sapo' (thẻ sapo trên trang) | 'mo_ta_meta' (og/meta description) |
    # 'doan_dau' (đoạn mở đầu bài) | 'nguoi_dung_dan' (trang chặn tải, người dùng dán tiêu đề + sapo).
    # Dùng để báo cáo độ phủ khi chạy thử nhiều URL.
    sapo_source: Optional[str] = None
    final_url: Optional[str] = None     # chỉ có khi link chuyển hướng sang địa chỉ khác


class Overall(BaseModel):
    score: Optional[float] = None
    # Điểm nguyên /100 (làm tròn nửa lên từ score). Giao diện hiển thị đúng số này và MỨC được xếp theo số này.
    score_100: Optional[int] = None
    score_raw: Optional[float] = None
    trust_level: TrustLevel
    trust_label_vi: str
    # Ngưỡng đã dùng để xếp mức, theo điểm /100 (vd {"high": 70, "medium": 40}); giao diện vẽ thanh điểm từ đây.
    level_thresholds: dict[str, int] = Field(default_factory=dict)
    content_unverified: bool = False
    unverified_badge_vi: Optional[str] = None
    override_triggered: bool = False
    source_lock_triggered: bool = False
    contradiction_banner: bool = False
    summary_explanation: str
    # Cùng câu giải thích nhưng ý cần nhấn mạnh (kết luận, việc nên làm) nằm trong **...** để giao diện in đậm (10/12).
    summary_marked: Optional[str] = None
    applied_weights: dict[str, float]
    caps_applied: list[str] = Field(default_factory=list)


class TimingMs(BaseModel):
    fetch_ms: int = 0
    analysis_ms: int = 0
    total_ms: int = 0


class AnalyzeResponse(BaseModel):
    request_id: str
    input_type: InputType
    mock_mode: bool
    extracted_metadata: Optional[ExtractedMetadata] = None
    overall: Overall
    layers: Layers
    timing_ms: TimingMs
