"""Read-only analytics over native Harness runs and historical chat messages."""

import json
from collections import defaultdict

from sqlalchemy import BigInteger, and_, case, cast, exists, func, select, union_all

from open_webui.models.agents import AgentRun, AgentUsage
from open_webui.models.chat_messages import ChatMessage
from open_webui.models.groups import GroupMember
from open_webui.models.models import Model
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
    """Return one row per reply, with provider-reported token buckets."""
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
    )
    if start_date is not None:
        runs = runs.where(AgentRun.created_at >= start_date * 1000)
    if end_date is not None:
        runs = runs.where(AgentRun.created_at < (end_date + 1) * 1000)
    if group_users is not None:
        runs = runs.where(AgentRun.user_id.in_(group_users))
    runs = runs.cte("analytics_runs")

    input_tokens = (
        AgentUsage.uncached_input_tokens
        + AgentUsage.cache_read_tokens
        + AgentUsage.cache_write_tokens
    )
    usage = (
        select(
            AgentUsage.run_id,
            func.sum(input_tokens).label("input_tokens"),
            func.sum(AgentUsage.output_tokens).label("output_tokens"),
            func.sum(
                func.coalesce(AgentUsage.total_tokens, input_tokens + AgentUsage.output_tokens)
            ).label("total_tokens"),
        )
        .where(AgentUsage.run_id.in_(select(runs.c.id)))
        .group_by(AgentUsage.run_id)
        .subquery()
    )
    native = (
        select(
            runs.c.id,
            runs.c.chat_id,
            runs.c.user_id,
            runs.c.model_id,
            runs.c.created_at,
            func.coalesce(usage.c.input_tokens, 0).label("input_tokens"),
            func.coalesce(usage.c.output_tokens, 0).label("output_tokens"),
            func.coalesce(usage.c.total_tokens, 0).label("total_tokens"),
        )
        .select_from(runs.outerjoin(usage, usage.c.run_id == runs.c.id))
    )

    legacy_time = case(
        (ChatMessage.created_at > 10_000_000_000, ChatMessage.created_at // 1000),
        else_=ChatMessage.created_at,
    )
    legacy_input = func.coalesce(
        cast(ChatMessage.usage["input_tokens"].as_string(), BigInteger),
        cast(ChatMessage.usage["prompt_tokens"].as_string(), BigInteger),
        0,
    )
    legacy_output = func.coalesce(
        cast(ChatMessage.usage["output_tokens"].as_string(), BigInteger),
        cast(ChatMessage.usage["completion_tokens"].as_string(), BigInteger),
        0,
    )
    legacy = select(
        ChatMessage.id,
        ChatMessage.chat_id,
        ChatMessage.user_id,
        ChatMessage.model_id,
        legacy_time.label("created_at"),
        legacy_input.label("input_tokens"),
        legacy_output.label("output_tokens"),
        func.coalesce(
            cast(ChatMessage.usage["total_tokens"].as_string(), BigInteger),
            legacy_input + legacy_output,
        ).label("total_tokens"),
    ).where(
        ChatMessage.role == "assistant",
        ChatMessage.model_id.isnot(None),
        ~ChatMessage.user_id.like("shared-%"),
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


def grouped_usage(records, column):
    return select(
        column,
        func.count().label("message_count"),
        func.coalesce(func.sum(records.c.input_tokens), 0).label("input_tokens"),
        func.coalesce(func.sum(records.c.output_tokens), 0).label("output_tokens"),
        func.coalesce(func.sum(records.c.total_tokens), 0).label("total_tokens"),
    ).group_by(column)
