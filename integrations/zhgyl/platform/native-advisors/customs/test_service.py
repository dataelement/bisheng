from __future__ import annotations

from contextlib import redirect_stdout
import hashlib
import importlib.util
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen


HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[2] / "skills/customs-history/scripts"))
sys.path.append(str(HERE.parents[2] / "services/customs-history"))

spec = importlib.util.spec_from_file_location("customs_native_service", HERE / "service.py")
service = importlib.util.module_from_spec(spec)
spec.loader.exec_module(service)

import contract
import fetch_history
import server as upstream_server
import tool_adapter


def synthetic_snapshot(path: Path) -> Path:
    details = []
    bills = []
    for index, (house, amount) in enumerate(
        [
            ("DEMO-CUS-HISTORY", 1305),
            ("DEMO-CUS-ZERO", 0),
            ("DEMO-CUS-MISSING", None),
        ],
        1,
    ):
        bill_no = f"DEMO-CB-{index:03d}"
        row = dict.fromkeys(
            set(contract.DETAIL_FIELDS)
            - set(contract.FEE_FIELDS)
            - {"total_amount"},
            "synthetic",
        )
        row.update(
            sequence=index,
            contract_no=f"SIM-CCON-{index}",
            material_code="SIM-CMAT",
            model="BMS10-146 TYPE I",
            dangerous_goods="危化品",
            gross_weight_kg=100,
            length_cm=100,
            width_cm=80,
            height_cm=60,
            package_count=1,
            pieces=1,
            destination_code="42",
            destination="上海浦东机场",
            carrier="合成报关代理甲",
            master_no=f"SIM-CMBL-{index}",
            house_no=house,
            history_date="2026-10-01",
            bill_no=bill_no,
            coverage_houses=house,
            currency="CNY",
            source_row=index + 1,
            id=f"cargo:{index + 1}",
        )
        if amount is not None:
            row["customs_fee_amount"] = amount
        details.append(row)
        bill = {
            "bill_no": bill_no,
            "carrier": "合成报关代理甲",
            "currency": "CNY",
            "history_date": "2026-10-01",
            "house_numbers": house,
            "contracts": f"SIM-CCON-{index}",
            "detail_count": 1,
            "source_row": index + 1,
        }
        if amount is not None:
            bill["customs_fee_amount"] = amount
        bills.append(bill)
    snapshot = {
        "schemaVersion": contract.SCHEMA,
        "source": {
            "file": "报关数据宽表.xlsx",
            "sha256": hashlib.sha256(b"synthetic-customs-native").hexdigest(),
            "dataset_kind": "synthetic_integration_fixture",
            "revision": 4,
            "sheets": {"details": "报关数据"},
        },
        "details": details,
        "bills": bills,
    }
    contract.validate_source(snapshot["source"])
    contract.validate_entities(details, bills)
    path.write_text(json.dumps(snapshot, ensure_ascii=False), encoding="utf-8")
    return path


class SyntheticBusinessFlow(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        root = Path(cls.temp.name)
        cls.token = "upstream-" + "x" * 24
        instance = upstream_server.make_server(
            synthetic_snapshot(root / "snapshot.json"), cls.token
        )
        cls.server = instance
        cls.thread = threading.Thread(target=instance.serve_forever, daemon=True)
        cls.thread.start()
        cls.origin = f"http://127.0.0.1:{instance.server_port}"

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join(timeout=2)
        cls.temp.cleanup()

    def execute(self, workspace: Path, request: dict) -> dict:
        return tool_adapter.execute(
            {"request": request},
            workspace=workspace,
            base_url=self.origin,
            token=self.token,
        )

    def test_history_is_read_only_and_never_adds_default_recommendation(self):
        with tempfile.TemporaryDirectory() as directory:
            result = self.execute(
                Path(directory),
                {
                    "action": "history",
                    "query": {"house_numbers": ["DEMO-CUS-HISTORY"]},
                },
            )
        self.assertEqual(result["outcome"], "ok")
        self.assertIs(result["terminal"], True)
        self.assertNotIn("recommendation", result)
        self.assertNotIn("首选报关代理", result["answer"])
        self.assertIn("CNY 1,305.00", result["answer"])

    def test_missing_fee_stays_missing_and_explicit_zero_stays_zero(self):
        with tempfile.TemporaryDirectory() as directory:
            result = self.execute(
                Path(directory),
                {
                    "action": "history",
                    "query": {
                        "house_numbers": ["DEMO-CUS-ZERO", "DEMO-CUS-MISSING"]
                    },
                    "page_size": 5,
                },
            )
        self.assertEqual(result["outcome"], "ok")
        self.assertIn("CNY 0", result["answer"])
        self.assertIn("CNY 未提供", result["answer"])

    def test_detail_uses_current_workspace_and_other_workspace_is_isolated(self):
        with tempfile.TemporaryDirectory() as first, tempfile.TemporaryDirectory() as second:
            initial = self.execute(
                Path(first),
                {
                    "action": "history",
                    "query": {"house_numbers": ["DEMO-CUS-HISTORY"]},
                },
            )
            detail = self.execute(
                Path(first),
                {
                    "action": "detail",
                    "reference": "F01",
                    "query_id": initial["query_id"],
                },
            )
            isolated = self.execute(
                Path(second),
                {
                    "action": "detail",
                    "reference": "F01",
                    "query_id": initial["query_id"],
                },
            )
        self.assertEqual(detail["outcome"], "ok")
        self.assertIn("F01 报关记录与报关费", detail["answer"])
        self.assertEqual(isolated["outcome"], "needs_query")

    def test_worker_reads_private_file_and_returns_deterministic_business_answer(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            config = root / "client.json"
            config.write_text(
                json.dumps({"base_url": self.origin, "token": self.token}),
                encoding="utf-8",
            )
            request = {
                "action": "history",
                "query": {"house_numbers": ["DEMO-CUS-HISTORY"]},
            }

            class Input:
                buffer = io.BytesIO(contract.encode(request))

            output = io.StringIO()
            with (
                patch.object(service, "PRIVATE_ORIGIN", self.origin),
                patch.object(fetch_history, "PRIVATE_ORIGIN", self.origin),
                patch.object(sys, "stdin", Input()),
                redirect_stdout(output),
            ):
                service.worker(root, config)
            result = json.loads(output.getvalue())
        self.assertEqual(result["outcome"], "ok")
        self.assertIn("CNY 1,305.00", result["answer"])
        self.assertNotIn(self.token, output.getvalue())


class ServiceBoundary(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        root = Path(self.directory.name)
        self.config = root / "client.json"
        self.config.write_text(
            json.dumps(
                {"base_url": service.PRIVATE_ORIGIN, "token": "u" * 32}
            ),
            encoding="utf-8",
        )
        self.app = service.Application(root / "state", "s" * 32, self.config)

    def call(self, request: dict, context: str = "") -> dict:
        return self.app.execute(
            {"request_json": json.dumps(request), "context_id": context}
        )

    def assert_ended(self, result: dict, outcome: str) -> None:
        self.assertIs(result["terminal"], True)
        self.assertEqual(result["next_action"], "none")
        self.assertEqual(result["outcome"], outcome)
        self.assertTrue(result["answer"])

    def test_canonicalizes_the_observed_native_model_inquiry(self):
        request = {"action": "inquiry", "query": {"destination_port": "PVG", "model": "BMS10-146 TYPE I",
                   "gross_weight_kg": 100, "package_dimensions_cm": "100x80x60", "hazardous": True}}
        canonical, encoded = service.validate_model_request(request)
        self.assertEqual(canonical, {"action": "inquiry", "target": {"destination": "PVG", "model": "BMS10-146 TYPE I",
                         "gross_weight_kg": 100, "length_cm": 100, "width_cm": 80, "height_cm": 60, "dangerous_goods": "危化品"}})
        self.assertEqual(json.loads(encoded), canonical)
        with patch.object(service.subprocess, "run", return_value=subprocess.CompletedProcess([], 0,
                json.dumps(service.terminal("ok", "匹配完成")).encode(), b"")) as run:
            self.assert_ended(self.call(request), "ok")
        self.assertEqual(json.loads(run.call_args.kwargs["input"]), canonical)

    def test_canonicalizes_the_alternate_model_inquiry_with_explicit_units(self):
        request = {"action": "inquiry", "query": {"destination_port": "PVG", "model": "BMS10-146 TYPE I",
                   "gross_weight": "100 KG", "dimensions": "100×80×60 CM", "hazardous": True}}
        canonical, _ = service.validate_model_request(request)
        from inquiry import prepare
        target = prepare(canonical["target"])
        self.assertTrue(target["ready"])
        self.assertEqual(target["target"]["gross_weight_kg"], 100)
        self.assertEqual(target["target"]["height_cm"], 60)

    def test_inquiry_aliases_fail_closed_when_conflicting_or_ambiguous(self):
        for target in [
            {"destination": "PVG", "destination_port": "PEK"},
            {"hazardous": "unknown"},
            {"hazardous": False, "dangerous_goods": "危化品"},
            {"package_dimensions_cm": "100x80"},
            {"package_dimensions_cm": "100x80x60", "length_cm": 99},
            {"token": "do-not-accept"},
        ]:
            with self.subTest(target=target):
                self.assert_ended(self.call({"action": "inquiry", "query": target}), "invalid_request")
        self.assert_ended(self.call({"action": "inquiry", "query": {}, "target": {}}), "invalid_request")

    def test_credentials_urls_paths_unknown_envelopes_and_write_actions_rejected(self):
        for request in [
            {"action": "history", "query": {"house_numbers": ["X"]}, "token": "x"},
            {"action": "history", "query": {"house_numbers": ["X"]}, "base_url": "http://x"},
            {"action": "history", "query": {"house_numbers": ["X"]}, "workspace": "/tmp"},
            {"action": "update", "query": {"house_numbers": ["X"]}},
        ]:
            self.assert_ended(self.call(request), "invalid_request")
        self.assert_ended(
            self.app.execute(
                {
                    "request_json": '{"action":"history","action":"show"}',
                    "context_id": "",
                }
            ),
            "invalid_request",
        )
        self.assert_ended(
            self.app.execute(
                {
                    "request_json": '{"action":"history","query":{"house_numbers":["X"]}}',
                    "context_id": "",
                    "token": "x",
                }
            ),
            "invalid_request",
        )

    def test_context_is_opaque_isolated_and_detail_needs_prior_query(self):
        self.assert_ended(
            self.call({"action": "detail", "reference": "F01"}), "needs_query"
        )
        self.assert_ended(self.call({"action": "show"}, "../outside"), "invalid_context")
        self.assert_ended(self.call({"action": "show"}, "f" * 48), "expired_context")
        completed = subprocess.CompletedProcess(
            [],
            0,
            json.dumps(service.terminal("ok", "费用 F01")).encode(),
            b"",
        )
        with patch.object(service.subprocess, "run", return_value=completed):
            first = self.call(
                {"action": "history", "query": {"house_numbers": ["A"]}}
            )
            second = self.call(
                {"action": "history", "query": {"house_numbers": ["B"]}}
            )
            follow_up = self.call({"action": "show"}, first["context_id"])
        self.assertNotEqual(first["context_id"], second["context_id"])
        self.assertEqual(follow_up["context_id"], first["context_id"])
        self.assertIn("#customs-context-" + first["context_id"] + "-F01", first["answer"])

    def test_timeout_corrupt_result_busy_and_capacity_fail_closed(self):
        with patch.object(
            service.subprocess,
            "run",
            side_effect=subprocess.TimeoutExpired([], service.EXECUTION_TIMEOUT),
        ) as run:
            self.assert_ended(
                self.call(
                    {"action": "history", "query": {"house_numbers": ["A"]}}
                ),
                "timeout",
            )
            run.assert_called_once()
        completed = subprocess.CompletedProcess([], 0, b'{"answer":"incomplete"}', b"")
        with patch.object(service.subprocess, "run", return_value=completed):
            self.assert_ended(
                self.call(
                    {"action": "history", "query": {"house_numbers": ["B"]}}
                ),
                "execution_error",
            )
        with patch.object(service, "MAX_CONTEXTS", 0):
            self.assert_ended(
                self.call(
                    {"action": "history", "query": {"house_numbers": ["C"]}}
                ),
                "capacity",
            )
        before = {entry.name for entry in self.app.root.iterdir()}
        for _ in range(4):
            self.app.capacity.acquire()
        self.assert_ended(
            self.call({"action": "explain_limits"}), "busy"
        )
        self.assertEqual(
            {entry.name for entry in self.app.root.iterdir()}, before
        )

    def test_detail_without_query_id_is_accepted_for_worker_injection(self):
        completed = subprocess.CompletedProcess(
            [],
            0,
            json.dumps(service.terminal("ok", "详情 F01")).encode(),
            b"",
        )
        with patch.object(service.subprocess, "run", return_value=completed):
            initial = self.call(
                {"action": "history", "query": {"house_numbers": ["A"]}}
            )
            result = self.call(
                {"action": "detail", "reference": "F01"}, initial["context_id"]
            )
        self.assertEqual(result["context_id"], initial["context_id"])

    def test_service_token_file_is_exclusive_and_not_exposed_in_environment(self):
        token_file = Path(self.directory.name) / "service-token"
        token_file.write_text("t" * 32 + "\n", encoding="utf-8")
        with patch.dict(
            service.os.environ,
            {"CUSTOMS_SERVICE_TOKEN_FILE": str(token_file)},
            clear=True,
        ):
            self.assertEqual(service.read_service_token(), "t" * 32)
        with patch.dict(
            service.os.environ,
            {
                "CUSTOMS_SERVICE_TOKEN_FILE": str(token_file),
                "CUSTOMS_SERVICE_TOKEN": "x" * 32,
            },
            clear=True,
        ):
            with self.assertRaises(ValueError):
                service.read_service_token()

    def test_http_requires_service_bearer_and_openapi_uses_authorization_api_key(self):
        http = service.ThreadingHTTPServer(("127.0.0.1", 0), service.Handler)
        http.daemon_threads = True
        http.app = self.app
        thread = threading.Thread(target=http.serve_forever, daemon=True)
        thread.start()
        base = f"http://127.0.0.1:{http.server_port}"
        try:
            with self.assertRaises(HTTPError) as failure:
                urlopen(
                    Request(
                        base + "/customs/execute",
                        data=b"{}",
                        headers={"Content-Type": "application/json"},
                        method="POST",
                    ),
                    timeout=2,
                )
            self.assertEqual(failure.exception.code, 401)
            openapi = json.load(urlopen(base + "/openapi.json", timeout=2))
        finally:
            http.shutdown()
            http.server_close()
            thread.join(timeout=2)
        operation = openapi["paths"]["/customs/execute"]["post"]
        self.assertEqual(operation["operationId"], "customs_execute")
        scheme = openapi["components"]["securitySchemes"]["ApiKeyAuth"]
        self.assertEqual(
            (scheme["type"], scheme["in"], scheme["name"]),
            ("apiKey", "header", "Authorization"),
        )


if __name__ == "__main__":
    unittest.main(verbosity=2)
