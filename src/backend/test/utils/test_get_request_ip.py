from starlette.requests import Request

from bisheng.utils import get_request_ip


def _request(headers: dict[str, str], peer: str = "10.0.0.9") -> Request:
    return Request(
        {
            "type": "http",
            "headers": [(k.lower().encode(), v.encode()) for k, v in headers.items()],
            "client": (peer, 1234),
        }
    )


def test_prefers_proxy_set_real_ip_over_client_supplied_forwarded_for():
    # nginx overwrites X-Real-IP; the forged leftmost XFF entry must be ignored.
    req = _request({"X-Forwarded-For": "69.172.215.177, 192.168.1.20", "X-Real-IP": "192.168.1.20"})
    assert get_request_ip(req) == "192.168.1.20"


def test_falls_back_to_rightmost_forwarded_for_entry():
    req = _request({"X-Forwarded-For": "69.172.215.177, 192.168.1.20 "})
    assert get_request_ip(req) == "192.168.1.20"


def test_falls_back_to_peer_without_proxy_headers():
    assert get_request_ip(_request({})) == "10.0.0.9"
