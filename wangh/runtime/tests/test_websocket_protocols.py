"""Protocol checks for the shared WebUI, Worker and Executor WebSocket pin."""

import asyncio
import json
import socket
from contextlib import asynccontextmanager

import pytest
import socketio
import uvicorn
import websockets
from websockets.asyncio.client import ClientConnection, connect
from websockets.frames import OP_PING
from websockets.legacy.server import serve


@asynccontextmanager
async def uvicorn_server(app):
    listener = socket.socket()
    listener.bind(('127.0.0.1', 0))
    config = uvicorn.Config(
        app,
        log_level='error',
        lifespan='off',
        ws_ping_interval=0.05,
        ws_ping_timeout=0.5,
    )
    config.load()
    # Entry points use auto; retain its existing heartbeat and write-flow backend.
    assert (
        config.ws_protocol_class.__module__
        == 'uvicorn.protocols.websockets.websockets_impl'
    )
    server = uvicorn.Server(config)
    serving = asyncio.create_task(server.serve(sockets=[listener]))
    try:
        async with asyncio.timeout(5):
            while not server.started:
                if serving.done():
                    await serving
                await asyncio.sleep(0.001)
        yield f'ws://127.0.0.1:{listener.getsockname()[1]}'
    finally:
        server.should_exit = True
        await asyncio.wait_for(serving, 5)
        listener.close()


@pytest.mark.asyncio
async def test_legacy_backpressure_send_and_peer_close_share_drain(caplog):
    """A data writer and close-frame writer must not replace one drain waiter.

    Uvicorn's default backend uses this legacy protocol. Versions >=16 removed
    its drain lock, causing the production _drain_helper AssertionError here.
    """
    connected = asyncio.Future()

    async def application(protocol):
        connected.set_result(protocol)
        await protocol.wait_closed()

    async with serve(application, '127.0.0.1', 0, close_timeout=0.2) as server:
        port = server.sockets[0].getsockname()[1]
        async with connect(f'ws://127.0.0.1:{port}', close_timeout=0.2) as client:
            protocol = await connected
            # Enter the same state as transport write-buffer backpressure.
            protocol.pause_writing()
            sending = asyncio.create_task(protocol.send('fixture transport frame'))
            assert await asyncio.wait_for(client.recv(), 2) == 'fixture transport frame'
            assert not sending.done()
            closing = asyncio.create_task(client.close())
            try:
                async with asyncio.timeout(2):
                    while protocol.close_sent is None:
                        await asyncio.sleep(0)
                # Let the close writer reach drain while the data writer waits.
                await asyncio.sleep(0)
                reader_exception = protocol.transfer_data_exc
            finally:
                protocol.resume_writing()
                outcomes = await asyncio.wait_for(
                    asyncio.gather(sending, closing, return_exceptions=True), 2
                )
            assert reader_exception is None
            assert outcomes == [None, None]
            assert protocol.close_code == 1000
    assert not any(
        record.exc_info and isinstance(record.exc_info[1], AssertionError)
        for record in caplog.records
    )


@pytest.mark.asyncio
async def test_uvicorn_text_binary_headers_compression_and_heartbeat():
    incoming_ping = asyncio.Event()
    request = {}

    class ObservedClient(ClientConnection):
        def process_event(self, event):
            if getattr(event, 'opcode', None) == OP_PING:
                incoming_ping.set()
            super().process_event(event)

    async def application(scope, receive, send):
        request.update(scope)
        assert (await receive())['type'] == 'websocket.connect'
        await send({'type': 'websocket.accept'})
        for field in ('text', 'bytes'):
            message = await receive()
            await send({'type': 'websocket.send', field: message[field]})
        await receive()

    async with uvicorn_server(application) as url:
        # Terminal proxy uses the top-level connect alias and additional_headers.
        async with websockets.connect(
            f'{url}/echo?fixture=1',
            additional_headers={'X-Fixture': 'protocol-check'},
            compression='deflate',
            create_connection=ObservedClient,
        ) as client:
            await client.send('text fixture')
            assert await client.recv() == 'text fixture'
            await client.send(b'\x00binary fixture')
            assert await client.recv() == b'\x00binary fixture'
            pong = await client.ping(b'fixture')
            await asyncio.wait_for(pong, 2)
            await asyncio.wait_for(incoming_ping.wait(), 2)
            assert client.protocol.extensions
        assert client.close_code == 1000
    assert (b'x-fixture', b'protocol-check') in request['headers']
    assert request['query_string'] == b'fixture=1'


@pytest.mark.asyncio
async def test_socketio_websocket_handshake_echo_and_engineio_heartbeat():
    sio = socketio.AsyncServer(async_mode='asgi', ping_interval=0.05, ping_timeout=0.5)

    @sio.on('echo')
    async def echo(sid, data):
        await sio.emit('echo', data, to=sid)

    async with uvicorn_server(socketio.ASGIApp(sio)) as url:
        try:
            async with connect(f'{url}/socket.io/?EIO=4&transport=websocket') as client:
                opening = await asyncio.wait_for(client.recv(), 2)
                assert opening.startswith('0')
                handshake = json.loads(opening[1:])
                assert handshake['sid']
                assert handshake['upgrades'] == []
                await client.send('40')
                assert (await asyncio.wait_for(client.recv(), 2)).startswith('40')
                payload = ['echo', {'text': 'socketio fixture'}]
                await client.send('42' + json.dumps(payload))
                assert (
                    json.loads((await asyncio.wait_for(client.recv(), 2))[2:])
                    == payload
                )
                assert await asyncio.wait_for(client.recv(), 2) == '2'
                await client.send('3')
                await client.send('42' + json.dumps(payload))
                assert (
                    json.loads((await asyncio.wait_for(client.recv(), 2))[2:])
                    == payload
                )
            assert client.close_code == 1000
        finally:
            await sio.shutdown()
