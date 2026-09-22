from decimal import Decimal
from types import SimpleNamespace
import asyncio
import pytest

from open_webui.utils.credit.models import CompletionUsage
from open_webui.utils.credit.usage import CreditDeduct


def _deduct(usage: dict) -> CreditDeduct:
    deduct = CreditDeduct.__new__(CreditDeduct)
    deduct.is_error = False
    deduct.usage = CompletionUsage.model_validate(usage)
    return deduct


def test_only_request_bound_new_api_cost_is_authoritative():
    deduct = _deduct(
        {
            "prompt_tokens": 1_000_000,
            "completion_tokens": 1_000_000,
            "total_cost": 0.25,
            "new_api_quota": 125000,
            "new_api_request_id": "req-cost",
            "new_api_billing_source": "new_api",
        }
    )

    assert deduct.total_price == Decimal("0.25")
    assert deduct.usage_with_cost["total_cost"] == 0.25
    assert deduct.usage_with_cost["total_price"] == 0.25
    assert deduct.usage_with_cost["cost_detail"]["price_source"] == "new_api"


def test_provider_price_without_new_api_identity_is_removed():
    deduct = _deduct(
        {
            "prompt_tokens": 10,
            "completion_tokens": 2,
            "total_price": 0.75,
            "input_cost": 0.5,
        }
    )

    assert deduct.total_price == 0
    assert "total_price" not in deduct.usage_with_cost
    assert "input_cost" not in deduct.usage_with_cost
    assert "cost_detail" not in deduct.usage_with_cost


def test_pending_new_api_receipt_removes_provisional_cost():
    deduct = _deduct(
        {
            "prompt_tokens": 10,
            "completion_tokens": 2,
            "total_cost": 0.25,
            "new_api_request_id": "req-pending",
            "new_api_billing_source": "new_api",
            "new_api_billing_pending": True,
        }
    )

    assert deduct.total_price == 0
    assert "total_cost" not in deduct.usage_with_cost
    assert deduct.usage_with_cost["new_api_billing_pending"] is True


def test_explicit_zero_new_api_quota_is_authoritative():
    deduct = _deduct(
        {
            "prompt_tokens": 10,
            "completion_tokens": 1,
            "total_price": 0,
            "new_api_quota": 0,
            "new_api_request_id": "req-free",
            "new_api_billing_source": "new_api",
        }
    )

    assert deduct.authoritative_price == ("new_api_quota", Decimal(0))
    assert deduct.usage_with_cost["total_price"] == 0.0


def test_new_api_cost_survives_empty_provider_response():
    deduct = _deduct(
        {
            "prompt_tokens": 10,
            "completion_tokens": 0,
            "total_cost": 0.001,
            "new_api_quota": 500,
            "new_api_request_id": "req-tool-only",
            "new_api_billing_source": "new_api",
        }
    )

    assert deduct.is_empty_response is True
    assert deduct.total_price == Decimal("0.001")


def test_missing_total_is_not_synthesized_for_billing():
    deduct = _deduct({"input_tokens": 12, "output_tokens": 3})

    assert deduct.usage.total_tokens is None
    assert "total_tokens" not in deduct.usage_with_cost
    assert "total_price" not in deduct.usage_with_cost


@pytest.mark.parametrize("error", [asyncio.CancelledError(), RuntimeError("stream disconnected")])
def test_stop_or_stream_error_still_settles_authoritative_charge(monkeypatch, error):
    deduct = _deduct({
        "input_tokens": 10, "output_tokens": 0, "new_api_quota": 500,
        "new_api_request_id": "stopped", "new_api_billing_source": "new_api",
    })
    deduct.user = SimpleNamespace(id="user", name="User")
    deduct.model = None
    deduct.model_id = "model"
    deduct.is_stream = True
    deduct.is_error = True
    deduct.idempotency_key = "provider:stopped"
    calls = []

    def settle(**kwargs):
        calls.append(kwargs["form_data"])
        return None, True

    monkeypatch.setattr("open_webui.utils.credit.usage.Credits.add_credit_by_user_id_once", settle)
    deduct.__exit__(type(error), error, None)
    assert len(calls) == 1
    assert calls[0].amount == Decimal("-0.001")
