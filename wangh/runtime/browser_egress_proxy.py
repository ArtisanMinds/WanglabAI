#!/usr/bin/env python3
"""Loopback HTTP/CONNECT proxy that keeps the executor browser on the public internet.

Chromium in an Executor is driven by the model and by whatever pages it opens.
Its managed policy pins every request to this proxy, which resolves the target
itself, refuses non-public addresses (Docker networks, the host, link-local
metadata endpoints, loopback, CGNAT, multicast, reserved ranges) and then
connects to the vetted address, so DNS rebinding cannot swap the destination
after the check. The shell keeps its own network path; this guards the browser.

Configuration (environment):
  WANGLAB_BROWSER_PROXY_LISTEN       host:port to listen on (default 127.0.0.1:18080)
  WANGLAB_BROWSER_PROXY_ALLOW_CIDRS  comma-separated non-public CIDRs to allow
  WANGLAB_BROWSER_PROXY_DENY_CIDRS   comma-separated public CIDRs to deny as well
  WANGLAB_BROWSER_PROXY_PORTS        allowed destination ports (default 80,443)
  WANGLAB_BROWSER_PROXY_MAX_CONNECTIONS  concurrent tunnels (default 256)
"""

from __future__ import annotations

import asyncio
import ipaddress
import logging
import os
import socket
import sys
from dataclasses import dataclass, field
from urllib.parse import urlsplit

log = logging.getLogger("wanglab.browser-egress")

_HEADER_LIMIT = 64 * 1024
_CONNECT_TIMEOUT = 15.0
_IDLE_TIMEOUT = 300.0
_HOP_HEADERS = {
    "proxy-connection", "proxy-authorization", "connection", "keep-alive",
    "te", "trailer", "upgrade",
}


def _networks(raw: str) -> tuple[ipaddress._BaseNetwork, ...]:
    return tuple(
        ipaddress.ip_network(item.strip(), strict=False)
        for item in raw.split(",")
        if item.strip()
    )


def _ports(raw: str) -> frozenset[int]:
    ports = frozenset(int(item) for item in raw.split(",") if item.strip())
    if not ports or any(not 0 < port < 65536 for port in ports):
        raise ValueError("WANGLAB_BROWSER_PROXY_PORTS must list ports in 1-65535")
    return ports


@dataclass(frozen=True)
class Policy:
    allow: tuple = ()
    deny: tuple = ()
    ports: frozenset = field(default_factory=lambda: frozenset({80, 443}))

    @classmethod
    def from_env(cls, env=os.environ) -> "Policy":
        return cls(
            allow=_networks(env.get("WANGLAB_BROWSER_PROXY_ALLOW_CIDRS", "")),
            deny=_networks(env.get("WANGLAB_BROWSER_PROXY_DENY_CIDRS", "")),
            ports=_ports(env.get("WANGLAB_BROWSER_PROXY_PORTS", "80,443")),
        )

    def address_allowed(self, address: str) -> bool:
        ip = ipaddress.ip_address(address.split("%", 1)[0])
        if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
            ip = ip.ipv4_mapped
        if any(ip in network for network in self.deny):
            return False
        if any(ip in network for network in self.allow):
            return True
        return ip.is_global and not ip.is_multicast


class Refused(Exception):
    def __init__(self, status: int, reason: str):
        super().__init__(reason)
        self.status = status
        self.reason = reason


async def resolve(policy: Policy, host: str, port: int) -> list[tuple]:
    """Return connectable addresses for *host*, refusing if any is non-public."""
    if port not in policy.ports:
        raise Refused(403, f"port {port} is not allowed")
    host = host.strip("[]")
    if not host or len(host) > 253:
        raise Refused(400, "invalid host")
    loop = asyncio.get_running_loop()
    try:
        infos = await loop.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except socket.gaierror as exc:
        raise Refused(502, f"cannot resolve {host}") from exc
    if not infos:
        raise Refused(502, f"cannot resolve {host}")
    # Every answer must be public; a mixed answer is how rebinding attacks
    # smuggle an internal address past a first-answer check.
    for info in infos:
        if not policy.address_allowed(info[4][0]):
            raise Refused(403, f"{host} resolves to a non-public address")
    return infos


async def open_upstream(policy: Policy, host: str, port: int):
    last: Exception | None = None
    for family, _type, proto, _name, sockaddr in await resolve(policy, host, port):
        try:
            return await asyncio.wait_for(
                asyncio.open_connection(sockaddr[0], sockaddr[1], family=family, proto=proto),
                _CONNECT_TIMEOUT,
            )
        except (OSError, asyncio.TimeoutError) as exc:
            last = exc
    raise Refused(502, f"cannot connect to {host}:{port}") from last


async def _pipe(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
    try:
        while True:
            data = await asyncio.wait_for(reader.read(65536), _IDLE_TIMEOUT)
            if not data:
                break
            writer.write(data)
            await writer.drain()
    except (OSError, asyncio.TimeoutError, asyncio.IncompleteReadError):
        pass
    finally:
        try:
            writer.close()
        except OSError:
            pass


async def _reply(writer: asyncio.StreamWriter, status: int, reason: str) -> None:
    body = f"{reason}\n".encode()
    writer.write(
        f"HTTP/1.1 {status} Blocked\r\nContent-Type: text/plain\r\n"
        f"Content-Length: {len(body)}\r\nConnection: close\r\n\r\n".encode() + body
    )
    try:
        await writer.drain()
    except OSError:
        pass


def _split_authority(authority: str, default_port: int) -> tuple[str, int]:
    parsed = urlsplit(f"//{authority}")
    try:
        port = parsed.port or default_port
    except ValueError as exc:
        raise Refused(400, "invalid port") from exc
    if not parsed.hostname:
        raise Refused(400, "invalid host")
    return parsed.hostname, port


class EgressProxy:
    def __init__(self, policy: Policy, max_connections: int = 256):
        self.policy = policy
        self._slots = asyncio.Semaphore(max_connections)

    async def handle(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        if self._slots.locked():
            await _reply(writer, 503, "too many browser connections")
            writer.close()
            return
        async with self._slots:
            try:
                await self._handle(reader, writer)
            except Refused as exc:
                log.info("browser egress refused: %s", exc.reason)
                await _reply(writer, exc.status, exc.reason)
                writer.close()
            except (OSError, asyncio.TimeoutError, asyncio.IncompleteReadError, asyncio.LimitOverrunError, ValueError):
                writer.close()

    async def _handle(self, reader, writer) -> None:
        head = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), _CONNECT_TIMEOUT)
        if len(head) > _HEADER_LIMIT:
            raise Refused(431, "request headers too large")
        lines = head.decode("latin-1").split("\r\n")
        method, target, version = lines[0].split(" ", 2)
        if method.upper() == "CONNECT":
            host, port = _split_authority(target, 443)
            up_reader, up_writer = await open_upstream(self.policy, host, port)
            writer.write(f"{version} 200 Connection Established\r\n\r\n".encode())
            await writer.drain()
            await asyncio.gather(_pipe(reader, up_writer), _pipe(up_reader, writer))
            return

        url = urlsplit(target)
        if url.scheme != "http" or not url.hostname:
            raise Refused(400, "only absolute http:// URLs and CONNECT are proxied")
        host, port = _split_authority(url.netloc.rsplit("@", 1)[-1], 80)
        up_reader, up_writer = await open_upstream(self.policy, host, port)
        path = url.path or "/"
        if url.query:
            path += f"?{url.query}"
        headers = [
            line for line in lines[1:]
            if line and line.split(":", 1)[0].strip().lower() not in _HOP_HEADERS
        ]
        # One request per upstream connection keeps the proxy stateless.
        request = "\r\n".join([f"{method} {path} {version}", *headers, "Connection: close", "", ""])
        up_writer.write(request.encode("latin-1"))
        await up_writer.drain()
        await asyncio.gather(_pipe(reader, up_writer), _pipe(up_reader, writer))


async def serve(policy: Policy, host: str, port: int, max_connections: int = 256):
    proxy = EgressProxy(policy, max_connections)
    return await asyncio.start_server(proxy.handle, host, port, limit=_HEADER_LIMIT)


def main() -> int:
    logging.basicConfig(level=os.environ.get("WANGLAB_BROWSER_PROXY_LOG_LEVEL", "WARNING"))
    listen = os.environ.get("WANGLAB_BROWSER_PROXY_LISTEN", "127.0.0.1:18080")
    host, _, port = listen.rpartition(":")
    if host not in ("127.0.0.1", "::1", "localhost"):
        print("WANGLAB_BROWSER_PROXY_LISTEN must be a loopback address", file=sys.stderr)
        return 2
    policy = Policy.from_env()
    max_connections = int(os.environ.get("WANGLAB_BROWSER_PROXY_MAX_CONNECTIONS", "256"))

    async def run():
        server = await serve(policy, host, int(port), max_connections)
        async with server:
            await server.serve_forever()

    try:
        asyncio.run(run())
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
