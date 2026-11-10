"""The single browser-wire boundary between resident legacy pages and rc1."""

from copy import deepcopy

DSH_WIRE_HEADER = "X-Wanglab-DSH-Wire"
DSH_WIRE_QUERY = "dshWire"
DSH_WIRE_VERSION = "rc1"
LEGACY_DSH_WIRE = "legacy"


def browser_wire_version(value=None):
    """Missing markers identify the previously released browser protocol."""
    if value is None:
        return LEGACY_DSH_WIRE
    if value != DSH_WIRE_VERSION:
        raise ValueError("Unsupported DSH browser wire version")
    return DSH_WIRE_VERSION


def adapt_browser_stream_open(frame, wire_version):
    """Preserve the old ordinary conversation follow's explicit activation."""
    if wire_version != LEGACY_DSH_WIRE or not isinstance(frame, dict):
        return frame
    if frame.get("type") != "open" or frame.get("endpoint") != "session/follow":
        return frame
    payload = frame.get("payload")
    args = payload.get("args") if isinstance(payload, dict) else None
    request = args.get("request") if isinstance(args, dict) else None
    if (not isinstance(request, dict) or "activate" in request
        or not isinstance(request.get("address"), dict)
        or request["address"].get("kind") != "session"):
        return frame
    return {**frame, "payload": {**payload, "args": {**args,
        "request": {**request, "activate": True}}}}


def _legacy_values(values):
    if isinstance(values, dict) and isinstance(values.get("subagentCatalog"), list):
        return {**values, "subagentCatalog": [entry for entry in values["subagentCatalog"]
            if not isinstance(entry, dict) or entry.get("mode") != "external"]}
    return values


def adapt_browser_stream_item(frame, wire_version):
    """Expand event-batched controls without inventing sequence numbers."""
    if wire_version != LEGACY_DSH_WIRE or frame.get("type") != "item":
        return [frame]
    value = frame.get("value")
    if not isinstance(value, dict):
        return [frame]
    if value.get("type") == "projection" and isinstance(value.get("changes"), list):
        output = []
        for change in value["changes"]:
            if not isinstance(change, dict) or not isinstance(change.get("key"), str) or "val" not in change:
                raise ValueError("Invalid rc1 projection change")
            projected = {**value, "key": change["key"], "value": change["val"]}
            projected.pop("changes")
            if change["key"] == "subagentCatalog":
                projected["value"] = _legacy_values({"subagentCatalog": change["val"]})["subagentCatalog"]
            output.append({**frame, "value": projected})
        return output
    if value.get("type") == "baseline" and isinstance(value.get("value"), dict):
        projections = value["value"].get("projections")
        if isinstance(projections, dict):
            adapted = deepcopy(frame)
            for block in adapted["value"]["value"]["projections"].values():
                if isinstance(block, dict) and isinstance(block.get("values"), dict):
                    block["values"] = _legacy_values(block["values"])
            return [adapted]
    if value.get("type") == "snapshot" and isinstance(value.get("projections"), dict):
        return [{**frame, "value": {**value, "projections": {**value["projections"],
            "values": _legacy_values(value["projections"].get("values"))}}}]
    return [frame]


def legacy_projection_baseline(value):
    """An unsequenced migration hint cannot become a legacy exact baseline."""
    if value is None:
        return None
    if not isinstance(value, dict) or value.get("kind") != "sequenced" or type(value.get("asOfSeq")) is not int:
        raise ValueError("The conversation requires migration before an exact projection read")
    return {"asOfSeq": value["asOfSeq"], "values": _legacy_values(value["values"])}
