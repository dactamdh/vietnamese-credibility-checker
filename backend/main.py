"""FastAPI app.

Chạy từ thư mục gốc repo:
    uvicorn backend.main:app --reload
Swagger: http://127.0.0.1:8000/docs
"""
import logging
from contextlib import asynccontextmanager
from typing import Optional

from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import RedirectResponse

from . import config, mocks, pipeline, scheduler
from .modules import factcheck, language
from .schemas import AnalyzeRequest, AnalyzeResponse

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("main")


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Pre-warm nhóm lõi (e5-small + mô hình L2) để request đầu tiên không bị khựng khi bảo vệ.
    if not config.MOCK_MODE:
        for name, loader in (("Lớp 2", language.load), ("Lớp 3", factcheck.load)):
            try:
                loader()
                log.info("Đã nạp %s", name)
            except NotImplementedError:
                log.warning("%s chưa cài - lớp này sẽ trả status=error", name)
            except FileNotFoundError as e:  # chưa huấn luyện / chưa chép mô hình vào backend/data
                log.warning("%s: %s - lớp này sẽ trả status=error", name, e)
    if config.ENABLE_SCHEDULER:
        scheduler.start()
    log.info("MOCK_MODE=%s ENABLE_NLI=%s ENABLE_OCR=%s TAU_L3=%s", config.MOCK_MODE, config.ENABLE_NLI,
             config.ENABLE_OCR, config.TAU_L3)
    yield
    scheduler.stop()


app = FastAPI(title="Hệ thống hỗ trợ đánh giá độ tin cậy thông tin tiếng Việt", version="0.1.0", lifespan=lifespan)
app.add_middleware(CORSMiddleware, allow_origins=config.CORS_ORIGINS, allow_methods=["GET", "POST"], allow_headers=["*"])


@app.get("/", include_in_schema=False)
def root():
    return RedirectResponse("/docs")


@app.get("/api/v1/health")
def health():
    return {"status": "ok", "mock_mode": config.MOCK_MODE, "tau_l3": config.TAU_L3,
            "flags": {"nli": config.ENABLE_NLI, "ocr": config.ENABLE_OCR, "scheduler": config.ENABLE_SCHEDULER},
            "mock_scenarios": mocks.SCENARIOS if config.MOCK_MODE else {}}


@app.post("/api/v1/analyze", response_model=AnalyzeResponse)
def analyze(req: AnalyzeRequest,
            mock_scenario: Optional[str] = Query(None, description="Chỉ dùng khi MOCK_MODE=1. Giá trị: " + ", ".join(mocks.SCENARIOS))):
    if mock_scenario is not None and mock_scenario not in mocks.SCENARIOS:
        raise HTTPException(422, f"mock_scenario phải là một trong: {', '.join(mocks.SCENARIOS)}")
    if mock_scenario and mocks.input_kind(req.input_type) not in mocks.SCENARIOS[mock_scenario]["ap_dung"]:
        raise HTTPException(422, f"Kịch bản '{mocks.SCENARIOS[mock_scenario]['nhan']}' không dùng cho loại đầu vào này")
    return pipeline.run(req, mock_scenario if config.MOCK_MODE else None)


@app.post("/api/v1/ocr")
def ocr():
    if not config.ENABLE_OCR:
        raise HTTPException(404, "OCR chưa bật (ENABLE_OCR=0)")
    raise HTTPException(501, "OCR: Tuần 5")
