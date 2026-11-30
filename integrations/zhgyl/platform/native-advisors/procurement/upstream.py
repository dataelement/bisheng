"""Bounded MK procurement API client with one refresh-on-401 retry."""
from __future__ import annotations

import json
from pathlib import Path
import socket
import threading
import time
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

from config import ConfigError, client


CALL = "/openapi/tic-definition/integrationInterface/call"
MAX_PAGE = 4 * 1024 * 1024


class UpstreamError(Exception):
    def __init__(self, code: str):
        self.code = code


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def _unique(pairs):
    value = {}
    for key, item in pairs:
        if key in value:
            raise ValueError("duplicate json key")
        value[key] = item
    return value


def _decode(raw: bytes):
    return json.loads(
        raw,
        object_pairs_hook=_unique,
        parse_constant=lambda value: (_ for _ in ()).throw(ValueError(value)),
    )


def _encode(value: dict) -> bytes:
    return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode()


class Client:
    def __init__(self, client_file: Path):
        self.client_file = client_file
        self.opener = build_opener(ProxyHandler({}), NoRedirect())
        self.lock = threading.Lock()
        self.cached_token = ""
        self.cached_until = 0.0
        self.cached_fingerprint = ""

    def _post(self, url: str, body: dict, headers: dict, limit: int) -> tuple[int, dict, bytes]:
        request = Request(url, data=_encode(body), headers={"Content-Type": "application/json", **headers})
        try:
            with self.opener.open(request, timeout=8) as response:
                status, raw = response.status, response.read(limit + 1)
        except HTTPError as error:
            status, raw = error.code, error.read(limit + 1)
        except (URLError, TimeoutError, OSError, socket.timeout) as exc:
            raise UpstreamError("upstream_unavailable") from exc
        if len(raw) > limit:
            raise UpstreamError("upstream_response_budget")
        try:
            payload = _decode(raw)
        except (ValueError, TypeError) as exc:
            raise UpstreamError("upstream_invalid_response") from exc
        if not isinstance(payload, dict):
            raise UpstreamError("upstream_invalid_response")
        return status, payload, raw

    def _issue_locked(self, cfg: dict, fingerprint: str) -> str:
        status, payload, _ = self._post(
            cfg["base_url"].rstrip("/") + "/authapi/getToken",
            {"appKey": cfg["appKey"], "appSecret": cfg["appSecret"]},
            {},
            65536,
        )
        token, expires = payload.get("access_token"), payload.get("expires_in")
        if (
            status != 200
            or payload.get("errcode") != 0
            or not isinstance(token, str)
            or not 16 <= len(token) <= 4096
        ):
            raise UpstreamError("upstream_auth_failed")
        if type(expires) is not int or not 60 <= expires <= 86400:
            raise UpstreamError("upstream_auth_contract")
        self.cached_token = token
        self.cached_fingerprint = fingerprint
        self.cached_until = time.monotonic() + max(1, min(expires - 60, int(expires * 0.9)))
        return token

    def _token(self, force: bool = False) -> tuple[dict, str]:
        try:
            cfg, fingerprint = client(self.client_file)
        except ConfigError as exc:
            raise UpstreamError("client_config_invalid") from exc
        with self.lock:
            if (
                not force
                and self.cached_token
                and self.cached_fingerprint == fingerprint
                and time.monotonic() < self.cached_until
            ):
                return cfg, self.cached_token
            return cfg, self._issue_locked(cfg, fingerprint)

    def invalidate(self):
        with self.lock:
            self.cached_token = ""
            self.cached_until = 0.0
            self.cached_fingerprint = ""

    def page(self, model: str, match_mode: str, number: int, size: int = 50) -> tuple[dict, bytes]:
        for attempt in range(2):
            cfg, token = self._token(force=attempt == 1)
            route = CALL + "?" + urlencode({"functionCode": cfg["functionCode"]})
            status, payload, raw = self._post(
                cfg["base_url"].rstrip("/") + route,
                {"requestQuery": {"model": model, "match_mode": match_mode, "pageNum": number, "pageSize": size}},
                {"Authorization": "Bearer " + token},
                MAX_PAGE,
            )
            if status == 401 and attempt == 0:
                self.invalidate()
                continue
            if status == 401:
                raise UpstreamError("upstream_auth_failed_after_refresh")
            if status != 200:
                raise UpstreamError("upstream_http_error")
            return payload, raw
        raise UpstreamError("upstream_auth_failed_after_refresh")
