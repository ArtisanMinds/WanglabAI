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


def test_wangh_search_uses_the_current_models_native_provider():
    rows = {row.get("id"): row for row in _runtime_rows()}

    assert rows["web"]["config"]["searchProvider"] == "model-hosted"
    assert rows["web"]["config"]["fetchProvider"] == "model-hosted"
    assert rows["web-search-deepseek"]["disabled"] is False
    assert "wanglab-web-search-mcp" not in rows
    assert rows["tool-web"]["config"] == {
        "fetch": True,
        "fetchTimeoutMs": 60_000,
        "searchMaxQueries": 4,
        "searchMaxResults": 20,
        "searchTimeoutMs": 180_000,
    }


def test_wangh_fetch_uses_the_official_http_provider():
    rows = {row.get("id"): row for row in _runtime_rows()}
    root = Path(__file__).resolve().parents[4]
    # The worker image deploys the python/sdk-runtime closure (Dockerfile
    # dsh-build stage), so that manifest must carry the fetch provider.
    runtime_manifest = json.loads(
        (root / "wangh/dsh/python/sdk-runtime/package.json").read_text(encoding="utf-8")
    )

    assert rows["web-fetch-http"]["name"] == "@deepseek-ai/dsh-web-fetch-http"
    assert runtime_manifest["dependencies"]["@deepseek-ai/dsh-web-fetch-http"] == "workspace:*"


def test_wangh_leaves_time_context_opt_in_to_native_dsh_presets():
    rows = {row.get("id"): row for row in _runtime_rows()}

    # DSH's time-context plugin is opt-in. WangH must not turn it into a
    # process-wide prompt injection through the host patch.
    assert "time-context" not in rows


def test_wangh_keeps_the_native_chat_work_and_custom_mode_surface_enabled():
    rows = {row.get("id"): row for row in _runtime_rows()}

    assert "ui-agent-preset" not in rows
