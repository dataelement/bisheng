import importlib.util
import json
import os
from pathlib import Path
import re
import shutil
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch
import urllib.error
import urllib.request


HERE = Path(__file__).resolve().parent
REPO = HERE.parents[4]
sys.path.insert(0, str(HERE))
import config
import service
from upstream import Client, UpstreamError


def load(path, name):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class BridgeTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(prefix="procurement-bridge-test-")
        cls.root = Path(cls.tmp.name)
        seed = load(REPO / "integrations/zhgyl/platform/seed_local_acceptance.py", "bridge_seed")
        seed.procurement(cls.root / "synthetic")

        cls.engine = cls.root / "engine"
        shutil.copytree(REPO / "integrations/zhgyl/skills/procurement-history/scripts", cls.engine / "scripts")
        shutil.copytree(
            cls.root / "synthetic/skills/procurement-history/assets",
            cls.engine / "assets",
        )

        upstream_module = load(
            REPO / "integrations/zhgyl/services/procurement/server.py",
            "bridge_mock_procurement",
        )
        cls.credentials = {"appKey": "synthetic-app-key-0001", "appSecret": "synthetic-app-secret-0001"}
        credentials_file = cls.root / "upstream-credentials.json"
        credentials_file.write_text(json.dumps(cls.credentials))
        cls.upstream = upstream_module.ThreadingHTTPServer(("127.0.0.1", 0), upstream_module.Handler)
        cls.upstream.app = upstream_module.Application(
            cls.root / "synthetic/procurement/snapshot.json",
            credentials_file,
        )
        cls.upstream_thread = threading.Thread(target=cls.upstream.serve_forever, daemon=True)
        cls.upstream_thread.start()

        cls.client_file = cls.root / "client.json"
        cls.client_file.write_text(json.dumps({
            "base_url": f"http://127.0.0.1:{cls.upstream.server_port}",
            "functionCode": "mock_procurement_history_v1",
            **cls.credentials,
        }))
        cls.client_file.chmod(0o600)
        cls.bridge_token = "synthetic-bridge-token-00000001"
        cls.app = service.Application(
            cls.root / "state",
            cls.client_file,
            cls.bridge_token,
            cls.engine,
            HERE / "engine_runner.py",
        )
        cls.bridge = service.make_server(cls.app, "127.0.0.1", 0)
        cls.bridge_thread = threading.Thread(target=cls.bridge.serve_forever, daemon=True)
        cls.bridge_thread.start()
        cls.base = f"http://127.0.0.1:{cls.bridge.server_port}"

    @classmethod
    def tearDownClass(cls):
        cls.bridge.shutdown()
        cls.upstream.shutdown()
        cls.bridge_thread.join(timeout=2)
        cls.upstream_thread.join(timeout=2)
        cls.bridge.server_close()
        cls.upstream.server_close()
        cls.tmp.cleanup()

    @classmethod
    def post(cls, payload, token=None):
        headers = {"Content-Type": "application/json"}
        if token is not None:
            headers["Authorization"] = "Bearer " + token
        request = urllib.request.Request(
            cls.base + "/procurement/execute",
            json.dumps(payload, ensure_ascii=False).encode(),
            headers,
        )
        with urllib.request.urlopen(request, timeout=20) as response:
            return response.status, json.load(response)

    def execute(self, request, context=""):
        return self.post(
            {"request_json": json.dumps(request, ensure_ascii=False), "context_id": context},
            self.bridge_token,
        )[1]

    def test_native_openapi_passes_an_object_without_string_coercion(self):
        status, result = self.post({
            "request_json": {"action": "history", "model": "DEMO-QPL-001", "match_mode": "exact"},
            "context_id": "",
        }, self.bridge_token)
        self.assertEqual(status, 200)
        self.assertEqual(result["outcome"], "ok")
        self.assertIn("DEMO-QPL-001", result["answer"])
        with self.assertRaises(urllib.error.HTTPError) as error:
            self.post({
                "request_json": {"action": "history", "model": "DEMO-QPL-001", "page_files": ["/tmp/x"]},
                "context_id": "",
            }, self.bridge_token)
        self.assertEqual(error.exception.code, 400)
        self.assertEqual(json.load(error.exception)["outcome"], "forbidden_input")

    def test_history_compare_suppliers_and_confirmation(self):
        first = self.execute({"action": "history", "model": "DEMO-QPL-001"})
        self.assertEqual(first["protocol"], "procurement-native-bridge-v1")
        self.assertEqual(first["outcome"], "ok")
        self.assertRegex(first["context_id"], service.CONTEXT_RE)
        self.assertIn("100", first["answer"])
        self.assertNotIn("供应商推荐", first["answer"])
        compared = self.execute({"action": "compare", "positions": [1, 2]}, first["context_id"])
        self.assertEqual(compared["outcome"], "ok")
        self.assertIn("差额", compared["answer"])
        suppliers = self.execute(
            {"action": "suppliers", "target_model": "DEMO-QPL-001", "purchaser": "空客"},
            first["context_id"],
        )
        self.assertEqual(suppliers["outcome"], "ok")
        self.assertIn("QPL", suppliers["answer"])
        confirmed = self.execute(
            {"action": "confirm", "supplier_name": "合成QPL供应商甲", "target_model": "DEMO-QPL-001"},
            first["context_id"],
        )
        self.assertEqual(confirmed["outcome"], "confirmed")
        self.assertIn("仅记录本次询价对象选择", confirmed["answer"])
        confirmation_id = re.search(r"`([a-f0-9]{32})`", confirmed["answer"]).group(1)
        listed = self.execute({"action": "confirmations"}, first["context_id"])
        self.assertIn(confirmation_id, listed["answer"])
        revoked = self.execute({"action": "unconfirm", "confirmation_id": confirmation_id}, first["context_id"])
        self.assertIn("已撤销", revoked["answer"])

    def test_cached_short_token_refreshes_once_after_401(self):
        self.execute({"action": "history", "model": "DEMO-QPL-001"})
        with self.upstream.app.lock:
            self.upstream.app.tokens.clear()
        result = self.execute({"action": "suppliers", "model": "DEMO-QSL-001", "purchaser": "商飞"})
        self.assertEqual(result["outcome"], "ok")
        self.assertIn("QSL", result["answer"])
        with self.upstream.app.lock:
            self.assertEqual(len(self.upstream.app.tokens), 1)

    def test_repeated_401_stops_after_one_refresh(self):
        client = Client(self.client_file)
        issued = (200, {"errcode": 0, "access_token": "synthetic-short-token-0001", "expires_in": 7200}, b"{}")
        refused = (401, {}, b"{}")
        with patch.object(client, "_post", side_effect=[issued, refused, issued, refused]) as post:
            with self.assertRaises(UpstreamError) as error:
                client.page("DEMO-QPL-001", "exact", 1)
            self.assertEqual(error.exception.code, "upstream_auth_failed_after_refresh")
            self.assertEqual(post.call_count, 4)

    def test_upstream_failure_returns_terminal_without_partial_result(self):
        with patch.object(self.app.upstream, "page", side_effect=UpstreamError("upstream_unavailable")):
            status, result = self.post({
                "request_json": {"action": "history", "model": "DEMO-QPL-001"},
                "context_id": "",
            }, self.bridge_token)
        self.assertEqual(status, 200)
        self.assertEqual(result["outcome"], "upstream_unavailable")
        self.assertTrue(result["terminal"])
        self.assertEqual(result["next_action"], "none")
        self.assertEqual(result["context_id"], "")
        self.assertNotIn("models", result)

    def test_context_isolation_and_forbidden_internal_inputs(self):
        no_query = self.execute({"action": "compare", "positions": [1, 2]})
        self.assertEqual(no_query["outcome"], "needs_query")
        self.assertEqual(no_query["context_id"], "")
        one = self.execute({"action": "history", "model": "DEMO-QPL-001"})
        two = self.execute({"action": "history", "model": "DEMO-QSL-001"})
        self.assertNotEqual(one["context_id"], two["context_id"])
        status, missing = self.post(
            {"request_json": json.dumps({"action": "show"}), "context_id": "A" * 32},
            self.bridge_token,
        )
        self.assertEqual(status, 200)
        self.assertEqual(missing["outcome"], "context_not_found")
        self.assertTrue(missing["terminal"])
        with self.assertRaises(urllib.error.HTTPError) as caught:
            self.post({
                "request_json": json.dumps({"action": "history", "model": "x", "page_files": ["/tmp/x"]}),
                "context_id": "",
            }, self.bridge_token)
        self.assertEqual(caught.exception.code, 400)

    def test_auth_and_private_token_file(self):
        with self.assertRaises(urllib.error.HTTPError) as caught:
            self.post({"request_json": "{}", "context_id": ""}, "wrong-token-value-that-is-long")
        self.assertEqual(caught.exception.code, 401)
        token_file = self.root / "bridge-token"
        token_file.write_text(self.bridge_token + "\n")
        token_file.chmod(0o600)
        with patch.dict(os.environ, {"PROCUREMENT_BRIDGE_TOKEN_FILE": str(token_file)}, clear=True):
            self.assertEqual(config.bridge_token(), self.bridge_token)
        with patch.dict(os.environ, {
            "PROCUREMENT_BRIDGE_TOKEN_FILE": str(token_file),
            "PROCUREMENT_BRIDGE_TOKEN": self.bridge_token,
        }, clear=True):
            with self.assertRaises(config.ConfigError):
                config.bridge_token()
        token_file.chmod(0o640)
        with patch.dict(os.environ, {"PROCUREMENT_BRIDGE_TOKEN_FILE": str(token_file)}, clear=True):
            with self.assertRaises(config.ConfigError):
                config.bridge_token()


if __name__ == "__main__":
    unittest.main()
