from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from starlette.concurrency import run_in_threadpool

from open_webui.env import AGENT_EVENT_PAGE_SIZE
from open_webui.models.agents import Agents
from open_webui.utils.agent_runtime import cancel_agent_run
from open_webui.utils.agent_workspace import workspace_status
from open_webui.utils.auth import get_verified_user

router = APIRouter()


def _run_summary(run) -> dict:
    return run.model_dump(exclude={"config", "task_id", "user_id"})


def _session_summary(session) -> dict:
    return session.model_dump(exclude={"context_state", "user_id"})


def _job_summary(job) -> dict:
    return job.model_dump(exclude={"request", "result", "resource_limits", "user_id"})


def _event_summary(event) -> dict:
    item = event.model_dump()
    data = event.data if isinstance(event.data, dict) else {}
    keys_by_type = {
        "request.snapshot": ("model",),
        "provider.completed": ("usage",),
        "assistant.completed": ("usage",),
        "tool.called": ("call_id", "name", "arguments"),
        "tool.completed": ("call_id", "result", "error"),
        "run.failed": ("error",),
        "run.interrupted": ("error",),
        "run.recovered": ("attempt_count",),
    }
    summary = {
        key: data[key] for key in keys_by_type.get(event.type, ()) if key in data
    }
    if event.type == "request.snapshot":
        tools = data.get("tools")
        summary["tools_count"] = len(tools) if isinstance(tools, list) else 0
    item["data"] = summary
    return item


@router.get("/panel")
def get_agent_panel(
    chat_id: str,
    selected_run_id: str | None = None,
    event_after_seq: int = Query(default=-1, ge=-1),
    event_tail: bool = False,
    event_limit: int = Query(default=AGENT_EVENT_PAGE_SIZE, ge=1, le=500),
    run_limit: int = Query(default=12, ge=1, le=50),
    job_limit: int = Query(default=25, ge=1, le=100),
    user=Depends(get_verified_user),
):
    """Return the lightweight state needed by the polling Agent panel."""
    session = Agents.get_session_by_chat(chat_id, user.id)
    runs = Agents.list_runs(user.id, chat_id=chat_id, limit=run_limit)

    selected_run = None
    if selected_run_id:
        candidate = Agents.get_run(selected_run_id, user_id=user.id)
        if candidate is not None and candidate.chat_id == chat_id:
            selected_run = candidate
    if selected_run is None:
        latest_run_id = session.current_run_id if session else None
        selected_run = next(
            (run for run in runs if run.id == latest_run_id),
            runs[0] if runs else None,
        )

    jobs = (
        Agents.list_jobs(user.id, run_id=selected_run.id, limit=job_limit)
        if selected_run
        else []
    )
    usage = Agents.usage_totals(selected_run.id) if selected_run else None

    events = []
    has_more = False
    next_seq = event_after_seq
    if session:
        after_seq = (
            max(-1, session.last_event_seq - event_limit)
            if event_tail
            else event_after_seq
        )
        events, has_more = Agents.list_events(
            session.id,
            user_id=user.id,
            after_seq=after_seq,
            limit=event_limit,
        )
        next_seq = events[-1].seq if events else after_seq

    return {
        "session": _session_summary(session) if session else None,
        "runs": [_run_summary(run) for run in runs],
        "selected_run": (
            {**_run_summary(selected_run), "usage": usage} if selected_run else None
        ),
        "jobs": [_job_summary(job) for job in jobs],
        "events": {
            "items": [_event_summary(event) for event in events],
            "next_seq": next_seq,
            "has_more": has_more,
        },
    }


@router.get("/")
async def list_agent_runs(
    chat_id: str | None = None,
    limit: int = Query(default=50, ge=1, le=200),
    user=Depends(get_verified_user),
):
    return {"items": Agents.list_runs(user.id, chat_id=chat_id, limit=limit)}


@router.get("/workspace")
async def get_agent_workspace(user=Depends(get_verified_user)):
    status_data = await run_in_threadpool(workspace_status, user.id)
    Agents.update_workspace(user.id, used_bytes=status_data["used_bytes"])
    return status_data


@router.get("/runs/{run_id}")
async def get_agent_run(run_id: str, user=Depends(get_verified_user)):
    run = Agents.get_run(run_id, user_id=user.id)
    if run is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND)
    return {**run.model_dump(), "usage": Agents.usage_totals(run.id)}


@router.get("/runs/{run_id}/jobs")
async def get_agent_jobs(
    run_id: str,
    limit: int = Query(default=100, ge=1, le=500),
    user=Depends(get_verified_user),
):
    run = Agents.get_run(run_id, user_id=user.id)
    if run is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND)
    return {"items": Agents.list_jobs(user.id, run_id=run.id, limit=limit)}


@router.post("/runs/{run_id}/cancel")
async def cancel_run(
    request: Request,
    run_id: str,
    user=Depends(get_verified_user),
):
    run = Agents.request_cancel(run_id=run_id, user_id=user.id)
    if run is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND)
    await cancel_agent_run(getattr(request.app.state, "redis", None), run)
    return run


@router.get("/chats/{chat_id}/session")
async def get_agent_session(chat_id: str, user=Depends(get_verified_user)):
    session = Agents.get_session_by_chat(chat_id, user.id)
    if session is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND)
    return session


@router.get("/sessions/{session_id}/events")
async def get_agent_events(
    session_id: str,
    after_seq: int = Query(default=-1, ge=-1),
    limit: int = Query(default=AGENT_EVENT_PAGE_SIZE, ge=1, le=500),
    summary: bool = False,
    user=Depends(get_verified_user),
):
    items, has_more = Agents.list_events(
        session_id,
        user_id=user.id,
        after_seq=after_seq,
        limit=limit,
    )
    return {
        "items": [_event_summary(item) for item in items] if summary else items,
        "next_seq": items[-1].seq if items else after_seq,
        "has_more": has_more,
    }
