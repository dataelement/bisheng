"""Standalone, read-only customs business API.

The service reuses the existing deterministic customs engine. It has no BISHENG
imports and never accepts an upstream URL, credential, workspace path or write
operation from model input.
"""
from __future__ import annotations

import argparse
import functools
import hmac
import json
import os
from pathlib import Path
import re
import secrets
import stat
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit


HERE = Path(__file__).resolve().parent
ENGINE = HERE.parents[2] / "skills/customs-history/scripts"
MAX_BODY = 65536
MAX_CONFIG = 4096
MAX_CONTEXTS = 256
CONTEXT_TTL = 86400
EXECUTION_TIMEOUT = 75
PRIVATE_ORIGIN = os.environ.get("CUSTOMS_UPSTREAM_ORIGIN", "http://customs-api:8080")

sys.path.insert(0, str(ENGINE))
from contract import encode, loads  # noqa: E402


def terminal(code: str, answer: str) -> dict[str, object]:
    return {
        "status": "error",
        "outcome": code,
        "terminal": True,
        "next_action": "none",
        "answer": answer,
    }


def read_client_config(path: Path) -> dict[str, str]:
    """Read an exact, non-symlink private client file without logging its values."""
    if path.is_symlink() or not path.is_file():
        raise ValueError("Customs client config missing")
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    descriptor = os.open(path, flags)
    try:
        info = os.fstat(descriptor)
        if not stat.S_ISREG(info.st_mode):
            raise ValueError("Customs client config is not a regular file")
        raw = os.read(descriptor, MAX_CONFIG + 1)
    finally:
        os.close(descriptor)
    if len(raw) > MAX_CONFIG:
        raise ValueError("Customs client config exceeds budget")
    value = loads(raw)
    if not isinstance(value, dict) or set(value) != {"base_url", "token"}:
        raise ValueError("Customs client config schema invalid")
    origin = urlsplit(PRIVATE_ORIGIN)
    if (value["base_url"] != PRIVATE_ORIGIN or origin.scheme != "http" or not origin.hostname
            or not origin.port or origin.username is not None or origin.password is not None
            or origin.query or origin.fragment or origin.path not in ("", "/")):
        raise ValueError("Customs client origin invalid")
    token = value["token"]
    if not isinstance(token, str) or not 24 <= len(token) <= 256:
        raise ValueError("Customs client credential invalid")
    return {"base_url": PRIVATE_ORIGIN, "token": token}


def read_service_token() -> str:
    direct = os.environ.get("CUSTOMS_SERVICE_TOKEN")
    file_name = os.environ.get("CUSTOMS_SERVICE_TOKEN_FILE")
    if bool(direct) == bool(file_name):
        raise ValueError("Set exactly one customs service credential source")
    if direct:
        token = direct
    else:
        path = Path(file_name).absolute()
        if path.is_symlink() or not path.is_file():
            raise ValueError("Customs service credential file missing")
        descriptor = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
        try:
            info = os.fstat(descriptor)
            if not stat.S_ISREG(info.st_mode):
                raise ValueError("Customs service credential is not a regular file")
            raw = os.read(descriptor, 513)
        finally:
            os.close(descriptor)
        if len(raw) > 512:
            raise ValueError("Customs service credential exceeds budget")
        try:
            token = raw.decode("utf-8").strip()
        except UnicodeError as exc:
            raise ValueError("Customs service credential encoding invalid") from exc
    if not 24 <= len(token) <= 256:
        raise ValueError("Customs service credential invalid")
    return token


def normalize_inquiry(request: dict[str, object]) -> dict[str, object]:
    if request.get("action") != "inquiry":
        return request
    if "query" in request and "target" in request:
        raise ValueError("Conflicting inquiry representations")
    target = request.get("target", request.get("query"))
    if not isinstance(target, dict):
        return request
    target = dict(target)
    if "destination_port" in target:
        if "destination" in target:
            raise ValueError("Conflicting destinations")
        target["destination"] = target.pop("destination_port")
    if "hazardous" in target:
        hazardous = target.pop("hazardous")
        if "dangerous_goods" in target or type(hazardous) is not bool:
            raise ValueError("Ambiguous dangerous-goods flag")
        target["dangerous_goods"] = "危化品" if hazardous else "非危化品"
    number = r"([0-9]{1,8}(?:\.[0-9]{1,5})?)"
    unit = r"([^\s0-9]{1,8})"
    axes = ("length", "width", "height")
    fields = tuple(axis + "_cm" for axis in axes)
    dimensions_pattern = r"\s*[xX×]\s*".join([number] * 3)
    if isinstance(target.get("gross_weight"), str):
        weight = target["gross_weight"]
        match = re.fullmatch(r"\s*" + number + r"\s*" + unit + r"\s*", weight) if len(weight) <= 64 else None
        if match is None:
            raise ValueError("Expected a gross weight and unit")
        target["gross_weight"] = {"value": match[1], "unit": match[2]}
    if "dimensions" in target:
        dimensions = target.pop("dimensions")
        match = re.fullmatch(r"\s*" + dimensions_pattern + r"\s*" + unit + r"\s*", dimensions) if isinstance(dimensions, str) and len(dimensions) <= 64 else None
        if match is None or set(fields + ("packaging", "package_dimensions_cm")) & target.keys():
            raise ValueError("Expected three unambiguous dimensions and a unit")
        target["packaging"] = dict(zip(axes + ("unit",), match.groups()))
    if "package_dimensions_cm" in target:
        dimensions = target.pop("package_dimensions_cm")
        if not isinstance(dimensions, str) or len(dimensions) > 64 or set(fields + ("packaging",)) & target.keys():
            raise ValueError("Ambiguous packaging dimensions")
        match = re.fullmatch(r"\s*" + dimensions_pattern + r"\s*", dimensions)
        if match is None:
            raise ValueError("Expected three dimensions in centimeters")
        target.update(zip(fields, map(float, match.groups())))
    return {**{key: value for key, value in request.items() if key != "query"}, "target": target}


def validate_model_request(text: object) -> tuple[dict[str, object], bytes]:
    if isinstance(text, str):
        if len(text.encode("utf-8")) > MAX_BODY:
            raise ValueError("Request exceeds budget")
        request = loads(text)
    else:
        request = text
    if not isinstance(request, dict):
        raise ValueError("Request must be an object")
    # Reuse the model-facing engine validator. Unknown keys, credentials, URLs,
    # receipts, paths and unsupported actions are rejected before state creation.
    import tool_adapter

    request = normalize_inquiry(request)
    candidate = request
    if request.get("action") == "detail" and "query_id" not in request:
        candidate = {**request, "query_id": "0" * 12}
    tool_adapter.validate({"request": candidate})
    return request, encode(request)


def worker(root: Path, config_path: Path) -> None:
    import customs
    import fetch_history
    import tool_adapter

    config = read_client_config(config_path)
    fetch_history.PRIVATE_ORIGIN = config["base_url"]
    tool_adapter.fetch = functools.partial(fetch_history.fetch, allow_private=True)
    tool_adapter.fetch_inquiry = functools.partial(
        fetch_history.fetch_inquiry, allow_private=True
    )
    request = loads(sys.stdin.buffer.read(MAX_BODY + 1))
    if request.get("action") == "detail" and "query_id" not in request:
        with customs.locked(root):
            state = customs.read(customs.safe(root, customs.STATE))[1]
            customs.validate_state(state)
            request["query_id"] = state["query_id"]
    result = tool_adapter.execute(
        {"request": request},
        workspace=root,
        base_url=config["base_url"],
        token=config["token"],
    )
    print(json.dumps(result, ensure_ascii=False, allow_nan=False))


class Application:
    def __init__(self, state_dir: str | Path, token: object, client_config: str | Path):
        if not isinstance(token, str) or not 24 <= len(token) <= 256:
            raise ValueError("Service credential missing")
        self.token = token
        raw_root = Path(state_dir).absolute()
        raw_root.mkdir(parents=True, exist_ok=True)
        if raw_root.is_symlink() or not raw_root.is_dir():
            raise ValueError("State directory invalid")
        self.root = raw_root.resolve()
        self.client_config = Path(client_config).absolute()
        read_client_config(self.client_config)
        self.capacity = threading.BoundedSemaphore(4)

    def _new_context(self) -> tuple[str, Path]:
        now = time.time()
        active = sum(
            entry.is_dir()
            and not entry.is_symlink()
            and now - entry.stat().st_mtime <= CONTEXT_TTL
            for entry in self.root.iterdir()
        )
        if active >= MAX_CONTEXTS:
            raise OverflowError("Context capacity reached")
        for _ in range(8):
            context = secrets.token_hex(24)
            root = self.root / context
            try:
                root.mkdir(mode=0o700)
                return context, root
            except FileExistsError:
                continue
        raise OverflowError("Context allocation failed")

    def execute(self, body: object) -> dict[str, object]:
        if not isinstance(body, dict) or set(body) != {"request_json", "context_id"}:
            return terminal(
                "invalid_request", "报关请求参数无效，本轮已结束；请检查查询条件。"
            )
        try:
            request, raw = validate_model_request(body["request_json"])
        except Exception:
            return terminal(
                "invalid_request", "报关请求参数无效，本轮已结束；请检查查询条件。"
            )

        context = body["context_id"]
        if not isinstance(context, str):
            return terminal(
                "invalid_context", "报关查询上下文无效，本轮已结束；请重新查询历史。"
            )
        if not context:
            if request.get("action") not in ("history", "inquiry", "explain_limits"):
                return terminal(
                    "needs_query",
                    "尚无当前报关查询，无法继续筛选或定位 F01；本轮已结束，请先查询报关历史。",
                )
            root = None
        else:
            if not re.fullmatch(r"[a-f0-9]{48}", context):
                return terminal(
                    "invalid_context",
                    "报关查询上下文无效，本轮已结束；请重新查询历史。",
                )
            root = self.root / context
            if (
                root.is_symlink()
                or not root.is_dir()
                or time.time() - root.stat().st_mtime > CONTEXT_TTL
            ):
                return terminal(
                    "expired_context",
                    "报关查询上下文不存在或已过期，本轮已结束；请重新查询历史。",
                )

        if not self.capacity.acquire(blocking=False):
            return terminal("busy", "报关查询服务暂忙，本轮已结束；请稍后重试。")
        try:
            if root is None:
                try:
                    context, root = self._new_context()
                except OverflowError:
                    return terminal(
                        "capacity", "报关查询服务暂忙，本轮已结束；请稍后重试。"
                    )
            completed = subprocess.run(
                [
                    sys.executable,
                    str(HERE / "service.py"),
                    "--worker",
                    str(root),
                    "--client-config",
                    str(self.client_config),
                ],
                input=raw,
                capture_output=True,
                timeout=EXECUTION_TIMEOUT,
                env={"PYTHONHASHSEED": "0", "CUSTOMS_UPSTREAM_ORIGIN": PRIVATE_ORIGIN},
            )
            if completed.returncode or len(completed.stdout) > 1024 * 1024:
                return terminal(
                    "execution_error",
                    "报关查询未能完成，本轮已结束；这不表示没有历史费用。",
                )
            result = json.loads(completed.stdout)
            if (
                result.get("terminal") is not True
                or result.get("next_action") != "none"
                or not isinstance(result.get("answer"), str)
            ):
                raise ValueError("Result contract invalid")
            os.utime(root, None)
            result["context_id"] = context
            answer = result["answer"]
            result["answer"] = re.sub(
                r"(?<![A-Za-z0-9])F\d{2,}(?![A-Za-z0-9])",
                lambda match: "["
                + match[0]
                + "](#customs-context-"
                + context
                + "-"
                + match[0]
                + ")",
                answer,
            )
            return result
        except subprocess.TimeoutExpired:
            return terminal(
                "timeout",
                "报关查询超过处理时限，本轮已结束；这不表示没有历史费用，请稍后重试。",
            )
        except Exception:
            return terminal(
                "execution_error",
                "报关查询未能完成，本轮已结束；这不表示没有历史费用。",
            )
        finally:
            self.capacity.release()


class Handler(BaseHTTPRequestHandler):
    server_version = "CustomsBusinessAPI/1.0"

    def log_message(self, *_args: object) -> None:
        return

    def reply(self, status: int, value: object) -> None:
        raw = json.dumps(value, ensure_ascii=False, allow_nan=False).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        try:
            self.wfile.write(raw)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def do_GET(self) -> None:
        if self.path == "/health":
            self.reply(200, {"status": "ok", "service": "customs-native-api"})
        elif self.path == "/openapi.json":
            self.reply(200, loads((HERE / "openapi.json").read_bytes()))
        else:
            self.reply(404, terminal("not_found", "报关接口不存在，本轮已结束。"))

    def do_POST(self) -> None:
        self.connection.settimeout(5)
        if self.path != "/customs/execute":
            self.reply(404, terminal("not_found", "报关接口不存在，本轮已结束。"))
            return
        authorization = self.headers.get("Authorization", "")
        expected = "Bearer " + self.server.app.token
        if not hmac.compare_digest(authorization.encode(), expected.encode()):
            self.reply(
                401,
                terminal(
                    "unauthorized",
                    "报关工具鉴权失败，本轮已结束；请联系管理员检查工具配置。",
                ),
            )
            return
        length = self.headers.get("Content-Length", "")
        if (
            self.headers.get("Transfer-Encoding")
            or not length.isdigit()
            or not 0 < int(length) <= MAX_BODY
        ):
            self.reply(
                413, terminal("invalid_request", "报关请求大小超限，本轮已结束。")
            )
            return
        if self.headers.get_content_type() != "application/json":
            self.reply(
                415, terminal("invalid_request", "报关请求格式错误，本轮已结束。")
            )
            return
        try:
            body = loads(self.rfile.read(int(length)))
            self.reply(200, self.server.app.execute(body))
        except Exception:
            self.reply(
                400, terminal("invalid_request", "报关请求无法解析，本轮已结束。")
            )

    def _method_not_allowed(self) -> None:
        self.reply(
            405, terminal("method_not_allowed", "报关接口只允许只读查询。")
        )

    do_PUT = do_PATCH = do_DELETE = _method_not_allowed


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--worker")
    parser.add_argument("--client-config", required=True)
    parser.add_argument("--state", default="/state")
    parser.add_argument("--bind", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8080)
    args = parser.parse_args()
    if args.worker:
        try:
            worker(Path(args.worker), Path(args.client_config))
        except Exception:
            print(
                json.dumps(
                    terminal(
                        "state_error",
                        "报关查询状态或私有连接配置无法读取，本轮已结束；请联系管理员。",
                    ),
                    ensure_ascii=False,
                )
            )
        return
    app = Application(
        args.state, read_service_token(), args.client_config
    )
    server = ThreadingHTTPServer((args.bind, args.port), Handler)
    server.daemon_threads = True
    server.app = app
    server.serve_forever()


if __name__ == "__main__":
    main()
