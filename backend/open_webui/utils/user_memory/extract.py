"""One structured extraction call per completed turn.

The prompt and the strict contract follow graph-memory's
``src/extractor/extract.ts`` + ``contract.ts``: one self-contained summary, an
outcome enum and zero or more SPO triples derived only from that summary.
WanglabAI adds ``keep`` so small talk produces no memory, and a list of
summaries the user rated "not useful" so similar items are not extracted
again.  Output that violates the contract is never repaired.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
from typing import Any, Awaitable, Callable, Optional

from open_webui.utils.user_memory.text import tokenize

log = logging.getLogger(__name__)

OUTCOMES = ("completed", "partial", "failed", "informational", "unknown")
MAX_TRIPLES = 12
MAX_SUMMARY_CHARS = 600
REJECTED_SIMILARITY = 0.6
EXTRACTION_MAX_TOKENS = 600
EXTRACTION_TIMEOUT_SECONDS = 90

EXTRACT_SYSTEM = """[Task]
Turn one completed dialogue turn of a single user into at most one long-term memory: one self-contained summary sentence, an outcome, and zero or more subject-predicate-object triples.

[Input]
- <Current Turn> is the only source of facts: the user's message and the assistant's final visible answer.
- <Previous Summaries> only resolve pronouns and references such as "continue that"; never repeat them as new facts.
- <Not Useful> lists memories this user rejected. If this turn would produce a similar memory, set keep to false.

[Rules]
1. keep is false for greetings, small talk, one-off trivia, or anything with no lasting value for this user's future conversations. Otherwise keep is true.
2. summary is one short self-contained sentence naming the concrete subject, the conclusion, and any completion the final answer explicitly reports, written in the user's language. Do not add facts that are not in the input. Never include passwords, keys, tokens or other credentials.
3. outcome is one of completed, partial, failed, informational, unknown, judged from the final answer.
4. triples are split only from summary. subject and object are concrete searchable phrases, predicate is a short natural phrase. Use [] when no relation is explicit.

[Output]
Return exactly one JSON object with exactly the four fields keep, summary, outcome, triples. No other text.
Example: {"keep":true,"summary":"The weekly meeting moved to Thursday and the calendar was updated.","outcome":"completed","triples":[{"subject":"weekly meeting","predicate":"moved to","object":"Thursday"}]}
Example: {"keep":false,"summary":"Greeting only.","outcome":"informational","triples":[]}"""


class ExtractionContractError(ValueError):
    """The model returned something other than the required JSON object."""


def build_user_prompt(question: str, answer: str, prior: list[str], rejected: list[str]) -> str:
    return (
        "<Previous Summaries>\n"
        + (json.dumps(prior, ensure_ascii=False) if prior else "(none)")
        + "\n\n<Not Useful>\n"
        + (json.dumps(rejected, ensure_ascii=False) if rejected else "(none)")
        + "\n\n<Current Turn>\nuser: " + question + "\n\n---\n\nassistant: " + answer
    )


def _strip_fence(raw: str) -> str:
    text = raw.strip()
    match = re.fullmatch(r"```(?:json)?\s*(\{[\s\S]*\})\s*```", text)
    return match.group(1) if match else text


def parse_extraction(raw: Any) -> dict:
    """Validate the four-field contract; raise ExtractionContractError otherwise."""
    if not isinstance(raw, str) or not raw.strip():
        raise ExtractionContractError("empty extraction output")
    try:
        value = json.loads(_strip_fence(raw))
    except ValueError as error:
        raise ExtractionContractError("extraction output is not JSON") from error
    if not isinstance(value, dict) or set(value) != {"keep", "summary", "outcome", "triples"}:
        raise ExtractionContractError("extraction output must have exactly keep, summary, outcome, triples")
    if not isinstance(value["keep"], bool):
        raise ExtractionContractError("keep must be a boolean")
    summary = value["summary"]
    if not isinstance(summary, str) or not summary.strip():
        raise ExtractionContractError("summary must be a non-empty string")
    if value["outcome"] not in OUTCOMES:
        raise ExtractionContractError("outcome is not in the allowed enum")
    triples = value["triples"]
    if not isinstance(triples, list):
        raise ExtractionContractError("triples must be an array")
    clean: list[dict] = []
    for triple in triples:
        if (
            not isinstance(triple, dict)
            or set(triple) != {"subject", "predicate", "object"}
            or not all(isinstance(triple[key], str) and triple[key].strip() for key in triple)
        ):
            raise ExtractionContractError("each triple needs non-empty subject, predicate, object")
        clean.append({key: re.sub(r"\s+", " ", triple[key].strip()) for key in ("subject", "predicate", "object")})
    return {
        "keep": value["keep"],
        "summary": summary.strip()[:MAX_SUMMARY_CHARS],
        "outcome": value["outcome"],
        "triples": clean[:MAX_TRIPLES],
    }


def similar_to_rejected(summary: str, rejected: list[str]) -> bool:
    tokens = set(tokenize(summary))
    if not tokens:
        return False
    for other in rejected:
        other_tokens = set(tokenize(other))
        if other_tokens and len(tokens & other_tokens) / len(tokens | other_tokens) >= REJECTED_SIMILARITY:
            return True
    return False


def response_text(response: Any) -> str:
    """Read assistant text from a Chat Completions / Responses result."""
    data = response
    if not isinstance(data, dict):
        body = getattr(response, "body", None)
        if isinstance(body, (bytes, bytearray, str)):
            try:
                data = json.loads(body.decode("utf-8") if isinstance(body, (bytes, bytearray)) else body)
            except (TypeError, ValueError):
                return ""
        else:
            dump = getattr(response, "model_dump", None)
            data = dump() if callable(dump) else {}
    if not isinstance(data, dict):
        return ""
    if isinstance(data.get("output_text"), str):
        return data["output_text"]
    choices = data.get("choices") or []
    if choices and isinstance(choices[0], dict):
        content = (choices[0].get("message") or {}).get("content")
        if isinstance(content, str):
            return content
        if isinstance(content, list):
            return "".join(
                part.get("text", "") for part in content if isinstance(part, dict) and isinstance(part.get("text"), str)
            )
    for item in data.get("output") or []:
        if isinstance(item, dict):
            for part in item.get("content") or []:
                if isinstance(part, dict) and isinstance(part.get("text"), str):
                    return part["text"]
    return ""


def response_data(response: Any) -> dict:
    if isinstance(response, dict):
        return response
    body = getattr(response, "body", None)
    if isinstance(body, (bytes, bytearray, str)):
        try:
            value = json.loads(body.decode("utf-8") if isinstance(body, (bytes, bytearray)) else body)
            return value if isinstance(value, dict) else {}
        except (TypeError, ValueError):
            return {}
    return {}


async def select_model(request, user, configured: str) -> Optional[str]:
    """Admin-chosen memory model, then TASK_MODEL, then a cheap visible text model."""
    from open_webui.utils.agent_runtime import is_image_model

    models = getattr(request.app.state, "MODELS", {}) or {}
    task_model = str(getattr(request.app.state.config, "TASK_MODEL", "") or "")
    wanted = [model_id for model_id in (configured, task_model) if model_id]
    if any(model_id not in models for model_id in wanted) or not models:
        from open_webui.utils.models import get_all_models

        await get_all_models(request, user=user)
        models = getattr(request.app.state, "MODELS", {}) or {}
    for model_id in wanted:
        if model_id in models and not is_image_model(models[model_id]):
            return model_id
    from open_webui.utils.models import get_filtered_models

    available = await asyncio.to_thread(get_filtered_models, list(models.values()), user)
    candidates = [candidate for candidate in available if not is_image_model(candidate)]
    if not candidates:
        return None

    def priority(candidate):
        candidate_id = str(candidate.get("id") or "")
        native = str(candidate.get("catalogModelId") or candidate_id).lower().replace(" ", "-")
        return (
            0 if "deepseek" in native and "flash" in native else 1,
            0 if "mini" in native or "flash" in native else 1,
            candidate_id,
        )

    return min(candidates, key=priority)["id"]


CompleteFn = Callable[[str, str, str], Awaitable[Any]]


def openwebui_complete(request, user) -> CompleteFn:
    """Call the model through OpenWebUI's provider adapters (credit-checked and deducted)."""

    async def complete(model_id: str, system: str, prompt: str) -> Any:
        from starlette.requests import Request

        from open_webui.routers.openai import generate_chat_completion

        task_request = Request({**request.scope, "state": {}})
        payload = {
            "model": model_id,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": prompt}],
            "stream": False,
            "response_format": {"type": "json_object"},
            "max_tokens": EXTRACTION_MAX_TOKENS,
            "metadata": {"task": "user_memory_extraction"},
        }
        return await asyncio.wait_for(
            generate_chat_completion(
                task_request, payload, user, bypass_system_prompt=True, bypass_model_params=True,
            ),
            timeout=EXTRACTION_TIMEOUT_SECONDS,
        )

    return complete


async def record_billing(response: Any, *, user_id: str, run_id: Optional[str], model_id: str, turn_id: str) -> None:
    """Attach the extraction receipt to the turn's AgentRun, like the title task."""
    from open_webui.models.agents import Agents
    from open_webui.utils.new_api_billing import NEW_API_BILLING_PENDING, authoritative_new_api_cost
    from open_webui.utils.response import USAGE_COST_KEYS, normalize_usage

    data = response_data(response)
    usage = data.get("usage")
    if not run_id or not isinstance(usage, dict):
        return
    request_id = str(usage.get("new_api_request_id") or "").strip()
    if usage.get("new_api_billing_source") != "new_api" or not request_id:
        return
    provider_usage = {
        **usage,
        **(usage.get("provider_usage") if isinstance(usage.get("provider_usage"), dict) else {}),
        "wanglab_request_purpose": "user-memory",
        "wanglab_credit_model_id": model_id,
        "wanglab_credit_api_path": "/api/v1/memories/extract",
        "wanglab_memory_turn_id": turn_id,
    }
    provider_usage.pop("provider_usage", None)
    cost = authoritative_new_api_cost(usage)
    if not cost:
        for key in (*USAGE_COST_KEYS, "cost_detail", "new_api_quota", "new_api_quota_per_unit",
                    "new_api_billing_multiplier"):
            provider_usage.pop(key, None)
        provider_usage[NEW_API_BILLING_PENDING] = True
    await asyncio.to_thread(
        Agents.record_usage,
        run_id=run_id,
        user_id=user_id,
        provider="new-api:user-memory",
        provider_response_id=(str(data.get("id") or "").strip() or None),
        step_key=f"user-memory:{request_id}",
        idempotency_key=f"user-memory:{request_id}",
        usage=normalize_usage(usage),
        provider_usage=provider_usage,
        cost=cost,
    )
    if not cost:
        from open_webui.routers import agents as agents_router

        agents_router._wake_pending_relay_reconcile()
