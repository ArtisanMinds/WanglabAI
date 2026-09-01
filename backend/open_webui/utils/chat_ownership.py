def has_explicit_dsh_binding(payload: object) -> bool:
    if not isinstance(payload, dict):
        return False
    if (
        str(payload.get("wangh_surface") or payload.get("wanghSurface") or "")
        .strip()
        .lower()
        == "dsh"
    ):
        return True
    return any(
        isinstance(payload.get(key), str) and bool(payload[key].strip())
        for key in ("harness_session_id", "dsh_session_id")
    )
