"""Điều phối 1 lượt phân tích: chuẩn bị ngữ cảnh -> 4 lớp -> gộp điểm -> đóng gói response + timing."""
import logging
import time
import uuid
from dataclasses import replace
from datetime import datetime
from urllib.parse import urlparse

from . import config, mocks, scoring
from .config import ScoringConfig
from .context import AnalysisContext
from .modules import crosssource, factcheck, language, source
from .schemas import (AnalyzeRequest, AnalyzeResponse, CrossSourceResult, ExtractedMetadata, FactcheckResult, InputType,
                      LanguageResult, Layers, LayerStatus, SourceResult, TimingMs)
from .utils.text_norm import count_words

log = logging.getLogger("pipeline")


def _request_id() -> str:
    return f"req_{datetime.now():%Y%m%d_%H%M%S}_{uuid.uuid4().hex[:6]}"


def _safe(fn, result_cls, *args):
    """Một lớp lỗi không được làm hỏng cả request: trả status='error' và lớp đó bị loại khỏi gộp điểm."""
    try:
        return fn(*args)
    except NotImplementedError as e:
        return result_cls(status=LayerStatus.error, reasons=[f"Chưa cài đặt: {e}"])
    except Exception as e:  # noqa: BLE001
        log.exception("Lớp %s lỗi", result_cls.__name__)
        return result_cls(status=LayerStatus.error, reasons=[f"Lỗi khi phân tích: {type(e).__name__}"])


def run(req: AnalyzeRequest, mock_scenario: str | None = None, cfg: ScoringConfig | None = None) -> AnalyzeResponse:
    t0 = time.perf_counter()
    cfg = cfg or ScoringConfig()
    is_url = req.input_type == InputType.url
    fetch_ms = 0
    # Văn bản thuần quá ngắn: Lớp 2 đứng ngoài, quyết định TRƯỚC khi gọi mô hình để không tốn suy luận vô ích.
    # Lớp 3/4 vẫn chạy, trọng số tự chuẩn hóa lại. Với URL, Lớp 2 chấm tiêu đề + sapo và tự áp ngưỡng (Tuần 2).
    short_text_l2 = None
    if not is_url:
        n = count_words(req.text or "")
        if n < config.L2_MIN_WORDS:
            short_text_l2 = LanguageResult(status=LayerStatus.not_applicable, reasons=[
                f"Văn bản có {n} từ, quá ngắn để đánh giá cách viết (cần từ {config.L2_MIN_WORDS} từ)"])

    if config.MOCK_MODE:
        layers, meta = mocks.build(mock_scenario or "auto", req.input_type, req.url)
        if short_text_l2 is not None:
            layers.language = short_text_l2
        if cfg.tau_l3 is None:
            cfg = replace(cfg, tau_l3=config.MOCK_TAU_L3)
    else:
        # URL: văn bản gửi kèm CHỈ là nội dung dán dự phòng, chỉ vào ctx qua source.use_pasted khi trang chặn tải (10/12).
        # Gán thẳng vào ctx.text thì link 404 / IP nội bộ vẫn mang đoạn dán bị từ chối sang word_count, Lớp 2, Lớp 3/4.
        ctx = AnalysisContext(input_type=req.input_type, url=req.url, text="" if is_url else (req.text or ""))
        src_err = None
        if is_url:
            tf = time.perf_counter()
            try:
                source.fetch(ctx)
            except NotImplementedError as e:
                src_err = e
            except Exception as e:  # noqa: BLE001 - không tải được trang: Lớp 1 vẫn chấm phần không cần nội dung trang
                if not isinstance(e, source.FetchError):
                    log.exception("Lỗi khi đọc trang %s", req.url)
                ctx.fetch_error = source.describe_error(e)
                ctx.fetch_kind = getattr(e, "kind", "unavailable")
                # Trang chặn tải tự động: dùng tiêu đề + sapo người dùng dán (nếu có). Link không tồn tại thì không nhận.
                if req.text and ctx.fetch_kind in source.PASTE_OK:
                    source.use_pasted(ctx, req.text)
            fetch_ms = int((time.perf_counter() - tf) * 1000)
        if not is_url:
            src = SourceResult(status=LayerStatus.not_applicable, reasons=["Đầu vào là văn bản, không có nguồn đăng tải"])
        elif isinstance(src_err, NotImplementedError):
            src = SourceResult(status=LayerStatus.error, reasons=[f"Chưa cài đặt: {src_err}"])
        else:
            # Lớp 1 tự quyết khi không tải được trang: tên miền bị cảnh báo / giả dạng vẫn bị chấm thấp, còn lại trả lỗi
            # (không cộng điểm nguồn cho trang không tồn tại).
            src = _safe(source.analyze, SourceResult, ctx)
        layers = Layers(
            source=src,
            language=short_text_l2 or _safe(language.analyze, LanguageResult, ctx),
            factcheck=_safe(factcheck.analyze, FactcheckResult, ctx, cfg.tau_l3),
            crosssource=_safe(crosssource.analyze, CrossSourceResult, ctx),
        )
        if is_url and not ctx.domain:   # dự phòng khi Lớp 1 lỗi trước khi kịp đọc tên miền
            host = (urlparse(req.url).hostname or "").lower()
            ctx.domain = host[4:] if host.startswith("www.") else host or None
        meta = ExtractedMetadata(title=ctx.title, domain=ctx.domain, publish_date=ctx.publish_date,
                                 word_count=count_words(ctx.text) if ctx.text else None, author=ctx.author,
                                 sapo=ctx.sapo, sapo_source=ctx.sapo_source,
                                 final_url=ctx.final_url if ctx.final_url and ctx.final_url != req.url else None
                                 ) if is_url else None
        if meta is not None and not any(meta.model_dump().values()):
            meta = None

    overall = scoring.combine(layers, cfg)
    total_ms = int((time.perf_counter() - t0) * 1000)
    return AnalyzeResponse(
        request_id=_request_id(), input_type=req.input_type, mock_mode=config.MOCK_MODE, extracted_metadata=meta,
        overall=overall, layers=layers,
        timing_ms=TimingMs(fetch_ms=fetch_ms, analysis_ms=max(total_ms - fetch_ms, 0), total_ms=total_ms),
    )
