import hashlib
from typing import Any

from open_webui.env import AGENT_HARNESS_DSH_KEY, AGENT_HARNESS_DSH_URLS


class HarnessPoolConfigurationError(RuntimeError):
    pass


def assigned_harness_worker(context_state: Any) -> str | None:
    """Read the durable DSH worker assignment from an Agent session state."""

    if not isinstance(context_state, dict):
        return None
    harness = context_state.get("harness")
    if not isinstance(harness, dict):
        return None
    worker = harness.get("worker_url")
    if not isinstance(worker, str) or not worker.strip():
        return None
    return worker.strip().rstrip("/")


def select_harness_worker(
    affinity_key: str,
    *,
    assigned_worker: str | None = None,
) -> str | None:
    """Select or validate one stable DSH worker for a durable session.

    Rendezvous hashing assigns sessions that have never used the shared pool.
    Once WangH persists an assignment, that worker remains authoritative: DSH
    session storage is local to its worker and silently rehashing an existing
    session would create a second, empty history on another state volume.
    """

    if not AGENT_HARNESS_DSH_URLS:
        return None
    if assigned_worker:
        normalized = str(assigned_worker).strip().rstrip("/")
        if normalized in AGENT_HARNESS_DSH_URLS:
            return normalized
        raise HarnessPoolConfigurationError(
            "The DSH worker assigned to this conversation is not configured"
        )
    key = str(affinity_key or "default")
    return max(
        AGENT_HARNESS_DSH_URLS,
        key=lambda url: hashlib.sha256(f"{key}\0{url}".encode("utf-8")).digest(),
    )


def harness_worker_headers() -> dict[str, str]:
    """Return server-only authentication for the configured DSH pool."""

    if not AGENT_HARNESS_DSH_KEY:
        raise HarnessPoolConfigurationError(
            "AGENT_HARNESS_DSH_KEY is required when shared DSH workers are configured"
        )
    return {"Authorization": f"Bearer {AGENT_HARNESS_DSH_KEY}"}
