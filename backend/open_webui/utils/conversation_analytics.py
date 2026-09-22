"""Conversation activity counts and usage from the settled credit ledger."""

import json
from collections import defaultdict

from sqlalchemy import and_, case, exists, func, literal, select, union_all

from open_webui.models.agents import AgentRun
from open_webui.models.chat_messages import ChatMessage
from open_webui.models.groups import GroupMember
from open_webui.models.models import Model
from open_webui.models.users import User
from open_webui.utils.model_presentation import model_group_icon_url, model_group_name


def analytics_model_catalog(db) -> tuple[dict[str, str], dict[str, dict]]:
    """Merge explicit aliases only when their name, group, route and preset agree."""
    rows = list(db.execute(select(
        Model.id, Model.name, Model.base_model_id, Model.meta, Model.params,
        Model.is_active, Model.updated_at,
    )).mappings())
    by_id = {row["id"]: row for row in rows}

    def value(row, key):
        meta = row["meta"] or {}
        for source in (meta, *(meta.get(namespace) or {} for namespace in ("dsh", "dshProfile", "dsh_profile"))):
            candidate = source.get(key)
            if isinstance(candidate, str) and candidate.strip():
                return candidate.strip()
        return ""

    groups = defaultdict(list)
    native_groups = defaultdict(set)
    for row in rows:
        base = by_id.get(row["base_model_id"])
        native = value(row, "catalogModelId") or (value(base, "catalogModelId") if base else "") or row["base_model_id"] or row["id"]
        provider = value(row, "catalogProvider") or value(row, "provider_family")
        if not provider and base:
            provider = value(base, "catalogProvider") or value(base, "provider_family")
        group = model_group_name(dict(row))
        signature = (
            native, (row["name"] or row["id"]).casefold(), group.casefold(), provider.casefold(),
            json.dumps(row["params"] or {}, sort_keys=True, ensure_ascii=True),
        )
        groups[signature].append(row)
        native_groups[native].add(signature)

    aliases, presentation = {}, {}
    for signature, members in groups.items():
        native = signature[0]
        primary = min(members, key=lambda row: (
            row["id"] != native, not row["is_active"], -(row["updated_at"] or 0), row["id"],
        ))
        canonical = native if len(native_groups[native]) == 1 else primary["id"]
        for row in members:
            aliases[row["id"]] = canonical
        if native not in by_id and len(native_groups[native]) == 1:
            aliases[native] = canonical
        presentation[canonical] = {
            "name": primary["name"] or canonical,
            "icon_url": model_group_icon_url(model_group_name(dict(primary))),
        }
    return aliases, presentation


def conversation_records(
    *,
    start_date: int | None = None,
    end_date: int | None = None,
    group_id: str | None = None,
    model_aliases: dict[str, str] | None = None,
):
    """Return reply identities only; copied history is never a billing source."""
    group_users = (
        select(GroupMember.user_id).where(GroupMember.group_id == group_id)
        if group_id is not None else None
    )

    runs = select(
        AgentRun.id,
        AgentRun.chat_id,
        AgentRun.user_id,
        AgentRun.model_id,
        (AgentRun.created_at // 1000).label("created_at"),
    ).where(
        AgentRun.chat_id.isnot(None),
        ~AgentRun.user_id.like("shared-%"),
        AgentRun.user_id.in_(select(User.id)),
    )
    if start_date is not None:
        runs = runs.where(AgentRun.created_at >= start_date * 1000)
    if end_date is not None:
        runs = runs.where(AgentRun.created_at < (end_date + 1) * 1000)
    if group_users is not None:
        runs = runs.where(AgentRun.user_id.in_(group_users))
    runs = runs.cte("analytics_runs")

    native = select(runs)

    legacy_time = case(
        (ChatMessage.created_at > 10_000_000_000, ChatMessage.created_at // 1000),
        else_=ChatMessage.created_at,
    )
    legacy = select(
        ChatMessage.id,
        ChatMessage.chat_id,
        ChatMessage.user_id,
        ChatMessage.model_id,
        legacy_time.label("created_at"),
    ).where(
        ChatMessage.role == "assistant",
        ChatMessage.model_id.isnot(None),
        ~ChatMessage.user_id.like("shared-%"),
        ChatMessage.user_id.in_(select(User.id)),
        # Compatibility runs may have a legacy projection; their native usage owns the reply.
        ~exists().where(and_(
            AgentRun.chat_id == ChatMessage.chat_id,
            AgentRun.user_id == ChatMessage.user_id,
            ChatMessage.id == AgentRun.chat_id + "-" + AgentRun.message_id,
        )),
    )
    if start_date is not None:
        legacy = legacy.where(legacy_time >= start_date)
    if end_date is not None:
        legacy = legacy.where(legacy_time <= end_date)
    if group_users is not None:
        legacy = legacy.where(ChatMessage.user_id.in_(group_users))

    records = union_all(legacy, native).subquery("conversation_records")
    aliases = {alias: model for alias, model in (model_aliases or {}).items() if alias != model}
    if not aliases:
        return records
    return select(*(
        case(aliases, value=column, else_=column).label("model_id")
        if column.key == "model_id" else column
        for column in records.c
    )).subquery("canonical_conversation_records")


def grouped_usage(records, column, charges):
    """Keep response counts separate from charges, including deleted chats."""
    key = column.key
    combined = union_all(
        select(
            column.label(key),
            func.count().label("message_count"),
            literal(0).label("input_tokens"),
            literal(0).label("output_tokens"),
            literal(0).label("total_tokens"),
            literal(0).label("total_cost"),
        ).group_by(column),
        select(
            charges.c[key],
            literal(0),
            func.sum(charges.c.input_tokens),
            func.sum(charges.c.output_tokens),
            func.sum(charges.c.total_tokens),
            func.sum(charges.c.total_cost),
        ).group_by(charges.c[key]),
    ).subquery("accounted_usage")
    return select(
        combined.c[key],
        *(func.coalesce(func.sum(combined.c[field]), 0).label(field) for field in (
            "message_count", "input_tokens", "output_tokens", "total_tokens", "total_cost",
        )),
    ).group_by(combined.c[key])
