"""Deterministic OpenAI wire stub for the two assistant batch fixtures only.

This replaces model decisions, not BiSheng, native tools, the executor or storage.
It accepts no arbitrary Python or file path and never contacts a real provider.
"""

import json
import re
import threading
from collections import Counter
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from time import time
from uuid import uuid4

MODEL = "e2e-assistant-batch-stub"
TEST_KEY = "e2e-batch-no-real-credential"
TOOL = "bisheng_code_interpreter"
CALL_PREFIX = "call_e2e_batch_"


def completion(body):
    if body.get("model") != MODEL:
        raise ValueError("unsupported test model")
    messages = body.get("messages") or []
    if not messages:
        raise ValueError("missing messages")
    last = messages[-1]
    if last.get("role") == "tool" and str(last.get("tool_call_id", "")).startswith(CALL_PREFIX):
        return {"role": "assistant", "content": "Batch fixture completed."}, "stop", None
    user = next((m for m in reversed(messages) if m.get("role") == "user"), {})
    content = user.get("content", "")
    if isinstance(content, list):
        content = "\n".join(b.get("text", "") for b in content if b.get("type") == "text")
    sentinels = set(re.findall(r"\bBATCH_(?:FIRST|SECOND)_109\b", content))
    filenames = re.findall(r"output/(e2e-assistant-worker-[0-9a-f]{8}\.txt)\b", content)
    tools = {tool.get("function", {}).get("name") for tool in body.get("tools") or []}
    if len(sentinels) != 1 or len(set(filenames)) != 1 or TOOL not in tools:
        raise ValueError("only the two named batch fixtures are supported")
    sentinel = sentinels.pop()
    filename = filenames[0]
    code = (
        "from pathlib import Path\n"
        f"p = Path('output') / {filename!r}\n"
        "p.parent.mkdir(parents=True, exist_ok=True)\n"
        f"p.write_bytes({sentinel.encode()!r})\n"
    )
    message = {
        "role": "assistant",
        "content": None,
        "tool_calls": [
            {
                "id": CALL_PREFIX + uuid4().hex[:16],
                "type": "function",
                "function": {"name": TOOL, "arguments": json.dumps({"python_code": code})},
            }
        ],
    }
    return message, "tool_calls", sentinel


def stream_chunks(identifier, message, reason):
    delta = dict(message)
    if "tool_calls" in delta:
        delta["tool_calls"] = [{"index": index, **call} for index, call in enumerate(delta["tool_calls"])]
    for part, finish in ((delta, None), ({}, reason)):
        yield {
            "id": identifier,
            "object": "chat.completion.chunk",
            "created": int(time()),
            "model": MODEL,
            "choices": [{"index": 0, "delta": part, "finish_reason": finish}],
        }


class BatchModelHandler(BaseHTTPRequestHandler):
    counts = Counter()
    lock = threading.Lock()

    def log_message(self, *_args):
        # The probe exports counters; request bodies and headers are not logged.
        return

    def reply(self, status, payload):
        encoded = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(encoded)))
        self.end_headers()
        self.wfile.write(encoded)

    def do_GET(self):
        if self.path == "/health":
            return self.reply(200, {"status": "ready", "model_kind": "deterministic_test_stub"})
        if self.path == "/metrics":
            with self.lock:
                return self.reply(200, dict(self.counts))
        if self.path == "/v1/models":
            return self.reply(
                200, {"object": "list", "data": [{"id": MODEL, "object": "model", "max_model_len": 32768}]}
            )
        return self.reply(404, {"error": {"message": "unknown test endpoint"}})

    def do_POST(self):
        if self.path != "/v1/chat/completions":
            return self.reply(404, {"error": {"message": "unknown test endpoint"}})
        if self.headers.get("Authorization") != "Bearer " + TEST_KEY:
            return self.reply(401, {"error": {"message": "test credential required"}})
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if not 0 < length <= 1024 * 1024:
                raise ValueError("invalid request size")
            body = json.loads(self.rfile.read(length))
            message, reason, sentinel = completion(body)
        except (ValueError, TypeError, KeyError):
            with self.lock:
                self.counts["rejected"] += 1
            return self.reply(400, {"error": {"message": "unsupported batch test request"}})
        with self.lock:
            self.counts[reason] += 1
            if sentinel:
                self.counts[sentinel] += 1
        identifier = "chatcmpl-e2e-" + uuid4().hex
        if not body.get("stream"):
            return self.reply(
                200,
                {
                    "id": identifier,
                    "object": "chat.completion",
                    "created": int(time()),
                    "model": MODEL,
                    "choices": [{"index": 0, "message": message, "finish_reason": reason}],
                    "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2},
                },
            )
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        for chunk in stream_chunks(identifier, message, reason):
            self.wfile.write(("data: " + json.dumps(chunk) + "\n\n").encode())
            self.wfile.flush()
        self.wfile.write(b"data: [DONE]\n\n")


if __name__ == "__main__":
    ThreadingHTTPServer(("0.0.0.0", 8000), BatchModelHandler).serve_forever()
