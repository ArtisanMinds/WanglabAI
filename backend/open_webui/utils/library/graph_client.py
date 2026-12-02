"""Run evidence extraction on the local model, polling outside the GPU queue."""
from __future__ import annotations

import asyncio
from collections import Counter
import contextlib
from itertools import permutations
import json
import os
import re
import time

import httpx
from sqlalchemy.exc import SQLAlchemyError

from open_webui.utils.library import guide
from open_webui.utils.library.graph_index import GRAPH_VERSION, _contains, graph_from_guide, normalize_term, rebind_graph
from open_webui.utils.library.model_gateway import cache_key, json_response, table_rows
from open_webui.utils.library.references import _END_SECTION, is_reference_heading

MODEL = "Qwen/Qwen3-8B"
REVISION = "b968826d9c46dd6066d109eabc6255188de91218"
WAIT_SECONDS = 1800
RUN_SECONDS = 300
REVIEW_SECONDS = 75
REVIEW_SENTENCES = 18
REVIEW_SENTENCE_CHARS = 480
REVIEW_VERSION = "graph-relation-review-v3"
_SENTENCE_END = re.compile(r"[.!?]+[\"')\]]*(?=\s|$)|[。！？]+[”’）】]*")
_ABBREVIATION = re.compile(r"\b(?:(?i:figs?|eqs?|refs?|secs?|vol|no|dr|vs|al|cf|approx)\.|[A-Z]\.|(?:[a-zA-Z]\.){2,})$")
_CLAUSE_BREAK = re.compile(r"[,;:，；：。！？!?]|\b(?:whereas|while|although|but|however|because)\b|而|但是|然而", re.I)
_QUALIFIED = re.compile(r"\b(?:if|unless|provided that|whether|except|not|never|neither|no|without|may|might|could|would)\b"
                        r"|并非|不会|没有|并不|如果|除非", re.I)
_DETERMINER = r"(?:the|a|an|this|that|these|those)"
_OBJECT_PREFIX = rf"(?:\s+{_DETERMINER})?(?:\s+(?:pre[- ]?trained|precomputed|simulated|learned))?"
_OBJECT_TAIL = re.compile(r"(?:[.!?,;:，；：。！？)]|\b(?:and|or|to|in|at|on|under|during|for|with|via)\b|和|与|及|以及)", re.I)
_ANNOTATION = re.compile(r"\s*(?:\[(?:\d+\s*(?:[,–-]\s*\d+\s*)*)\]|\(([^()]+)\))")

# A narrow English phrase grammar for explicit scientific relations, plus common direct Chinese predicates.
_ACTIVE = (r"predict(?:s|ed)?|estimate(?:s|d)?|measure(?:s|d)?|model(?:s|ed|led)?|use(?:s|d)?|"
           r"utilize(?:s|d)?|employ(?:s|ed)?|support(?:s|ed)?|provide(?:s|d)?|generate(?:s|d)?|"
           r"enable(?:s|d)?|contain(?:s|ed)?|represent(?:s|ed)?|improve(?:s|d)?|reduce(?:s|d)?|"
           r"control(?:s|led)?|capture(?:s|d)?|detect(?:s|ed)?|include(?:s|d)?|extend(?:s|ed)?|"
           r"outperform(?:s|ed)?|match(?:es|ed)?|extract(?:s|ed)?|stabilize(?:s|d)?|"
           r"reconstruct(?:s|ed)?|calculate(?:s|d)?|(?:rely|relies|relied)\s+on|consist(?:s|ed)?\s+of|"
           r"depend(?:s|ed)?\s+on|build(?:s)?\s+on|integrate(?:s|d)?|combine(?:s|d)?|"
           r"采用|使用|包含|支持|提供|生成|预测|估计|测量|检测|控制|集成|重建|提高|降低|依赖于|基于|用于|优于")
_PARTICIPLE = (r"(?:integrated|combined|paired|coupled)\s+with|(?:connected|linked|coupled)\s+to|"
               r"(?:trained|evaluated|validated|built|based)\s+on|derived\s+from|"
               r"(?:developed|designed|used|utilized)\s+for|"
               r"(?:predicted|measured|estimated|generated|modeled|modelled|controlled|supported)\s+by")
_FINITE_PREDICATE = re.compile(rf"(?P<predicate>{_ACTIVE}|(?:is|are|was|were)\s+(?:{_PARTICIPLE})){_OBJECT_PREFIX}", re.I)
_REDUCED_PREDICATE = re.compile(rf"(?P<predicate>{_PARTICIPLE}){_OBJECT_PREFIX}", re.I)
_HOST_VERB = re.compile(rf"\b(?:use(?:s|d)?|utilize(?:s|d)?|employ(?:s|ed)?|include(?:s|d)?|"
                        rf"present(?:s|ed)?|develop(?:s|ed)?|propose(?:s|d)?)(?:\s+{_DETERMINER})?$", re.I)


def configured():
    return bool(os.environ.get("LIBRARY_GRAPH_URL") and os.environ.get("LIBRARY_SEMANTIC_TOKEN"))


async def generate(client, scope, system, prompt, *, request_id=""):
    key = cache_key(MODEL, REVISION, GRAPH_VERSION, scope, system, prompt, request_id)
    body = dict(key=key, scope=scope, system=system, prompt=prompt)
    identity = None
    waiting = time.monotonic() + WAIT_SECONDS
    running = None
    completed = False
    try:
        while time.monotonic() < (running or waiting):
            try:
                submitting = identity is None
                response = await (client.get(f"/tasks/{identity}") if identity else client.post("/tasks", json=body))
                if identity and response.status_code == 404:
                    identity = None  # service restarted, submit the same idempotency key
                elif response.status_code not in {429, 502, 503, 504}:
                    response.raise_for_status()
                    task = response.json()
                    identity = task["id"]
                    # Idempotent submission returns status only, including for a
                    # finished task. Read its saved result from the detail endpoint.
                    if submitting and task["status"] in {"completed", "failed", "cancelled"}:
                        continue
                    if task["status"] == "completed":
                        completed = True
                        return json_response(task["text"])
                    if task["status"] in {"failed", "cancelled"}:
                        raise ValueError(task.get("error") or "local_graph_failed")
                    if task["status"] == "running" and running is None:
                        running = time.monotonic() + RUN_SECONDS
            except httpx.TransportError:
                pass
            await asyncio.sleep(2)
        raise ValueError("local_graph_run_timeout" if running else "local_graph_queue_timeout")
    finally:
        if identity and not completed:
            with contextlib.suppress(httpx.HTTPError):
                await client.delete(f"/tasks/{identity}", timeout=3)


def source_regions(pages):
    for page, value in sorted(pages.items()):
        for region in guide._anchor_regions(value["regions"], page):
            if region["kind"] not in {"reference", "header", "metadata", "footnote"} and region.get("role") != "metadata":
                yield region


def _source_batches(pages):
    batch, size = [], 0
    for region in source_regions(pages):
        text = region["text"].strip()
        source_id = region["region_id"]
        for start in range(0, len(text), 6000):
            excerpt = text[start:start + 6000]
            if batch and (size + len(excerpt) > 9000 or len(batch) >= 20):
                yield batch
                batch, size = [], 0
            segment_id = f"{source_id}-segment-{start}" if len(text) > 6000 else source_id
            batch.append({"id": segment_id, "kind": region["kind"], "text": excerpt, "source_id": source_id})
            size += len(excerpt)
    if batch:
        yield batch


def _metadata_only(batch):
    return all(is_reference_heading(item["text"]) or (
        item["kind"] == "heading" and (_END_SECTION.fullmatch(item["text"].strip(" .:：")) or
        normalize_term(item["text"]).strip(" .:：") in {
            "作者简介", "作者介绍", "作者信息", "author biography", "author biographies", "about the authors",
        })) for item in batch)


def batches(pages):
    # Preserve the prompt and cache key of every batch that contains research evidence.
    for batch in _source_batches(pages):
        if not _metadata_only(batch):
            yield batch


def combine(parts):
    entities, edges = {}, {}
    for part in parts:
        for entry in part["entities"]:
            key = entry["label"].casefold()
            item = entities.setdefault(key, dict(name=entry["label"], type=entry["type"], aliases=[], source_ids=[]))
            for dest, source in (("aliases", "aliases"), ("source_ids", "block_ids")):
                item[dest] = list(dict.fromkeys([*item[dest], *entry.get(source, [])]))[:5]
        names = {e["id"]: e["label"].casefold() for e in part["entities"]}
        for relation in part["relations"]:
            pair = (names[relation["source"]], names[relation["target"]], relation["predicate"])
            proofs = edges.setdefault(pair, [])
            for proof in relation["evidence"]:
                ref = {"source_id": proof["block_id"], "quote": proof["quote"]}
                if ref not in proofs:
                    proofs.append(ref)
    degree = Counter(name for source, target, _ in edges for name in (source, target))
    keep = sorted(entities, key=lambda k: (-degree[k], -len(entities[k]["source_ids"]), k))[:24]
    relations = [{"source": entities[s]["name"], "target": entities[t]["name"], "predicate": predicate,
                  "evidence": evidence[:2]} for (s, t, predicate), evidence in edges.items() if s in keep and t in keep]
    return {"entities": [entities[k] for k in keep], "relations": relations[:32]}


def _sentences(text):
    start = 0
    for ending in _SENTENCE_END.finditer(text):
        end = ending.end()
        if ending.group() == "." and _ABBREVIATION.search(text[start:end]):
            continue
        yield text[start:end].strip()
        start = end
    if remainder := text[start:].strip():
        yield remainder


def _candidates(regions, entities):
    names = [entry["name"] for entry in entities]
    terms = [{normalize_term(term): term for term in [entry["name"], *entry.get("aliases", [])]}
             for entry in entities]
    occurrences = Counter(term for names_and_aliases in terms for term in names_and_aliases)
    seen = set()
    for region in regions:
        if region["kind"] not in {"paragraph", "text", "caption"}:
            continue
        for sentence in _sentences(region["text"]):
            normalized = normalize_term(sentence)
            if not 8 <= len(sentence) <= REVIEW_SENTENCE_CHARS or normalized in seen:
                continue
            matches = []
            for index, names_and_aliases in enumerate(terms):
                mention = next((term for key, term in names_and_aliases.items()
                                if key and occurrences[key] == 1 and _contains(key, normalized)), None)
                if mention:
                    matches.append({"id": f"e{index + 1}", "name": names[index], "mention": mention,
                                    "aliases": entities[index].get("aliases", [])})
            options = [{"source": source["id"], "target": target["id"], "predicate_span": span}
                       for source, target in permutations(matches, 2)
                       if (span := _witnessed_predicate(sentence, source, target))]
            if options:
                seen.add(normalized)
                yield region["region_id"], {"id": f"s{len(seen)}", "sentence": sentence,
                                            "entities": matches, "options": options}
                if len(seen) >= REVIEW_SENTENCES:
                    return


def _mentions(mention, sentence):
    literal = r"\s+".join(re.escape(word) for word in mention.split())
    return re.finditer(rf"(?<![a-zA-Z0-9_]){literal}(?![a-zA-Z0-9_])", sentence, re.I)


def _skip_annotations(text, entity):
    aliases = {normalize_term(alias) for alias in [entity["name"], *entity.get("aliases", [])]}
    while (match := _ANNOTATION.match(text)) and (match[1] is None or normalize_term(match[1]) in aliases):
        text = text[match.end():]
    return text.strip()


def _witnessed_predicate(sentence, source, target, span=None):
    if _QUALIFIED.search(sentence):
        return None
    for left in _mentions(source["mention"], sentence):
        prefix = _CLAUSE_BREAK.split(sentence[:left.start()])[-1].strip()
        at_start = not prefix or re.fullmatch(_DETERMINER, prefix, re.I)
        pattern = _FINITE_PREDICATE if at_start else _REDUCED_PREDICATE if _HOST_VERB.search(prefix) else None
        if pattern is None:
            continue
        for right in _mentions(target["mention"], sentence):
            if left.end() >= right.start():
                continue
            gap = _skip_annotations(sentence[left.end():right.start()], source)
            match = pattern.fullmatch(gap)
            if match is None or (span is not None and normalize_term(match["predicate"]) != span):
                continue
            tail = _skip_annotations(sentence[right.end():], target)
            # Unqualified claims end here or continue with a coordinated object or adjunct.
            if not tail or _OBJECT_TAIL.match(tail):
                return match["predicate"]
    return None


def _selected_relations(items, candidates):
    by_id = {entry["id"]: (source_id, entry) for source_id, entry in candidates}
    relations = []
    for item in items[:8]:
        if not isinstance(item, dict) or not all(isinstance(item.get(key), str)
                for key in ("sentence_id", "source", "target", "predicate_span")):
            continue
        if item["sentence_id"] not in by_id or item["source"] == item["target"]:
            continue
        source_id, candidate = by_id[item["sentence_id"]]
        allowed = {entity["id"]: entity for entity in candidate["entities"]}
        source, target = allowed.get(item["source"]), allowed.get(item["target"])
        span = normalize_term(item["predicate_span"])
        if not source or not target or not 1 <= len(span) <= 120:
            continue
        if predicate := _witnessed_predicate(candidate["sentence"], source, target, span):
            relations.append({"source": source["name"], "target": target["name"], "predicate": predicate,
                              "evidence": [{"source_id": source_id, "quote": candidate["sentence"]}]})
    return relations


def _client():
    return httpx.AsyncClient(base_url=os.environ["LIBRARY_GRAPH_URL"], trust_env=False,
        headers={"Authorization": "Bearer " + os.environ["LIBRARY_SEMANTIC_TOKEN"]}, timeout=12)


async def review_relations(pages, graph, *, scope, language, read_cache, write_cache, request_id=""):
    """Optionally recover explicitly stated edges from a saved, validated zero-edge guide graph."""
    if graph.get("relations") or len(graph.get("entities") or []) < 2 or not configured():
        return graph
    try:
        regions = list(source_regions(pages))
        scope_fields = dict(user_id=scope, document_id="source-regions", parse_version=GRAPH_VERSION)
        blocks = [{**region, **scope_fields, "id": region["region_id"], "meta": {"region_id": region["region_id"]}}
                  for region in regions]
        checked = combine([graph_from_guide(graph, blocks, **scope_fields)])
        candidates = list(_candidates(regions, checked["entities"]))
        if not candidates:
            return graph
        system = guide.skill()["local_graph_relation_review"]
        prompt = json.dumps({"candidates": [candidate for _, candidate in candidates]}, ensure_ascii=False)
        key = cache_key(REVIEW_VERSION, scope, REVISION, GRAPH_VERSION, language, system, prompt,
                        [source_id for source_id, _ in candidates])
        async with asyncio.timeout(REVIEW_SECONDS):
            saved = await read_cache(key)
            if not isinstance(saved, dict) or saved.get("relation_review_version") != REVIEW_VERSION:
                saved = None
            if saved is None:
                async with _client() as client:
                    response = await generate(client, scope, system, prompt, request_id=request_id)
                if not isinstance(response.get("relations"), list):
                    return graph
                edges = _selected_relations(response["relations"], candidates)
            else:
                edges = combine([saved])["relations"]
            validated = graph_from_guide({**checked, "relations": edges}, blocks, **scope_fields)
            relations = combine([validated])["relations"]
            if saved is None:
                await write_cache(key, {**validated, "relation_review_version": REVIEW_VERSION})
    except (httpx.HTTPError, SQLAlchemyError, TimeoutError, ValueError, KeyError, TypeError, OSError):
        return graph
    return {**graph, "relations": relations} if relations else graph


async def from_pages(pages, *, scope, language, read_cache, write_cache, report_progress=None, request_id=""):
    system = guide.skill()["local_graph"].replace("{target_language}", language)
    parts = []
    scope_fields = dict(user_id=scope, document_id="source-regions", parse_version=GRAPH_VERSION)
    planned = list(batches(pages))

    def batch_key(batch):
        prompt = json.dumps([{key: item[key] for key in ("id", "kind", "text")} for item in batch],
                            ensure_ascii=False)
        return cache_key("graph-regions", scope, REVISION, GRAPH_VERSION, system, prompt)

    keys = [batch_key(batch) for batch in planned]
    total = len(planned)
    plan_key = cache_key(keys)
    completed = 0
    reported = None

    async def report(done, *, artifact=None):
        nonlocal reported
        if report_progress is not None and total and (done != reported or artifact is not None):
            await report_progress(plan_key, done, total, artifact=artifact)
            reported = done

    async with _client() as client:
        async def extract_split(batch, *, final, split_key=None, failure=None):
            if len(batch) == 1:
                item, = batch
                lines = item["text"].splitlines(keepends=True)
                if (item["kind"] == "table" and len(lines) > 3
                        and lines[1].strip() and not table_rows(lines[1])):
                    # Retry a dense Markdown table by rows, retaining the header
                    # in both halves and rebinding evidence to its original region.
                    middle = 2 + (len(lines) - 2) // 2
                    left = [{**item, "id": f"{item['id']}-segment-0", "text": "".join(lines[:middle])}]
                    right = [{**item, "id": f"{item['id']}-segment-{middle}",
                              "text": "".join(lines[:2] + lines[middle:])}]
                    if split_key is not None:
                        await write_cache(split_key, {"split": True})
                    return [*await extract(left, batch_key(left), final=False),
                            *await extract(right, batch_key(right), final=final)]
                sentences = list(_sentences(item["text"]))
                if len(sentences) < 2:
                    boundaries = [match.end() for match in _CLAUSE_BREAK.finditer(item["text"])
                                  if item["text"][:match.end()].strip() and item["text"][match.end():].strip()]
                    if not boundaries:
                        raise failure or ValueError("graph_output_truncated")
                    boundary = min(boundaries, key=lambda position: abs(position - len(item["text"]) / 2))
                else:
                    boundary = 0
                    for sentence in sentences[:len(sentences) // 2]:
                        boundary = item["text"].index(sentence, boundary) + len(sentence)
                left, right = ([{**item, "id": f"{item['id']}-segment-{start}", "text": text}]
                               for start, text in ((0, item["text"][:boundary]),
                                                   (boundary, item["text"][boundary:])))
            else:
                middle = len(batch) // 2
                left, right = batch[:middle], batch[middle:]
            if split_key is not None:
                await write_cache(split_key, {"split": True})
            return [*await extract(left, batch_key(left), final=False),
                    *await extract(right, batch_key(right), final=final)]

        async def extract(batch, key, *, final):
            saved = await read_cache(key)
            if saved is not None:
                if saved.get("split") is True:
                    return await extract_split(batch, final=final)
                return [saved]
            if _metadata_only(batch):
                return []
            # Flush the preceding cached batches once before the next model call.
            await report(completed)
            # Keep canonical region IDs in the cache, but avoid repeating them in model output.
            passages = [{"id": f"r{index}", "kind": item["kind"], "text": item["text"]}
                        for index, item in enumerate(batch, start=1)]
            prompt = json.dumps(passages, ensure_ascii=False)
            try:
                response = await generate(client, scope, system, prompt, request_id=request_id)
                # An empty object is a valid no-facts answer for a generic heading.
                if response and not all(isinstance(response.get(field), list) for field in ("entities", "relations")):
                    raise ValueError("invalid_model_result")
            except ValueError as error:
                if str(error) not in {"invalid_model_result", "graph_output_truncated", "graph_context_too_long"}:
                    raise
                return await extract_split(batch, final=final, split_key=key, failure=error)
            blocks = [{**item, **scope_fields, "meta": {"region_id": passage["id"]}}
                      for item, passage in zip(batch, passages, strict=True)]
            checked = graph_from_guide(response, blocks, **scope_fields)
            source_ids = {item["id"]: item["source_id"] for item in batch}
            if any(segment != source for segment, source in source_ids.items()):
                checked.update(rebind_graph(checked, source_ids, **scope_fields))
            if final and report_progress is not None:
                await report(completed + 1, artifact=(key, checked))
            else:
                await write_cache(key, checked)
            return [checked]
        for batch, key in zip(planned, keys, strict=True):
            parts.extend(await extract(batch, key, final=True))
            completed += 1
        await report(completed)
    return await review_relations(pages, combine(parts), scope=scope, language=language,
                                  read_cache=read_cache, write_cache=write_cache, request_id=request_id)
