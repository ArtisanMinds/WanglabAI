WEB_TOOL_MODEL_NAMES = {
    "web_search": "web_search",
    "web_fetch": "web_fetch",
    "web_research": "web_research",
    "deepseek-search": "web_search",
    "deepseek-fetch": "web_fetch",
}


def credit_model_name(model_id: str | None, name: str | None) -> str | None:
    """Keep virtual tool labels consistent without rewriting settled receipts."""
    return WEB_TOOL_MODEL_NAMES.get(model_id, name)


def credit_log_summary(detail: dict | None) -> dict:
    """The billing list and statistics fields, without prompts or request payloads."""
    detail = detail if isinstance(detail, dict) else {}
    params = detail.get("api_params")
    params = params if isinstance(params, dict) else {}
    model = params.get("model")
    model = model if isinstance(model, dict) else {}
    projected_model = {
        key: model[key] for key in ("id", "name") if model.get(key) is not None
    }
    name = credit_model_name(model.get("id"), model.get("name"))
    if name is not None:
        projected_model["name"] = name
    usage = detail.get("usage")
    return {
        "desc": detail.get("desc") or "",
        "api_params": {"model": projected_model},
        "usage": usage if isinstance(usage, dict) else {},
    }
