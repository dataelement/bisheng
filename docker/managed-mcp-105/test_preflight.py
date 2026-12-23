import base64
import io
import os
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

import preflight
from preflight import (
    DEPENDENCY_IMAGE_KEYS,
    DIR_KEYS,
    FILE_KEYS,
    IMAGE_KEYS,
    REQUIRED,
    main,
    validate,
)


VALID_BACKEND_COPY = (
    "open_api:\n"
    "  qwenwork_sso:\n"
    "    userinfo_url: https://127.0.0.1:19102/auth/oauth2/userinfo\n"
    "    mcp_enabled: true\n"
    # The backend config uses custom tags; they must not break the check.
    "database:\n"
    "  connection_args: !env ${SYNTHETIC_VAR}\n"
)


class InputShapeTest(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        root = Path(self.temporary.name)
        self.env = dict.fromkeys(REQUIRED, "synthetic")
        for key in IMAGE_KEYS + DEPENDENCY_IMAGE_KEYS:
            self.env[key] = "registry.example.invalid/test@sha256:" + "a" * 64
        for key in DIR_KEYS:
            self.env[key] = str(root)
        for key in FILE_KEYS:
            path = root / key
            path.write_text("# empty synthetic file\n", encoding="utf-8")
            self.env[key] = str(path)
        Path(self.env["MCP_TEST_MYSQL_USER_FILE"]).write_bytes(
            b"synthetic-user-secret\n"
        )
        Path(self.env["MCP_TEST_MYSQL_ROOT_FILE"]).write_bytes(
            b"synthetic-root-secret\n"
        )
        Path(self.env["MCP_TEST_REDIS_CONFIG"]).write_text(
            'bind 0.0.0.0 -::0\nprotected-mode yes\nrequirepass "synthetic-redis-secret"\nsave ""\n',
            encoding="utf-8",
        )
        Path(self.env["MCP_BACKEND_TEST_CONFIG"]).write_text(
            "open_api:\n  qwenwork_sso:\n    userinfo_url: https://127.0.0.1:19102/auth/oauth2/userinfo\n    mcp_enabled: true\n",
            encoding="utf-8",
        )
        self.env.update(
            MCP_TEST_REDIS_PASSWORD="synthetic-redis-secret",
            MCP_BACKEND_TLS_HOST="synthetic-backend.test.invalid",
            MCP_BACKEND_CONTAINER="synthetic-backend",
            MCP_IAM_CONTAINER="synthetic-iam",
            MCP_TEST_REDIS_HOST="synthetic-redis.test.invalid",
            MCP_TEST_REDIS_PORT="6379",
            MCP_TEST_DATASOURCE_URL="jdbc:synthetic:test",
            MCP_TEST_DATASOURCE_PASSWORD="synthetic-user-secret",
            MCP_BACKEND_CONFIG_TARGET="/app/bisheng/config.yaml",
            MCP_TEST_PAT_ENCRYPTION_KEY=base64.b64encode(bytes(32)).decode(),
        )

    def test_valid_shape_and_deny_all(self):
        self.assertEqual(validate(self.env), [])

    def test_required_input(self):
        self.assertIn("MCP_GATEWAY_IMAGE: missing", validate({}))

    def test_only_approved_offline_image_ids(self):
        proxy = (
            "sha256:f603a61590af41c726dca7900c169a4c4768f834e540170da73e295f6726ba9b"
        )
        mysql = (
            "sha256:6cd09145362dfe6831b14545de3d5fd6cc75c37cfd6ef8561429c1fc73518b39"
        )
        self.assertEqual(
            validate(
                {
                    **self.env,
                    "MCP_TLS_PROXY_IMAGE": proxy,
                    "MCP_TEST_MYSQL_IMAGE": mysql,
                }
            ),
            [],
        )
        for key, value in (
            ("MCP_TLS_PROXY_IMAGE", "sha256:" + "a" * 64),
            ("MCP_TEST_MYSQL_IMAGE", "sha256:" + "a" * 64),
            ("MCP_TEST_REDIS_IMAGE", mysql),
            ("MCP_GATEWAY_IMAGE", proxy),
        ):
            with self.subTest(key=key):
                self.assertTrue(
                    any(
                        error.startswith(key + ":")
                        for error in validate({**self.env, key: value})
                    )
                )

    def test_database_secrets_and_config_target(self):
        user = Path(self.env["MCP_TEST_MYSQL_USER_FILE"])
        root = Path(self.env["MCP_TEST_MYSQL_ROOT_FILE"])
        root.write_bytes(b"synthetic-user-secret\n")
        self.assertTrue(
            any(
                error.startswith("MCP_TEST_MYSQL_USER_FILE:")
                for error in validate(self.env)
            )
        )
        for key, path, content in (
            ("MCP_TEST_MYSQL_USER_FILE", user, ""),
            ("MCP_TEST_MYSQL_ROOT_FILE", root, ""),
            ("MCP_TEST_MYSQL_USER_FILE", user, "synthetic-user-secret\r\n"),
            ("MCP_TEST_MYSQL_ROOT_FILE", root, " synthetic-root-secret\n"),
        ):
            with self.subTest(key=key, content=content):
                path.write_bytes(content.encode("utf-8"))
                self.assertTrue(
                    any(error.startswith(key + ":") for error in validate(self.env))
                )
        user.write_bytes(b"synthetic-user-secret\n")
        root.write_bytes(b"synthetic-root-secret\n")
        mismatch = {**self.env, "MCP_TEST_DATASOURCE_PASSWORD": "synthetic-mismatch"}
        errors = "\n".join(validate(mismatch))
        self.assertIn("MCP_TEST_DATASOURCE_PASSWORD:", errors)
        self.assertNotIn("synthetic-mismatch", errors)
        for target in (
            "bisheng/config.yaml",
            "C:\\app\\config.yaml",
            "/app/../etc/passwd",
            "/app/bisheng/",
            "/app/bisheng/config",
            "",
        ):
            with self.subTest(target=target):
                self.assertTrue(
                    any(
                        error.startswith("MCP_BACKEND_CONFIG_TARGET:")
                        for error in validate(
                            {**self.env, "MCP_BACKEND_CONFIG_TARGET": target}
                        )
                    )
                )

    def test_redis_config_and_backend_copy(self):
        redis = Path(self.env["MCP_TEST_REDIS_CONFIG"])
        backend = Path(self.env["MCP_BACKEND_TEST_CONFIG"])
        for content in (
            "protected-mode yes\nrequirepass synthetic-redis-secret\n",
            "bind 127.0.0.1\nrequirepass synthetic-redis-secret\n",
            "bind 10.0.0.0\nrequirepass synthetic-redis-secret\n",
            "bind 0.0.0.0\nbind 127.0.0.1\nrequirepass synthetic-redis-secret\n",
            "bind 0.0.0.0\nrequirepass synthetic-redis-secret\nrequirepass synthetic-other-secret\n",
            "bind 0.0.0.0\nrequirepass synthetic-other-secret\n",
        ):
            with self.subTest(redis=content):
                redis.write_text(content, encoding="utf-8")
                errors = "\n".join(validate(self.env))
                self.assertIn("MCP_TEST_REDIS_CONFIG:", errors)
                self.assertNotIn("synthetic-other-secret", errors)
        for content in (
            'bind 0.0.0.0 -::0\nrequirepass "synthetic-redis-secret"\n',
            "bind\t0.0.0.0 -::0\nrequirepass\tsynthetic-redis-secret\n",
            "bind 0.0.0.0\nrequirepass 'synthetic-redis-secret'\n",
        ):
            with self.subTest(redis=content):
                redis.write_text(content, encoding="utf-8")
                self.assertEqual(validate(self.env), [])
        for content in (
            "open_api:\n  qwenwork_sso:\n    userinfo_url: https://127.0.0.1:19102/auth/oauth2/userinfo\n    mcp_enabled: false\n",
            "open_api:\n  qwenwork_sso:\n    userinfo_url: http://127.0.0.1:9102/auth/oauth2/userinfo\n    mcp_enabled: true\n",
            "open_api:\n  qwenwork_sso:\n    userinfo_url: https://127.0.0.1:9102/auth/oauth2/userinfo\n    mcp_enabled: true\n",
            "open_api:\n  qwenwork_sso:\n    userinfo_url: https://iam.example.invalid/auth/oauth2/userinfo\n    mcp_enabled: true\n",
            "open_api:\n  mcp_enabled: true\n  qwenwork_sso:\n    userinfo_url: https://127.0.0.1:19102/auth/oauth2/userinfo\n",
            "open_api:\n  qwenwork_sso:\n    userinfo_url: https://127.0.0.1:19102/auth/oauth2/userinfo\n",
        ):
            with self.subTest(backend=content):
                backend.write_text(content, encoding="utf-8")
                self.assertTrue(
                    any(
                        error.startswith("MCP_BACKEND_TEST_CONFIG:")
                        for error in validate(self.env)
                    )
                )
        backend.write_text(VALID_BACKEND_COPY, encoding="utf-8")
        # Hosts without PyYAML get the weaker textual check.
        with patch.object(preflight, "yaml", None):
            self.assertEqual(validate(self.env), [])
            backend.write_text(
                "open_api:\n  qwenwork_sso:\n    userinfo_url: https://127.0.0.1:9102/auth/oauth2/userinfo\n    mcp_enabled: true\n",
                encoding="utf-8",
            )
            self.assertTrue(
                any(
                    error.startswith("MCP_BACKEND_TEST_CONFIG:")
                    for error in validate(self.env)
                )
            )

    def test_strip_paths_and_non_utf8_password(self):
        existing = self.env["MCP_GATEWAY_BASE_CONFIG"]
        for key in ("MCP_ORDINARY_GATEWAY_STRIP_FRAGMENT", "MCP_FRONTEND_STRIP_CONF"):
            for value in ("relative.yml", str(Path(existing).parent / "missing")):
                with self.subTest(key=key, value=value):
                    errors = validate({**self.env, key: value})
                    self.assertTrue(
                        any(error.startswith(key + ":") for error in errors)
                    )
            with self.subTest(key=key, value="existing"):
                self.assertEqual(validate({**self.env, key: existing}), [])
        errors = validate(
            {**self.env, "MCP_TEST_DATASOURCE_PASSWORD": "synthetic-\udcff"}
        )
        self.assertTrue(
            any(error.startswith("MCP_TEST_DATASOURCE_PASSWORD:") for error in errors)
        )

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
