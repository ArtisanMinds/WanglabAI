"""Starlette's streaming/Range response bound to an already authorized inode.

Adapted from open-terminal's _WorkspaceDownloadResponse. Opening before returning
also lets an in-flight preview finish when its composer attachment is removed.
"""

import asyncio
import os
from typing import BinaryIO

from starlette.datastructures import MutableHeaders
from starlette.requests import ClientDisconnect
from starlette.responses import FileResponse, StreamingResponse


class OpenedFileResponse(FileResponse):
    def __init__(self, stream: BinaryIO, **kwargs):
        self.stream = stream
        super().__init__(
            f"/proc/self/fd/{stream.fileno()}",
            stat_result=os.fstat(stream.fileno()),
            **kwargs,
        )

    async def __call__(self, scope, receive, send):
        scope = {**scope, "extensions": {
            key: value for key, value in scope.get("extensions", {}).items()
            if key != "http.response.pathsend"
        }}

        async def send_file(message):
            if message["type"] == "http.response.start":
                headers = MutableHeaders(raw=message["headers"])
                content_range = headers.get("content-range", "")
                if content_range.startswith("*/"):
                    headers["content-range"] = "bytes " + content_range
                elif content_range.startswith("multipart/byteranges;"):
                    headers["content-type"] = content_range
                    del headers["content-range"]
            await send(message)

        try:
            if tuple(map(int, scope.get("asgi", {}).get("spec_version", "2.0").split("."))) >= (2, 4):
                try:
                    await super().__call__(scope, receive, send_file)
                except OSError as error:
                    raise ClientDisconnect() from error
            else:
                response_task = asyncio.create_task(super().__call__(scope, receive, send_file))
                disconnect_task = asyncio.create_task(StreamingResponse.listen_for_disconnect(self, receive))
                tasks = {response_task, disconnect_task}
                try:
                    completed, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
                    for task in completed:
                        await task
                finally:
                    for task in tasks:
                        task.cancel()
                    await asyncio.gather(*tasks, return_exceptions=True)
        finally:
            self.stream.close()
