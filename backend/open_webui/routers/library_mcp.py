"""Authenticated Library MCP, mounted with the Library feature gate."""

import asyncio

from fastapi import APIRouter, Depends, HTTPException, Query, Request

from open_webui.utils.auth import get_verified_user

router = APIRouter()


@router.api_route("/mcp", methods=["GET", "POST", "DELETE"])
async def library_mcp(request: Request, paper_id: str | None = Query(None, max_length=200),
                      user=Depends(get_verified_user)):
    # External MCP clients use their own bearer credential, never an ambient browser cookie.
    if not request.headers.get("authorization", "").lower().startswith("bearer "):
        raise HTTPException(401, "A bearer token is required for Library MCP")
    manager = getattr(request.app.state, "library_mcp", None)
    if manager is None:
        raise HTTPException(503, "Library MCP is starting")
    if paper_id:
        def owned():
            from open_webui.internal.db import get_db
            from open_webui.utils.library.service import require_paper
            with get_db() as db:
                require_paper(db, str(user.id), paper_id)
        await asyncio.to_thread(owned)
    request.state.library_mcp_user_id = str(user.id)
    request.state.library_mcp_scope = {"paper_ids": [paper_id]} if paper_id else {}
    from open_webui.utils.library.mcp import MCPResponse
    return MCPResponse(manager)
