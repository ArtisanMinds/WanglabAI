"""Keep RC1 conversation creation separate from restoring a stored identity."""

from dataclasses import dataclass


class DshSessionIdentityError(RuntimeError):
    pass


@dataclass(frozen=True)
class DshSessionReady:
    value: dict
    created: bool
    preset_recorded: bool = True


async def dsh_session_preset(rpc, projection, *, rpc_id: str) -> tuple[str, bool]:
    """Read a saved preset, or the native default for an explicitly unselected one."""
    if not isinstance(projection, dict) or projection.get("kind") != "sequenced":
        raise DshSessionIdentityError("DSH session projections are unavailable")
    values = projection.get("values")
    if not isinstance(values, dict) or "agentPreset" not in values:
        raise DshSessionIdentityError("DSH session.projections returned no agent preset")
    actual = values["agentPreset"]
    if actual is None:
        roster = await rpc("agentPreset.list", {}, rpc_id=f"{rpc_id}:default-preset")
        presets = roster.get("presets") if isinstance(roster, dict) else None
        defaults = [row.get("id") for row in presets
                    if isinstance(row, dict) and row.get("isDefault") is True] if isinstance(presets, list) else []
        if len(defaults) != 1 or not isinstance(defaults[0], str) or not defaults[0].strip():
            raise DshSessionIdentityError("DSH returned no unique default agent preset")
        return defaults[0], False
    if not isinstance(actual, str) or not actual.strip():
        raise DshSessionIdentityError("DSH session.projections returned an invalid agent preset")
    return actual, True


async def ensure_dsh_session(rpc, payload: dict, *, rpc_id: str,
                             allow_create: bool, preserve_preset: bool = False) -> DshSessionReady:
    session_id = payload["sessionId"]
    requested = payload.get("agentPreset")
    try:
        projection = await rpc(
            "session.projections", {"sessionId": session_id},
            rpc_id=f"{rpc_id}:projections",
        )
    except RuntimeError as error:
        code = getattr(error, "error", {}).get("code")
        if code not in {"session/not-found", "session-not-found"}:
            raise
        projection = None

    # RC1 projections returns null for a missing identity. A migration hint
    # or malformed non-null value is never permission to create a replacement.
    if projection is None:
        if not allow_create:
            raise DshSessionIdentityError("DSH bound session is unavailable")
        value = await rpc("session.create", payload, rpc_id=f"{rpc_id}:create")
        if not isinstance(value, dict) or value.get("sessionId") != session_id:
            raise DshSessionIdentityError(
                "DSH session.create returned a different session identity"
            )
        return DshSessionReady(value, True)

    actual, preset_recorded = await dsh_session_preset(rpc, projection, rpc_id=rpc_id)
    if requested and requested != actual and not preserve_preset:
        actual = await rpc(
            "agentPreset.select", {"sessionId": session_id, "agentPreset": requested},
            rpc_id=f"{rpc_id}:preset-select",
        )
        if actual != requested:
            raise DshSessionIdentityError("DSH did not commit the requested agent preset")
        preset_recorded = True
    return DshSessionReady({"sessionId": session_id, "agentPreset": actual}, False, preset_recorded)
