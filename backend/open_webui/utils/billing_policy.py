"""Settlement multiplier for newly ingested New API receipts."""

from decimal import Decimal

from open_webui.utils.image_generation import image_model_family


def model_cost_multiplier(model_id: object) -> Decimal:
    """Image generation keeps the upstream charge; other models settle at 1.05."""
    return Decimal("1") if image_model_family(model_id) else Decimal("1.05")
