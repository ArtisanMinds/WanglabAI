from decimal import Decimal

from open_webui.utils.credit.models import CompletionUsage
from open_webui.utils.credit.usage import CreditDeduct


def _deduct(usage: dict) -> CreditDeduct:
    deduct = CreditDeduct.__new__(CreditDeduct)
    deduct.is_error = False
    deduct.empty_no_cost = False
    deduct._prompt_unit_price = Decimal("2")
    deduct._completion_unit_price = Decimal("3")
    deduct._request_unit_price = Decimal("0")
    deduct.is_official_usage = True
    deduct.usage = CompletionUsage.model_validate(usage)
    return deduct


def test_upstream_total_cost_is_authoritative():
    deduct = _deduct(
        {
            "prompt_tokens": 1_000_000,
            "completion_tokens": 1_000_000,
            "total_tokens": 2_000_000,
            "total_cost": 0.25,
        }
    )

    assert deduct.total_price == Decimal("0.25")
    assert deduct.usage_with_cost["total_cost"] == 0.25
    assert deduct.usage_with_cost["total_price"] == 0.25
    assert deduct.usage_with_cost["cost_detail"]["price_source"] == "upstream"
    assert deduct.usage_with_cost["cost_detail"]["upstream_price_key"] == "total_cost"


def test_local_model_price_uses_upstream_token_usage_only():
    deduct = _deduct(
        {
            "prompt_tokens": 1_000_000,
            "completion_tokens": 1_000_000,
            "total_tokens": 2_000_000,
        }
    )

    assert deduct.total_price == Decimal("5")
    assert deduct.usage_with_cost["cost_detail"]["price_source"] == "local"


def test_missing_upstream_usage_is_not_locally_estimated_or_charged():
    deduct = _deduct(
        {
            "prompt_tokens": 0,
            "completion_tokens": 0,
            "total_tokens": 0,
        }
    )
    deduct.is_official_usage = False

    assert deduct.total_price == Decimal("0")
    assert deduct.usage_with_cost["total_price"] == 0.0
    assert deduct.usage_with_cost["cost_detail"]["is_official_usage"] is False
    assert deduct.usage_with_cost["cost_detail"]["is_calculate"] is False


def test_explicit_zero_upstream_price_is_preserved():
    deduct = _deduct(
        {
            "prompt_tokens": 10,
            "completion_tokens": 1,
            "total_tokens": 11,
            "total_price": 0,
        }
    )

    assert deduct.total_price == Decimal("0")


def test_upstream_price_survives_empty_response_policy():
    deduct = _deduct(
        {
            "prompt_tokens": 10,
            "completion_tokens": 0,
            "total_cost": 0.001,
        }
    )
    deduct.empty_no_cost = True

    assert deduct.is_empty_response is True
    assert deduct.total_price == Decimal("0.001")


def test_missing_total_is_not_synthesized_for_billing():
    deduct = _deduct(
        {
            "input_tokens": 12,
            "output_tokens": 3,
        }
    )

    assert deduct.usage.total_tokens is None
    assert "total_tokens" not in deduct.usage_with_cost
