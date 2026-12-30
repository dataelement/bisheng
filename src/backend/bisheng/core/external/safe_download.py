"""HTTP downloads with DNS-pinned connections on every hop.

Callers outside knowledge and chat attachment imports retain their existing intranet access. Loopback
and link-local remain denied by ``egress_policy``. No proxy environment,
credentials, ambient cookies or automatic redirects. Keep Host/SNI on the
original hostname while connecting to a validated numeric IP. Configured object
storage is handled separately by its SDK, never an IP bypass.
"""

import asyncio
import ipaddress
from contextlib import asynccontextmanager, contextmanager
from urllib.parse import urljoin, urlsplit, urlunsplit

import httpx

from bisheng_langchain.utils.egress_policy import (
    DestinationDenied,
    ResolvedDestination,
    _allowed,
    parse_destination,
    resolve_destination,
)

MAX_REDIRECTS = 5
MAX_DOWNLOAD_BYTES = 100 * 1024 * 1024


_INTRANET = tuple(ipaddress.ip_network(cidr) for cidr in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "fc00::/7"))
# Cloud platform services outside the usual link-local range and IPv6 transition networks.
_PROTECTED = tuple(
    ipaddress.ip_network(cidr)
    for cidr in (
        "100.100.100.200",
        "168.63.129.16",
        "fd00:ec2::254",
        "fd20:ce::254",
        "64:ff9b::/96",
        "64:ff9b:1::/48",
        "2002::/16",
        "2001::/32",
    )
)


class ImportDestinationDenied(ValueError):
    """The import policy rejects this address regardless of the setting."""


class IntranetImportDisabled(ImportDestinationDenied):
    """An administrator can enable access to this private destination."""


def resolve_download(url: str, allow_intranet: bool | None) -> ResolvedDestination:
    # None is reserved for existing non-import callers. Reuse the exact answers used for pinning.
    try:
        target = resolve_destination(url)
    except DestinationDenied as exc:
        if allow_intranet is None:
            raise
        raise ImportDestinationDenied() from exc
    if allow_intranet is None:
        return target

    internal = False
    for address in target.ips:
        ip = ipaddress.ip_address(address)
        if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
            ip = ip.ipv4_mapped
        if not _allowed(ip) or any(ip in network for network in _PROTECTED):
            raise ImportDestinationDenied()
        if any(ip in network for network in _INTRANET):
            internal = True
        elif not ip.is_global or ip.is_reserved or (ip.version == 6 and ip.is_site_local):
            raise ImportDestinationDenied()
    if internal and not allow_intranet:
        raise IntranetImportDisabled()
    return target


def is_public_address(address: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    """Return whether ``address`` is an allowed download peer (intranet OK).

    Name retained for call-site stability; policy now matches pre-hardening
    web-link rules (deny loopback/link-local/multicast/unspecified only).
    """
    return _allowed(address)


def same_origin(url: str, configured_url: str) -> bool:
    """Strict origin equality, not string-prefix trust (no userinfo/port tricks)."""
    try:
        return parse_destination(url).origin == parse_destination(configured_url).origin
    except ValueError:
        return False


def _connection(target):
    parsed = urlsplit(target.url)
    address = target.ips[0]
    host = f"[{address}]" if ":" in address else address
    pinned = urlunsplit((target.scheme, f"{host}:{target.port}", parsed.path or "/", parsed.query, ""))
    hostname = f"[{target.hostname}]" if ":" in target.hostname else target.hostname
    default_port = 443 if target.scheme == "https" else 80
    authority = hostname if target.port == default_port else f"{hostname}:{target.port}"
    return pinned, authority


def _check_peer(response, target):
    stream = response.extensions.get("network_stream")
    peer = stream.get_extra_info("server_addr") if stream is not None else None
    if not isinstance(peer, list | tuple) or not peer or str(ipaddress.ip_address(peer[0])) not in target.ips:
        raise ValueError("Unable to verify download peer address")
    # Consumers see the source URL, never the implementation's numeric IP URL.
    response.request.url = httpx.URL(target.url)


@contextmanager
def public_stream(url: str, *, headers=None, allow_intranet: bool | None = None, max_redirects: int = MAX_REDIRECTS):
    current = url
    try:
        with httpx.Client(
            verify=True,
            trust_env=False,
            follow_redirects=False,
            timeout=30,
            limits=httpx.Limits(max_keepalive_connections=0),
        ) as client:
            for _ in range(max_redirects + 1):
                target = resolve_download(current, allow_intranet)
                pinned, authority = _connection(target)
                request_headers = dict(headers or {})
                request_headers.update({"Host": authority, "Accept-Encoding": "identity"})
                client.cookies.clear()
                with client.stream(
                    "GET", pinned, headers=request_headers, extensions={"sni_hostname": target.hostname}
                ) as response:
                    _check_peer(response, target)
                    if response.is_redirect:
                        location = response.headers.get("location")
                        if not location:
                            raise ValueError("Download redirect location is missing")
                        current = urljoin(current, location)
                        continue
                    yield response
                    return
            raise ValueError("Download redirects too many times")
    except httpx.HTTPError as exc:
        raise ValueError("Remote file download failed") from exc


@asynccontextmanager
async def public_astream(url: str, *, headers=None, allow_intranet: bool | None = None):
    current = url
    try:
        async with asyncio.timeout(60):
            async with httpx.AsyncClient(
                verify=True,
                trust_env=False,
                follow_redirects=False,
                timeout=30,
                limits=httpx.Limits(max_keepalive_connections=0),
            ) as client:
                for _ in range(MAX_REDIRECTS + 1):
                    target = await asyncio.to_thread(resolve_download, current, allow_intranet)
                    pinned, authority = _connection(target)
                    request_headers = dict(headers or {})
                    request_headers.update({"Host": authority, "Accept-Encoding": "identity"})
                    client.cookies.clear()
                    async with client.stream(
                        "GET", pinned, headers=request_headers, extensions={"sni_hostname": target.hostname}
                    ) as response:
                        _check_peer(response, target)
                        if response.is_redirect:
                            location = response.headers.get("location")
                            if not location:
                                raise ValueError("Download redirect location is missing")
                            current = urljoin(current, location)
                            continue
                        yield response
                        return
                raise ValueError("Download redirects too many times")
    except (httpx.HTTPError, TimeoutError) as exc:
        raise ValueError("Remote file download failed") from exc


class BoundedDownload:
    """File-like interface consumed by save_download_file without buffering."""

    def __init__(self, response, max_bytes=MAX_DOWNLOAD_BYTES):
        self.response, self.max_bytes = response, max_bytes

    def iter_content(self, chunk_size):
        total = 0
        for chunk in self.response.iter_bytes(chunk_size):
            total += len(chunk)
            if total > self.max_bytes:
                raise ValueError("Remote file exceeds download limit")
            yield chunk
