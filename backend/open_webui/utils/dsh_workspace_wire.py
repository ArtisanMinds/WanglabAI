"""Current DSH resource responses over the existing, confined Executor downloads."""
from __future__ import annotations

import codecs
import json
import re
import uuid
from collections.abc import AsyncIterator

from fastapi import HTTPException
from starlette.responses import StreamingResponse

MAX_FILE_BYTES = 50 * 1024 * 1024
MAX_PAGE_BYTES = 2 * 1024 * 1024
MAX_LINES = 5000


def bounded_integer(value, default: int, minimum: int, maximum: int) -> int:
    """Narrow page coordinates before they reach an Executor request."""
    if value is None:
        return default
    if isinstance(value, bool) or not isinstance(value, int) or not minimum <= value <= maximum:
        raise ValueError('Invalid workspace file range')
    return value


def file_metadata(path: str, headers) -> dict:
    """Keep the opened file's opaque ETag and total size, including byte ranges."""
    content_range = headers.get('content-range', '')
    match = re.fullmatch(r'bytes (?:\d+-\d+|\*)/(\d+)', content_range)
    size = int(match[1]) if match else int(headers['content-length'])
    version = headers.get('etag')
    if not version or size < 0:
        raise ValueError('Executor returned invalid file metadata')
    return {'absolutePath': path, 'version': version, 'bytes': size}


async def text_page(chunks: AsyncIterator[bytes], offset: int, limit: int) -> dict:
    """DSH's bounded cutPage algorithm; discarded leading lines are never buffered."""
    decoder = codecs.getincrementaldecoder('utf-8')('strict')
    lines, current, size, number = [], '', 0, 1
    last = offset + limit - 1

    def admit(text: str):
        nonlocal size, current
        size += len(text.encode('utf-8'))
        if size > MAX_PAGE_BYTES:
            raise HTTPException(413, 'Workspace text page exceeds the preview limit')
        current += text

    async def decoded():
        async for chunk in chunks:
            text = decoder.decode(chunk)
            if '\x00' in text:
                raise ValueError('Workspace file is binary')
            yield text
        yield decoder.decode(b'', final=True)

    async for chunk in decoded():
        position = 0
        while position < len(chunk):
            if number > last:
                return {'offset': offset, 'text': '\n'.join(lines), 'lines': len(lines), 'eof': False}
            newline = chunk.find('\n', position)
            segment = chunk[position:] if newline == -1 else chunk[position:newline]
            if number >= offset:
                admit(segment)
            if newline == -1:
                break
            if number >= offset:
                if lines:
                    admit('\n')
                    current = current[:-1]
                lines.append(current)
                current = ''
            number += 1
            position = newline + 1
    # A terminal newline owns an empty final line. Keeping that line allows
    # source editors to round-trip the original bytes, including page edges.
    if number > last:
        return {'offset': offset, 'text': '\n'.join(lines), 'lines': len(lines), 'eof': False}
    if number >= offset and (current or number > 1):
        if lines:
            size += 1
            if size > MAX_PAGE_BYTES:
                raise HTTPException(413, 'Workspace text page exceeds the preview limit')
        lines.append(current)
    return {'offset': offset, 'text': '\n'.join(lines), 'lines': len(lines), 'eof': True}


def binary_response(rpc_id: str, value: dict, upstream=None) -> StreamingResponse:
    """Stream Typert's existing multipart byte format without aggregating the file."""
    boundary = 'dsh-' + uuid.uuid4().hex
    metadata = {'type': 'server-response', 'rpcId': rpc_id,
        'result': {'ok': True, 'value': {**value, 'data': None}},
        'attachments': [{'codec': 'bytes', 'part': 'bytes0', 'path': ['data']}]}

    async def body():
        try:
            yield (f'--{boundary}\r\nContent-Disposition: form-data; name="metadata"\r\n'
                'Content-Type: application/json\r\n\r\n').encode()
            yield json.dumps(metadata, ensure_ascii=True, separators=(',', ':')).encode()
            yield (f'\r\n--{boundary}\r\nContent-Disposition: form-data; name="bytes0"; filename="bytes"\r\n'
                'Content-Type: application/octet-stream\r\n\r\n').encode()
            if upstream is not None:
                async for chunk in upstream.content.iter_chunked(64 * 1024):
                    yield chunk
            yield f'\r\n--{boundary}--\r\n'.encode()
        finally:
            if upstream is not None:
                upstream.release()

    return StreamingResponse(body(), media_type=f'multipart/form-data; boundary={boundary}',
        headers={'Cache-Control': 'private, no-store'})
