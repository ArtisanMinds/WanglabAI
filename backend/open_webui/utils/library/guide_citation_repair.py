"""The single text-only repair included in a new guide's quote."""

from decimal import Decimal, ROUND_CEILING

from open_webui.utils.library.model_gateway import translate_block

MAX_INPUT_BYTES = 8192
MAX_OUTPUT_TOKENS = 2048
_MESSAGE_OVERHEAD_TOKENS = 64


def quote(model_id: str) -> float | None:
    from open_webui.utils.billing_policy import billing_model_metadata, model_cost_multiplier
    from open_webui.utils.billing_settings import load_billing_settings
    from open_webui.utils.model_prices import published_price

    price = published_price(model_id)
    if price.get("mode") != "tokens":
        return None
    settings, revision = load_billing_settings()
    multiplier = model_cost_multiplier(model_id, billing_model_metadata(model_id, revision=revision), settings=settings)
    input_cost = Decimal(str(price["input"])) * (MAX_INPUT_BYTES + _MESSAGE_OVERHEAD_TOKENS)
    output_cost = Decimal(str(price["output"])) * MAX_OUTPUT_TOKENS
    return float(((input_cost + output_cost) * multiplier / 1_000_000).quantize(Decimal(".000001"), rounding=ROUND_CEILING))


async def translate(region, index, *, model_id, language, glossary, instructions, styles, complete):
    from open_webui.utils.library.citation_style import _MATH, citation_sequence

    formulas = [{"text": match[0]} for match in _MATH.finditer(region["text"])
                if not citation_sequence(match[0], styles)]
    block = {"id": region["region_id"], "page_index": index, "kind": region["kind"],
             "text": region["text"], "meta": {"formulas": formulas}}
    return await translate_block(block, model_id=model_id, target_language=language, glossary=glossary,
                                 instructions=instructions, citation_styles=styles, complete=complete, allow_split=False)
