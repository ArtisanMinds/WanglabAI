"""The executor browser may reach the public internet but not internal services."""

import asyncio
import importlib.util
import json
import sys
from pathlib import Path

import pytest

_ROOT = Path(__file__).resolve().parents[1]
_SPEC = importlib.util.spec_from_file_location("browser_egress_proxy", _ROOT / "browser_egress_proxy.py")
proxy = importlib.util.module_from_spec(_SPEC)
sys.modules[_SPEC.name] = proxy
_SPEC.loader.exec_module(proxy)


@pytest.mark.parametrize(
    "address",
    [
        "127.0.0.1", "10.201.2.89", "172.18.0.5", "192.168.1.10", "169.254.169.254",
        "100.64.0.1", "0.0.0.0", "224.0.0.1", "::1", "fd00::1", "fe80::1",
        "::ffff:172.18.0.2", "::ffff:127.0.0.1",
    ],
)
def test_internal_addresses_are_refused(address):
    assert not proxy.Policy().address_allowed(address)


@pytest.mark.parametrize("address", ["1.1.1.1", "140.82.112.3", "2606:4700:4700::1111"])
def test_public_addresses_are_allowed(address):
    assert proxy.Policy().address_allowed(address)


def test_operator_cidrs_adjust_the_policy():
    policy = proxy.Policy.from_env({
        "WANGLAB_BROWSER_PROXY_ALLOW_CIDRS": "10.201.0.0/16",
        "WANGLAB_BROWSER_PROXY_DENY_CIDRS": "1.1.1.0/24",
        "WANGLAB_BROWSER_PROXY_PORTS": "443",
    })
    assert policy.address_allowed("10.201.2.89")
    assert not policy.address_allowed("10.202.0.1")
    assert not policy.address_allowed("1.1.1.1")
    assert policy.ports == frozenset({443})
    with pytest.raises(ValueError):
        proxy.Policy.from_env({"WANGLAB_BROWSER_PROXY_PORTS": "0"})


@pytest.mark.asyncio
async def test_resolution_refuses_ports_and_mixed_answers(monkeypatch):
    policy = proxy.Policy()
    with pytest.raises(proxy.Refused, match="port 6379"):
        await proxy.resolve(policy, "example.com", 6379)

    async def mixed(host, port, **_kwargs):
        return [
            (2, 1, 6, "", ("93.184.215.14", port)),
            (2, 1, 6, "", ("172.18.0.3", port)),
        ]

    monkeypatch.setattr(asyncio.get_running_loop(), "getaddrinfo", mixed)
    with pytest.raises(proxy.Refused, match="non-public"):
        await proxy.resolve(policy, "rebind.example", 443)


async def _request(port, payload):
    reader, writer = await asyncio.open_connection("127.0.0.1", port)
    writer.write(payload)
    await writer.drain()
    return reader, writer


@pytest.mark.asyncio
async def test_connect_to_docker_service_name_is_refused():
    server = await proxy.serve(proxy.Policy(ports=frozenset({6379})), "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    async with server:
        reader, writer = await _request(port, b"CONNECT localhost:6379 HTTP/1.1\r\nHost: localhost:6379\r\n\r\n")
        response = await asyncio.wait_for(reader.read(), 5)
        writer.close()
    assert response.startswith(b"HTTP/1.1 403")
    assert b"non-public" in response


@pytest.mark.asyncio
async def test_plain_http_to_link_local_metadata_is_refused():
    server = await proxy.serve(proxy.Policy(), "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    async with server:
        reader, writer = await _request(
            port, b"GET http://169.254.169.254/latest/meta-data/ HTTP/1.1\r\nHost: 169.254.169.254\r\n\r\n"
        )
        response = await asyncio.wait_for(reader.read(), 5)
        writer.close()
    assert response.startswith(b"HTTP/1.1 403")


@pytest.mark.asyncio
async def test_allowed_connect_tunnels_bytes_and_http_strips_proxy_headers():
    received = []

    async def echo(reader, writer):
        data = await reader.read(4096)
        received.append(data)
        writer.write(b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\n\r\nok")
        await writer.drain()
        writer.close()

    upstream = await asyncio.start_server(echo, "127.0.0.1", 0)
    upstream_port = upstream.sockets[0].getsockname()[1]
    policy = proxy.Policy(allow=proxy._networks("127.0.0.0/8"), ports=frozenset({upstream_port}))
    server = await proxy.serve(policy, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    async with upstream, server:
        reader, writer = await _request(port, f"CONNECT 127.0.0.1:{upstream_port} HTTP/1.1\r\n\r\n".encode())
        assert (await reader.readuntil(b"\r\n\r\n")).startswith(b"HTTP/1.1 200")
        writer.write(b"tunnelled")
        await writer.drain()
        assert (await asyncio.wait_for(reader.read(), 5)).endswith(b"ok")
        writer.close()

        reader, writer = await _request(
            port,
            f"GET http://127.0.0.1:{upstream_port}/x?y=1 HTTP/1.1\r\nHost: 127.0.0.1\r\n"
            "Proxy-Authorization: Basic c2VjcmV0\r\nProxy-Connection: keep-alive\r\n\r\n".encode(),
        )
        assert (await asyncio.wait_for(reader.read(), 5)).endswith(b"ok")
        writer.close()
    assert received[0] == b"tunnelled"
    assert received[1].startswith(b"GET /x?y=1 HTTP/1.1\r\n")
    assert b"Proxy-" not in received[1] and b"Connection: close" in received[1]


def test_chromium_policy_pins_the_proxy():
    policy = json.loads((_ROOT / "chromium-policy.json").read_text())
    assert policy["ProxySettings"] == {
        "ProxyMode": "fixed_servers",
        "ProxyServer": "http://127.0.0.1:18080",
        "ProxyBypassList": "<-loopback>",
    }
    assert policy["WebRtcIPHandling"] == "disable_non_proxied_udp"
