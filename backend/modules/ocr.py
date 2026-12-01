"""Cổng 3 - OCR cục bộ (mở rộng có điều kiện, chỉ tích hợp Tuần 5 nếu thử 10 ảnh ở Tuần 3 đạt).

POST /api/v1/ocr nhận ảnh -> trả extracted_text để người dùng sửa -> gửi lại /api/v1/analyze với input_type='ocr_text'.
Không gửi ảnh cho bên thứ ba.
"""


def extract_text(image_bytes: bytes) -> str:
    raise NotImplementedError("OCR: chỉ bật khi ENABLE_OCR=1 (Tuần 5)")
