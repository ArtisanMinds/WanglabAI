"""MCP transport for the same scoped tools used by native Library conversations.

Reuse the MCP SDK's stateless HTTP transport (also used by the local HippoRAG
integration), without a second index, model loop, or per-user server process.
"""

import logging
from types import SimpleNamespace
from urllib.parse import urljoin

from fastapi import HTTPException
from mcp import types
from mcp.server import Server
from mcp.server.streamable_http_manager import StreamableHTTPSessionManager
from pydantic import ValidationError
from starlette.responses import Response

from open_webui.utils.library.tools import execute_library_tool, library_tool_definitions

log = logging.getLogger(__name__)


def _reader_links(value, base_url):
    if isinstance(value, list):
        return [_reader_links(item, base_url) for item in value]
    if isinstance(value, dict):
        return {key: urljoin(base_url, item) if key in {"viewer_url", "crop_url"}
                and isinstance(item, str) and item.startswith("/") else _reader_links(item, base_url)
                for key, item in value.items()}
    return value


def create_manager():
    from open_webui.utils.library.guide import skill

    server = Server("WanglabAI Library", version="0.9.1", instructions=skill()["question-answering"])
    definitions = {item["name"]: item for item in library_tool_definitions({})}

    @server.list_tools()
    async def list_tools():
        return [types.Tool(name=item["name"], description=item["description"],
                           inputSchema=item["parameters"], annotations=types.ToolAnnotations(
                               readOnlyHint=item["name"] != "library_update_paper",
                               destructiveHint=False, openWorldHint=False))
                for item in definitions.values()]

    @server.call_tool()
    async def call_tool(name, arguments):
        if name not in definitions:
            return types.CallToolResult(isError=True, content=[types.TextContent(type="text", text="Unknown tool")])
        request = server.request_context.request
        session = SimpleNamespace(context_state={"library": request.state.library_mcp_scope})
        try:
            result = await execute_library_tool(name, request.state.library_mcp_user_id, session, arguments)
            return _reader_links(result, str(request.base_url))
        except HTTPException as error:
            message = str(error.detail)
        except ValidationError:
            message = "Invalid Library tool arguments"
        except Exception:
            log.exception("Library MCP tool failed: %s", name)
            message = "Library tool unavailable; try again"
        return types.CallToolResult(isError=True, content=[types.TextContent(type="text", text=message)])

    return StreamableHTTPSessionManager(server, stateless=True, json_response=True)


class MCPResponse(Response):
    """Let FastAPI resolve normal auth before the SDK handles the ASGI exchange."""

    def __init__(self, manager):
        super().__init__()
        self.manager = manager

    async def __call__(self, scope, receive, send):
        await self.manager.handle_request(scope, receive, send)
