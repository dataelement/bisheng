"""Prepare an opt-in diagnostics overlay for the testing frontend."""

import argparse
import ipaddress
from pathlib import Path
import re
from urllib.parse import urlsplit


INCLUDE_DIR = b"/etc/nginx/mcp-connection-diagnostics"
UPSTREAM = b"@MCP_DIAGNOSTIC_UPSTREAM@"
COLLECTOR_PATH = b"/mcp-connection-events"


def render_vhost(source, listen_directive):
    if not re.fullmatch(r"listen [A-Za-z0-9.:\[\] _-]+;", listen_directive):
        raise ValueError("Expected a literal Nginx listen directive")
    if source.startswith(b"\xef\xbb\xbf") or INCLUDE_DIR in source or COLLECTOR_PATH in source:
        raise ValueError("Use a vhost without a BOM or existing diagnostics routing")
    listener = re.compile(
        rb"^([ \t]*)" + re.escape(listen_directive.encode("ascii")) + rb"[ \t]*(\r?\n)", re.M
    )
    matches = list(listener.finditer(source))
    if len(matches) != 1:
        raise ValueError("The listen directive must match exactly one line in the vhost")
    match = matches[0]
    indent, newline = match.groups()
    http_include = b"include " + INCLUDE_DIR + b"/http.conf;" + newline
    collector_include = indent + b"include " + INCLUDE_DIR + b"/collector.conf;" + newline
    return http_include + source[:match.end()] + collector_include + source[match.end():]


def render_collector(template, origin):
    if not re.fullmatch(r"https?://(?:[A-Za-z0-9.-]+|\[[0-9A-Fa-f:]+\])(?::[0-9]+)?", origin):
        raise ValueError("Use a literal HTTP(S) gateway origin with no path or credentials")
    parsed = urlsplit(origin)
    host = parsed.hostname
    if parsed.port == 0:
        raise ValueError("Gateway port must be between 1 and 65535")
    if ":" in host:
        ipaddress.IPv6Address(host)
    elif not all(re.fullmatch(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?", label)
                 for label in host.rstrip(".").split(".")):
        raise ValueError("Use a valid gateway hostname or IP address")
    marker = b"    proxy_pass " + UPSTREAM + b";"
    if (template.count(marker) != 1 or template.count(UPSTREAM) != 1
            or not re.search(rb"(?m)^location = " + COLLECTOR_PATH + rb" \{", template)):
        raise ValueError("Use the versioned gateway collector template")
    replacement = b"    proxy_pass " + origin.encode("ascii") + b";"
    if parsed.scheme == "https":
        end = template.index(marker) + len(marker)
        newline = b"\r\n" if template[end:end + 2] == b"\r\n" else b"\n"
        replacement += newline + newline.join((
            b"    proxy_ssl_server_name on;",
            b"    proxy_ssl_name " + host.encode("ascii") + b";",
            b"    proxy_ssl_verify on;",
            b"    proxy_ssl_trusted_certificate /etc/ssl/certs/ca-certificates.crt;",
        ))
    return template.replace(marker, replacement)


def prepare(base_conf, fragments, output, origin, listen_directive):
    vhost = render_vhost(base_conf.read_bytes(), listen_directive)
    collector = render_collector((fragments / "collector.conf.template").read_bytes(), origin)
    http_conf = (fragments / "http.conf").read_bytes()
    output.mkdir(mode=0o700)
    (output / "default.conf").write_bytes(vhost)
    (output / "collector.conf").write_bytes(collector)
    (output / "http.conf").write_bytes(http_conf)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-conf", type=Path, required=True)
    parser.add_argument("--gateway-fragments", type=Path, required=True)
    parser.add_argument("--gateway-origin", required=True)
    parser.add_argument("--out-dir", type=Path, required=True)
    parser.add_argument("--listen-directive", default="listen 3001;")
    args = parser.parse_args()
    try:
        prepare(args.base_conf, args.gateway_fragments, args.out_dir, args.gateway_origin, args.listen_directive)
    except (ValueError, OSError) as error:
        # Do not echo input paths, hosts, or malformed URLs.
        parser.exit(2, f"Cannot prepare frontend diagnostics configuration ({type(error).__name__}).\n")


if __name__ == "__main__":
    main()
