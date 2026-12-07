import pytest


@pytest.fixture(autouse=True)
def _no_network(monkeypatch, tmp_path):
    """Không test nào được gọi mạng thật (06/12, Lớp 1 + RDAP). Mặc định: tên miền không phân giải được, tải trang và RDAP
    báo lỗi. Test cần phản hồi cụ thể thì tự thay source._resolve / source._hop / rdap._get_json."""
    from backend import config
    from backend.modules import source
    from backend.utils import rdap

    def no_dns(host):
        raise source.FetchError(f"Không tìm thấy tên miền {host} (kiểm thử: mạng bị chặn)")

    def no_http(url):
        raise AssertionError(f"Kiểm thử không được gọi mạng thật: {url}")

    def no_rdap(url):
        raise ConnectionError("kiểm thử: mạng bị chặn")

    monkeypatch.setattr(source, "_resolve", no_dns)
    monkeypatch.setattr(source, "_hop", no_http)
    monkeypatch.setattr(rdap, "_get_json", no_rdap)
    monkeypatch.setattr(rdap, "_services", None)
    monkeypatch.setattr(config, "RDAP_DIR", str(tmp_path))
