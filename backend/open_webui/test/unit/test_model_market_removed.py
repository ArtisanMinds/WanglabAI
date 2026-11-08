"""The model market lists only models that are currently authorized."""

import asyncio
from types import SimpleNamespace

from open_webui.routers import dsh_web, models
from open_webui.utils import model_prices


def test_market_has_no_row_for_a_removed_model_or_its_leftover_order_and_price(monkeypatch):
    user = SimpleNamespace(id="member", role="user")
    catalog = {"flash": {"id": "flash", "name": "Flash", "urlIdx": 0, "catalogModelId": "native-flash"}}
    request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(config=SimpleNamespace(
        MODEL_GROUPS=[{"name": "Retired group"}], MODEL_ORDER_LIST=["removed", "flash"],
    ))))
    monkeypatch.setattr(dsh_web, "_authorized_model_catalog", lambda *_args, **_kwargs: catalog)
    monkeypatch.setattr(model_prices, "_PUBLISHED_PRICES", {
        "native-flash": {"mode": "tokens", "input": 1, "output": 2},
        "removed": {"mode": "tokens", "input": 9, "output": 9},
    })

    result = asyncio.run(models.get_model_prices(request, user))

    assert [(item["id"], item["name"], item["price"]["mode"]) for item in result["items"]] == [
        ("flash", "Flash", "tokens"),
    ]
