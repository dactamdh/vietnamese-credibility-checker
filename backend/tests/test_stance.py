from backend.modules.stance import rule_v1
from backend.schemas import Stance


def test_prefix_patterns():
    assert rule_v1("Bác bỏ thông tin tăng thuế chuyển khoản") == Stance.REFUTE
    assert rule_v1("“Không có chuyện” bắt cóc trẻ em ở Phú Thọ") == Stance.REFUTE
    assert rule_v1("[Video] Đính chính về số liệu dân số") == Stance.REFUTE


def test_suffix_pattern():
    assert rule_v1("Thông tin cấm xe máy năm 2027 là tin đồn thất thiệt!") == Stance.REFUTE


def test_not_at_start_is_not_refute():
    assert rule_v1("Quốc hội thảo luận luật mới để bác bỏ tin giả trên mạng") is None
    assert rule_v1("Bác sĩ khuyến cáo uống đủ nước") is None   # 'bác' không phải 'bác bỏ'


def test_format_tags_stripped():
    assert rule_v1("Clip: Không có chuyện sập cầu") == Stance.REFUTE
    assert rule_v1("(Infographic) Sự thật về tin nhắn trúng thưởng") == Stance.REFUTE
