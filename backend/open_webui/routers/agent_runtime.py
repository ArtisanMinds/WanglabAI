import asyncio
import time
from typing import Optional

from fastapi import APIRouter, Header, HTTPException, Request, status
from pydantic import BaseModel, Field

from open_webui.env import AGENT_RUNTIME_LEASE_MS, AGENT_RUNTIME_MAX_ATTEMPTS
from open_webui.models.agents import AgentLeaseLost, Agents
from open_webui.utils.agent_runtime import (
    attach_run_metadata,
    finish_agent_run,
    verify_internal_runtime_token,
)

router = APIRouter()


class ClaimForm(BaseModel):
    worker_id: str = Field(min_length=1, max_length=200)
    lease_ms: int = Field(default=AGENT_RUNTIME_LEASE_MS, ge=5_000, le=600_000)


class HeartbeatForm(ClaimForm):
    lease_generation: int = Field(ge=1)


class RecoverForm(BaseModel):
    cursor: Optional[str] = Field(default=None, max_length=100)
    limit: int = Field(default=200, ge=1, le=1000)


def _runtime_auth(
    authorization: Optional[str] = Header(default=None),
    x_agent_runtime_token: Optional[str] = Header(default=None),
) -> None:
    token = x_agent_runtime_token or ""
    if authorization and authorization.lower().startswith("bearer "):
        token = authorization[7:].strip()
    if not verify_internal_runtime_token(token):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED)


@router.get("/health", dependencies=[])
async def runtime_health(
    authorization: Optional[str] = Header(default=None),
    x_agent_runtime_token: Optional[str] = Header(default=None),
):
    _runtime_auth(authorization, x_agent_runtime_token)
    return {"status": True, "version": 1}


@router.post("/recover")
async def recover_runs(
    request: Request,
    form_data: RecoverForm,
    authorization: Optional[str] = Header(default=None),
    x_agent_runtime_token: Optional[str] = Header(default=None),
):
    _runtime_auth(authorization, x_agent_runtime_token)
    run_ids, next_cursor, has_more = Agents.recover_expired_runs(
        AGENT_RUNTIME_MAX_ATTEMPTS,
        cursor=form_data.cursor,
        limit=form_data.limit,
    )
    return {
        "run_ids": run_ids,
        "next_cursor": next_cursor,
        "has_more": has_more,
    }


@router.post("/runs/{run_id}/claim")
async def claim_run(
    run_id: str,
    form_data: ClaimForm,
    authorization: Optional[str] = Header(default=None),
    x_agent_runtime_token: Optional[str] = Header(default=None),
):
    _runtime_auth(authorization, x_agent_runtime_token)
    run = Agents.claim_run(
        run_id,
        form_data.worker_id,
        form_data.lease_ms,
        AGENT_RUNTIME_MAX_ATTEMPTS,
    )
    if run is None:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT)
    return run


@router.post("/runs/{run_id}/heartbeat")
async def heartbeat_run(
    run_id: str,
    form_data: HeartbeatForm,
    authorization: Optional[str] = Header(default=None),
    x_agent_runtime_token: Optional[str] = Header(default=None),
):
    _runtime_auth(authorization, x_agent_runtime_token)
    if not Agents.heartbeat_run(
        run_id,
        form_data.worker_id,
        form_data.lease_generation,
        form_data.lease_ms,
    ):
        raise HTTPException(status_code=status.HTTP_409_CONFLICT)
    run = Agents.get_run(run_id)
    return {"status": True, "cancel_requested": bool(run and run.cancel_requested)}


@router.get("/runs/{run_id}")
async def runtime_get_run(
    run_id: str,
    authorization: Optional[str] = Header(default=None),
    x_agent_runtime_token: Optional[str] = Header(default=None),
):
    _runtime_auth(authorization, x_agent_runtime_token)
    run = Agents.get_run(run_id)
    if run is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND)
    return run


@router.post("/runs/{run_id}/execute")
async def execute_run(
    request: Request,
    run_id: str,
    form_data: HeartbeatForm,
    authorization: Optional[str] = Header(default=None),
    x_agent_runtime_token: Optional[str] = Header(default=None),
):
    _runtime_auth(authorization, x_agent_runtime_token)
    run = Agents.mark_run_running(
        run_id,
        form_data.worker_id,
        form_data.lease_generation,
        form_data.lease_ms,
    )
    if run is None:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT)

    metadata = {"agent_run_id": run.id}
    attach_run_metadata(metadata, run)
    callback = getattr(request.app.state, "agent_execute_run", None)
    if callback is None:
        finish_agent_run(
            metadata,
            "failed",
            error={"message": "Agent execution callback is unavailable"},
        )
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE)

    execution = asyncio.create_task(callback(request, run))
    last_heartbeat = time.monotonic()
    try:
        while not execution.done():
            await asyncio.wait({execution}, timeout=1.0)
            current = Agents.get_run(run.id)
            if current is None or current.cancel_requested:
                execution.cancel()
                try:
                    await execution
                except asyncio.CancelledError:
                    pass
                finish_agent_run(metadata, "cancelled")
                return {"status": False, "cancelled": True}
            if time.monotonic() - last_heartbeat >= max(5.0, form_data.lease_ms / 3000):
                if not Agents.heartbeat_run(
                    run.id,
                    form_data.worker_id,
                    form_data.lease_generation,
                    form_data.lease_ms,
                ):
                    execution.cancel()
                    raise RuntimeError("Agent run lease was lost")
                last_heartbeat = time.monotonic()

        result = await execution
        current = Agents.get_run(run.id)
        if current and current.status not in {"completed", "failed", "cancelled"}:
            finish_agent_run(metadata, "completed")
        return result if result is not None else {"status": True}
    except BaseException as error:
        if not execution.done():
            execution.cancel()
        current = Agents.get_run(run.id)
        try:
            if current and current.cancel_requested:
                finish_agent_run(metadata, "cancelled")
            else:
                finish_agent_run(metadata, "failed", error={"message": str(error)})
        except AgentLeaseLost:
            pass
        raise
