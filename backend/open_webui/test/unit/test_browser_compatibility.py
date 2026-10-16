import pytest

from open_webui.routers import dsh_web


@pytest.mark.parametrize(
    "document",
    [
        '<html><head><script>startNative()</script></head><body></body></html>',
        '<html><HEAD data-layout="mobile"><script>startNative()</script></HEAD><body></body></html>',
        '<script>startNative()</script><div>Conversation</div>',
    ],
)
def test_iframe_compatibility_runs_before_native_bootstrap(monkeypatch, document):
    prelude = "globalThis.compatibilityInstalled = true;"
    monkeypatch.setattr(dsh_web, "_browser_compatibility_script", lambda: prelude)

    result = dsh_web.rewrite_dsh_html(
        document,
        session_id="native-session",
        embedded=True,
        read_only=True,
    )

    assert result.index(prelude) < result.index("window.__DSH_BASE_PATH__")
    assert result.index(prelude) < result.index("startNative()")
    assert "window.__DSH_SESSION_ID__" in result
    assert "window.__DSH_READ_ONLY__ = true" in result
    assert "loader.js" not in result


def test_inline_compatibility_cannot_terminate_its_script_element(monkeypatch, tmp_path):
    module_path = tmp_path / "routers" / "dsh_web.py"
    asset = tmp_path / "static" / "loader.js"
    asset.parent.mkdir()
    asset.write_text('globalThis.example = "</ScRiPt><script>";', encoding="utf-8")
    monkeypatch.setattr(dsh_web, "Path", lambda _: module_path)
    dsh_web._browser_compatibility_script.cache_clear()
    try:
        prelude = dsh_web._browser_compatibility_script()
        assert "</script" not in prelude.lower()
        assert '<\\/ScRiPt>' in prelude
    finally:
        dsh_web._browser_compatibility_script.cache_clear()
