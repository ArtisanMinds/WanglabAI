import asyncio
import json
import os
import time
from unittest.mock import AsyncMock

os.environ.setdefault("ENABLE_DB_MIGRATIONS", "False")

from open_webui.utils import agent_runtime


def test_agent_runtime_status_reads_current_resource_pool_snapshot():
    updated_at = int(time.time() * 1000)
    redis = AsyncMock()
    redis.get.return_value = json.dumps(
        {
            "state": "congested",
            "active_workspaces": 4,
            "active_runs": 4,
            "queued": 1,
            "delayed": 2,
            "resource_waiting": 1,
            "waiting": 1,
            "capacity": 4,
            "cpu_demand_ratio": 0,
            "memory_reservation_ratio": 1,
            "shared_cpu_cores": 8,
            "shared_memory_bytes": 16 * 1024**3,
            "user_cpu_limit": 4,
            "user_memory_limit_bytes": 4 * 1024**3,
            "updated_at": updated_at,
        }
    )

    result = asyncio.run(agent_runtime.get_agent_runtime_status(redis))

    redis.get.assert_awaited_once_with(agent_runtime.AGENT_RUNTIME_STATUS_KEY)
    assert result["state"] == "congested"
    assert result["active_workspaces"] == 4
    assert result["active_runs"] == 4
    assert result["resource_waiting"] == 1
    assert result["waiting"] == 1
    assert result["capacity"] == 4
    assert result["updated_at"] == updated_at


def test_agent_runtime_status_rejects_expired_snapshot():
    redis = AsyncMock()
    redis.get.return_value = json.dumps(
        {
            "state": "busy",
            "active_workspaces": 4,
            "capacity": 4,
            "updated_at": int(time.time() * 1000) - 15_001,
        }
    )

    result = asyncio.run(agent_runtime.get_agent_runtime_status(redis))

    assert result["state"] == "unavailable"
    assert result["active_workspaces"] == 0
    assert result["updated_at"] is None
