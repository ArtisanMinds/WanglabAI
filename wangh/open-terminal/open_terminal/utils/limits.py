"""Bounded upload reads and ASGI query normalization from OpenTerminal 0.14.2."""

from urllib.parse import parse_qsl, urlencode

CHUNK_SIZE = 64 * 1024


class NormalizeNullQueryMiddleware:
    """Remove literal null query values without wrapping response streams."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http":
            params = parse_qsl(
                scope.get("query_string", b"").decode("latin-1"),
                keep_blank_values=True,
            )
            cleaned = [(key, value) for key, value in params if value.lower() != "null"]
            if len(cleaned) != len(params):
                scope = {**scope, "query_string": urlencode(cleaned).encode()}
        await self.app(scope, receive, send)
