import json
from pathlib import Path

import yaml


class _DshPatchLoader(yaml.SafeLoader):
    pass


_DshPatchLoader.add_constructor(
    "tag:yaml.org,2002:js",
    lambda loader, node: loader.construct_scalar(node),
)


def _runtime_rows():
    root = Path(__file__).resolve().parents[4]
    patch = yaml.load(
        (root / "wangh/runtime/wanglab.patch.yml").read_text(encoding="utf-8"),
        Loader=_DshPatchLoader,
    )
    return [
        row
        for entry in patch
        for row in (entry.get("insert") or [entry])
        if isinstance(row, dict)
    ]


def test_wangh_search_uses_one_neutral_provider_without_hosted_llm_routing():
    rows = {row.get("id"): row for row in _runtime_rows()}

    assert rows["web"]["config"]["searchProvider"] == "wanglab-mcp"
    assert rows["web"]["config"]["fetchProvider"] == "http"
    # Search is enabled through the provider-neutral DSH plugin. The hosted
    # DeepSeek implementation must not register as a second provider.
    assert rows["web-search-deepseek"]["disabled"] is True
    assert rows["wanglab-web-search-mcp"]["name"] == (
        "/opt/wangh/wanglab-search-provider.mjs"
    )
    assert rows["wanglab-web-search-mcp"]["config"]["timeoutMs"] == 55_000
    assert rows["tool-web"]["config"] == {
        "fetch": True,
        "fetchTimeoutMs": 60_000,
        "searchMaxQueries": 4,
        "searchTimeoutMs": 60_000,
    }


def test_wangh_fetch_uses_the_official_http_provider():
    rows = {row.get("id"): row for row in _runtime_rows()}
    root = Path(__file__).resolve().parents[4]
    cli_manifest = json.loads(
        (root / "wangh/dsh/apps/cli/package.json").read_text(encoding="utf-8")
    )

    assert rows["web-fetch-http"]["name"] == "@deepseek-ai/dsh-web-fetch-http"
    assert cli_manifest["dependencies"]["@deepseek-ai/dsh-web-fetch-http"] == "workspace:^"


def test_wangh_injects_current_browser_time_without_per_step_prompt_churn():
    rows = {row.get("id"): row for row in _runtime_rows()}

    assert rows["time-context"] == {
        "id": "time-context",
        "name": "@deepseek-ai/dsh-time-context",
        "config": {"refreshIntervalMs": 60_000},
    }


def test_wangh_keeps_the_native_chat_work_and_custom_mode_surface_enabled():
    rows = {row.get("id"): row for row in _runtime_rows()}

    assert "ui-agent-preset" not in rows
