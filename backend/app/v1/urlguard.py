"""Safe downloads from caller-supplied URLs (SSRF protection).

- http/https only, no user:password@ in the URL;
- the host must resolve only to public addresses: loopback, private (10/8, 172.16/12, 192.168/16),
  link-local and cloud metadata (169.254/16), CGNAT (100.64/10), multicast, reserved and
  unspecified addresses are refused, in IPv4 and IPv6 (including IPv4-mapped IPv6);
- the address actually connected to is checked again (DNS-rebinding safe);
- redirects are followed by hand (max 3), each hop checked;
- size limit (declared and counted) and an overall time limit.
"""

import asyncio
import ipaddress
import socket
from pathlib import Path
from urllib.parse import urljoin, urlsplit

import httpx

from app.config import settings

BLOCKED_NAMES = {"localhost", "localhost.localdomain", "ip6-localhost", "ip6-loopback", "metadata.google.internal"}
MAX_REDIRECTS = 3
CHUNK = 1 << 20


class URLProblem(Exception):
    """A URL we won't fetch, or a fetch that failed. `code` is the API error code."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code, self.message = code, message


def ip_blocked(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
        ip = ip.ipv4_mapped
    return (not ip.is_global) or ip.is_multicast or ip.is_reserved or ip.is_unspecified or ip.is_loopback \
        or ip.is_link_local or ip.is_private


def parse(url: str) -> tuple[str, str, int]:
    """(scheme, host, port) or URLProblem for anything but a plain http(s) URL."""
    try:
        parts = urlsplit(url.strip())
    except ValueError:
        raise URLProblem("validation_error", "That isn't a valid URL.")
    if parts.scheme not in ("http", "https"):
        raise URLProblem("validation_error", "Only http:// and https:// URLs are accepted.")
    if parts.username or parts.password:
        raise URLProblem("validation_error", "URLs with a user name or password aren't accepted.")
    host = (parts.hostname or "").strip().lower().rstrip(".")
    if not host:
        raise URLProblem("validation_error", "The URL has no host name.")
    try:
        port = parts.port or (443 if parts.scheme == "https" else 80)
    except ValueError:
        raise URLProblem("validation_error", "The URL has an invalid port.")
    return parts.scheme, host, port


async def check_address(url: str, *, allow_private: bool | None = None, allowed_hosts: set[str] | None = None) -> None:
    """Address-only check (no download): scheme, host name, and every address it resolves to."""
    allow_private = settings.allow_private_urls if allow_private is None else allow_private
    _, host, port = parse(url)
    if allow_private or (allowed_hosts and host in allowed_hosts):
        return
    if host in BLOCKED_NAMES or host.endswith(".localhost") or host.endswith(".internal"):
        raise URLProblem("video_blocked_address", "That address points inside a private network, which isn't allowed.")
    try:
        literal = ipaddress.ip_address(host.strip("[]"))
        addresses = [literal]
    except ValueError:
        try:
            infos = await asyncio.get_running_loop().getaddrinfo(host, port, type=socket.SOCK_STREAM)
        except socket.gaierror:
            raise URLProblem("video_fetch_failed", f"Couldn't find the host “{host}”.")
        addresses = [ipaddress.ip_address(info[4][0].split("%")[0]) for info in infos]
    if not addresses or any(ip_blocked(ip) for ip in addresses):
        raise URLProblem("video_blocked_address", "That address points inside a private network, which isn't allowed.")


async def fetch(url: str, dest: Path, *, max_bytes: int, timeout_s: float | None = None,
                allow_private: bool | None = None) -> int:
    """Download `url` to `dest` safely. Returns the number of bytes."""
    allow_private = settings.allow_private_urls if allow_private is None else allow_private
    timeout_s = timeout_s or settings.video_fetch_timeout_s
    try:
        return await asyncio.wait_for(_fetch(url, dest, max_bytes, allow_private), timeout_s)
    except TimeoutError:
        dest.unlink(missing_ok=True)
        raise URLProblem("video_fetch_failed", f"Downloading the video took longer than {timeout_s:.0f} s.")


async def _fetch(url: str, dest: Path, max_bytes: int, allow_private: bool) -> int:
    dest.parent.mkdir(parents=True, exist_ok=True)
    async with httpx.AsyncClient(follow_redirects=False, timeout=30) as client:
        for _ in range(MAX_REDIRECTS + 1):
            await check_address(url, allow_private=allow_private)
            try:
                async with client.stream("GET", url, headers={"User-Agent": "VideoVoiceoverEngine/1.0"}) as r:
                    if not allow_private:
                        stream = r.extensions.get("network_stream")
                        peer = stream.get_extra_info("server_addr") if stream else None
                        if peer and ip_blocked(ipaddress.ip_address(str(peer[0]).split("%")[0])):
                            raise URLProblem("video_blocked_address",
                                             "That address points inside a private network, which isn't allowed.")
                    if r.status_code in (301, 302, 303, 307, 308) and r.headers.get("location"):
                        url = urljoin(url, r.headers["location"])
                        continue
                    if r.status_code != 200:
                        raise URLProblem("video_fetch_failed", f"The video URL answered with HTTP {r.status_code}.")
                    declared = r.headers.get("content-length")
                    if declared and declared.isdigit() and int(declared) > max_bytes:
                        raise URLProblem("payload_too_large", f"The video is larger than {max_bytes // 1_048_576} MB.")
                    size = 0
                    with dest.open("wb") as out:
                        async for chunk in r.aiter_bytes(CHUNK):
                            size += len(chunk)
                            if size > max_bytes:
                                raise URLProblem("payload_too_large",
                                                 f"The video is larger than {max_bytes // 1_048_576} MB.")
                            out.write(chunk)
                    if size == 0:
                        raise URLProblem("video_invalid", "The video URL returned an empty file.")
                    return size
            except URLProblem:
                dest.unlink(missing_ok=True)
                raise
            except httpx.HTTPError as e:
                dest.unlink(missing_ok=True)
                raise URLProblem("video_fetch_failed", f"Couldn't download the video ({type(e).__name__}).")
    raise URLProblem("video_fetch_failed", f"The video URL redirected more than {MAX_REDIRECTS} times.")
