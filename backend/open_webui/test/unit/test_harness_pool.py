import pytest

from open_webui.utils import harness_pool


def test_rendezvous_affinity_is_stable_when_worker_order_changes(monkeypatch):
    workers = (
        "http://dsh-worker-1:8000",
        "http://dsh-worker-2:8000",
        "http://dsh-worker-3:8000",
    )
    monkeypatch.setattr(harness_pool, "AGENT_HARNESS_DSH_URLS", workers)
    selected = {
        session: harness_pool.select_harness_worker(session)
        for session in ("session-a", "session-b", "session-c", "session-d")
    }

    monkeypatch.setattr(harness_pool, "AGENT_HARNESS_DSH_URLS", tuple(reversed(workers)))

    assert {
        session: harness_pool.select_harness_worker(session) for session in selected
    } == selected


def test_rendezvous_addition_only_moves_sessions_to_new_worker(monkeypatch):
    original = ("http://dsh-worker-1:8000", "http://dsh-worker-2:8000")
    monkeypatch.setattr(harness_pool, "AGENT_HARNESS_DSH_URLS", original)
    before = {
        f"session-{index}": harness_pool.select_harness_worker(f"session-{index}")
        for index in range(200)
    }
    added = "http://dsh-worker-3:8000"
    monkeypatch.setattr(harness_pool, "AGENT_HARNESS_DSH_URLS", (*original, added))

    for session, previous in before.items():
        current = harness_pool.select_harness_worker(session)
        assert current == previous or current == added


def test_persisted_assignment_does_not_move_when_pool_expands(monkeypatch):
    original = ("http://dsh-worker-1:8000", "http://dsh-worker-2:8000")
    monkeypatch.setattr(harness_pool, "AGENT_HARNESS_DSH_URLS", original)
    assigned = harness_pool.select_harness_worker("session-a")

    monkeypatch.setattr(
        harness_pool,
        "AGENT_HARNESS_DSH_URLS",
        (*original, "http://dsh-worker-3:8000", "http://dsh-worker-4:8000"),
    )

    assert (
        harness_pool.select_harness_worker(
            "session-a", assigned_worker=assigned
        )
        == assigned
    )


def test_missing_persisted_worker_fails_instead_of_rehashing(monkeypatch):
    monkeypatch.setattr(
        harness_pool,
        "AGENT_HARNESS_DSH_URLS",
        ("http://dsh-worker-1:8000",),
    )

    with pytest.raises(
        harness_pool.HarnessPoolConfigurationError,
        match="assigned to this conversation",
    ):
        harness_pool.select_harness_worker(
            "session-a", assigned_worker="http://retired-worker:8000/"
        )


def test_assignment_is_read_from_harness_context():
    assert harness_pool.assigned_harness_worker(
        {"harness": {"worker_url": "http://dsh-worker-2:8000/"}}
    ) == "http://dsh-worker-2:8000"
    assert harness_pool.assigned_harness_worker({"harness": {}}) is None
