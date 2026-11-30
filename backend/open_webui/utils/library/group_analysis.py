"""Group analysis reports (课题组分析): reproducible signals from what a research group published, read by a model.

Signals come only from active group rows (shared papers and group papers) and their published graph, never from
a member's own library. Group papers are dated by publication month, shared papers by share time. A model call
interprets each section's signals; a finding survives only when it cites ids present in those signals.
Reports live in the group's settings row under `analyses`, newest first.
"""
from __future__ import annotations

import asyncio
import json
import re
import time
import uuid
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta
from itertools import combinations
from pathlib import Path

from fastapi import HTTPException

from open_webui.internal.db import get_db
from open_webui.models.library import LibraryGroupSetting, LibraryGroupShare
from open_webui.utils.library import groups, metadata
from open_webui.utils.library.bibliography import CAS_YEAR, IMPACT_FACTOR_YEAR, clean_doi
from open_webui.utils.library.graph_analysis import _communities, _concepts, _group_scope
from open_webui.utils.library.guide import cost_of
from open_webui.utils.library.model_gateway import OutputTruncated, json_response, openwebui_complete
from open_webui.utils.library.references import normalize_title
from open_webui.utils.library.usage import add_receipt
from open_webui.utils.user_memory.text import estimate_tokens, normalize_term

SECTIONS = ("trajectory", "progress", "citations", "led_vs_participated", "collaboration", "reading_vs_publishing",
            "member_topics", "changes")
EVIDENCE = {"share": ("share_id", "share_ids", "paper_ids", "group_paper", "shared_copy"),
            "entity": ("entity", "entities", "new_entities"), "community": ("community",),
            "institution": ("institution", "new_institutions"), "member": ("member",), "work": ("work",)}
HORIZONS = ("near", "mid")
# Everything but the time range: reports with equal values are compared with each other.
CONDITIONS = ("collection", "role", "members", "tags", "authors", "types", "entities")
MAX_REPORTS, MAX_ROWS = 30, 200
MAX_PAPERS = 100  # Published graph reads per batch; all batches are combined.
STALE_SECONDS = 30 * 60
SECTION_CONCURRENCY = 4
SECTION_TOKENS = 3800  # with the trajectory's larger share, the signals stay within about 30k tokens
TRAJECTORY_TOKENS = 6000
SECTION_OUTPUT, SYNTHESIS_OUTPUT = 2500, 3000
CONTINUES = 0.2  # entity Jaccard between consecutive periods' themes
HALF_YEARS_FROM = 8  # a year with this many group papers is read as two halves
MAX_PERIODS, PERIOD_THEMES, MAX_MEMBERS = 8, 6, 12
RECENT_YEARS = 3  # a reference at most this many years older than the citing paper is recent
MIN_TITLE_KEY = 20  # shorter normalized titles match unrelated works


# ---------------------------------------------------------------- range and storage

def window(kind: str = "all", *, year: int | None = None, start: date | None = None, end: date | None = None,
           today: date | None = None) -> dict:
    """Beijing calendar days, `end` inclusive; all time has no start."""
    today = today or groups._beijing_day(int(time.time()))
    if kind == "year":
        if year is None:
            raise HTTPException(422, "Choose a year")
        start, end = date(year, 1, 1), min(date(year, 12, 31), today)
    elif kind == "custom":
        if start is None or end is None or end < start:
            raise HTTPException(422, "Choose a valid date range")
    elif kind in ("3m", "6m", "12m"):
        back = today.year * 12 + today.month - 1 - int(kind[:-1])
        first = date(back // 12, back % 12 + 1, 1)
        start, end = first + timedelta(days=min(today.day, 28) - 1), today
    elif kind == "all":
        start, end = None, today
    else:
        raise HTTPException(422, "Unknown analysis range")
    return {"kind": kind, "start": start.isoformat() if start else None, "end": end.isoformat(),
            **({"year": year} if kind == "year" else {})}


def conditions(value: dict) -> dict:
    """The selection a report reads: the Papers filters plus graph entities, lists sorted so equal choices compare equal."""
    span = value.get("range") or {}
    role = value.get("role") if value.get("collection") != "shared" else None
    lists = {key: sorted({str(item).strip() for item in value.get(key) or [] if str(item).strip()})
             for key in ("members", "tags", "authors", "types", "entities")}
    community = value.get("community") if isinstance(value.get("community"), dict) else None
    return {"range": window(span.get("kind") or "all", year=span.get("year"), start=span.get("start"), end=span.get("end")),
            "collection": "output" if role else value.get("collection") or "all", "role": role, **lists,
            "community": {"id": community.get("id"), "label": str(community.get("label") or "")[:200]} if community else None}


def _bounds(span: dict) -> tuple[int, int]:
    start = groups._day_start(date.fromisoformat(span["start"])) if span["start"] else 0
    return start, groups._day_start(date.fromisoformat(span["end"]) + timedelta(days=1))


def records(db, group_id: str) -> list[dict]:
    record = db.get(LibraryGroupSetting, group_id)
    return list(((record.data or {}) if record else {}).get("analyses") or [])


def _write(db, group_id: str, change) -> list[dict]:
    """Rewrite only `analyses`, under the same row lock as the group's other settings."""
    groups._lock_group(db, group_id)
    record = db.get(LibraryGroupSetting, group_id)
    if record is None:
        record = LibraryGroupSetting(group_id=group_id, data={}, updated_at=int(time.time()))
        db.add(record)
    items = change(list((record.data or {}).get("analyses") or []))[:MAX_REPORTS]
    record.data = {**(record.data or {}), "analyses": items}
    return items


def _state(item: dict, now: int) -> dict:
    if item.get("status") == "running" and (not item.get("paid_by") or now - item.get("created_at", 0) > STALE_SECONDS):
        return {**item, "status": "failed", "error": "interrupted"}
    return item


def summary(item: dict) -> dict:
    report = item.get("report") or {}
    return {**{key: value for key, value in _state(item, int(time.time())).items()
               if key not in {"report", "signals", "snapshot"}},
            "title": report.get("title", ""), "summary": report.get("summary", "")}


def detail(item: dict) -> dict:
    result = {key: value for key, value in _state(item, int(time.time())).items() if key != "snapshot"}
    if result.get("signals"):
        result["signals"] = {key: value for key, value in result["signals"].items() if key not in {"read_to_publish", "cited"}}
    return result


def find(db, group_id: str, analysis_id: str) -> dict:
    item = next((item for item in records(db, group_id) if item.get("id") == analysis_id), None)
    if item is None:
        raise HTTPException(404, "Analysis not found")
    return item


def previous(db, group_id: str, selection: dict) -> dict | None:
    """The latest finished report over the same selection, whatever its time range."""
    return next((item for item in records(db, group_id) if item.get("status") == "done" and item.get("snapshot")
                 and same_selection(item.get("conditions") or {}, selection)), None)


def running(db, group_id: str) -> bool:
    now = int(time.time())
    return any(_state(item, now)["status"] == "running" for item in records(db, group_id))


def begin(db, group_id: str, user_id: str, *, selection: dict, model_id: str, pack: dict, payer_id: str) -> dict:
    now = int(time.time())
    item = {"id": uuid.uuid4().hex, "status": "running", "created_at": now, "finished_at": None,
            "created_by": user_id, "paid_by": payer_id, "conditions": selection,
            "range": selection["range"], "model_id": model_id,
            "cost": 0.0, "tokens": 0, "pack_summary": pack["counts"]}

    def add(items):
        if any(_state(other, now)["status"] == "running" for other in items):
            raise HTTPException(409, "An analysis is already running for this group")
        return [item, *items]
    _write(db, group_id, add)
    return item


def remove(db, group_id: str, analysis_id: str, *, user_id: str, manager: bool):
    item = find(db, group_id, analysis_id)
    if item.get("created_by") != user_id and not manager:
        raise HTTPException(403, "Only the author or a group manager can delete this analysis")
    _write(db, group_id, lambda items: [other for other in items if other.get("id") != analysis_id])


def _finish(group_id: str, analysis_id: str, changes: dict):
    with get_db() as db:
        _write(db, group_id, lambda items: [{**item, **changes} if item.get("id") == analysis_id else item
                                            for item in items])
        db.commit()


# ---------------------------------------------------------------- selection

def _month_index(paper) -> int:
    value = paper["when"]
    return int(value[:4]) * 12 + (int(value[5:7]) if len(value) >= 7 else 1) - 1


def same_selection(first: dict, second: dict) -> bool:
    return all((first.get(key) or None) == (second.get(key) or None) for key in CONDITIONS)


def _rows(db, group_id: str, conditions: dict) -> tuple[list[dict], int]:
    """The newest selected papers of each kind up to the window end (earlier ones give first appearances)."""
    start, end = _bounds(conditions["range"])
    data = LibraryGroupShare.data
    fields = ("published", "member_authors", "bib", "role", "tags", "category", "collection")
    rows = groups.filter_shares(db, db.query(LibraryGroupShare).filter_by(group_id=group_id, revoked_at=None), group_id,
                                collection=conditions["collection"], role=conditions["role"]).filter(
        groups.timeline_at() < end).order_by(groups.timeline_at().desc(), LibraryGroupShare.id).with_entities(
        LibraryGroupShare.id, LibraryGroupShare.title, LibraryGroupShare.user_id, groups.timeline_at(),
        *(data[key] for key in fields))
    members, tags, types = set(conditions["members"]), set(conditions["tags"]), set(conditions["types"])
    if conditions["authors"]:
        by_name, _ = groups.group_author_index(db, group_id, "all")
        author_papers = {paper for name in conditions["authors"] for paper in by_name.get(groups._normalized(name), ())}
        rows = rows.filter(LibraryGroupShare.id.in_(author_papers))
    papers, kept = [], Counter()
    for identity, title, sharer, at, *values in rows:
        info = dict(zip(fields, values))
        bib, output = info["bib"] if isinstance(info["bib"], dict) else {}, info["collection"] == "output"
        if ((members and sharer not in members) or (tags and not tags <= set(groups._share_tag_names(info["tags"], info["category"])))
                or (types and groups._share_type(bib) not in types)
                or kept[output] >= MAX_ROWS * (4 if conditions["entities"] else 1)):
            continue
        kept[output] += 1
        month = datetime.fromtimestamp(at, groups.BEIJING).strftime("%Y-%m")
        papers.append({"id": identity, "title": title, "output": output, "at": at, "sharer": sharer,
                       "role": info["role"] if output else None,
                       "when": str(info["published"] or month) if output else month, "bib": bib,
                       "members": groups.output_author_positions(info) if output else [],
                       "entities": set(), "terms": set(), "references": []})
    return papers, start


def selected(db, user_id: str, group_id: str, conditions: dict, *, graph: bool = False):
    """Selected papers; with chosen entities only those whose published graph mentions one of them."""
    papers, start = _rows(db, group_id, conditions)
    if not (graph or conditions["entities"]):
        return papers, start, None
    found = attach_graph(db, user_id, group_id, papers)
    if conditions["entities"]:
        wanted, kept, chosen = {normalize_term(name) for name in conditions["entities"]}, Counter(), []
        for paper in papers:
            if paper["terms"] & wanted and kept[paper["output"]] < MAX_ROWS:
                kept[paper["output"]] += 1
                chosen.append(paper)
        papers = chosen
    return papers, start, found


def counts(papers, start: int) -> dict:
    window = [paper for paper in papers if paper["at"] >= start]
    outputs = [paper for paper in window if paper["output"]]
    return {"total": len(window), "outputs": len(outputs), **_role_counts(window)}


def attach_graph(db, user_id: str, group_id: str, papers) -> dict:
    """Each paper's published graph concepts, merged across papers as in the group graph, and each group
    paper's published reference list beside the references of its bibliographic record."""
    entities, relations, references = [], [], {}
    ids = [paper["id"] for paper in papers]
    for offset in range(0, len(ids), MAX_PAPERS):
        _, _, saved, found, _ = _group_scope(db, user_id, group_id, share_ids=ids[offset:offset + MAX_PAPERS],
                                            query=None, tags=None, author=None, sharer=None, days=None,
                                            collection="all", published_only=True, include_semantic_index=False,
                                            include_references=True)
        entities.extend(saved["entities"])
        relations.extend(saved["relations"])
        references.update(found)
    for paper in papers:
        if paper["output"]:
            paper["references"] = [*references.get(paper["id"], []), *(paper["bib"].get("references") or [])]
    names = {}
    for members in _concepts(entities):
        name = min(Counter(label for label, _ in members).items(), key=lambda item: (-item[1], -len(item[0]), item[0]))[0]
        for _, entity in members:
            names[(entity["paper_id"], entity["id"])] = name
    by_id = {paper["id"]: paper for paper in papers}
    passages = defaultdict(set)
    for entity in entities:
        name = names.get((entity["paper_id"], entity["id"]))
        if name is None:
            continue
        paper = by_id[entity["paper_id"]]
        paper["entities"].add(name)
        paper["terms"].update(normalize_term(term) for term in (name, entity.get("label"), *(entity.get("aliases") or [])) if term)
        for source_id in entity.get("source_ids", []):
            passages[(entity["paper_id"], source_id)].add(name)
    links = []
    for relation in relations:
        paper_id = relation["evidence"][0]["paper_id"]
        first, second = names.get((paper_id, relation["source"])), names.get((paper_id, relation["target"]))
        if first and second and first != second:
            links.append((first, second, paper_id))
    return {"passages": dict(passages), "relations": links}


# ---------------------------------------------------------------- signals

def _weights(papers, graph) -> tuple[dict, list, dict, Counter]:
    ids = {paper["id"] for paper in papers}
    nodes = {}
    for paper in papers:
        for name in sorted(paper["entities"]):
            nodes.setdefault(name, {"kind": "knowledge", "name": name, "paper_ids": []})["paper_ids"].append(paper["id"])
    edges = [{"kind": "knowledge", "source": a, "target": b, "weight": 1} for a, b, paper_id in graph["relations"]
             if paper_id in ids]
    passages = {key: names for key, names in graph["passages"].items() if key[0] in ids}
    degree = Counter()
    for edge in edges:
        degree.update((edge["source"], edge["target"]))
    for names in passages.values():
        for pair in combinations(sorted(names), 2):
            degree.update(pair)
    return nodes, edges, passages, degree


def _role_counts(papers) -> dict:
    return {"led": sum(p["role"] == "led" for p in papers), "participated": sum(p["role"] == "participated" for p in papers),
            "shared": sum(not p["output"] for p in papers)}


def _themes(papers, graph, prefix: str, limit: int) -> tuple[list[dict], dict]:
    """Louvain themes (seed 0, as in the graph view) over relations and same-passage mentions."""
    nodes, edges, passages, degree = _weights(papers, graph)
    found = _communities(nodes, edges, passages, degree, set(nodes), [paper["id"] for paper in papers])[:limit]
    members = defaultdict(set)
    for name, node in nodes.items():
        if "community" in node:
            members[f"{prefix}{node['community']}"].add(name)
    by_id = {paper["id"]: paper for paper in papers}
    themes = [{"community": f"{prefix}{item['id']}", "label": item["label"], "entities": item["entities"][:6],
               "paper_ids": item["paper_ids"][:5], **_role_counts([by_id[i] for i in item["paper_ids"]])}
              for item in found]
    return themes, {theme["community"]: members[theme["community"]] for theme in themes}


def _jaccard(first: set, second: set) -> float:
    return len(first & second) / len(first | second) if first | second else 0.0


def periods(papers) -> list[tuple[str, list]]:
    years = defaultdict(list)
    for paper in papers:
        years[paper["when"][:4]].append(paper)
    result = []
    for year in sorted(years):
        items = years[year]
        if len(items) < HALF_YEARS_FROM:
            result.append((year, items))
            continue
        for half, part in ((1, [p for p in items if _month_index(p) % 12 < 6]), (2, [p for p in items if _month_index(p) % 12 >= 6])):
            if part:
                result.append((f"{year}-H{half}", part))
    return result[-MAX_PERIODS:]


def trajectory(papers, graph) -> dict:
    """Themes per period and how each continues, splits, merges, emerges or fades into the next."""
    found, members = [], {}
    for label, items in periods(papers):
        themes, sets = _themes(items, graph, f"{label}:", PERIOD_THEMES)
        members.update(sets)
        found.append({"period": label, "outputs": len(items), **_role_counts(items),
                      "graph_papers": sum(bool(p["entities"]) for p in items), "themes": themes})
    transitions = []
    for before, after in zip(found, found[1:]):
        links = [(a["community"], b["community"], round(j, 2)) for a in before["themes"] for b in after["themes"]
                 if (j := _jaccard(members[a["community"]], members[b["community"]])) >= CONTINUES]
        out = Counter(a for a, _, _ in links)

        def add(kind, sources, targets, scores=()):
            transitions.append({"from_period": before["period"], "to_period": after["period"], "kind": kind,
                                "from": sources, "to": targets, "jaccard": list(scores)})
        for theme in before["themes"]:
            identity = theme["community"]
            if not out[identity]:
                add("fading", [identity], [])
            elif out[identity] > 1:
                add("split", [identity], [b for a, b, _ in links if a == identity], [j for a, _, j in links if a == identity])
        for theme in after["themes"]:
            identity = theme["community"]
            sources = [a for a, b, _ in links if b == identity]
            if not sources:
                theme["status"] = "emerging"
                add("emerging", [], [identity])
            elif len(sources) > 1:
                theme["status"] = "merged"
                add("merged", sources, [identity], [j for _, b, j in links if b == identity])
            else:
                theme["status"] = "split" if out[sources[0]] > 1 else "continuing"
                if out[sources[0]] == 1:
                    add("continuing", sources, [identity], [j for _, b, j in links if b == identity])
    return {"periods": found, "transitions": transitions}


def _ref(paper) -> dict:
    return {"share_id": paper["id"], "when": paper["when"], **({"role": paper["role"]} if paper["role"] else {})}


def carried(papers, source, target, start: int, limit: int = 15) -> list[dict]:
    """Entities first seen in a `source` paper that later (a later month) appear in a `target` paper in the window."""
    seen = defaultdict(list)
    for paper in sorted(papers, key=lambda p: (_month_index(p), p["at"], p["id"])):
        for name in paper["entities"]:
            seen[name].append(paper)
    pairs = {}
    for name, found in seen.items():
        first = found[0]
        if not all(source(p) for p in found if _month_index(p) == _month_index(first)):
            continue
        later = next((p for p in found if target(p) and _month_index(p) > _month_index(first) and p["at"] >= start), None)
        if later is not None:
            pairs.setdefault((first["id"], later["id"]), (first, later, []))[2].append(name)
    items = [{"from": _ref(first), "to": _ref(later), "lag_months": _month_index(later) - _month_index(first),
              "entities": sorted(names)[:8]} for first, later, names in pairs.values()]
    return sorted(items, key=lambda item: (-len(item["entities"]), item["to"]["when"], item["from"]["share_id"]))[:limit]


def led_vs_participated(window_outputs, all_outputs, graph, start: int) -> dict:
    _, _, _, degree = _weights(window_outputs, graph)
    counts = {role: Counter() for role in groups.OUTPUT_ROLES}
    papers = defaultdict(list)
    for paper in window_outputs:
        for name in paper["entities"]:
            if paper["role"] in counts:
                counts[paper["role"]][name] += 1
            papers[name].append(paper["id"])
    led, participated = set(counts["led"]), set(counts["participated"])

    def ranked(names):
        return [{"entity": name, "led": counts["led"][name], "participated": counts["participated"][name],
                 "degree": degree[name], "share_ids": papers[name][:3]}
                for name in sorted(names, key=lambda n: (-len(papers[n]), -degree[n], n))[:12]]
    years = defaultdict(Counter)
    positions = Counter()
    for paper in window_outputs:
        years[paper["when"][:4]][paper["role"]] += 1
        positions.update(groups.publication_positions(paper["members"]))

    def is_role(role):
        return lambda paper: paper["role"] == role
    return {**_role_counts(window_outputs),
            "by_year": [{"year": year, "led": value["led"], "participated": value["participated"]} for year, value in sorted(years.items())],
            "member_positions": dict(positions),
            "led_only": ranked(led - participated), "participated_only": ranked(participated - led), "both": ranked(led & participated),
            "participated_to_led": carried(all_outputs, is_role("participated"), is_role("led"), start),
            "led_to_participated": carried(all_outputs, is_role("led"), is_role("participated"), start)}


def _partners(paper, terms, identities, affiliations) -> tuple[dict, dict]:
    bib = paper["bib"]
    member_indices = {item.get("index") for item in paper["members"]}
    people = {}
    for index, author in enumerate(bib.get("authors") or []):
        if index not in member_indices and (identity := identities.get((paper["id"], index))):
            people[identity.id] = (identity.name, groups.author_affiliations(author, bib)[:2])
    return people, groups._output_institutions(bib, paper["members"], terms, affiliations=affiliations)


def collaboration(window_outputs, all_outputs, terms, *, roster=()) -> dict:
    """External co-authors and institutions: who is new in each period, who recurs, what each yields, and how
    many partner institutions each publication year reaches."""
    label = {paper["id"]: name for name, items in periods(window_outputs) for paper in items}
    first, tally = {}, {"institution": defaultdict(list), "author": defaultdict(list)}
    names, first_year, yearly = {}, {}, defaultdict(set)
    papers = [{**paper, "member_authors": paper["members"]} for paper in all_outputs]
    affiliations = {paper["id"]: groups.affiliation_institutions(paper["bib"]) for paper in papers}
    identities = groups._share_author_identities(papers, roster, affiliations)
    for paper in sorted(all_outputs, key=lambda p: (_month_index(p), p["id"])):
        people, places = _partners(paper, terms, identities, affiliations[paper["id"]])
        for kind, found in (("author", people), ("institution", places)):
            for key, value in found.items():
                first.setdefault((kind, key), label.get(paper["id"], "before"))
                names.setdefault((kind, key), value)
                if paper["id"] in label:
                    tally[kind][key].append(paper)
        for key in places:
            first_year.setdefault(key, paper["when"][:4])
            if paper["id"] in label:
                yearly[paper["when"][:4]].add(key)
    per_period = []
    for period, items in periods(window_outputs):
        new = {kind: [names[(kind, key)] for (k, key), at in first.items() if k == kind and at == period] for kind in tally}
        per_period.append({"period": period, "institutions": len({key for key, found in tally["institution"].items()
                                                                  if any(label[p["id"]] == period for p in found)}),
                           "new_institutions": new["institution"][:6],
                           "new_authors": [value[0] for value in new["author"]][:6]})

    def ranked(kind, limit):
        result = []
        for key, found in sorted(tally[kind].items(), key=lambda item: (-len(item[1]), item[0]))[:limit]:
            counts = _role_counts(found)
            result.append({**({"institution": names[(kind, key)]} if kind == "institution" else
                              {"name": names[(kind, key)][0], "affiliations": names[(kind, key)][1]}),
                           "papers": len(found), "led": counts["led"], "participated": counts["participated"],
                           "periods": sorted({label[p["id"]] for p in found}), "first_seen": first[(kind, key)],
                           "share_ids": [p["id"] for p in found][:3]})
        return result
    by_year = [{"year": year, "institutions": len(keys), "new_institutions": sum(first_year[key] == year for key in keys)}
               for year, keys in sorted(yearly.items())]
    return {"configured": bool(terms), "periods": per_period, "by_year": by_year, "institutions": ranked("institution", 12),
            "authors": ranked("author", 10),
            "recurring_institutions": sum(len({label[p["id"]] for p in found}) > 1 for found in tally["institution"].values())}


def _year(value) -> int | None:
    found = re.search(r"(?<!\d)(1[89]\d\d|20\d\d)(?!\d)", str(value or ""))
    return int(found.group(1)) if found else None


def _median(values):
    values = sorted(values)
    if not values:
        return None
    middle = len(values) // 2
    return round(values[middle] if len(values) % 2 else (values[middle - 1] + values[middle]) / 2, 2)


def _share(count, total):
    return round(count / total, 2) if total else None


def _venue_level(items, venues: dict) -> dict:
    metrics = [found for paper in items if (found := venues[paper["id"]])]
    return {"with_metrics": len(metrics), "jcr_q1": sum(item.get("jcr_quartile") == "Q1" for item in metrics),
            "cas_1": sum(item.get("cas_quartile") == "1区" for item in metrics),
            "median_impact_factor": _median([item["impact_factor"] for item in metrics if item.get("impact_factor")])}


def progress(window_outputs, partners: dict) -> dict:
    """Per publication year of the group's papers: output, leadership, member positions, venue level and partner
    breadth; then the earlier half of the active years beside the recent half."""
    years = defaultdict(list)
    for paper in window_outputs:
        years[paper["when"][:4]].append(paper)
    if not years:
        return {"years": []}
    breadth = {row["year"]: row for row in partners["by_year"]}
    venues = {paper["id"]: metadata.with_metrics(paper["bib"]).get("metrics") or {} for paper in window_outputs}

    def summary(items, span):
        roles = _role_counts(items)
        level = _venue_level(items, venues)
        return {"papers_per_year": round(len(items) / span, 2), "led_share": _share(roles["led"], roles["led"] + roles["participated"]),
                "jcr_q1_share": _share(level["jcr_q1"], level["with_metrics"]), "median_impact_factor": level["median_impact_factor"]}
    rows = []
    for year in map(str, range(int(min(years)), int(max(years)) + 1)):
        items = years.get(year, [])
        positions = Counter()
        for paper in items:
            positions.update(groups.publication_positions(paper["members"]))
        ranked = sorted(items, key=lambda p: (-(venues[p["id"]].get("impact_factor") or 0), p["role"] != "led", p["id"]))
        roles = _role_counts(items)
        rows.append({"year": year, "papers": len(items), "led": roles["led"], "participated": roles["participated"],
                     "types": dict(Counter(groups._share_type(p["bib"]) for p in items)),
                     "positions": {key: positions[key] for key in ("first", "co_first", "corresponding") if positions[key]},
                     **_venue_level(items, venues), "institutions": breadth.get(year, {}).get("institutions", 0),
                     "new_institutions": breadth.get(year, {}).get("new_institutions", 0),
                     "share_ids": [p["id"] for p in ranked[:3]]})
    result = {"metrics_edition": {"impact_factor": IMPACT_FACTOR_YEAR, "cas": CAS_YEAR}, "years": rows}
    active = [row["year"] for row in rows]
    if len(active) >= 2:
        middle = len(active) // 2
        for name, span in (("earlier", active[:middle]), ("recent", active[middle:])):
            result[name] = {"years": f"{span[0]}–{span[-1]}",
                            **summary([p for year in span for p in years.get(year, [])], len(span))}
    return result


def work_key(doi=None, title=None) -> str | None:
    """A cited work by DOI, else by its normalized title."""
    if found := clean_doi(doi):
        return f"doi:{found.casefold()}"
    name = normalize_title(title)
    return f"title:{name}" if len(name) >= MIN_TITLE_KEY else None


def _papers_by_work(papers) -> dict:
    found = {}
    for paper in papers:
        for key in (work_key(paper["bib"].get("doi")), work_key(title=paper["bib"].get("title") or paper["title"])):
            if key:
                found.setdefault(key, paper)
    return found


def citations(window_outputs, all_outputs, all_shared) -> dict:
    """What the group's papers cite: reference age per period, works cited by several group papers, works first
    cited in each period, and group papers citing earlier group papers. A shared copy only marks that the group
    library holds the work."""
    canonical = {}  # a title-only reference counts with the DOI another reference gives the same title
    for paper in all_outputs:
        for item in paper["references"]:
            if isinstance(item, dict) and (doi := work_key(item.get("doi"))) and (title := work_key(title=item.get("title"))):
                canonical.setdefault(title, doi)
    ours, copies = _papers_by_work(all_outputs), _papers_by_work(all_shared)
    works, cites, lineage = {}, defaultdict(list), []
    in_window = {paper["id"] for paper in window_outputs}
    for paper in sorted(all_outputs, key=lambda p: (_month_index(p), p["id"])):
        for item in paper["references"]:
            if not isinstance(item, dict):
                continue
            keys = [key for key in (work_key(item.get("doi")), work_key(title=item.get("title"))) if key]
            if not keys:
                continue
            identity = keys[0] if keys[0].startswith("doi:") else canonical.get(keys[0], keys[0])
            own = next((ours[key] for key in (identity, *keys) if key in ours), None)
            if identity in cites[paper["id"]] or (own is not None and own["id"] == paper["id"]):
                continue
            cites[paper["id"]].append(identity)
            title = " ".join(str(item.get("title") or "").split())[:300]
            work = works.setdefault(identity, {"title": "", "year": None, "papers": [], "own": own,
                                               "copy": next((copies[key] for key in (identity, *keys) if key in copies), None)})
            work["title"] = work["title"] or title or (own or {}).get("title") or identity.partition(":")[2]
            work["year"] = work["year"] or _year(item.get("year")) or (_year(own["when"]) if own else None)
            work["papers"].append(paper)
            if own is not None and paper["id"] in in_window:
                lineage.append({"from": _ref(own), "to": _ref(paper), "lag_months": _month_index(paper) - _month_index(own),
                                "entities": sorted(own["entities"] & paper["entities"])[:6]})

    def row(identity, citing=None):
        work = works[identity]
        return {"work": identity, "title": work["title"], **({"year": work["year"]} if work["year"] else {}),
                **({"papers": len(citing), "share_ids": [p["id"] for p in citing][:4],
                    "first_cited": citing[0]["when"], "last_cited": citing[-1]["when"]} if citing else {}),
                **({"group_paper": work["own"]["id"]} if work["own"] else {}),
                **({"shared_copy": work["copy"]["id"]} if work["copy"] else {})}
    windowed = {identity: [p for p in work["papers"] if p["id"] in in_window] for identity, work in works.items()}
    per_period = []
    for label, items in periods(window_outputs):
        ids = {p["id"] for p in items}
        ages = [age for p in items if (year := _year(p["when"])) for identity in cites[p["id"]]
                if works[identity]["year"] and (age := year - works[identity]["year"]) >= 0]
        listed = [len(cites[p["id"]]) for p in items if cites[p["id"]]]
        new = sorted((identity for identity, work in works.items() if work["papers"][0]["id"] in ids),
                     key=lambda identity: (-len(windowed[identity]), identity))
        per_period.append({"period": label, "papers": len(items), "with_references": len(listed),
                           "references": sum(listed), "median_references": _median(listed), "median_age": _median(ages),
                           "recent_share": _share(sum(age <= RECENT_YEARS for age in ages), len(ages)),
                           "own_citations": sum(works[identity]["own"] is not None for p in items for identity in cites[p["id"]]),
                           "new_works": [row(identity) for identity in new[:5]]})
    foundations = sorted((identity for identity, citing in windowed.items() if len(citing) >= 2),
                         key=lambda identity: (-len(windowed[identity]), identity))
    return {"coverage": {"papers": len(window_outputs), "with_references": sum(bool(cites[p["id"]]) for p in window_outputs),
                         "distinct_works": sum(bool(citing) for citing in windowed.values())},
            "periods": per_period, "foundations": [row(identity, windowed[identity]) for identity in foundations[:12]],
            "lineage": sorted(lineage, key=lambda item: (item["to"]["when"], item["from"]["share_id"]))[-12:]}


def reading_vs_publishing(window_shared, window_outputs, graph) -> dict:
    themes, _ = _themes([*window_outputs, *window_shared], graph, "all:", 12)
    entity_counts, in_outputs = Counter(), Counter()
    for paper in window_shared:
        entity_counts.update(paper["entities"])
    for paper in window_outputs:
        in_outputs.update(paper["entities"])
    return {"shared_graph_papers": sum(bool(p["entities"]) for p in window_shared),
            "output_graph_papers": sum(bool(p["entities"]) for p in window_outputs),
            "bridges": [theme for theme in themes if theme["shared"] and theme["led"] + theme["participated"]],
            "opportunities": [theme for theme in themes if theme["shared"] >= 2 and not theme["led"] + theme["participated"]],
            "blind_spots": [theme for theme in themes if not theme["shared"] and theme["led"] + theme["participated"]],
            "shared_entities": [{"entity": name, "shared": count, "outputs": in_outputs[name],
                                 "share_ids": [p["id"] for p in (*window_shared, *window_outputs) if name in p["entities"]][:5]}
                                for name, count in sorted(entity_counts.items(), key=lambda item: (-item[1], item[0]))[:12]]}


def member_topics(window_shared, all_shared, output_members: dict, names: dict) -> dict:
    """What each member shares: main topics, when they first appear, overlap with group-paper themes, distinctiveness."""
    window_counts, totals = defaultdict(Counter), Counter()
    for paper in window_shared:
        window_counts[paper["sharer"]].update(paper["entities"])
        totals[paper["sharer"]] += 1
    everyone = Counter()
    for counts in window_counts.values():
        everyone.update(counts)
    weight = sum(everyone.values())
    published = set().union(*output_members.values()) if output_members else set()
    result = []
    for member, _ in sorted(totals.items(), key=lambda item: (-item[1], item[0]))[:MAX_MEMBERS]:
        counts = window_counts[member]
        own = sum(counts.values())
        rest = weight - own
        ratio = {name: (count / own) / ((everyone[name] - count + 1) / (rest + 1)) for name, count in counts.items()} if own else {}
        history = sorted((p for p in all_shared if p["sharer"] == member), key=lambda p: (p["at"], p["id"]))
        first = {}
        for paper in history:
            for name in sorted(paper["entities"]):
                first.setdefault(name, paper["when"][:4])
        by_year = defaultdict(list)
        for name, year in first.items():
            if counts[name]:
                by_year[year].append(name)
        papers = [p["id"] for p in window_shared if p["sharer"] == member]
        result.append({
            "member": member, "name": names.get(member, ""), "shared": totals[member], "shared_all_time": len(history),
            "share_ids": papers[:3],
            "entities": [name for name, _ in sorted(counts.items(), key=lambda item: (-item[1], item[0]))[:6]],
            "first_seen": [{"period": year, "entities": sorted(found, key=lambda n: (-counts[n], n))[:5]}
                           for year, found in sorted(by_year.items())[-4:]],
            "toward_outputs": {"overlap": round(len(set(counts) & published) / len(counts), 2) if counts else 0.0,
                               "entities": sorted(set(counts) & published, key=lambda n: (-counts[n], n))[:6],
                               "communities": [identity for identity, members in output_members.items() if members & set(counts)][:3]},
            "distinctive": [{"entity": name, "ratio": round(value, 2)} for name, value in sorted(
                ratio.items(), key=lambda item: (-item[1], item[0])) if value >= 2 and len(totals) > 1][:5]})
    return {"members": result}


def snapshot(span: dict, counts: dict, themes: list[dict], members: dict, collaborators: dict, outputs,
             cited: dict) -> dict:
    entities = Counter()
    for paper in outputs:
        entities.update(paper["entities"])
    return {"range": span, "counts": counts, "foundations": [{"work": item["work"], "title": item["title"]}
                                                             for item in cited["foundations"]],
            "themes": [{"label": theme["label"], "entities": sorted(members[theme["community"]])[:20]} for theme in themes],
            "institutions": [item["institution"] for item in collaborators["institutions"]],
            "entities": [name for name, _ in sorted(entities.items(), key=lambda item: (-item[1], item[0]))[:20]]}


def changes(current: dict, themes: list[dict], members: dict, prior: dict | None) -> dict | None:
    if not prior or not prior.get("snapshot"):
        return None
    before = prior["snapshot"]
    old = [set(theme["entities"]) for theme in before.get("themes") or []]
    now = [members[theme["community"]] for theme in themes]
    share = lambda c: round(c["led"] / (c["led"] + c["participated"]), 2) if c.get("led", 0) + c.get("participated", 0) else None
    return {
        "previous_range": before.get("range"), "previous_created_at": prior.get("created_at"),
        "counts": {key: {"before": before["counts"].get(key, 0), "now": value} for key, value in current["counts"].items()},
        "led_share": {"before": share(before["counts"]), "now": share(current["counts"])},
        "new_themes": [theme for theme, found in zip(themes, now) if all(_jaccard(found, set(o)) < CONTINUES for o in old)],
        "ended_themes": [{"label": theme["label"], "entities": theme["entities"][:6]} for theme, found in zip(before.get("themes") or [], old)
                         if all(_jaccard(found, other) < CONTINUES for other in now)],
        "new_institutions": [name for name in current["institutions"] if name not in set(before.get("institutions") or [])],
        # Reports from before the citations section saved no foundations to compare with.
        "new_foundations": [item for item in current["foundations"] if item["work"] not in
                            {known["work"] for known in before["foundations"]}][:8] if "foundations" in before else None,
        "new_entities": [name for name in current["entities"] if name not in set(before.get("entities") or [])][:12]}


def _lists(value):
    if isinstance(value, list):
        yield value
        items = value
    elif isinstance(value, dict):
        items = value.values()
    else:
        return
    for item in items:
        yield from _lists(item)


def _bound(value, budget: int):
    """Ranked lists lose their tail until the section fits its token budget."""
    while estimate_tokens(json.dumps(value, ensure_ascii=False)) > budget:
        longest = max(_lists(value), key=len, default=None)
        if not longest or len(longest) < 2:
            break
        del longest[max(1, len(longest) // 2):]
    return value


def references(value, titles: dict) -> dict:
    """Every id the signals mention, by evidence type, with its label."""
    found = {kind: {} for kind in EVIDENCE}
    keys = {key: kind for kind, names in EVIDENCE.items() for key in names}

    def walk(item):
        if isinstance(item, dict):
            for key, child in item.items():
                kind = keys.get(key)
                for identity in ([child] if isinstance(child, str) else child if isinstance(child, list) else []):
                    if kind and isinstance(identity, str) and identity:
                        label = (titles.get(identity, "") if kind == "share" else
                                 item.get("label") or identity if kind == "community" else
                                 item.get("name") or identity if kind == "member" else
                                 item.get("title") or identity if kind == "work" else identity)
                        found[kind].setdefault(identity, label)
                walk(child)
        elif isinstance(item, list):
            for child in item:
                walk(child)
    walk(value)
    return found


def applicable(counts: dict, selection: dict, prior: dict | None) -> list[str]:
    """Sections the selection can answer; led beside participated needs both roles selectable."""
    shared = counts["total"] - counts["outputs"]
    return [name for name, ready in (
        ("trajectory", counts["total"] > 0), ("progress", counts["outputs"] > 0), ("citations", counts["outputs"] > 0),
        ("led_vs_participated", counts["outputs"] > 0 and not selection["role"]),
        ("collaboration", counts["outputs"] > 0), ("reading_vs_publishing", counts["outputs"] > 0 and shared > 0),
        ("member_topics", shared > 0), ("changes", counts["total"] > 0 and prior is not None)) if ready]


def evidence_pack(db, user_id: str, group_id: str, selection: dict, prior: dict | None = None) -> dict:
    groups.require_member(db, user_id, group_id)
    papers, start, graph = selected(db, user_id, group_id, selection, graph=True)
    outputs = [p for p in papers if p["output"]]
    shared = [p for p in papers if not p["output"]]
    window_outputs = [p for p in outputs if p["at"] >= start]
    window_shared = [p for p in shared if p["at"] >= start]
    terms = groups._keyword_terms(groups.group_settings(db, group_id)["affiliation_keywords"])
    output_themes, output_members = _themes(window_outputs, graph, "out:", 12)
    roster = groups.group_author_roster(db, group_id) if any(p["members"] for p in outputs) else ()
    partners = collaboration(window_outputs, outputs, terms, roster=roster)
    cited = citations(window_outputs, outputs, shared)
    total = {**counts(papers, start), "graph_papers": sum(bool(p["entities"]) for p in [*window_outputs, *window_shared])}
    current = snapshot(selection["range"], total, output_themes, output_members, partners, window_outputs, cited)
    names = applicable(total, selection, prior)
    subject = window_outputs or window_shared
    builders = {
        "trajectory": lambda: {"subject": "group_papers" if window_outputs else "shared_papers",
                               **trajectory(subject, graph), "group_paper_themes": output_themes},
        "progress": lambda: progress(window_outputs, partners),
        "citations": lambda: cited,
        "led_vs_participated": lambda: led_vs_participated(window_outputs, outputs, graph, start),
        "collaboration": lambda: partners,
        "reading_vs_publishing": lambda: reading_vs_publishing(window_shared, window_outputs, graph),
        "member_topics": lambda: member_topics(window_shared, shared, output_members,
                                               groups.user_names(db, {p["sharer"] for p in window_shared})),
        "changes": lambda: changes(current, output_themes, output_members, prior),
    }
    sections = {name: _bound(builders[name](), TRAJECTORY_TOKENS if name == "trajectory" else SECTION_TOKENS)
                if name in names else None for name in SECTIONS}
    titles = {p["id"]: p["title"] for p in papers}
    return {"conditions": selection, "range": selection["range"], "counts": total, "applicable": names,
            "sections": sections, "snapshot": current, "refs": references(sections, titles),
            "papers": {p["id"]: {"title": p["title"], "when": p["when"], "kind": "output" if p["output"] else "shared",
                                 **({"role": p["role"]} if p["role"] else {})} for p in papers}}


def empty(pack: dict, name: str) -> bool:
    signals = pack["sections"].get(name)
    if name not in pack["applicable"] or signals is None:
        return True
    if name == "reading_vs_publishing":
        return not (signals["shared_graph_papers"] and signals["output_graph_papers"])
    if name == "citations":
        return not signals["coverage"]["with_references"]
    return name == "trajectory" and not any(period["themes"] for period in signals.get("periods", []))


# ---------------------------------------------------------------- model

def skill() -> dict[str, str]:
    text = (Path(__file__).with_name("skills") / "group_analysis.md").read_text(encoding="utf-8")
    sections = {}
    for part in re.split(r"^## ", text, flags=re.M)[1:]:
        name, _, body = part.partition("\n")
        sections[name.strip()] = body.strip()
    return sections


def prompt(name: str, language: str) -> str:
    sections = skill()
    return (sections["model"] + "\n\n" + sections[name]).replace("{target_language}", language)


def payload(pack: dict, name: str) -> str:
    signals = pack["sections"][name]
    used = references(signals, {})["share"]
    papers = {identity: pack["papers"][identity] for identity in used if identity in pack["papers"]}
    if name == "reading_vs_publishing":
        papers = {identity: {key: value for key, value in paper.items() if key != "when"} for identity, paper in papers.items()}
    return json.dumps({"section": name, "range": pack["range"], "counts": pack["counts"], "signals": signals,
                       "papers": papers},
                      ensure_ascii=False)


def estimate(model_id: str | None, inputs: list[int]) -> dict:
    """Section inputs plus the expected answers and a synthesis call, priced at the model's published rate."""
    from open_webui.utils.model_prices import published_price

    if not inputs:
        return {"available": False, "calls": 0}
    prompt_tokens = sum(inputs) + estimate_tokens(prompt("synthesis", "zh-CN")) + SECTION_OUTPUT * len(inputs)
    output_tokens = SECTION_OUTPUT * len(inputs) + SYNTHESIS_OUTPUT
    price = published_price(model_id) if model_id else {}
    base = {"calls": len(inputs) + 1, "input_tokens": prompt_tokens, "output_tokens": output_tokens}
    if price.get("mode") != "tokens":
        return {**base, "available": False}
    total = (prompt_tokens * price["input"] + output_tokens * price["output"]) / 1_000_000
    # A repair retry or reasoning tokens can raise the bill; the guide warns on the upper bound too.
    return {**base, "available": True, "total": round(total, 6), "low": round(total * 0.8, 6), "high": round(total * 1.5, 6)}


def pack_estimate(pack: dict, model_id: str | None) -> dict:
    return estimate(model_id, [estimate_tokens(prompt(name, "zh-CN")) + estimate_tokens(payload(pack, name))
                               for name in SECTIONS if not empty(pack, name)])


def preview(db, user_id: str, group_id: str, selection: dict, model_id: str | None) -> dict:
    """The live count of the condition panel and a rough price; the start call prices the real signals."""
    papers, start, _ = selected(db, user_id, group_id, selection)
    total = counts(papers, start)
    names = applicable(total, selection, previous(db, group_id, selection))
    rough = min(SECTION_TOKENS, 400 + 60 * total["total"]) + 300
    return {"counts": total, "sections": names, "model_id": model_id,
            "estimate": estimate(model_id, [rough + estimate_tokens(prompt(name, "zh-CN")) for name in names])}


def balance(user_id: str) -> float | None:
    from open_webui.models.credits import Credits

    credit = Credits.get_credit_by_user_id(user_id=user_id)
    try:
        return float(credit.credit) if credit is not None else 0.0
    except (TypeError, ValueError):
        return None


def over_budget(cost: dict, credit: float | None) -> bool:
    return bool(cost.get("available")) and credit is not None and credit < cost["high"]


def findings(value, refs: dict, *, limit: int = 8, extra: tuple[str, ...] = ()) -> list[dict]:
    """Findings whose evidence ids exist in the signals; anything uncited is dropped."""
    result = []
    for item in value if isinstance(value, list) else []:
        if not isinstance(item, dict):
            continue
        text = " ".join(str(item.get("text") or "").split())[:1200]
        evidence, seen = [], set()
        for ref in item.get("evidence") if isinstance(item.get("evidence"), list) else []:
            kind, identity = (ref.get("type"), str(ref.get("id") or "")) if isinstance(ref, dict) else (None, "")
            if identity in refs.get(kind, {}) and (kind, identity) not in seen:
                seen.add((kind, identity))
                evidence.append({"type": kind, "id": identity, "label": refs[kind][identity]})
        if text and evidence:
            result.append({**{key: str(item[key]) for key in extra if key in item}, "text": text, "evidence": evidence[:8]})
    return result[:limit]


def section_result(name: str, value: dict, refs: dict) -> dict:
    result = {"key": name, "findings": findings(value.get("findings"), refs)}
    if name == "trajectory":
        result["periods"] = findings(value.get("periods"), refs, limit=MAX_PERIODS, extra=("period",))
    if name == "member_topics":
        result["members"] = [item for item in findings(value.get("members"), refs, limit=MAX_MEMBERS, extra=("member",))
                             if item.get("member") in refs["member"]]
    result["insufficient_data"] = not result["findings"] and bool(value.get("insufficient_data", True))
    return result


def error_code(error: BaseException) -> str:
    if isinstance(error, HTTPException):
        from open_webui.utils.credit.utils import DEFAULT_NO_CREDIT_MESSAGE_EN, DEFAULT_NO_CREDIT_MESSAGE_ZH
        if error.detail in {DEFAULT_NO_CREDIT_MESSAGE_ZH, DEFAULT_NO_CREDIT_MESSAGE_EN}:
            return "insufficient_credit"
    if isinstance(error, asyncio.TimeoutError):
        return "model_timeout"
    if isinstance(error, ValueError) and str(error).replace("_", "").isalnum():
        return str(error)
    return "group_analysis_failed"


async def run(request, payer, group_id: str, analysis_id: str, pack: dict, *, model_id: str, language: str,
              reasoning_effort: str | None = None) -> None:
    """One call per section with signals (bounded parallel, as the guide's parallel mode), then a synthesis."""
    provider = openwebui_complete(request, payer, job_id=f"group-analysis:{analysis_id}", purpose="group_analysis",
                                  reasoning_effort=reasoning_effort)
    usage, spent = {}, [0.0]
    titles = {identity: paper["title"] for identity, paper in pack["papers"].items()}

    async def complete(system, content):
        try:
            receipt = await provider(model_id, system, content)
        except OutputTruncated as error:
            add_receipt(usage, {"usage": error.usage})
            spent[0] += cost_of({"usage": error.usage})  # a cut-off answer is still billed
            raise
        add_receipt(usage, receipt)
        spent[0] += cost_of(receipt)
        return receipt

    async def ask(system, content) -> dict:
        try:
            return json_response((await complete(system, content))["text"])
        except ValueError as error:
            if str(error) != "invalid_model_result":
                raise
        return json_response((await complete(system + "\n\n" + skill()["repair"], content))["text"])

    slots = asyncio.Semaphore(SECTION_CONCURRENCY)

    async def section(name):
        if name not in pack["applicable"]:
            return {"key": name, "findings": [], "skipped": True}
        if empty(pack, name):
            return {"key": name, "findings": [], "insufficient_data": True}
        async with slots:
            try:
                refs = references(pack["sections"][name], titles)
                return section_result(name, await ask(prompt(name, language), payload(pack, name)), refs)
            except Exception as error:  # one failed section keeps the others; its code is shown
                return {"key": name, "findings": [], "error": error_code(error)}

    report, error = {}, None
    try:
        parts = await asyncio.gather(*(section(name) for name in SECTIONS))
        report = {"language": language, "title": "", "summary": "",
                  "sections": [part for part in parts if part["key"] != "changes"],
                  "changes_since_previous": next(part for part in parts if part["key"] == "changes"),
                  "position": {"strengths": [], "gaps": []}, "recommendations": []}
        failures = [part["error"] for part in parts if part.get("error")]
        if "insufficient_credit" in failures or (failures and len(failures) == sum(not empty(pack, name) for name in SECTIONS)):
            error = "insufficient_credit" if "insufficient_credit" in failures else failures[0]
        else:
            digest = {part["key"]: {key: part.get(key) for key in ("findings", "periods", "members", "insufficient_data")
                                    if part.get(key) is not None} for part in parts}
            value = await ask(prompt("synthesis", language), json.dumps(
                {"range": pack["range"], "counts": pack["counts"], "sections": digest}, ensure_ascii=False))
            refs = {kind: {} for kind in EVIDENCE}
            for part in parts:
                for finding in [*part.get("findings", []), *part.get("periods", []), *part.get("members", [])]:
                    for evidence in finding["evidence"]:
                        refs[evidence["type"]][evidence["id"]] = evidence["label"]
            report.update(title=" ".join(str(value.get("title") or "").split())[:160],
                          summary=str(value.get("summary") or "").strip()[:2000],
                          position={key: findings(value.get(key), refs, limit=4) for key in ("strengths", "gaps")},
                          recommendations=[{key: entry for key, entry in item.items() if key != "horizon" or entry in HORIZONS}
                                           for item in findings(value.get("recommendations"), refs, limit=6,
                                                                extra=("horizon",))])
    except asyncio.CancelledError:
        await asyncio.to_thread(_finish, group_id, analysis_id, {"status": "failed", "error": "interrupted",
                                "finished_at": int(time.time()), "cost": round(spent[0], 6)})
        raise
    except Exception as failure:
        error = error_code(failure)
    trajectory_signals = pack["sections"]["trajectory"] or {}
    cited_signals = pack["sections"]["citations"] or {}
    signals = {"trajectory": {key: trajectory_signals.get(key) for key in ("subject", "periods", "transitions")},
               "progress": pack["sections"]["progress"],
               "citations": {key: cited_signals.get(key) for key in ("coverage", "periods", "foundations", "lineage")},
               **{key: (pack["sections"]["led_vs_participated"] or {}).get(key) for key in ("participated_to_led", "led_to_participated")},
               "members": [{key: item[key] for key in ("member", "name", "shared", "entities", "distinctive")}
                           for item in (pack["sections"]["member_topics"] or {}).get("members", [])]}
    signals["papers"] = {identity: pack["papers"][identity] for identity in references(signals, {})["share"]
                         if identity in pack["papers"]}
    await asyncio.to_thread(_finish, group_id, analysis_id, {
        "status": "failed" if error else "done", "finished_at": int(time.time()), "cost": round(spent[0], 6),
        "tokens": int(usage.get("total_tokens", 0)), "usage": usage, "report": report, "signals": signals,
        **({"error": error} if error else {"snapshot": pack["snapshot"]})})
