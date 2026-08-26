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
    # Search is enabled through the provider-neutral DSH plugin. The hosted
    # DeepSeek implementation must not register as a second provider.
    assert rows["web-search-deepseek"]["disabled"] is True
    assert rows["wanglab-web-search-mcp"]["name"] == (
        "/opt/wangh/wanglab-search-provider.mjs"
    )
    assert rows["wanglab-web-search-mcp"]["config"]["timeoutMs"] == 25_000
