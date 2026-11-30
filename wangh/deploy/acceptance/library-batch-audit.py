#!/usr/bin/env python3
"""Audit saved research-group publications in one read-only database snapshot."""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from collections import Counter
from pathlib import Path

import sqlalchemy as sa

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "backend"))

from open_webui.utils.library import guide
from open_webui.utils.library.embedding_profiles import EMBEDDING_PROFILES, validate_vector
from open_webui.utils.library.graph_index import normalize_term
from open_webui.utils.library.storage import get_document_path
from open_webui.utils.library.translation_source import TRANSLATION_WHITESPACE, matches_printed_source, same_language, saved_source

ARTIFACTS = ("materials", "references", "printed_references", "graph", "guide_paper", "translation")


def stage(receipt, missing, unverified, **metrics):
    return {"status": "partial" if missing else "unverified" if unverified else "ready",
            "gaps": missing, "unverified": unverified, "receipt_status": receipt.get("status"), **metrics}


def audit_paper(db, tables, share, profile):
    paper, document, blocks, artifacts, jobs, vectors = tables
    original = db.execute(sa.select(paper.c.user_id, paper.c.document_id, paper.c.metadata_json, document.c.sha256,
        document.c.parse_version).select_from(paper.outerjoin(document, paper.c.document_id == document.c.id)).where(
            paper.c.id == share.paper_id)).one_or_none()
    source = db.execute(sa.select(document).where(document.c.id == share.document_id)).one_or_none()
    result = {"paper_id": share.paper_id, "share_id": share.id, "title": share.title, "source_version": None}
    if source is None or source.sha256 != share.sha256:
        return {**result, "gaps": ["published_document_missing_or_hash_mismatch"], "stages": {}}
    info = share.data or {}
    published = share.published or {}
    frozen = published.get("published_parse") or {}
    parser = (frozen.get("parse_version") or info.get("parse_version")) if info.get("published_complete") else source.parse_version
    if not parser:
        return {**result, "gaps": ["publication_parse_version_unverified"], "stages": {}}
    version = f"{source.sha256}:{parser}"
    live_version = f"{source.sha256}:{source.parse_version}"
    gaps = ["publication_pending"] if not info.get("published_complete") else []
    original_version = f"{original.sha256}:{original.parse_version}" if original and original.parse_version else None
    result.update(source_version=version, document_source_version=live_version,
                  original_source_version=original_version, original_document_id=original.document_id if original else None,
                  document_id=source.id, gaps=gaps)
    page_meta = frozen.get("meta") if info.get("published_complete") else source.meta
    if page_meta is None and parser == source.parse_version:
        page_meta = source.meta
    pages = {item["page_index"]: item for item in (page_meta or {}).get("pages", []) if "page_index" in item}
    count = (frozen.get("page_count") or source.page_count) if info.get("published_complete") else source.page_count
    required_pages = set(range(count or 0))
    block_rows = db.execute(sa.select(blocks.c.id, blocks.c.page_index, blocks.c.kind, blocks.c.text, blocks.c.meta).where(
            blocks.c.document_id == source.id, blocks.c.user_id == source.user_id,
            blocks.c.parse_version == parser)).all()
    by_id = {row.id: row for row in block_rows}
    rows = [item for item in published.get("published_artifacts", []) if item.get("source_version") == version]
    paper_owner = original.user_id if original else share.user_id
    if not info.get("published_complete"):
        # Pending publications may draw on matching artifacts from the original paper.
        rows.extend(dict(row) for row in db.execute(sa.select(artifacts.c.id, artifacts.c.kind,
            artifacts.c.source_version, artifacts.c.data).where(
                artifacts.c.paper_id == share.paper_id, artifacts.c.user_id == paper_owner,
                artifacts.c.document_id == source.id, artifacts.c.source_version == version,
                artifacts.c.kind.in_(ARTIFACTS)).order_by(artifacts.c.created_at.desc(), artifacts.c.id.desc())).mappings())
    outputs = {}
    translation_rows = []
    for row in rows:
        if row["kind"] == "translation":
            translation_rows.append(row["data"] or {})
        else:
            outputs.setdefault(row["kind"], row["data"] or {})
    state = info.get("guide") or {}
    current_state = state if state.get("source_version") == version else {}
    original_state = ((original.metadata_json or {}).get("guide") or {}) if original else {}
    job_results = db.execute(sa.select(jobs.c.id, jobs.c.status, jobs.c.result).where(
        jobs.c.paper_id == share.paper_id, jobs.c.user_id == paper_owner, jobs.c.kind == "guide",
        jobs.c.result["source_version"].as_string() == version).order_by(jobs.c.updated_at.desc())).all()
    settled_job = info.get("settled_guide_job") if info.get("published_complete") else None
    job = next((row for row in job_results if row.id == settled_job and row.status == "completed"), None)
    if job is None:
        job = next((row for row in job_results if row.id == current_state.get("job_id") or
                    row.id == original_state.get("job_id") and (not info.get("published_complete") or
                    current_state.get("created_at") == original_state.get("created_at"))), None)
    result["guide_jobs"] = [{"id": row.id, "status": row.status} for row in job_results]
    stages = result["stages"] = {}

    def receipt(name):
        for value in (current_state, (job.result or {}) if job else {}):
            value = (value.get("pipeline") or {}).get(name, {})
            if value.get("source_version") == version:
                return value
        return {}

    recognized = {index for index, page in pages.items() if page.get("guide") or page.get("extraction") == "vision"}
    covered = required_pages & recognized
    missing_pages = sorted(required_pages - covered)
    failed_pages = sorted(index for index in required_pages if pages.get(index, {}).get("extraction") == "failed")
    stages["recognition"] = stage(receipt("recognition"),
        (["missing_recognition_pages"] if missing_pages and pages else []) +
        (["recognition_blocks_missing"] if covered and not block_rows else []),
        (["page_count_unverified"] if not count else []) + (["page_records_unverified"] if not pages else []),
        page_count=count, recognized_pages=len(covered), missing_pages=[index + 1 for index in missing_pages],
        failed_pages=[index + 1 for index in failed_pages], saved_blocks=len(block_rows))

    record = outputs.get("guide_paper", {})
    bib = {**(record.get("bib") or {}), **(info.get("bib") or {})}
    sections = current_state.get("sections") or record.get("guide") or []
    language = current_state.get("target_language") or record.get("target_language")
    saved_languages = sorted({item["target_language"] for item in translation_rows
                              if item.get("target_language") and not item.get("translation_stale")})
    language_source = "guide" if language else None
    if not language and len(saved_languages) == 1:
        language, = saved_languages
        language_source = "translation_artifacts"
    quality = guide.metadata_stage(bib, sections, language or "", pages=sorted(covered) if pages and count else None)
    metadata_gaps = [name for name in ("missing_fields", "missing_sections", "invalid_section_pages") if quality.get(name)]
    if quality["status"] != "ready" and not metadata_gaps and pages and count:
        metadata_gaps.append("guide_requirements_incomplete")
    stages["metadata"] = stage(receipt("metadata"), metadata_gaps,
        (["guide_language_unverified"] if not language else []) +
        (["guide_page_range_unverified"] if not count or not pages else []), **{
            key: value for key, value in quality.items() if key != "status"})

    materials = outputs.get("materials", {}).get("items", [])
    def locations(items):
        return [{field: item.get(field) for field in ("label", "region_id", "page_index")} for item in items]

    unlocated, unverified_locations = (locations(items) for items in guide.material_locations(materials, required_pages))
    missing_materials = guide.unmatched_material_captions(materials, pages.values(), path=get_document_path(source))
    material_receipt = receipt("materials")
    inventory_confirmed = (material_receipt.get("status") == "ready" or
        bool(count and covered == required_pages and "materials" in outputs
             and material_receipt.get("items") == len(materials) and "missing_materials" in material_receipt))
    stages["materials"] = stage(material_receipt, (["materials_without_crop"] if unlocated else []) +
        (["caption_without_material"] if missing_materials else []),
        (["materials_artifact_unverified"] if "materials" not in outputs else []) +
        (["material_locations_unverified"] if unverified_locations else []) +
        (["material_inventory_unverified"] if not inventory_confirmed else []),
        items=len(materials), unlocated=unlocated, unverified_locations=unverified_locations, missing_materials=missing_materials)

    references = outputs.get("references", {}).get("items", [])
    ref_receipt = receipt("references")
    printed = outputs.get("printed_references", {}).get("items", [])
    numbered = Counter(item["number"] for item in references if type(item.get("number")) is int and item["number"] > 0)
    expected = max(ref_receipt.get("expected_numbered") or 0, max((item["number"] for item in printed
        if type(item.get("number")) is int and 1 <= item["number"] <= 9999), default=0), max(numbered, default=0))
    missing_numbers = sorted((set(range(1, min(expected, 9999) + 1)) - numbered.keys()) | set(ref_receipt.get("missing_numbers", [])))
    duplicates = sorted(number for number, occurrences in numbered.items() if occurrences > 1)
    stages["references"] = stage(ref_receipt,
        (["missing_reference_numbers"] if missing_numbers else []) + (["duplicate_reference_numbers"] if duplicates else []),
        (["references_artifact_unverified"] if "references" not in outputs else []) +
        (["bibliography_coverage_unverified"] if not printed and (ref_receipt.get("coverage_source") not in {"printed", "none", "recognized"}
         or ref_receipt.get("status") != "ready") else []), items=len(references), missing_numbers=missing_numbers,
        duplicate_numbers=duplicates, coverage_source="printed" if printed else ref_receipt.get("coverage_source"),
        missing_abstracts=sum(not item.get("abstract") for item in references))

    source_blocks = [row for row in block_rows if row.kind not in {"reference", "formula"}]
    original_regions = {(row.meta or {}).get("region_id") for row in source_blocks
                        if same_language((row.meta or {}).get("language") or bib.get("language"), language)} - {None}
    text_blocks = {row.id for row in source_blocks
                   if not same_language((row.meta or {}).get("language") or bib.get("language"), language)}
    not_required = bool(source_blocks) and not text_blocks
    translated, mismatched = set(), set()
    printed_pages = {}
    # Compare frozen translations to the original blocks with the reader's current matching rules.
    for item in translation_rows:
        key = item.get("block_id")
        if (key not in text_blocks or not language or item.get("target_language") != language
                or item.get("translation_stale") is True or not (item.get("translation") or "").strip(TRANSLATION_WHITESPACE)):
            continue
        block = by_id[key]
        if saved_source(item) == block.text or matches_printed_source(item, block, source, printed_pages):
            translated.add(key)
        else:
            mismatched.add(key)
    missing_translations = [{"block_id": key, "page_index": by_id[key].page_index,
                             "reason": "source_mismatch" if key in mismatched else "no_saved_translation"}
                            for key in sorted(text_blocks - translated)]
    citation_issues = [{"page_index": index, "region_id": issue.get("region_id"), "status": issue.get("status")}
                       for index in sorted(covered) for issue in (pages[index].get("guide") or {}).get("quality", {}).get("citation_issues", [])
                       if issue.get("region_id") not in original_regions]
    verified_citations = covered and all("citation_issues" in (pages[index].get("guide") or {}).get("quality", {}) for index in covered)
    translation_receipt = receipt("translations")
    citation_checks = not_required or verified_citations or (translation_receipt.get("citation_issues") == 0 and
                                               translation_receipt.get("status") == "ready")
    stages["translations"] = stage(translation_receipt,
        (["missing_translation_blocks"] if language and missing_translations else []) +
        (["translation_citation_issues"] if citation_issues else []),
        (["target_language_unverified"] if not language else []) + (["citation_checks_unverified"] if not citation_checks else []) +
        (["translation_block_inventory_unverified"] if not block_rows else []),
        target_language=language, language_source=language_source, saved_languages=saved_languages,
        not_required=not_required, source_language=bib.get("language"),
        translated_blocks=len(translated), total_blocks=len(text_blocks),
        missing_blocks=missing_translations if language else [], citation_issues=citation_issues)

    graph = outputs.get("graph", {})
    graph_present = isinstance(graph.get("entities"), list) and isinstance(graph.get("relations"), list)
    entities, relations = (graph["entities"], graph["relations"]) if graph_present else ([], [])
    evidence_ids = {block for item in entities for block in item.get("block_ids", [])} | {
        proof.get("block_id") for item in relations for proof in item.get("evidence", [])}
    unresolved = sorted(str(key) for key in evidence_ids - by_id.keys())
    entity_ids = {item.get("id") for item in entities if item.get("id")}
    invalid_relations = []
    for relation in relations:
        evidence = relation.get("evidence") or []
        if (not evidence or not {relation.get("source"), relation.get("target")} <= entity_ids or any(
                not (row := by_id.get(item.get("block_id"))) or not (quote := normalize_term(item.get("quote") or ""))
                or quote not in normalize_term(row.text) for item in evidence)):
            invalid_relations.append(relation.get("id"))
    unanchored = [entity.get("id") for entity in entities if not entity.get("block_ids")]
    graph_receipt = receipt("graph")
    stages["graph"] = stage(graph_receipt, (["graph_evidence_blocks_missing"] if unresolved else []) +
        (["graph_relations_unresolved"] if invalid_relations else []) + (["graph_entities_unanchored"] if unanchored else []),
        [] if graph_present and (graph.get("status") == "ready" or graph_receipt.get("status") == "ready")
        else ["complete_graph_unverified"], entities=len(entities), relations=len(relations), missing_blocks=unresolved,
        unresolved_relations=invalid_relations, unanchored_entities=unanchored)

    eligible = {row.id for row in block_rows if row.text.strip()}
    indexed, invalid = set(), []
    vector_rows = db.execute(sa.select(vectors.c.block_id, vectors.c.dimension, vectors.c.vector).where(
        vectors.c.document_id == source.id, vectors.c.user_id == source.user_id, vectors.c.source_version == version,
        vectors.c.model_id == profile.model_id, vectors.c.model_revision == profile.revision).execution_options(yield_per=128))
    for row in vector_rows:
        if row.block_id not in eligible:
            continue
        try:
            if row.dimension != profile.dimension:
                raise ValueError("wrong stored dimension")
            validate_vector(row.vector, profile.dimension)
        except ValueError:
            invalid.append(row.block_id)
        else:
            indexed.add(row.block_id)
    stages["embedding"] = stage(receipt("embedding"), ["missing_or_invalid_vectors"] if eligible - indexed else [],
        [] if eligible else ["vector_block_inventory_unverified"], model_id=profile.model_id, revision=profile.revision,
        indexed_blocks=len(indexed), total_blocks=len(eligible), invalid_blocks=sorted(invalid),
        missing_blocks=sorted(eligible - indexed - set(invalid)))
    for outcome in stages.values():
        outcome["source_version"] = version
    return result


def audit(db, group_id, paper_ids, profile, schema):
    meta = sa.MetaData(schema=schema)
    group = sa.Table("group", meta, autoload_with=db)
    share = sa.Table("library_group_share", meta, autoload_with=db)
    tables = [sa.Table(f"library_{name}", meta, autoload_with=db) for name in
              ("paper", "document", "block", "artifact", "job", "embedding")]
    name = db.scalar(sa.select(group.c.name).where(group.c.id == group_id))
    query = sa.select(share).where(share.c.group_id == group_id, share.c.revoked_at.is_(None))
    if paper_ids:
        query = query.where(share.c.paper_id.in_(paper_ids))
    papers = [audit_paper(db, tables, row, profile) for row in db.execute(query.order_by(share.c.paper_id, share.c.id))]
    absent = sorted(set(paper_ids) - {row["paper_id"] for row in papers})
    for row in papers:
        row["passed"] = not row["gaps"] and set(row["stages"]) == set(guide.PIPELINE_STAGES) and all(
            item["status"] == "ready" for item in row["stages"].values())
    return {"read_only": True, "created_at": int(time.time()), "group_id": group_id,
            "group_name": name, "unmatched_paper_ids": absent,
            "counts": {"publications": len(papers), "passed": sum(row["passed"] for row in papers),
                       "stages": {key: dict(Counter(row["stages"].get(key, {}).get("status", "unverified")
                                                for row in papers)) for key in guide.PIPELINE_STAGES}},
            "passed": bool(papers and name and not absent and all(row["passed"] for row in papers)), "papers": papers}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--group-id", required=True)
    parser.add_argument("--paper-id", action="append", default=[], help="Repeat for each paper in the batch")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--schema", default=os.getenv("DATABASE_SCHEMA") or None)
    parser.add_argument("--embedding-profile", choices=EMBEDDING_PROFILES,
                        default=os.getenv("LIBRARY_EMBED_PROFILE", "bge-m3"))
    args = parser.parse_args()
    url = os.getenv("LIBRARY_BATCH_DATABASE_URL")
    if not url:
        parser.error("Set LIBRARY_BATCH_DATABASE_URL to the database to audit")
    url = sa.make_url(url)
    if url.get_backend_name() == "sqlite":
        if not url.database or url.database == ":memory:":
            parser.error("Set LIBRARY_BATCH_DATABASE_URL to an existing SQLite database file")
        database = Path(url.database).resolve()
        if args.output.resolve() == database or (args.output.exists() and database.exists() and args.output.samefile(database)):
            parser.error("The report and SQLite database must be different files")
        url = url.set(database=database.as_uri()).update_query_dict({"mode": "ro", "uri": "true"})
    engine = sa.create_engine(url)
    try:
        with engine.connect() as db:
            if db.dialect.name == "postgresql":
                db.exec_driver_sql("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
                if db.exec_driver_sql("SHOW transaction_read_only").scalar_one() != "on":
                    raise RuntimeError("Expected a read-only PostgreSQL transaction")
            elif db.dialect.name == "sqlite":
                db.exec_driver_sql("PRAGMA query_only = ON")
                db.exec_driver_sql("BEGIN")
            else:
                parser.error("Only PostgreSQL and SQLite are supported")
            result = audit(db, args.group_id, args.paper_id, EMBEDDING_PROFILES[args.embedding_profile], args.schema)
    finally:
        engine.dispose()
    args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"group_id": args.group_id, "passed": result["passed"], "counts": result["counts"]}))
    return 0 if result["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
