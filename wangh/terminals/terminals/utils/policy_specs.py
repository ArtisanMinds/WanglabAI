"""Shared helpers for resolved terminal policy specs."""

from terminals.config import settings
from terminals.db.session import async_session
from terminals.utils.parsing import parse_cpu_nanos, parse_kubernetes_quantity, parse_size


class PolicyNotFoundError(Exception):
    """Raised when a named policy does not exist."""


def effective_cpu_limit(value: str | None) -> str | None:
    """Apply the process-wide maximum to a policy's requested CPU quota."""
    maximum = settings.max_cpu
    if not value:
        return maximum or None
    try:
        requested = parse_cpu_nanos(value)
    except (ValueError, TypeError, OverflowError) as exc:
        raise ValueError("Invalid cpu_limit") from exc
    if requested < 0:
        raise ValueError("Invalid cpu_limit")
    if maximum and (requested == 0 or requested > parse_cpu_nanos(maximum)):
        return maximum
    return value


def merge_policy_defaults(policy_data: dict) -> dict:
    """Merge env var defaults with policy overrides."""
    defaults = {}
    image = settings.image
    parse_storage = parse_size
    if settings.backend in ("kubernetes", "kubernetes-operator"):
        image = settings.effective_kubernetes_image
        defaults["storage"] = settings.kubernetes_storage_size
        parse_storage = parse_kubernetes_quantity
    if image:
        defaults["image"] = image
    result = {**defaults, **{k: v for k, v in policy_data.items() if v is not None}}
    cpu = effective_cpu_limit(result.get("cpu_limit"))
    if cpu is not None:
        result["cpu_limit"] = cpu
    # Match upstream provisioning caps for saved policies as well as new ones.
    storage_cap = settings.max_storage if settings.backend == "docker" or result.get("storage") else ""
    for field, cap, parse in (
        ("memory_limit", settings.max_memory, parse_size),
        ("storage", storage_cap, parse_storage),
    ):
        if cap:
            ceiling = parse(cap)
            if ceiling <= 0:
                raise ValueError(f"{field} cap must be positive")
            if not result.get(field) or not 0 < parse(result[field]) <= ceiling:
                result[field] = cap
    return result


async def resolve_policy_spec(policy_id: str) -> tuple[str, dict | None]:
    """Look up a policy by ID. Returns (policy_id, merged spec)."""
    if async_session is None:
        return policy_id, None

    from sqlalchemy import select

    from terminals.models.policy import Policy

    async with async_session() as session:
        row = await session.execute(select(Policy).where(Policy.id == policy_id))
        policy = row.scalar_one_or_none()
        if policy is None:
            raise PolicyNotFoundError(policy_id)

        return policy_id, merge_policy_defaults(policy.data or {})
