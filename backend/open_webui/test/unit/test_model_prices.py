import asyncio
from types import SimpleNamespace

from open_webui.routers import dsh_web, models
from open_webui.utils import model_prices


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
        "flash": {"id": "flash", "name": "Flash", "urlIdx": 0, "catalogModelId": "native-flash"},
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
