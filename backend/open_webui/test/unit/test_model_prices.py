import asyncio
from types import SimpleNamespace

from open_webui.routers import dsh_web, models
from open_webui.utils import model_prices


def test_published_prices_preserve_upstream_snapshot():
    assert model_prices.published_price("gpt-6-sol") == {"mode": "tokens", "input": 2, "output": 10}
    assert model_prices.published_price("gpt-6.1-sol") == {"mode": "tokens", "input": 2, "output": 10}
    assert model_prices.published_price("gpt-6.2-sol") == {"mode": "tokens", "input": 2, "output": 10}
    assert model_prices.published_price("gpt-6.2-astra") == {"mode": "tokens", "input": 8, "output": 40}
    assert model_prices.published_price("gpt-6.3-astra") == {"mode": "tokens", "input": 8, "output": 40}
    for retired in ("gpt-5.6-sol", "gpt-5.6-terra"):
        assert model_prices.published_price(retired) == {"mode": "unavailable"}
    for retired in ("gemini-3.8-flash", "gemini-4-argon"):
        assert model_prices.published_price(retired) == {"mode": "unavailable"}
    assert model_prices.published_price("gemini-4-carbon") == {"mode": "tokens", "input": 4, "output": 20}
    assert model_prices.published_price("gemini-4-neon") == {"mode": "tokens", "input": 6, "output": 30}
    assert model_prices.published_price("gemini-4-hydrogen") == {"mode": "tokens", "input": 3, "output": 15}
    assert model_prices.published_price("nano-banana-2.1") == {"mode": "request", "request": 0.55}
    assert model_prices.published_price("nano-banana-3") == {"mode": "request", "request": 0.75}
    assert model_prices.published_price("nano-banana-pro") == {"mode": "request", "request": 0.75}
    assert model_prices.published_price("seedream-5-pro") == {"mode": "request", "request": 0.5}
    assert model_prices.published_price("doubao-seed-2.1-pro") == {
        "mode": "tokens", "input": 6, "output": 30,
    }
    for lite in ("doubao-seed-2.1-lite", "doubao-seed-2-1-lite-260915"):
        assert model_prices.published_price(lite) == {"mode": "tokens", "input": 0, "output": 0}
    assert model_prices.published_price("doubao-seedream-5.0-pro") == {
        "mode": "request", "request": 0.5,
    }
    assert model_prices.published_price("doubao-seedream-5.5") == {
        "mode": "request", "request": 0.5,
    }
    assert model_prices.published_price("gpt-image-2.6-flare") == {"mode": "request", "request": 0.25}
    assert model_prices.published_price("gpt-image-2.6-sunburst") == {"mode": "request", "request": 0.5}
    assert model_prices.published_price("gpt-image-2.5-flare") == {"mode": "request", "request": 0.25}
    assert model_prices.published_price("gpt-image-2.5-sunburst") == {"mode": "request", "request": 0.5}
    assert model_prices.published_price("claude-opus-5-5") == {"mode": "tokens", "input": 4, "output": 20}
    assert model_prices.published_price("claude-sonnet-5-5") == {"mode": "tokens", "input": 2, "output": 10}
    assert model_prices.published_price("claude-fable-5-2") == {"mode": "tokens", "input": 8, "output": 40}
    assert model_prices.published_price("kimi-k3.1-pro") == {"mode": "tokens", "input": 13, "output": 68}
    assert model_prices.published_price("glm-5.3-flash") == {"mode": "tokens", "input": 1, "output": 3.2}
    assert model_prices.published_price("glm-5.4") == {"mode": "tokens", "input": 8, "output": 28}
    assert model_prices.published_price("ChatGPT 4o mini") == {"mode": "tokens", "input": 0, "output": 0}
    assert model_prices.published_price("deepseek-v4-pro") == {"mode": "unavailable"}
    assert model_prices.published_price("claude-opus-4-8") == {"mode": "unavailable"}
    assert model_prices.published_price("claude-fable-5") == {"mode": "unavailable"}
    assert model_prices.published_price("grok-image") == {"mode": "request", "request": 0.1}
    assert model_prices.published_price("gpt-5.5") == {"mode": "unavailable"}
    assert model_prices.published_price("grok-4.5") == {"mode": "unavailable"}
    for removed_model in ("nano-banana-2", "claude-opus-5", "claude-sonnet-5"):
        assert model_prices.published_price(removed_model) == {"mode": "unavailable"}
    assert model_prices.published_price("gemini-3.1-pro") == {"mode": "unavailable"}
    assert model_prices._PUBLISHED_PRICES["gpt-6-sol"]["input"] == 2
    assert model_prices.published_price("unknown") == {"mode": "unavailable"}


def test_prices_show_only_base_input_output_rates():
    assert model_prices.project_price({
        "model_ratio": "0.25", "completion_ratio": "4", "cache_ratio": "0.1",
    }) == {"mode": "tokens", "input": 0.5, "output": 2.0}
    assert model_prices.project_price({"quota_type": 1, "model_price": "0.03"}) == {
        "mode": "request", "request": 0.03,
    }
    assert model_prices.project_price({"billing_expr": (
        'len < 200000 ? tier("standard", p * 2 + c * 6 + cr * 0.3)'
        ' : tier("long_context", p * 4 + c * 12 + cr * 0.6)'
    )}) == {"mode": "tokens", "input": 2.0, "output": 6.0}
    assert model_prices.project_price({"billing_expr": 'tier("dynamic", unknown(p))'}) == {"mode": "unavailable"}


def test_market_prices_only_project_authorized_models_in_directory_order(monkeypatch):
    user = SimpleNamespace(id="member", role="user")
    catalog = {
        "flash": {"id": "flash", "name": "Flash", "urlIdx": 0, "catalogModelId": "native-flash",
                  "info": {"meta": {"capabilities": {"text": True, "vision": True, "output_text": True}}}},
        "astra": {"id": "astra", "name": "Astra", "urlIdx": 1, "catalogModelId": "native-astra"},
    }
    request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(config=SimpleNamespace(
        MODEL_GROUPS=[], MODEL_ORDER_LIST=["astra", "flash"],
        OPENAI_API_BASE_URLS=["https://pricing.test/v1", "https://pricing.test/v1beta"],
    ))))
    monkeypatch.setattr(dsh_web, "_authorized_model_catalog", lambda request, actual_user: catalog if actual_user is user else {})
    monkeypatch.setattr(model_prices, "_PUBLISHED_PRICES", {
        "native-flash": {"mode": "tokens", "input": 0.2, "output": 0.4},
        "native-astra": {"mode": "tokens", "input": 2.0, "output": 6.0},
        "private-model": {"mode": "tokens", "input": 10, "output": 20},
    })
    result = asyncio.run(models.get_model_prices(request, user))
    assert [item["id"] for item in result["items"]] == ["astra", "flash"]
    assert result["items"][0]["price"] == {"mode": "tokens", "input": 2.0, "output": 6.0}
    assert result["currency"] == "USD"
    assert result["items"][1]["inputModalities"] == ["text", "image"]
    assert result["items"][1]["outputModalities"] == ["text"]
    for item in result["items"]:
        displayed = dsh_web._project_model_page_display(item["id"], catalog[item["id"]], {})
        assert displayed["price"] == item["price"]


def test_modality_and_price_changes_invalidate_the_same_directory_cache(monkeypatch):
    model = {
        "id": "Gemini Pro", "name": "Gemini Pro", "api_type": "gemini",
        "catalogProvider": "google", "catalogModelId": "gemini-4-argon",
        "info": {"meta": {"capabilities": {"text": True, "vision": True, "video": False}}},
    }
    user = SimpleNamespace(id="member", role="user")
    request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(config=SimpleNamespace(
        MODEL_GROUPS=[], MODEL_ORDER_LIST=[],
    ))))
    context = SimpleNamespace(session={"model_id": model["id"]}, chat=None)
    monkeypatch.setattr(dsh_web, "_authorized_model_catalog", lambda *_args, **_kwargs: {model["id"]: model})
    monkeypatch.setattr(model_prices, "_PUBLISHED_PRICES", {
        "gemini-4-argon": {"mode": "tokens", "input": 3, "output": 15},
    })
    before = dsh_web._embedded_model_metadata(request, user, context)["cache_revision"]
    model["info"]["meta"]["capabilities"]["vision"] = False
    after_vision = dsh_web._embedded_model_metadata(request, user, context)["cache_revision"]
    assert after_vision != before
    model["info"]["meta"]["capabilities"]["output_text"] = False
    after_output = dsh_web._embedded_model_metadata(request, user, context)["cache_revision"]
    assert after_output != after_vision
    model_prices._PUBLISHED_PRICES["gemini-4-argon"] = {"mode": "tokens", "input": 4, "output": 16}
    after_price = dsh_web._embedded_model_metadata(request, user, context)["cache_revision"]
    assert after_price != after_output
