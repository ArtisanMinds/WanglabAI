"""Explore saved Library evidence and bibliographic links without model calls."""
from __future__ import annotations

import hashlib
from collections import Counter, defaultdict
from itertools import combinations
from types import SimpleNamespace
from urllib.parse import quote

import networkx as nx
from fastapi import HTTPException
from sqlalchemy import JSON, case, column, func, literal_column, select, true, type_coerce
from sqlalchemy.dialects.postgresql import JSONB, aggregate_order_by
from open_webui.models.library import LibraryArtifact, LibraryBlock, LibraryDocument, LibraryGroupShare, LibraryPaper
from open_webui.utils.library import service, semantic
from open_webui.utils.library.bibliography import clean_doi
from open_webui.utils.library.graph_index import MAX_ALIASES, is_locator
from open_webui.utils.library.institution_names import institution_localities
from open_webui.utils.user_memory.text import normalize_term

MAX_PAPERS, MAX_NODES, MAX_EDGES = 100, 800, 1500  # nodes and edges per view
NODE_VIEWS = (("knowledge",), ("paper", "author", "institution"))
EDGE_VIEWS = (("knowledge",), ("authorship", "affiliation"), ("citation",), ("co_citation",))
# A merged relation keeps a few quotes; the reader opens the rest from the papers.
MAX_EDGE_EVIDENCE, MAX_NODE_EVIDENCE, MAX_QUOTE = 6, 3, 300
MAX_COMMUNITIES, MAX_COMMUNITY_ENTITIES = 40, 12
REFERENCE_FIELDS = ("doi", "title", "year", "page_index")  # what the map and group analysis read
PROOF_KEYS = ("source_id", "paper_id", "share_id", "title", "page", "viewer_url")


def citation(block, label=None):
    paper_id, block_id = block["paper_id"], block.get("block_id") or block["id"]
    return {"source_id": f"library:{paper_id}:{block_id}", "block_id": block_id,
            "paper_id": paper_id, "title": block.get("title", ""), "page_index": block["page_index"],
            "page": block["page_index"] + 1, "bbox": block.get("bbox"), "text": block["text"],
            "viewer_url": f"/library/papers/{quote(paper_id, safe='')}?page={block['page_index'] + 1}",
            **({"label": label} if label else {})}


# A citation shows these columns; the block's layout metadata stays in the database.
BLOCK_COLUMNS = (LibraryBlock.id, LibraryBlock.document_id, LibraryBlock.user_id, LibraryBlock.parse_version,
                 LibraryBlock.page_index, LibraryBlock.bbox, LibraryBlock.text)


def _block_citation(block, paper_id, title):
    return citation({"id": block.id, "paper_id": paper_id, "page_index": block.page_index, "bbox": block.bbox,
                     "text": block.text, "title": title})


def _proof(source, text):
    """The map shows a passage link and a bounded quote, never the block's full text or box."""
    return {**{key: source[key] for key in PROOF_KEYS if key in source}, "quote": str(text or "")[:MAX_QUOTE]}


def _public_graph(graph, paper_id, sources):
    nodes, edges = [], []
    normalized = {}

    def quoted(block_id, quote):
        if block_id not in normalized:
            normalized[block_id] = normalize_term(sources[block_id]["text"])
        return normalize_term(quote) in normalized[block_id]

    for entity in graph.get("entities", []):
        proofs = [sources[bid] for bid in entity.get("block_ids", []) if bid in sources]
        if proofs:
            nodes.append({**entity, "paper_id": paper_id,
                          "source_ids": [proof["source_id"] for proof in proofs]})
    allowed = {node["id"] for node in nodes}
    for relation in graph.get("relations", []):
        proofs = [{**sources[item["block_id"]], "quote": item["quote"]}
                  for item in relation.get("evidence", []) if item.get("block_id") in sources and str(item.get("quote", "")).strip()
                  and quoted(item["block_id"], item.get("quote", ""))]
        if proofs and relation.get("source") in allowed and relation.get("target") in allowed:
            edges.append({**relation, "evidence": proofs})
    return {"entities": nodes, "relations": edges}


def graph_evidence(db, user_id, paper_ids, *, selected=None, include_sources=False):
    graphs = {"entities": [], "relations": []}
    sources_by_id, indexed_papers = {}, []
    if not paper_ids:
        return {**graphs, "status": "not_indexed", **({"sources": {}, "indexed_papers": []} if include_sources else {})}
    # Batch current versions and blocks so many papers do not cause N+1 queries.
    papers = db.query(LibraryPaper.id, LibraryPaper.title, LibraryPaper.document_id).join(LibraryDocument,
        LibraryDocument.id == LibraryPaper.document_id).filter(
        LibraryPaper.id.in_(paper_ids), LibraryPaper.user_id == user_id,
        LibraryPaper.deleted_at.is_(None), LibraryDocument.user_id == user_id).all()
    versions = {paper.id: paper for paper in papers}
    latest = db.query(LibraryArtifact.id.label("id"), func.row_number().over(
        partition_by=LibraryArtifact.paper_id,
        order_by=(LibraryArtifact.created_at.desc(), LibraryArtifact.id.desc())).label("position")).join(
        LibraryDocument, LibraryDocument.id == LibraryArtifact.document_id).filter(
        LibraryArtifact.user_id == user_id, LibraryDocument.user_id == user_id,
        LibraryArtifact.paper_id.in_(list(versions)), LibraryArtifact.kind == "graph",
        LibraryArtifact.source_version == LibraryDocument.sha256 + ":" + LibraryDocument.parse_version).subquery()
    artifacts = db.query(LibraryArtifact).join(latest, latest.c.id == LibraryArtifact.id).filter(
        latest.c.position == 1).all()
    ids = _evidence_block_ids(artifact.data for artifact in artifacts)
    if selected is not None:
        ids.intersection_update(selected)
    blocks = defaultdict(list)
    for block in db.query(*BLOCK_COLUMNS).join(LibraryDocument, LibraryDocument.id == LibraryBlock.document_id).filter(
            LibraryBlock.id.in_(ids), LibraryBlock.user_id == user_id, LibraryDocument.user_id == user_id,
            LibraryBlock.parse_version == LibraryDocument.parse_version) if ids else ():
        blocks[block.document_id].append(block)
    for artifact in artifacts:
        paper = versions[artifact.paper_id]
        graph = artifact.data or {}
        if artifact.document_id != paper.document_id or not _saved_graph(graph):
            continue
        indexed_papers.append(paper.id)
        sources = {block.id: _block_citation(block, paper.id, paper.title) for block in blocks[paper.document_id]}
        public = _public_graph(graph, paper.id, sources)
        graphs["entities"].extend(public["entities"])
        graphs["relations"].extend(public["relations"])
        sources_by_id.update((source["source_id"], source) for source in sources.values())
    return {**graphs, "status": ("ready" if graphs["entities"] else "no_results" if indexed_papers else "not_indexed"),
            **({"sources": sources_by_id, "indexed_papers": indexed_papers} if include_sources else {})}


def _saved_graph(graph):
    return isinstance(graph.get("entities"), list) and isinstance(graph.get("relations"), list)


def _evidence_block_ids(graphs):
    ids = set()
    for data in graphs:
        data = data or {}
        ids.update(bid for entity in data.get("entities", []) for bid in entity.get("block_ids", []))
        ids.update(proof["block_id"] for relation in data.get("relations", [])
                   for proof in relation.get("evidence", []) if proof.get("block_id"))
    return ids


def _personal_papers(db, user_id, *, paper_ids, query, folder_id, tags, favorite, article_type=None):
    """Use catalog scope; explicit IDs may also be authorized shared copies."""
    if paper_ids:
        selection = db.query(LibraryPaper).filter(LibraryPaper.id.in_(paper_ids),
            LibraryPaper.user_id == user_id, LibraryPaper.deleted_at.is_(None))
        if selection.count() != len(set(paper_ids)):
            raise HTTPException(404, "Paper not found")
        if folder_id or tags or favorite is not None or query:
            selection = service.paper_query(db, user_id, query=query, folder_id=folder_id,
                tags=tags, favorite=favorite).filter(LibraryPaper.id.in_(paper_ids))
    else:
        selection = service.paper_query(db, user_id, query=query, folder_id=folder_id,
            tags=tags, favorite=favorite)
    if article_type:
        selection = selection.filter(LibraryPaper.metadata_json["bib"]["article_type"].as_string() == article_type)
    return selection, selection.order_by(LibraryPaper.updated_at.desc(), LibraryPaper.id).limit(MAX_PAPERS)


def _personal_scope(db, user_id, *, paper_ids, query, folder_id, tags, favorite, include_semantic_index, article_type=None):
    selection, chosen = _personal_papers(db, user_id, paper_ids=paper_ids, query=query, folder_id=folder_id,
                                       tags=tags, favorite=favorite, article_type=article_type)
    total = selection.count()
    papers = chosen.with_entities(LibraryPaper.id, LibraryPaper.title, LibraryPaper.metadata_json).all()
    ids = [p.id for p in papers]
    works = [{"id": p.id, "title": p.title, "bib": (p.metadata_json or {}).get("bib") or {},
              "url": f"/library/papers/{quote(p.id, safe='')}"} for p in papers]
    saved = graph_evidence(db, user_id, ids, include_sources=True)
    # Guide references live in an owner/revision-scoped artifact, separately from publisher metadata.
    latest_references = db.query(LibraryArtifact.id.label("id"), func.row_number().over(
        partition_by=LibraryArtifact.paper_id,
        order_by=(LibraryArtifact.created_at.desc(), LibraryArtifact.id.desc())).label("position")).join(
        LibraryDocument, LibraryDocument.id == LibraryArtifact.document_id).join(
        LibraryPaper, LibraryPaper.id == LibraryArtifact.paper_id).filter(
        LibraryArtifact.user_id == user_id, LibraryDocument.user_id == user_id,
        LibraryPaper.user_id == user_id, LibraryPaper.document_id == LibraryArtifact.document_id,
        LibraryArtifact.paper_id.in_(ids), LibraryArtifact.kind == "references",
        LibraryArtifact.source_version == LibraryDocument.sha256 + ":" + LibraryDocument.parse_version).subquery()
    references = {paper_id: (data or {}).get("items", [])
                  for paper_id, data in db.query(LibraryArtifact.paper_id, LibraryArtifact.data).join(latest_references,
                      latest_references.c.id == LibraryArtifact.id).filter(latest_references.c.position == 1)}
    indexed = semantic.readiness(db, user_id, paper_ids=ids) if include_semantic_index else None
    return total, works, saved, references, indexed


def _slim_references(db, value):
    """A published references entry with only the fields the map reads from each reference.

    The database builds it, so the abstracts and printed text beside them, most of the
    snapshot, never reach the application.
    """
    if db.get_bind().dialect.name == "sqlite":
        entry = func.json_each(value, "$.data.items").table_valued("value", "type", "key").alias("entry")
        fields = [part for key in REFERENCE_FIELDS for part in (key, func.json_extract(entry.c.value, f"$.{key}"))]
        listed = select(func.json_group_array(func.json_object(*fields))).where(entry.c.type == "object")
        return func.json_object("kind", "references", "source_version", func.json_extract(value, "$.source_version"),
                                "data", func.json_object("items", func.json(listed.scalar_subquery())))
    entry = func.jsonb_array_elements(value["data"]["items"]).table_valued(
        column("value", JSONB), with_ordinality="position").render_derived(name="entry")
    fields = [part for key in REFERENCE_FIELDS for part in (key, entry.c.value[key])]
    listed = select(func.coalesce(func.jsonb_agg(aggregate_order_by(func.jsonb_build_object(*fields), entry.c.position)),
                                  literal_column("'[]'::jsonb"))).where(func.jsonb_typeof(entry.c.value) == "object")
    return func.jsonb_build_object("kind", "references", "source_version", value["source_version"],
                                   "data", func.jsonb_build_object("items", listed.scalar_subquery()))


def _published_items(db, share_ids, kinds=("graph", "references")):
    """Graph and reference entries of each publication; its translations stay in the database."""
    from open_webui.utils.library.groups import published_artifact_values

    items = published_artifact_values(db)
    kind = items.c.value["kind"].as_string()
    entry = (type_coerce(case((kind == "references", _slim_references(db, items.c.value)), else_=items.c.value), JSON)
             if "references" in kinds else items.c.value)
    found = defaultdict(list)
    for share_id, item in db.query(LibraryGroupShare.id, entry).join(items, true()).filter(
            LibraryGroupShare.id.in_(share_ids), kind.in_(kinds)):
        found[share_id].append(item)
    return found


def _group_shares(db, user_id, group_id, *, share_ids, query, tags, author, sharer, days, collection, role,
                  settle_tags=True, article_type=None):
    from open_webui.utils.library import groups

    groups.require_member(db, user_id, group_id)
    if tags and settle_tags:
        groups.settle_finished(db, group_id)
    rows = groups.filter_shares(db, db.query(LibraryGroupShare).filter_by(group_id=group_id, revoked_at=None),
                                group_id, author=author, sharer=sharer, days=days, collection=collection, role=role, tags=tags,
                                article_type=article_type)
    if share_ids:
        rows = rows.filter(LibraryGroupShare.id.in_(share_ids))
    if query and query.strip():
        escaped = query.strip().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        rows = rows.filter(LibraryGroupShare.title.ilike(f"%{escaped}%", escape="\\") |
                           LibraryGroupShare.note.ilike(f"%{escaped}%", escape="\\"))
    return rows.order_by(LibraryGroupShare.created_at.desc(), LibraryGroupShare.id)


def _group_sources(db, chosen):
    data = LibraryGroupShare.data
    # Only the publication keys the map reads.
    fields = ("bib", "parse_version", "published_complete", "role", "member_authors")
    loaded = {row[0]: row for row in db.query(LibraryGroupShare.id, LibraryGroupShare.title,
              LibraryGroupShare.document_id, *(data[key] for key in fields)).filter(
              LibraryGroupShare.id.in_(chosen))} if chosen else {}
    shares = [SimpleNamespace(id=row[0], title=row[1], document_id=row[2],
                              data={key: value for key, value in zip(fields, row[3:]) if value is not None})
              for row in (loaded[identity] for identity in chosen)]
    # The revision columns only: a document's parse metadata is large and the map never reads it.
    documents = {row.id: row for row in db.query(LibraryDocument.id, LibraryDocument.user_id, LibraryDocument.sha256,
        LibraryDocument.parse_version).filter(LibraryDocument.id.in_({share.document_id for share in shares}))}
    return [(share, _published_revision(share, documents.get(share.document_id))) for share in shares]


def _group_scope(db, user_id, group_id, *, share_ids, query, tags, author, sharer, days, collection="shared", role=None,
                 published_only=False, include_semantic_index=True, include_references=False, article_type=None):
    """Read the active shares and their frozen evidence. Work identifiers are share IDs."""
    from open_webui.utils.library import groups

    rows = _group_shares(db, user_id, group_id, share_ids=share_ids, query=query, tags=tags, author=author,
                         sharer=sharer, days=days, collection=collection, role=role, article_type=article_type)
    total = rows.count()
    chosen = [identity for identity, in rows.with_entities(LibraryGroupShare.id).limit(MAX_PAPERS)]
    if chosen and not published_only:
        groups._settle_legacy_guides(db, group_id, chosen)
        groups.settle_publications(db, group_id, chosen)
    include_references = include_references or not published_only
    kinds = ("graph", "references") if include_references else ("graph",)
    items = _published_items(db, chosen, kinds) if chosen else {}
    works, published, references, revisions = [], [], {}, []
    for share, source in _group_sources(db, chosen):
        works.append({"id": share.id, "share_id": share.id, "title": share.title, "url": "",
                      "member_authors": share.data.get("member_authors") or [],
                      "bib": groups.share_bibliography(share), **({"role": share.data["role"]} if "role" in share.data else {})})
        if source is None or not source.parse_version:
            continue
        revisions.append(source)
        version = f"{source.sha256}:{source.parse_version}"
        # The publication cache only: reading it never refreshes from the sharer's current library.
        artifacts = {}
        for item in items.get(share.id, []):
            if item.get("source_version") == version:
                artifacts.setdefault(item.get("kind"), item.get("data") or {})
        if include_references:
            references[share.id] = list((artifacts.get("references") or {}).get("items") or [])
        graph = artifacts.get("graph") or {}
        if (graph.get("user_id") == source.user_id and graph.get("document_id") == source.id
                and graph.get("parse_version") == source.parse_version and _saved_graph(graph)):
            published.append((share, source, graph))
    ids = _evidence_block_ids(graph for _, _, graph in published)
    blocks = defaultdict(list)
    for block in db.query(*BLOCK_COLUMNS).filter(LibraryBlock.id.in_(ids)) if ids else ():
        blocks[(block.document_id, block.user_id, block.parse_version)].append(block)
    saved = {"entities": [], "relations": [], "sources": {}, "indexed_papers": [share.id for share, _, _ in published]}
    for share, source, graph in published:
        sources = {}
        for block in blocks[(source.id, source.user_id, source.parse_version)]:
            sources[block.id] = {**_block_citation(block, share.id, share.title), "share_id": share.id, "viewer_url": ""}
        public = _public_graph(graph, share.id, sources)
        saved["entities"].extend(public["entities"])
        saved["relations"].extend(public["relations"])
        saved["sources"].update((proof["source_id"], proof) for proof in sources.values())
    indexed = _published_readiness(db, revisions) if include_semantic_index else None
    return total, works, saved, references, indexed


def _published_revision(share, document):
    """The revision `groups._published_source` reads: a complete publication keeps the parse
    version it froze, which its `published_parse` snapshot repeats."""
    if document is None:
        return None
    frozen = share.data.get("parse_version") if share.data.get("published_complete") else None
    return SimpleNamespace(id=document.id, user_id=document.user_id, sha256=document.sha256,
                           parse_version=frozen or document.parse_version)


def _published_readiness(db, sources):
    """Semantic coverage of the published extraction, counted on the sharers' published revision."""
    counts = semantic.validated_document_counts(db, sources).values()
    indexed = sum(count for count, _ in counts)
    total = sum(count for _, count in counts)
    state = "ready" if total and indexed >= total else "partial" if indexed else "not_indexed"
    return {"status": state if semantic.configured() else "unavailable", "indexed_blocks": indexed,
            "total_blocks": total, "source_version": None, "model_id": semantic.EMBED_MODEL,
            "revision": semantic.EMBED_REVISION, "retrieval": "not_used"}


def index_status(db, user_id, *, paper_ids=None, query=None, folder_id=None, tags=None, favorite=None, group_id=None,
                 author=None, sharer=None, days=None, collection="shared", role=None, article_type=None):
    if group_id:
        rows = _group_shares(db, user_id, group_id, share_ids=paper_ids, query=query, tags=tags, author=author,
                             sharer=sharer, days=days, collection=collection, role=role, settle_tags=False, article_type=article_type)
        chosen = [identity for identity, in rows.with_entities(LibraryGroupShare.id).limit(MAX_PAPERS)]
        return _published_readiness(db, [source for _, source in _group_sources(db, chosen)
                                         if source is not None and source.parse_version])
    _, chosen = _personal_papers(db, user_id, paper_ids=paper_ids, query=query, folder_id=folder_id,
                                 tags=tags, favorite=favorite, article_type=article_type)
    return semantic.readiness(db, user_id, paper_ids=[identity for identity, in chosen.with_entities(LibraryPaper.id)])


def _snippet(text, label, width=240):
    """A short window of the source passage around the entity name."""
    text = " ".join(str(text or "").split())
    if len(text) <= width:
        return text
    at = text.casefold().find(str(label).casefold())
    start = max(0, min(at - width // 3, len(text) - width)) if at >= 0 else 0
    return ("…" if start else "") + text[start:start + width].strip() + ("…" if start + width < len(text) else "")


def analyze(db, user_id, *, paper_ids=None, query=None, folder_id=None, tags=None, favorite=None, group_id=None,
            author=None, sharer=None, days=None, collection="shared", role=None, include_semantic_index=True, article_type=None):
    from open_webui.utils.library.groups import affiliation_institutions, group_author_roster, _share_author_identities

    if group_id:
        total, papers, saved, references, indexed = _group_scope(
            db, user_id, group_id, share_ids=paper_ids, query=query, tags=tags, author=author, sharer=sharer, days=days,
            collection=collection, role=role, include_semantic_index=include_semantic_index, article_type=article_type)
    else:
        total, papers, saved, references, indexed = _personal_scope(
            db, user_id, paper_ids=paper_ids, query=query, folder_id=folder_id, tags=tags, favorite=favorite,
            include_semantic_index=include_semantic_index, article_type=article_type)
    ids = [work["id"] for work in papers]
    sources = saved.get("sources") or {}
    nodes, edges = {}, {}

    def node(identity, name, kind, paper_id):
        if identity not in nodes:
            nodes[identity] = {"id": identity, "name": name, "kind": kind, "paper_ids": []}
        if paper_id not in nodes[identity]["paper_ids"]:
            nodes[identity]["paper_ids"].append(paper_id)
        return identity

    def edge(source, target, kind, paper_id, evidence=None, label="", **details):
        """One edge per pair, kind and label; repeated statements raise its weight."""
        if source == target:
            return None
        key = (source, target, kind, normalize_term(label))
        item = edges.get(key)
        if item is None:
            item = edges[key] = {"id": f"edge:{len(edges)}", "source": source, "target": target, "kind": kind,
                                 "paper_ids": [], "evidence": [], **({"label": label} if label else {}), **details}
        if paper_id not in item["paper_ids"]:
            item["paper_ids"].append(paper_id)
        if "weight" not in details:
            item["weight"] = item.get("weight", 0) + 1
        seen = {(proof.get("source_id"), proof.get("quote")) for proof in item["evidence"]}
        for proof in evidence or []:
            if len(item["evidence"]) < MAX_EDGE_EVIDENCE and (proof.get("source_id"), proof.get("quote")) not in seen:
                item["evidence"].append(proof)
        return item

    def stable(value):
        return hashlib.sha256(value.encode()).hexdigest()[:24]

    merged, passages = {}, defaultdict(set)
    for members in _concepts(saved["entities"]):
        # The most frequent spelling; a tie prefers the fuller name over an abbreviation.
        name = min(Counter(label for label, _ in members).items(), key=lambda item: (-item[1], -len(item[0]), item[0]))[0]
        identity = "entity:" + stable(min(normalize_term(label) for label, _ in members))
        spellings = {}
        for label, entity in members:
            merged[entity["id"]] = identity
            node(identity, name, "knowledge", entity["paper_id"])
            for alias in (label, *(entity.get("aliases") or [])):
                if not is_locator(alias):
                    spellings.setdefault(normalize_term(alias), " ".join(alias.split()))
            proofs = nodes[identity].setdefault("evidence", [])
            for source_id in entity.get("source_ids", []):
                passages[source_id].add(identity)
                proof = sources.get(source_id)
                if proof and len(proofs) < MAX_NODE_EVIDENCE:
                    proofs.append(_proof(proof, _snippet(proof["text"], label)))
        nodes[identity]["entity_type"] = Counter(entity.get("type") or "concept"
                                                 for _, entity in members).most_common(1)[0][0]
        spellings.pop(normalize_term(name), None)
        if spellings:
            nodes[identity]["aliases"] = list(spellings.values())[:MAX_ALIASES]
    for relation in saved["relations"]:
        evidence = relation["evidence"]
        source, target = merged.get(relation["source"]), merged.get(relation["target"])
        if source and target:
            edge(source, target, "knowledge", evidence[0]["paper_id"],
                 [_proof(proof, proof.get("quote")) for proof in evidence],
                 label=" ".join(str(relation.get("predicate") or "").split()))
    dois = {}
    paper_dois = {}
    works = {}
    cited_dois = defaultdict(set)
    institution_aliases = defaultdict(dict)
    institution_keys = {}
    paper_affiliations = {paper["id"]: affiliation_institutions(paper["bib"]) for paper in papers}
    roster = group_author_roster(db, group_id) if group_id and any(p.get("member_authors") for p in papers) else ()
    authors = _share_author_identities(papers, roster, paper_affiliations)
    for paper in papers:
        bib = paper["bib"]
        affiliations_by_author, affiliations = paper_affiliations[paper["id"]]
        identity = node(f"paper:{paper['id']}", paper["title"], "paper", paper["id"])
        works[paper["id"]] = {"id": paper["id"], "title": paper["title"], "url": paper["url"],
            **({"share_id": paper["share_id"]} if paper.get("share_id") else {}),
            **({"role": paper["role"]} if paper.get("role") else {}),
            "year": bib.get("year"), "venue": bib.get("venue_short") or bib.get("venue") or "",
            "authors": [], "keywords": bib.get("keywords") or [], "related": []}
        doi = clean_doi(bib.get("doi"))
        if doi:
            dois.setdefault(doi.casefold(), []).append(identity)
            paper_dois[identity] = doi.casefold()
        for index, row in enumerate(affiliations_by_author):
            author = authors.get((paper["id"], index))
            if author is None:
                continue
            author_id = node(author.id, author.name, "author", paper["id"])
            if author.aliases:
                nodes[author_id]["aliases"] = list(author.aliases)
            works[paper["id"]]["authors"].append({"id": author_id, "name": author.name})
            edge(author_id, identity, "authorship", paper["id"])
            institutions = set()
            for raw in row:
                key, label, aliases = affiliations[raw]
                if not key:
                    continue
                identity_key = f"{paper['id']}:{key}" if key.startswith("ambiguous:") else key
                institution = node(f"institution:{stable(identity_key)}", label, "institution", paper["id"])
                institution_keys[institution] = key
                spellings = institution_aliases[institution]
                for alias in aliases:
                    normalized = normalize_term(alias)
                    if normalized and normalized != normalize_term(label):
                        spellings.setdefault(normalized, alias)
                if institution in institutions:
                    continue
                institutions.add(institution)
                edge(author_id, institution, "affiliation", paper["id"])
    for institution, spellings in institution_aliases.items():
        if spellings:
            nodes[institution]["aliases"] = list(spellings.values())
    label_counts = Counter(nodes[n]["name"].casefold() for n in institution_keys)
    homonyms = {n: key for n, key in institution_keys.items() if label_counts[nodes[n]["name"].casefold()] > 1}
    locations = institution_localities(homonyms.values())
    for n, key in homonyms.items():
        if place := locations.get(key):
            nodes[n]["name_detail"] = place
        elif key.startswith("ambiguous:"):
            nodes[n]["name_detail"] = works[nodes[n]["paper_ids"][0]]["title"]
    by_name = defaultdict(list)
    for n in nodes.values():
        if n["kind"] == "author":
            by_name[n["name"].casefold()].append(n)
    namesakes = [group for group in by_name.values() if len(group) > 1]
    if namesakes:
        affiliations = {n["id"]: Counter() for group in namesakes for n in group}
        for link in edges.values():
            if link["kind"] == "affiliation" and link["source"] in affiliations:
                org = nodes[link["target"]]
                label = " · ".join(filter(None, (org["name"], org.get("name_detail"))))
                affiliations[link["source"]][label] += link["weight"]
        for group in namesakes:
            frequency = Counter(label for n in group for label in affiliations[n["id"]])
            for n in group:
                labels = affiliations[n["id"]].most_common()
                n["name_detail"] = next((label for label, _ in labels if frequency[label] == 1),
                                        works[n["paper_ids"][0]]["title"])
    co_citations = defaultdict(list)
    for paper in papers:
        seen = set()
        cited = [("references", item) for item in references.get(paper["id"], [])]
        cited.extend(("bibliography", item) for item in paper["bib"].get("references") or [])
        work = works[paper["id"]]
        for origin, reference in cited:
            doi = clean_doi(reference.get("doi")) if isinstance(reference, dict) else None
            if not doi:
                continue
            doi = doi.casefold()
            cited_dois[paper["id"]].add(doi)
            for target in dois.get(doi, []):
                if target == f"paper:{paper['id']}" or target in seen:
                    continue
                seen.add(target)
                page = reference.get("page_index") if origin == "references" else None
                location = f"?page={page + 1}" if type(page) is int and page >= 0 else ""
                edge(f"paper:{paper['id']}", target, "citation", paper["id"], sources=[{
                    "paper_id": paper["id"], "title": paper["title"], "doi": doi, "origin": origin,
                    "viewer_url": work["url"] + location if work["url"] else "",
                    **({"share_id": work["share_id"]} if work.get("share_id") else {}),
                    **({"page": page + 1} if location else {}),
                }])
        for pair in combinations(sorted(seen), 2):
            # Duplicate library versions of the same DOI do not form a co-citation.
            if paper_dois.get(pair[0]) != paper_dois.get(pair[1]):
                co_citations[pair].append(paper["id"])
    for (first, second), citing in sorted(co_citations.items(), key=lambda item: (-len(item[1]), item[0])):
        edge(first, second, "co_citation", citing[0], weight=len(citing))["paper_ids"] = citing
    # Bibliographic coupling counts distinct cited DOIs, including works outside the selected shelf.
    for index, first in enumerate(ids):
        for second in ids[index + 1:]:
            count = len(cited_dois[first] & cited_dois[second])
            if count:
                works[first]["related"].append({"paper_id": second, "shared_references": count})
                works[second]["related"].append({"paper_id": first, "shared_references": count})
    for work in works.values():
        work["related"].sort(key=lambda item: (-item["shared_references"], item["paper_id"]))
    all_edges = list(edges.values())
    degree = Counter(endpoint for item in all_edges for endpoint in (item["source"], item["target"]))
    all_nodes = list(nodes.values())

    def balanced(items, limit, kinds, rank):
        """Share the cap across views; a dense knowledge graph cannot consume every slot.

        Within a view the best connected items come first, so truncation keeps the backbone.
        """
        buckets = [sorted((item for item in items if item["kind"] == kind), key=rank) for kind in kinds]
        kept, position = [], 0
        while len(kept) < limit:
            available = [bucket[position] for bucket in buckets if position < len(bucket)]
            if not available:
                break
            kept.extend(available[:limit - len(kept)])
            position += 1
        return kept

    # Each view draws only its own kinds, so each view has its own budget: authors and
    # institutions never take the knowledge map's places, and the knowledge map never theirs.
    kept = [item for kinds in NODE_VIEWS for item in balanced(
        all_nodes, MAX_NODES, kinds, lambda item: -degree[item["id"]])]
    if len(kept) < len(all_nodes):
        authors = {item["id"] for item in kept if item["kind"] == "author"}
        institutions = Counter(item["target"] for item in all_edges
                               if item["kind"] == "affiliation" and item["source"] in authors)
        ranked_institutions = iter(sorted((item for item in all_nodes if item["kind"] == "institution"),
            key=lambda item: (-institutions[item["id"]], -degree[item["id"]])))
        kept = [next(ranked_institutions) if item["kind"] == "institution" else item for item in kept]
    allowed = {n["id"] for n in kept}
    linked = [e for e in all_edges if e["source"] in allowed and e["target"] in allowed]
    visible_edges = [item for kinds in EDGE_VIEWS for item in balanced(
        linked, MAX_EDGES, kinds, lambda item: -(item.get("weight") or 1))]
    graph_papers = set(saved["indexed_papers"])
    communities = _communities(nodes, all_edges, passages, degree, allowed, ids)
    return {"nodes": kept, "edges": visible_edges, "communities": communities,
            "papers": [{**work, "graph_ready": work["id"] in graph_papers} for work in works.values()],
            "summary": {"total_papers": total, "shown_papers": len(papers),
                        "graph_papers": len(graph_papers),
                        **({"semantic_index": indexed} if indexed is not None else {}),
                        "total_nodes": len(all_nodes), "total_edges": len(all_edges),
                        "truncated": total > len(papers) or len(all_nodes) > len(kept) or len(all_edges) > len(visible_edges)}}


def _concepts(entities):
    """Group per-document entities into concepts with union-find.

    One normalized name is one concept whatever its type; an alias joins entities of the same
    type only, because a short abbreviation can name different things in different fields.
    """
    entities = sorted(((" ".join(str(entity.get("label") or "").split()), entity) for entity in entities),
                      key=lambda item: (item[1].get("paper_id", ""), item[1]["id"]))
    entities = [(label, entity) for label, entity in entities if label and not is_locator(label)]
    parent = list(range(len(entities)))

    def find(index):
        while parent[index] != index:
            parent[index] = parent[parent[index]]
            index = parent[index]
        return index

    owners = {}
    for index, (label, entity) in enumerate(entities):
        kind, name = entity.get("type") or "concept", normalize_term(label)
        aliases = (normalize_term(alias) for alias in entity.get("aliases") or [] if not is_locator(alias))
        for key in (("name", name), (kind, name), *((kind, alias) for alias in aliases)):
            if key in owners:
                parent[find(index)] = find(owners[key])
            else:
                owners[key] = index
    groups = defaultdict(list)
    for index, item in enumerate(entities):
        groups[find(index)].append(item)
    return list(groups.values())


def _communities(nodes, edges, passages, degree, visible, paper_order):
    """Themes for global questions: Louvain over relations and same-passage mentions, no model call."""
    graph = nx.Graph()
    graph.add_nodes_from(sorted(identity for identity, item in nodes.items() if item["kind"] == "knowledge"))
    links = Counter()
    for item in edges:
        if item["kind"] == "knowledge":
            links[tuple(sorted((item["source"], item["target"])))] += item["weight"]
    for members in passages.values():
        links.update(combinations(sorted(members), 2))
    graph.add_weighted_edges_from((first, second, weight) for (first, second), weight in sorted(links.items()))
    found = [sorted(members) for members in nx.community.louvain_communities(graph, seed=0) if len(members) > 1]
    found.sort(key=lambda members: (-len(members), members[0]))
    order = {paper_id: index for index, paper_id in enumerate(paper_order)}
    result = []
    for number, members in enumerate(found[:MAX_COMMUNITIES]):
        ranked = sorted(members, key=lambda identity: (-degree[identity], nodes[identity]["name"].casefold()))
        for identity in members:
            nodes[identity]["community"] = number
        papers = {paper_id for identity in members for paper_id in nodes[identity]["paper_ids"]}
        result.append({"id": number, "label": nodes[ranked[0]]["name"], "size": len(members),
                       "entities": [identity for identity in ranked if identity in visible][:MAX_COMMUNITY_ENTITIES],
                       "paper_ids": sorted(papers, key=lambda paper_id: order.get(paper_id, len(order)))})
    return result
