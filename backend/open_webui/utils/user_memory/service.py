"""Entry points used by the DSH prompt path and the Harness turn lifecycle.

Every public function here is failure-contained: memory problems are logged
and never change the outcome of a user's prompt or turn.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any, Optional

from open_webui.models.user_memory import (
    TURN_DONE,
    TURN_INVALID,
    TURN_SKIPPED,
    UserMemories,
    UserMemoryTurnModel,
)
from open_webui.utils.user_memory import config as memory_config
from open_webui.utils.user_memory.extract import (
    EXTRACT_SYSTEM,
    CompleteFn,
    ExtractionContractError,
    build_user_prompt,
    openwebui_complete,
    parse_extraction,
    record_billing,
    response_text,
    select_model,
    similar_to_rejected,
)
from open_webui.utils.user_memory.recall import recall
from open_webui.utils.user_memory.text import (
    render_memory_block,
    strip_memory_blocks,
    strip_memory_text,
    visible_user_text,
)

log = logging.getLogger(__name__)

QUEUE_SIZE = 64
WORKERS = 2
MIN_QUESTION_CHARS = 2

_queues: dict[int, asyncio.Queue] = {}
_workers: dict[int, list[asyncio.Task]] = {}


# --------------------------------------------------------------- eligibility
def _app_config(request) -> Any:
    return getattr(getattr(getattr(request, "app", None), "state", None), "config", None)


def globally_enabled(request) -> bool:
    return bool(memory_config.read(_app_config(request))["ENABLE_USER_MEMORY"])


def memory_active(request, user_id: str) -> bool:
    return globally_enabled(request) and UserMemories.is_enabled(str(user_id))


def owned_private_chat(user_id: str, chat_id: str) -> bool:
    """Only the user's own, unshared, persisted chats feed or receive memory."""
    chat_id = str(chat_id or "")
    if not chat_id or chat_id.startswith(("local:", "shared-")):
        return False
    from open_webui.internal.db import get_db
    from open_webui.models.chats import Chat

    with get_db() as db:
        row = db.query(Chat.user_id, Chat.share_id).filter(Chat.id == chat_id).first()
    return row is not None and str(row.user_id) == str(user_id) and not row.share_id


# ------------------------------------------------------------------- recall
def _memory_dict(memory) -> dict:
    return memory.model_dump()


def build_recall(user_id: str, chat_id: str, query: str, *, top_k: int, token_budget: int,
                 request_id: Optional[str] = None) -> tuple[str, list[str]]:
    """Synchronous recall for one user; records the recall once per request id."""
    if request_id:
        previous = UserMemories.recall_for_request(user_id, chat_id, request_id)
        if previous is not None:
            # A redelivered prompt must carry the identical context block.
            items = [m for m in (UserMemories.get_memory(user_id, mid) for mid in previous) if m]
            return render_memory_block([_memory_dict(m) for m in items], token_budget=token_budget)
    memories = [_memory_dict(memory) for memory in UserMemories.recall_candidates(user_id)]
    if not memories:
        return "", []
    result = recall(
        memories, query, top_k=top_k, token_budget=token_budget,
        exclude_ids=UserMemories.recalled_ids_for_chat(user_id, chat_id),
        exclude_chat_id=chat_id,
    )
    if result.memory_ids:
        UserMemories.record_recall(user_id, chat_id, result.memory_ids, request_id=request_id)
    return result.block, result.memory_ids


async def attach_recalled_memory(request, user, chat_id: str, content: list, *,
                                 request_id: Optional[str] = None, mode: str = "queue") -> list:
    """Append one hidden recalled-memory block to a native DSH prompt.

    Returns ``content`` unchanged when memory is off, the turn is a steer, the
    chat is not the user's own private chat, or nothing relevant is found.
    """
    try:
        if not isinstance(content, list):
            return content
        content = strip_memory_blocks(content)
        if mode != "queue":
            return content
        user_id = str(getattr(user, "id", "") or "")
        query = visible_user_text(content)
        if not user_id or len(query) < MIN_QUESTION_CHARS:
            return content
        if not await asyncio.to_thread(memory_active, request, user_id):
            return content
        if not await asyncio.to_thread(owned_private_chat, user_id, chat_id):
            return content
        values = memory_config.read(_app_config(request))
        block, ids = await asyncio.to_thread(
            build_recall, user_id, str(chat_id), query,
            top_k=values["USER_MEMORY_RECALL_TOP_K"],
            token_budget=values["USER_MEMORY_RECALL_TOKEN_BUDGET"],
            request_id=request_id,
        )
        if not block:
            return content
        return [*content, {"type": "text", "text": block}]
    except Exception:
        log.warning("User memory recall skipped", exc_info=True)
        return content


def strip_for_title(text: str) -> str:
    """Prompt text without the recalled-memory block, for the title task."""
    try:
        return strip_memory_text(text)
    except Exception:
        return text


# --------------------------------------------------------------- extraction
async def process_turn(request, user, turn_id: str, *, complete: Optional[CompleteFn] = None) -> Optional[str]:
    """Claim one due turn and make at most one extraction call for it.

    Returns the final turn status, or ``None`` when another process holds it.
    """
    user_id = str(user.id)
    turn: Optional[UserMemoryTurnModel] = await asyncio.to_thread(UserMemories.claim_turn, turn_id)
    if turn is None or turn.user_id != user_id:
        return None
    if not await asyncio.to_thread(memory_active, request, user_id):
        await asyncio.to_thread(UserMemories.finish_turn, turn.id, TURN_SKIPPED, error="memory disabled")
        return TURN_SKIPPED
    if not await asyncio.to_thread(owned_private_chat, user_id, turn.chat_id):
        await asyncio.to_thread(UserMemories.finish_turn, turn.id, TURN_SKIPPED, error="chat not eligible")
        return TURN_SKIPPED
    try:
        prior, rejected = await asyncio.gather(
            asyncio.to_thread(UserMemories.recent_summaries_for_chat, user_id, turn.chat_id),
            asyncio.to_thread(UserMemories.rejected_summaries, user_id),
        )
        values = memory_config.read(_app_config(request))
        model_id = await select_model(request, user, values["USER_MEMORY_MODEL"])
        if not model_id:
            raise RuntimeError("no text model is available for memory extraction")
        complete = complete or openwebui_complete(request, user)
        response = await complete(model_id, EXTRACT_SYSTEM,
                                  build_user_prompt(turn.question, turn.answer, prior, rejected))
        try:
            await record_billing(response, user_id=user_id, run_id=turn.run_id, model_id=model_id, turn_id=turn.id)
        except Exception:
            log.warning("User memory billing receipt failed for turn %s", turn.id, exc_info=True)
        result = parse_extraction(response_text(response))
    except ExtractionContractError as error:
        # A contract violation is quarantined, never repaired or retried.
        await asyncio.to_thread(UserMemories.finish_turn, turn.id, TURN_INVALID, error=str(error))
        return TURN_INVALID
    except Exception as error:
        log.info("User memory extraction failed for turn %s: %s", turn.id, type(error).__name__)
        await asyncio.to_thread(UserMemories.fail_turn, turn.id, f"{type(error).__name__}: {error}"[:300])
        return "pending"
    if not result["keep"] or similar_to_rejected(result["summary"], rejected):
        await asyncio.to_thread(UserMemories.finish_turn, turn.id, TURN_SKIPPED)
        return TURN_SKIPPED
    memory = await asyncio.to_thread(
        UserMemories.add_extracted, user_id, turn=turn, summary=result["summary"],
        outcome=result["outcome"], triples=result["triples"],
    )
    await asyncio.to_thread(UserMemories.finish_turn, turn.id, TURN_DONE, memory_id=memory.id if memory else None)
    return TURN_DONE


async def _worker(queue: asyncio.Queue) -> None:
    while True:
        request, user, turn_id = await queue.get()
        try:
            await process_turn(request, user, turn_id)
        except asyncio.CancelledError:
            raise
        except Exception:
            log.warning("User memory worker error for turn %s", turn_id, exc_info=True)
        finally:
            queue.task_done()


def _queue_for_loop() -> asyncio.Queue:
    loop = asyncio.get_running_loop()
    key = id(loop)
    queue = _queues.get(key)
    workers = _workers.get(key, [])
    if queue is None or not workers or all(task.done() for task in workers):
        queue = asyncio.Queue(maxsize=QUEUE_SIZE)
        _queues[key] = queue
        _workers[key] = [
            loop.create_task(_worker(queue), name=f"wanglab-user-memory-{index}") for index in range(WORKERS)
        ]
    return queue


def _offer(request, user, turn_id: str) -> bool:
    try:
        _queue_for_loop().put_nowait((request, user, turn_id))
        return True
    except asyncio.QueueFull:
        # The durable row stays pending; a later turn of this user sweeps it.
        return False


def _enqueue_and_sweep(user_id: str, chat_id: str, request_id: str, question: str, answer: str,
                       run_id: Optional[str]) -> list[str]:
    turn = UserMemories.enqueue_turn(user_id, chat_id, request_id, question, answer, run_id=run_id)
    due = UserMemories.due_turn_ids(user_id, limit=2)
    ids = [turn.id] if turn is not None and turn.id in due else []
    ids.extend(turn_id for turn_id in due if turn_id not in ids)
    return ids[:2]


async def _schedule(request, user, *, run_id: Optional[str], chat_id: str, request_id: str,
                    question: str, answer: str) -> None:
    try:
        user_id = str(user.id)
        question = visible_user_text(question)
        answer = str(answer or "").strip()
        if len(question) < MIN_QUESTION_CHARS or not answer or not request_id:
            return
        if not await asyncio.to_thread(memory_active, request, user_id):
            return
        if not await asyncio.to_thread(owned_private_chat, user_id, chat_id):
            return
        for turn_id in await asyncio.to_thread(
            _enqueue_and_sweep, user_id, str(chat_id), str(request_id), question, answer, run_id,
        ):
            if not _offer(request, user, turn_id):
                break
    except Exception:
        log.warning("User memory scheduling skipped", exc_info=True)


def schedule_turn_memory(request, user, *, run_id: Optional[str], chat_id: Optional[str],
                         request_id: Optional[str], question: str, answer: str) -> None:
    """Fire-and-forget: persist the finished turn and queue its extraction."""
    if not chat_id or not request_id or user is None:
        return
    try:
        asyncio.get_running_loop().create_task(
            _schedule(request, user, run_id=run_id, chat_id=str(chat_id), request_id=str(request_id),
                      question=question, answer=answer),
            name=f"wanglab-user-memory-schedule:{chat_id}",
        )
    except RuntimeError:
        log.debug("No running loop for user memory scheduling")
