"""Cancellation for buffered requests whose executor work finishes before headers."""

import asyncio

import httpx
from fastapi import HTTPException, Request


async def send_with_disconnect(
    client: httpx.AsyncClient, upstream: httpx.Request, request: Request
) -> httpx.Response:
    """Send after consuming the incoming body; the caller owns a returned response.

    Disconnect or task cancellation closes the pending upstream request, including
    a response that arrives concurrently. Streaming uploads must not use this helper.
    """
    send = asyncio.create_task(client.send(upstream, stream=True))

    async def wait_for_disconnect():
        while (await request.receive())["type"] != "http.disconnect":
            pass

    disconnected = asyncio.create_task(wait_for_disconnect())
    returned = False
    try:
        done, _ = await asyncio.wait({send, disconnected}, return_when=asyncio.FIRST_COMPLETED)
        if disconnected in done:
            raise HTTPException(status_code=499, detail="File comparison cancelled")
        response = await send
        returned = True
        return response
    finally:
        disconnected.cancel()
        send.cancel()
        await asyncio.gather(send, disconnected, return_exceptions=True)
        if not returned and not send.cancelled() and send.exception() is None:
            await send.result().aclose()
