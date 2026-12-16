"""Bounded HTTPS GET with DNS pinning for platform-side reads of public resources."""

import ipaddress
import socket
from urllib.parse import urlparse, urlunparse

import httpx


def public_addresses(hostname: str) -> tuple[str, ...]:
    """Resolve once and return only public IPs used by the HTTP connection."""

    if not hostname:
        raise ValueError("HTTPS hostname is missing")
    addresses = socket.getaddrinfo(hostname, 443, type=socket.SOCK_STREAM)
    if not addresses:
        raise ValueError("HTTPS hostname did not resolve")
    public: list[str] = []
    for entry in addresses:
        address = ipaddress.ip_address(entry[4][0])
        if not address.is_global:
            raise ValueError("HTTPS hostname resolved to a non-public address")
        value = address.compressed
        if value not in public:
            public.append(value)
    return tuple(public)


def _pinned_url(url: str, address: str) -> str:
    parsed = urlparse(url)
    ip = ipaddress.ip_address(address)
    netloc = f"[{ip.compressed}]" if ip.version == 6 else ip.compressed
    return urlunparse(("https", netloc, parsed.path or "/", "", parsed.query, ""))


async def read_pinned(
    client: httpx.AsyncClient,
    url: str,
    hostname: str,
    addresses: tuple[str, ...],
    *, max_bytes: int,
) -> tuple[httpx.Response, bytes] | None:
    request_headers = {"Host": hostname}
    for address in addresses:
        try:
            async with client.stream(
                "GET",
                _pinned_url(url, address),
                headers=request_headers,
                extensions={"sni_hostname": hostname},
            ) as response:
                if response.status_code != 200:
                    continue
                encoding = response.headers.get("content-encoding", "").lower()
                if encoding not in {"", "identity"}:
                    continue
                content_length = response.headers.get("content-length")
                if content_length and int(content_length) > max_bytes:
                    continue
                raw = bytearray()
                async for chunk in response.aiter_raw():
                    if len(raw) + len(chunk) > max_bytes:
                        raw.clear()
                        break
                    raw.extend(chunk)
                if raw:
                    return response, bytes(raw)
        except (httpx.HTTPError, ValueError):
            continue
    return None
