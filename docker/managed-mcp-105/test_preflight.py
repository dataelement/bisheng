import base64
import io
import os
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

from preflight import DIR_KEYS, FILE_KEYS, IMAGE_KEYS, REQUIRED, main, validate


class InputShapeTest(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        root = Path(self.temporary.name)
        self.env = dict.fromkeys(REQUIRED, "synthetic")
        for key in IMAGE_KEYS:
            self.env[key] = "registry.example.invalid/test@sha256:" + "a" * 64
        for key in DIR_KEYS:
            self.env[key] = str(root)
        for key in FILE_KEYS:
            path = root / key
            path.write_text("# empty synthetic file\n", encoding="utf-8")
            self.env[key] = str(path)
        self.env.update(
            MCP_BACKEND_TLS_HOST="synthetic-backend.test.invalid",
            MCP_BACKEND_CONTAINER="synthetic-backend",
            MCP_IAM_CONTAINER="synthetic-iam",
            MCP_TEST_REDIS_HOST="synthetic-redis.test.invalid",
            MCP_TEST_REDIS_PORT="6379",
            MCP_TEST_DATASOURCE_URL="jdbc:synthetic:test",
            MCP_TEST_PAT_ENCRYPTION_KEY=base64.b64encode(bytes(32)).decode(),
        )

    def test_valid_shape_and_deny_all(self):
        self.assertEqual(validate(self.env), [])

    def test_required_input(self):
        self.assertIn("MCP_GATEWAY_IMAGE: missing", validate({}))

    def test_invalid_fields(self):
        for key, value in (
            ("MCP_GATEWAY_IMAGE", "registry.example.invalid/test:latest"),
            ("MCP_BACKEND_TLS_HOST", "http://example.invalid"),
            ("MCP_BACKEND_TLS_HOST", "127.0.0.1"),
            ("MCP_TEST_REDIS_HOST", "localhost"),
            ("MCP_TEST_REDIS_PORT", "65536"),
            ("MCP_BACKEND_CONTAINER", "../invalid"),
            ("MCP_IAM_CONTAINER", "synthetic-backend"),
            ("MCP_GATEWAY_BASE_CONFIG", "relative.yml"),
            ("MCP_TEST_DATASOURCE_URL", "invalid"),
            ("MCP_TEST_PAT_ENCRYPTION_KEY", "invalid"),
        ):
            with self.subTest(key=key, value=value):
                errors = validate({**self.env, key: value})
                self.assertTrue(any(error.startswith(key + ":") for error in errors))
                self.assertNotIn(value, "\n".join(errors))

    def test_cli_does_not_print_values(self):
        stdout, stderr = io.StringIO(), io.StringIO()
        with (
            patch.dict(os.environ, self.env, clear=True),
            redirect_stdout(stdout),
            redirect_stderr(stderr),
        ):
            self.assertEqual(main(), 0)
        bad = {**self.env, "MCP_GATEWAY_IMAGE": "synthetic-sensitive-marker"}
        with (
            patch.dict(os.environ, bad, clear=True),
            redirect_stdout(stdout),
            redirect_stderr(stderr),
        ):
            self.assertEqual(main(), 1)
        self.assertNotIn(
            "synthetic-sensitive-marker", stdout.getvalue() + stderr.getvalue()
        )

    def test_exact_allowlist(self):
        path = Path(self.env["MCP_IAM_ALLOW_FILE"])
        path.write_text(
            "# loopback test\nallow 127.0.0.1;\nallow ::1;\n", encoding="utf-8"
        )
        self.assertEqual(validate(self.env), [])
        for line in (
            "allow all;",
            "allow 0.0.0.0;",
            "allow 127.0.0.1/8;",
            "allow 127.0.0.1; allow all;",
            "include other;",
            "allow fe80::1%eth0;",
        ):
            with self.subTest(line=line):
                path.write_text(line, encoding="utf-8")
                self.assertTrue(
                    any(
                        error.startswith("MCP_IAM_ALLOW_FILE:")
                        for error in validate(self.env)
                    )
                )


if __name__ == "__main__":
    unittest.main()
