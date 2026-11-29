"""Published New API base prices; Gemini Neon and GLM 5.4 synchronized on 2026-11-29."""

import ast
import json
from decimal import Decimal, InvalidOperation
from pathlib import Path

_PUBLISHED_PRICES = json.loads(Path(__file__).with_suffix(".json").read_text(encoding="utf-8"))


def published_price(model_id: str) -> dict:
    return dict(_PUBLISHED_PRICES.get(model_id, {"mode": "unavailable"}))


def _number(value):
    if value is None or isinstance(value, bool):
        return None
    try:
        number = Decimal(str(value))
        return number if number.is_finite() and number >= 0 else None
    except InvalidOperation:
        return None


def _linear_tier(expression: str) -> dict | None:
    """Read New API's linear token-price tier without executing its formula."""
    try:
        call = ast.parse(expression.strip(), mode="eval").body
    except (SyntaxError, ValueError):
        return None
    if not (
        isinstance(call, ast.Call) and isinstance(call.func, ast.Name)
        and call.func.id == "tier" and len(call.args) == 2 and not call.keywords
        and isinstance(call.args[0], ast.Constant) and isinstance(call.args[0].value, str)
    ):
        return None
    prices = {}
    names = {"p": "input", "c": "output", "cr": "cache_read", "cw": "cache_write"}

    def read(node):
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
            return read(node.left) and read(node.right)
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Mult):
            variable, constant = node.left, node.right
            if isinstance(variable, ast.Constant):
                variable, constant = constant, variable
            if isinstance(variable, ast.Name) and variable.id in names and isinstance(constant, ast.Constant):
                value = _number(constant.value)
                if value is not None and names[variable.id] not in prices:
                    prices[names[variable.id]] = float(value)
                    return True
        return False

    if not read(call.args[1]) or "input" not in prices or "output" not in prices:
        return None
    return {"name": call.args[0].value, **prices}


def _fixed_request_price(expression: str):
    """Read only New API's official tier(\"request\", fixed(number)) form."""
    try:
        call = ast.parse(expression.strip(), mode='eval').body
    except (SyntaxError, ValueError):
        return None
    if not (isinstance(call, ast.Call) and isinstance(call.func, ast.Name)
            and call.func.id == 'tier' and len(call.args) == 2 and not call.keywords
            and isinstance(call.args[0], ast.Constant) and call.args[0].value == 'request'):
        return None
    fixed = call.args[1]
    if not (isinstance(fixed, ast.Call) and isinstance(fixed.func, ast.Name)
            and fixed.func.id == 'fixed' and len(fixed.args) == 1 and not fixed.keywords
            and isinstance(fixed.args[0], ast.Constant)):
        return None
    return _number(fixed.args[0].value)


def _tiers(expression: str) -> list[dict]:
    parts = expression.split("?")
    if len(parts) != 2:
        tier = _linear_tier(expression)
        return [tier] if tier else []
    branches = parts[1].split(":")
    if len(branches) != 2:
        return []
    try:
        condition = ast.parse(parts[0].strip(), mode="eval").body
    except (SyntaxError, ValueError):
        return []
    if not (
        isinstance(condition, ast.Compare) and isinstance(condition.left, ast.Name)
        and condition.left.id == "len" and len(condition.ops) == 1
        and isinstance(condition.ops[0], (ast.Lt, ast.LtE))
        and isinstance(condition.comparators[0], ast.Constant)
        and type(condition.comparators[0].value) is int
        and condition.comparators[0].value > 0
    ):
        return []
    standard, extended = (_linear_tier(branch) for branch in branches)
    if not standard or not extended:
        return []
    threshold = condition.comparators[0].value
    standard["input_limit"] = threshold
    standard["limit_inclusive"] = isinstance(condition.ops[0], ast.LtE)
    extended["input_above"] = threshold
    extended["above_inclusive"] = isinstance(condition.ops[0], ast.Lt)
    return [standard, extended]


def project_price(row: dict) -> dict:
    """Expose the base input/output rates, leaving billing rules in New API."""
    expression = str(row.get("billing_expr") or "").strip()
    if expression:
        request_price = _fixed_request_price(expression)
        if request_price is not None:
            return {'mode': 'request', 'request': float(request_price)}
        tiers = _tiers(expression)
        if not tiers:
            return {"mode": "unavailable"}
        return {"mode": "tokens", "input": tiers[0]["input"], "output": tiers[0]["output"]}
    if row.get("quota_type") == 1:
        price = _number(row.get("model_price"))
        return {"mode": "request", "request": float(price)} if price is not None else {"mode": "unavailable"}
    ratio = _number(row.get("model_ratio"))
    completion = _number(row.get("completion_ratio"))
    if ratio is None or completion is None:
        return {"mode": "unavailable"}
    return {"mode": "tokens", "input": float(ratio * 2), "output": float(ratio * 2 * completion)}
