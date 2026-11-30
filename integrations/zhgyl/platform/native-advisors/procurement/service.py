#!/usr/bin/env python3
"""Private, read-only procurement bridge for a native BISHENG API tool."""
from __future__ import annotations

import argparse
import hmac
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import socket
import stat
import subprocess
import sys
import threading

from config import ConfigError, bridge_token, client
from upstream import Client, UpstreamError


MAX_BODY = 65536
MAX_TOTAL = 64 * 1024 * 1024
MAX_CONTEXTS = 256
CONTEXT_RE = re.compile(r"^[A-Za-z0-9_-]{32}$")
FORBIDDEN_KEYS = {
    "base_url", "url", "origin", "token", "access_token", "api_key",
    "appKey", "appSecret", "functionCode", "headers", "Authorization",
    "config", "workspace", "context_id", "page_files", "raw_json_file",
    "receipts", "error_kind",
}
ENGINE_FILES = {
    "batch_session.py", "fetch_history.py", "import_api_response.py",
    "procurement.py", "procurement_workflow.py", "qualification_lookup.py",
    "query_orders.py", "recommendation.py",
}


class ServiceError(Exception):
    def __init__(self, status: int, code: str, answer: str):
        self.status, self.code, self.answer = status, code, answer


def unique_object(pairs):
    value = {}
    for key, item in pairs:
        if key in value:
            raise ValueError("duplicate key")
        value[key] = item
    return value


def decode(raw: bytes):
    return json.loads(
        raw,
        object_pairs_hook=unique_object,
        parse_constant=lambda value: (_ for _ in ()).throw(ValueError(value)),
    )


def encode(value) -> bytes:
    return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode()


def failure(code: str, answer: str, context_id: str = "") -> dict:
    return {
        "protocol": "procurement-native-bridge-v1",
        "status": "final",
        "outcome": code,
        "terminal": True,
        "next_action": "none",
        "answer": answer,
        "context_id": context_id,
    }


class Engine:
    def __init__(self, root: Path, runner: Path):
        self.root, self.runner = root.resolve(), runner.resolve()
        scripts, assets = self.root / "scripts", self.root / "assets"
        if scripts.is_symlink() or assets.is_symlink() or not scripts.is_dir():
            raise ValueError("engine mount is invalid")
        if any(not (scripts / name).is_file() or (scripts / name).is_symlink() for name in ENGINE_FILES):
            raise ValueError("deterministic engine files are missing")
        if not (assets / "qualification-index.json").is_file() or (assets / "qualification-index.json").is_symlink():
            raise ValueError("qualification assets are missing")

    def run(self, context: Path, request: dict) -> dict:
        env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "LANG": "C.UTF-8", "TZ": "Asia/Shanghai"}
        try:
            done = subprocess.run(
                [sys.executable, "-I", str(self.runner), str(self.root / "scripts")],
                input=encode(request), stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                cwd=context, env=env, timeout=45, check=False,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise ServiceError(503, "engine_unavailable", "采购确定性处理超时或不可用；本轮已停止。") from exc
        if done.returncode != 0 or len(done.stdout) > 512 * 1024:
            raise ServiceError(503, "engine_failed", "采购确定性处理失败；本轮未返回部分结果。")
        try:
            result = decode(done.stdout)
        except (ValueError, TypeError) as exc:
            raise ServiceError(503, "engine_invalid_response", "采购确定性结果无法核验；本轮已停止。") from exc
        if (
            not isinstance(result, dict)
            or result.get("protocol") != "procurement-fixed-entry-v1"
            or result.get("terminal") is not True
            or result.get("next_action") != "none"
            or not isinstance(result.get("answer"), str)
            or not 0 < len(result["answer"].encode()) <= 256 * 1024
        ):
            raise ServiceError(503, "engine_invalid_response", "采购确定性结果无法核验；本轮已停止。")
        return result


class Application:
    def __init__(self, state: Path, client_file: Path, token: str, engine: Path, runner: Path):
        state.mkdir(parents=True, exist_ok=True, mode=0o700)
        if state.is_symlink() or not state.is_dir():
            raise ValueError("state directory is invalid")
        os.chmod(state, 0o700)
        info = state.stat()
        if info.st_uid != os.geteuid() or stat.S_IMODE(info.st_mode) != 0o700:
            raise ValueError("state directory ownership or mode is invalid")
        client(client_file)  # fail before listening; never log its contents
        self.state = state.resolve()
        self.token = token
        self.upstream = Client(client_file)
        self.engine = Engine(engine, runner)
        self.slots = threading.BoundedSemaphore(8)
        self.lock_guard = threading.Lock()
        self.locks: dict[str, threading.Lock] = {}

    def authorized(self, header: str) -> bool:
        expected = "Bearer " + self.token
        return len(header) == len(expected) and hmac.compare_digest(header.encode(), expected.encode())

    def context(self, supplied: str) -> tuple[str, Path, bool]:
        if supplied:
            if not CONTEXT_RE.fullmatch(supplied):
                raise ServiceError(400, "invalid_context", "采购上下文标识无效。")
            path = self.state / supplied
            if path.is_symlink() or not path.is_dir():
                raise ServiceError(404, "context_not_found", "采购上下文不存在或已失效。")
            return supplied, path, False
        with self.lock_guard:
            count = sum(1 for path in self.state.iterdir() if path.is_dir() and not path.is_symlink())
            if count >= MAX_CONTEXTS:
                raise ServiceError(503, "context_budget", "采购会话容量已满，请联系管理员处理。")
            for _ in range(8):
                ident = secrets.token_urlsafe(24)
                if not CONTEXT_RE.fullmatch(ident):
                    continue
                path = self.state / ident
                try:
                    path.mkdir(mode=0o700)
                    return ident, path, True
                except FileExistsError:
                    continue
        raise ServiceError(503, "context_unavailable", "采购上下文无法创建。")

    def context_lock(self, ident: str):
        with self.lock_guard:
            return self.locks.setdefault(ident, threading.Lock())

    @staticmethod
    def validate_public(request):
        if not isinstance(request, dict) or not request:
            raise ServiceError(400, "invalid_request", "采购请求结构无效。")

        def walk(value, depth=0):
            if depth > 8:
                raise ServiceError(400, "invalid_request", "采购请求嵌套层级超过上限。")
            if isinstance(value, dict):
                if len(value) > 50 or any(not isinstance(key, str) or len(key) > 100 for key in value):
                    raise ServiceError(400, "invalid_request", "采购请求对象超过结构上限。")
                if set(value) & FORBIDDEN_KEYS:
                    raise ServiceError(400, "forbidden_input", "请求不能包含接口地址、凭据或内部文件参数。")
                for item in value.values():
                    walk(item, depth + 1)
            elif isinstance(value, list):
                if len(value) > 100:
                    raise ServiceError(400, "invalid_request", "采购请求列表超过结构上限。")
                for item in value:
                    walk(item, depth + 1)
            elif isinstance(value, str) and len(value) > 4096:
                raise ServiceError(400, "invalid_request", "采购请求字段超过长度上限。")
        walk(request)
        return request

    @staticmethod
    def current_model(context: Path):
        registry = context / "uploads" / "procurement-runtime" / "session-registry.json"
        try:
            return decode(registry.read_bytes()).get("manifest", {}).get("query", {}).get("model")
        except (OSError, ValueError, AttributeError):
            return None

    @staticmethod
    def write_page(context: Path, raw: bytes) -> str:
        folder = context / "uploads" / "procurement-api"
        folder.mkdir(parents=True, exist_ok=True, mode=0o700)
        name = secrets.token_hex(16) + ".json"
        path = folder / name
        descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), 0o600)
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(raw)
            stream.flush()
            os.fsync(stream.fileno())
        return "uploads/procurement-api/" + name

    def fetch(self, context: Path, model: str, mode: str) -> list[str]:
        if not isinstance(model, str) or not 0 < len(model.strip()) <= 256 or mode not in {"exact", "regex"}:
            raise ServiceError(400, "invalid_request", "采购型号或匹配方式无效。")
        files, total = [], 0
        try:
            for page in range(1, 101):
                payload, raw = self.upstream.page(model, mode, page)
                data = payload.get("data", {}).get("data", {}) if isinstance(payload, dict) else {}
                pages = data.get("totalPages")
                if payload.get("success") is not True or type(pages) is not int or not 0 <= pages <= 100:
                    raise UpstreamError("upstream_invalid_response")
                total += len(raw)
                if total > MAX_TOTAL:
                    raise UpstreamError("upstream_response_budget")
                files.append(self.write_page(context, raw))
                if page >= max(1, pages):
                    return files
        except UpstreamError as exc:
            messages = {
                "upstream_auth_failed_after_refresh": "采购API刷新鉴权后仍被拒绝；本轮已停止。",
                "client_config_invalid": "采购API私密配置不可用；本轮已停止。",
                "upstream_response_budget": "采购API完整结果超过安全上限；本轮已停止。",
            }
            raise ServiceError(502, exc.code, messages.get(exc.code, "采购API调用或完整性校验失败；本轮未形成可分析结果。")) from exc
        raise ServiceError(502, "upstream_pagination", "采购API分页未在安全上限内结束。")

    def prepare(self, context: Path, request: dict) -> dict:
        request = json.loads(json.dumps(request, ensure_ascii=False, allow_nan=False))
        action = request.get("action", "history")
        if action == "batch":
            items = request.get("items")
            if isinstance(items, list) and 1 <= len(items) <= 20:
                for item in items:
                    if isinstance(item, dict) and isinstance(item.get("model"), str):
                        item["page_files"] = self.fetch(context, item["model"], "exact")
            return request
        needs_fetch = False
        if action in {"history", "suppliers"} and isinstance(request.get("model"), str):
            needs_fetch = (
                self.current_model(context) != request["model"]
                or "match_mode" in request
                or "reference_model" in request
            )
        elif action == "resolve" and isinstance(request.get("model"), str):
            needs_fetch = True
        if needs_fetch:
            request["page_files"] = self.fetch(context, request["model"], request.get("match_mode", "exact"))
        return request

    def execute(self, public: dict) -> dict:
        if not isinstance(public, dict) or set(public) != {"request_json", "context_id"}:
            raise ServiceError(400, "invalid_request", "请求须只包含request_json和context_id。")
        request_json, supplied = public["request_json"], public["context_id"]
        if not isinstance(supplied, str) or not isinstance(request_json, (dict, str)):
            raise ServiceError(400, "invalid_request", "采购请求类型无效。")
        try:
            if isinstance(request_json, str):
                request_json = decode(request_json.encode())
            request = self.validate_public(request_json)
        except (ValueError, TypeError) as exc:
            raise ServiceError(400, "invalid_request", "request_json不是有效JSON对象。") from exc
        action = request.get("action", "history")
        if not supplied and action not in {"history", "suppliers", "batch", "help", "explain_limits"}:
            return failure("needs_query", "尚无当前采购查询，不能执行续问动作；请先查询完整规格型号。")
        if not supplied and action in {"history", "suppliers"} and not isinstance(request.get("model"), str):
            return failure("needs_input", "请先提供需要查询的完整规格型号。")
        ident, context, created = self.context(supplied)
        try:
            with self.context_lock(ident):
                result = self.engine.run(context, self.prepare(context, request))
        except Exception:
            if created and context.parent == self.state and context.exists() and not context.is_symlink():
                shutil.rmtree(context)
            raise
        return {**result, "protocol": "procurement-native-bridge-v1", "context_id": ident}


class Handler(BaseHTTPRequestHandler):
    server_version = "ProcurementBridge/1.0"

    def log_message(self, *_):
        pass

    def reply(self, status: int, payload: dict):
        raw = encode(payload)
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):
        if self.path == "/health":
            self.reply(200, {"status": "ok", "service": "procurement-native-bridge", "read_only": True})
        elif self.path == "/openapi.json":
            self.reply(200, decode(Path(__file__).with_name("openapi.json").read_bytes()))
        else:
            self.reply(404, {"code": "not_found"})

    def do_POST(self):
        self.connection.settimeout(5)
        trace, acquired = secrets.token_hex(12), self.server.app.slots.acquire(blocking=False)
        try:
            if not acquired:
                raise ServiceError(429, "busy", "采购接口繁忙，请稍后由用户明确重试。")
            if self.path != "/procurement/execute":
                raise ServiceError(404, "not_found", "接口不存在。")
            if not self.server.app.authorized(self.headers.get("Authorization", "")):
                raise ServiceError(401, "unauthorized", "采购接口鉴权失败。")
            length = self.headers.get("Content-Length", "")
            if self.headers.get("Transfer-Encoding") or not length.isdigit() or not 0 < int(length) <= MAX_BODY:
                raise ServiceError(413, "body_budget", "请求体大小不符合要求。")
            if self.headers.get_content_type() != "application/json":
                raise ServiceError(415, "content_type", "仅接受application/json。")
            try:
                public = decode(self.rfile.read(int(length)))
            except (ValueError, TypeError) as exc:
                raise ServiceError(400, "invalid_request", "请求JSON无法读取。") from exc
            self.reply(200, {**self.server.app.execute(public), "trace_id": trace})
        except ServiceError as error:
            # Once a syntactically valid tool call reaches the business layer,
            # return a terminal tool result instead of provoking model retries.
            # HTTP errors remain for authentication, route and malformed input.
            transport_status = error.status if error.code in {
                "unauthorized", "not_found", "body_budget", "content_type",
                "invalid_request", "forbidden_input",
            } else 200
            self.reply(transport_status, {**failure(error.code, error.answer), "code": error.code, "trace_id": trace})
        except (BrokenPipeError, ConnectionResetError, socket.timeout):
            pass
        except Exception:
            self.reply(500, {**failure("internal_error", "采购接口内部错误；本轮已停止。"), "code": "internal_error", "trace_id": trace})
        finally:
            if acquired:
                self.server.app.slots.release()

    def do_PUT(self):
        self.reply(405, {"code": "method_not_allowed"})

    do_PATCH = do_DELETE = do_PUT


def make_server(app: Application, bind: str, port: int):
    server = ThreadingHTTPServer((bind, port), Handler)
    server.daemon_threads = True
    server.app = app
    return server


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--bind", default=os.environ.get("PROCUREMENT_BIND", "127.0.0.1"))
    parser.add_argument("--port", type=int, default=int(os.environ.get("PROCUREMENT_PORT", "8080")))
    args = parser.parse_args()
    if args.bind not in {"127.0.0.1", "0.0.0.0"}:
        raise SystemExit("unsupported bind address")
    base = Path(__file__).resolve().parent
    try:
        app = Application(
            Path(os.environ.get("PROCUREMENT_STATE_DIR", "/var/lib/zhgyl-procurement")),
            Path(os.environ.get("PROCUREMENT_CLIENT_FILE", "/run/secrets/procurement-client.json")),
            bridge_token(),
            Path(os.environ.get("PROCUREMENT_ENGINE_DIR", str(base.parents[2] / "skills/procurement-history"))),
            base / "engine_runner.py",
        )
    except ConfigError as exc:
        raise SystemExit("private configuration is invalid") from exc
    server = make_server(app, args.bind, args.port)
    print(encode({"listen": f"http://{args.bind}:{server.server_port}", "read_only": True}).decode(), flush=True)
    try:
        server.serve_forever()
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
