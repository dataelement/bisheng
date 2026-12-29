from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from render_frontend_diagnostics import prepare, render_collector, render_vhost


VHOST = b"# existing configuration\r\nserver {\r\n    listen 3001;\r\n    location / { try_files $uri /index.html; }\r\n}\r\n"
COLLECTOR = b"location = /mcp-connection-events {\n    proxy_pass @MCP_DIAGNOSTIC_UPSTREAM@;\n}\n"


class DiagnosticsOverlayTest(unittest.TestCase):
    def test_only_target_listener_is_wired_and_original_is_preserved(self):
        result = render_vhost(VHOST + b"server {\r\n    listen 3002;\r\n}\r\n", "listen 3001;")
        self.assertIn(b"listen 3001;\r\n    include /etc/nginx/mcp-connection-diagnostics/collector.conf;", result)
        self.assertTrue(result.endswith(b"server {\r\n    listen 3002;\r\n}\r\n"))
        self.assertEqual(result.count(b"collector.conf"), 1)
        self.assertIn(b"try_files $uri /index.html;", result)

    def test_duplicate_missing_or_already_wired_vhost_is_rejected(self):
        for invalid in (VHOST * 2, VHOST.replace(b"3001", b"3002"), render_vhost(VHOST, "listen 3001;"),
                        VHOST.replace(b"location / {", b"location = /mcp-connection-events {")):
            with self.subTest(vhost=invalid), self.assertRaises(ValueError):
                render_vhost(invalid, "listen 3001;")

    def test_only_literal_gateway_origins_are_accepted(self):
        for origin in ("https://user:pass@test.invalid", "http://test.invalid/path",
                       "http://test.invalid?", "http://test.invalid#",
                       "https://test.invalid:0", "http://test.invalid;include", "http://$host",
                       "http://test.invalid\n", "http://test.invalid/other?x=y"):
            with self.subTest(origin=origin), self.assertRaises(ValueError):
                render_collector(COLLECTOR, origin)
        tls = render_collector(COLLECTOR, "https://gateway.example.invalid:8443")
        self.assertIn(b"proxy_ssl_verify on;", tls)
        self.assertIn(b"proxy_ssl_server_name on;", tls)
        self.assertIn(b"proxy_ssl_name gateway.example.invalid;", tls)
        self.assertIn(b"proxy_ssl_trusted_certificate /etc/ssl/certs/ca-certificates.crt;", tls)
        self.assertNotIn(b"proxy_ssl_verify", render_collector(COLLECTOR, "http://gateway:18088"))

    def test_prepare_copies_the_versioned_fragments_and_never_overwrites(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            base, fragments, out = root / "base.conf", root / "snippets", root / "runtime"
            base.write_bytes(VHOST)
            fragments.mkdir()
            (fragments / "http.conf").write_bytes(b"# diagnostic log format\n")
            (fragments / "collector.conf.template").write_bytes(COLLECTOR)
            prepare(base, fragments, out, "http://gateway:18088", "listen 3001;")
            self.assertEqual(base.read_bytes(), VHOST)
            self.assertEqual((out / "http.conf").read_bytes(), b"# diagnostic log format\n")
            self.assertIn(b"proxy_pass http://gateway:18088;", (out / "collector.conf").read_bytes())
            with self.assertRaises(FileExistsError):
                prepare(base, fragments, out, "http://other:18088", "listen 3001;")


if __name__ == "__main__":
    unittest.main()
