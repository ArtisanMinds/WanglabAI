"""Comparable-period ratios adapted from LaborAny financial-report/scripts/analyze.py."""

import json
import math
import sys
from pathlib import Path


def figure(data, name):
    value = data.get(name)
    if value is not None and (type(value) not in (int, float) or not math.isfinite(value)):
        raise ValueError(f"Expected a finite number for {name}")
    return value


def analyze_financials(data):
    if not isinstance(data, dict):
        raise ValueError("Expected a JSON object of financial figures")
    metrics = {}
    turnovers = {}
    for key, numerator, denominator, growth, scale in (
        ("revenue_growth_pct", "revenue", "prior_revenue", True, 100),
        ("profit_growth_pct", "net_profit", "prior_net_profit", True, 100),
        ("gross_margin_pct", "gross_profit", "revenue", False, 100),
        ("net_margin_pct", "net_profit", "revenue", False, 100),
        ("debt_ratio_pct", "liabilities", "assets", False, 100),
        ("current_ratio", "current_assets", "current_liabilities", False, 1),
        ("goodwill_to_assets_pct", "goodwill", "assets", False, 100),
        ("operating_cash_margin_pct", "operating_cash_flow", "revenue", False, 100),
        ("inventory_turnover", "cost_of_sales", "average_inventory", False, 1),
        ("receivables_turnover", "net_credit_sales", "average_trade_receivables", False, 1),
        ("payables_turnover", "net_credit_purchases", "average_trade_payables", False, 1),
        ("asset_turnover", "revenue", "average_assets", False, 1),
    ):
        current, base = figure(data, numerator), figure(data, denominator)
        if current is None or base is None:
            continue
        if base <= 0:
            continue
        value = (current - base if growth else current) / base
        metrics[key] = round(scale * value, 4)
        if key in ("receivables_turnover", "inventory_turnover", "payables_turnover") and value > 0:
            turnovers[key] = value
    period_days = figure(data, "period_days")
    if period_days is not None:
        if period_days <= 0 or int(period_days) != period_days:
            raise ValueError("period_days must be a positive whole number")
        days = {key.replace("_turnover", "_days"): period_days / value for key, value in turnovers.items()}
        if len(days) == 3:
            days["cash_conversion_cycle_days"] = days["receivables_days"] + days["inventory_days"] - days["payables_days"]
        metrics.update({key: round(value, 4) for key, value in days.items()})
    cash, capex = figure(data, "operating_cash_flow"), figure(data, "cash_capex")
    if capex is not None and capex < 0:
        raise ValueError("cash_capex must be the nonnegative cash outflow for capital expenditure")
    if cash is not None and capex is not None:
        metrics["free_cash_flow"] = round(cash - capex, 4)
    return metrics


if __name__ == "__main__":
    try:
        if len(sys.argv) != 2:
            raise ValueError("Usage: ratios.py <financials.json>")
        print(json.dumps(analyze_financials(json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))), allow_nan=False))
    except (OSError, ValueError, OverflowError) as error:
        sys.exit(str(error))
