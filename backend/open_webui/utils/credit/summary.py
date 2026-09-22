def credit_log_summary(detail: dict | None) -> dict:
    """The billing list and statistics fields, without prompts or request payloads."""
    detail = detail if isinstance(detail, dict) else {}
    params = detail.get("api_params")
    params = params if isinstance(params, dict) else {}
    model = params.get("model")
    model = model if isinstance(model, dict) else {}
    usage = detail.get("usage")
    return {
        "desc": detail.get("desc") or "",
        "api_params": {"model": {key: model[key] for key in ("id", "name") if model.get(key) is not None}},
        "usage": usage if isinstance(usage, dict) else {},
    }
