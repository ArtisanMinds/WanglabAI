"""Insert explicitly selected missing reader translations from verified guide receipts."""

import argparse
from copy import deepcopy
import hashlib
import json
import sys
import time
import uuid

from open_webui.internal.db import get_db
from open_webui.models.library import LibraryArtifact, LibraryBlock, LibraryDocument, LibraryGroupShare, LibraryJob, LibraryPaper
from open_webui.utils.library import guide
from open_webui.utils.library.citation_style import citation_styles, numeric_citations, printed_citation_lines
from open_webui.utils.library.model_gateway import cache_key
from open_webui.utils.library.storage import get_document_path


def recover_regions(db, plan, paper, document, path):
    """Recheck only the requested regions, using their original paid recognition receipts."""
    styles = citation_styles(str(path), document.sha256)
    if "superscript" not in styles:
        raise ValueError("No native superscript citation evidence")
    pages = {page["page_index"]: page for page in document.meta["pages"]}
    recovered = {}
    for item in plan["pages"]:
        index = item["index"]
        saved = db.query(LibraryArtifact).filter_by(user_id=paper.user_id, paper_id=paper.id,
            document_id=document.id, kind="guide_page", model_id=plan["model_id"],
            source_version=plan["receipt_version"], cache_key=item["receipt_key"]).one()
        value = deepcopy(saved.data)
        requested = {block["region_id"]: block["citations"] for block in item["blocks"]}
        issues = value["quality"]["citation_issues"]
        if not requested.keys() <= {issue["region_id"] for issue in issues if issue["status"] == "source_unconfirmed"}:
            raise ValueError(f"Page {index + 1} does not contain the expected withheld drafts")
        page = pages[index]
        guide._restore_page_drafts(db, saved, value, page)
        regions = [region for region in value["regions"] if region["region_id"] in requested]
        if len(regions) != len(requested) or any(region["page_index"] != index or region["kind"] != "paragraph"
                or region["translation"] or not region.get("citation_draft") for region in regions):
            raise ValueError(f"Page {index + 1} does not have the exact cached source and drafts")
        verified, quality = guide.check_page_citations(regions, styles, issues,
            printed_lines=printed_citation_lines(path, index, styles))
        if quality["citation_issues"]:
            raise ValueError(f"Page {index + 1} failed native citation verification")
        for original, checked in zip(regions, verified, strict=True):
            identity = original["region_id"]
            if (not checked["translation"].strip() or numeric_citations(checked["text"], styles) != requested[identity]
                    or numeric_citations(checked["translation"], styles) != requested[identity]):
                raise ValueError(f"Verified citations differ from the plan for {identity}")
            recovered[identity] = (original["text"], checked)
    return recovered


def repair(db, plan, *, apply=False):
    """Validate both targets before inserting the selected rows in one transaction."""
    original_id, copy_id = plan["original_paper_id"], plan["reading_copy_paper_id"]
    papers_query = db.query(LibraryPaper).filter(LibraryPaper.id.in_([original_id, copy_id]),
        LibraryPaper.deleted_at.is_(None)).order_by(LibraryPaper.id)
    papers = {paper.id: paper for paper in (papers_query.with_for_update() if apply else papers_query)}
    if len(papers) != 2:
        raise ValueError("Expected separate original and reading-copy records")
    original, copy = papers[original_id], papers[copy_id]
    documents_query = db.query(LibraryDocument).filter(LibraryDocument.id.in_(
        [original.document_id, copy.document_id])).order_by(LibraryDocument.id)
    documents = {row.id: row for row in (documents_query.with_for_update() if apply else documents_query)}
    if len(documents) != 2:
        raise ValueError("Expected distinct source documents")
    original_document = documents[original.document_id]
    publication = db.query(LibraryGroupShare).filter_by(id=plan["group_share_id"], paper_id=original.id,
        document_id=original_document.id, user_id=original.user_id, sha256=original_document.sha256,
        revoked_at=None).one()
    if copy.metadata_json.get("group_share_id") != publication.id:
        raise ValueError("Reading copy does not belong to the specified publication")
    version = plan["source_version"]
    paths = set()
    for paper in (original, copy):
        doc = documents[paper.document_id]
        if doc.user_id != paper.user_id or f"{doc.sha256}:{doc.parse_version}" != version:
            raise ValueError(f"Current source changed for {paper.id}")
        paths.add(get_document_path(doc))
    for path in paths:
        with path.open("rb") as file:
            if hashlib.file_digest(file, "sha256").hexdigest() != original_document.sha256:
                raise ValueError("Original PDF checksum differs from the plan")
    if db.query(LibraryJob.id).filter(LibraryJob.paper_id.in_(papers),
            LibraryJob.kind.in_(("parse", "recognize", "guide", "translate")),
            LibraryJob.status.in_(("queued", "running"))).first():
        raise ValueError("Translation or recognition jobs are active for these targets")

    recovered = recover_regions(db, plan, original, original_document, get_document_path(original_document))
    targets = [item for page in plan["pages"] for item in page["blocks"]]
    if len(targets) != len(recovered):
        raise ValueError("Duplicate or missing recovered regions in the plan")
    pending, report = [], []
    language, model = plan["target_language"], plan["model_id"]
    for paper, field in ((original, "original_block_id"), (copy, "copy_block_id")):
        doc = documents[paper.document_id]
        block_ids = {item[field] for item in targets}
        blocks = {block.id: block for block in db.query(LibraryBlock).filter_by(user_id=paper.user_id,
            document_id=doc.id, parse_version=doc.parse_version, kind="paragraph").filter(LibraryBlock.id.in_(block_ids))}
        if len(blocks) != len(targets):
            raise ValueError(f"The requested source blocks for {paper.id} have changed")
        artifacts = db.query(LibraryArtifact).filter_by(user_id=paper.user_id, paper_id=paper.id)
        existing = set()
        readable = set()
        for row in artifacts.filter_by(document_id=doc.id,
            source_version=version, kind="translation").filter(
                LibraryArtifact.data["block_id"].as_string().in_(block_ids),
                LibraryArtifact.data["target_language"].as_string() == language):
            data = row.data
            existing.add(data["block_id"])
            if not data.get("translation_stale") and (data.get("translation") or "").strip():
                readable.add(data["block_id"])
        already_present = []
        for item in targets:
            identity = item["region_id"]
            source, checked = recovered[identity]
            block = blocks[item[field]]
            if block.meta.get("region_id") != identity or block.page_index != checked["page_index"] or block.text != source:
                raise ValueError(f"Source block does not match the cached region {identity} for {paper.id}")
            if block.id in existing:
                if block.id not in readable:
                    raise ValueError(f"Conflicting translation already exists for {block.id}")
                already_present.append(block.id)
                continue
            key = cache_key("guide-translation", block.id, block.text, model, language)
            context = original_document.meta["pages"][block.page_index]["guide"]
            if context["model_id"] != model or context["target_language"] != language or context["version"] != guide.GUIDE_VERSION:
                raise ValueError(f"The saved guide settings do not match the plan for {identity}")
            pending.append(LibraryArtifact(id=str(uuid.uuid4()), user_id=paper.user_id, paper_id=paper.id,
                document_id=doc.id, kind="translation", cache_key=key, model_id=model, source_version=version,
                created_at=int(time.time()), data={"revision": 1, "block_id": block.id, "page_index": block.page_index,
                    "bbox": block.bbox, "source": block.text, "translation": checked["translation"],
                    "target_language": language, "model_id": model, "glossary_hash": context["glossary_hash"],
                    "instructions_hash": context["instructions_hash"], "formulas": [], "version": context["version"]}))
        report.append({"paper_id": paper.id, "already_present": sorted(already_present),
                       "pending": [row.data["block_id"] for row in pending if row.paper_id == paper.id]})
    if apply and pending:
        db.add_all(pending)
        db.commit()
    return {"mode": "apply" if apply else "preview", "source_version": version,
            "inserted": len(pending) if apply else 0, "targets": report}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true", help="commit the verified inserts")
    args = parser.parse_args()
    plan = json.load(sys.stdin)
    with get_db() as db:
        report = repair(db, plan, apply=args.apply)
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
