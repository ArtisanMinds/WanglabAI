"""Owner-scoped Library persistence and fenced, explicitly requested jobs."""

from collections import Counter, OrderedDict
from datetime import datetime, timezone
import math
import re
import threading
import time
import unicodedata
import uuid

from fastapi import HTTPException
from sqlalchemy import Text, and_, case, cast, func, or_, select, tuple_
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import aliased, defer

from open_webui.internal.db import get_db
from open_webui.models.library import (
    LibraryAnnotation, LibraryArtifact, LibraryBlock, LibraryDocument, LibraryGroupShare, LibraryJob, LibraryNote,
    LibraryPaper, LibrarySetting,
)
from open_webui.models.users import User
from open_webui.utils.library.bibliography import ARTICLE_TYPES, MONTH_NAMES, normalize_type_and_month
from open_webui.utils.library.metadata import (
    CATALOG_BIB_FIELDS, CATALOG_TERM_LISTS, catalog_match, keyword_condition, like_patterns, with_metrics,
)
from open_webui.utils.library.search import canonical, entity_keys, mentions, search_term, stem
from open_webui.utils.library.storage import StoredPDF, discard_staged_pdf, get_document_path, link_pdf
from open_webui.utils.library.translation_source import TRANSLATION_WHITESPACE, translation_required

GUIDE_RETRY_KEY = "guide-retry:"
GUIDE_RETRY_DELAY = 5
GUIDE_RETRY_LIMIT = 5
GUIDE_CONCURRENCY = 3
GUIDE_TRANSIENT_PAGE_ERRORS = {"guide_page_timeout", "guide_page_disconnected", "guide_page_unavailable"}
GUIDE_PAGE_TRANSLATION_ERROR = "guide_translation_missing"
GUIDE_AUTO_RETRY_PAGE_ERRORS = GUIDE_TRANSIENT_PAGE_ERRORS | {GUIDE_PAGE_TRANSLATION_ERROR}
GUIDE_TRANSIENT_SUMMARY_ERRORS = {"guide_summary_timeout", "guide_summary_disconnected", "guide_summary_unavailable"}
LEGACY_GUIDE_RETRY_KEY = "wanglab-0917-paper-retry:"


def require_paper(db, user_id: str, paper_id: str, *, lock: bool = False):
    query = db.query(LibraryPaper).filter_by(id=paper_id, user_id=user_id, deleted_at=None)
    if lock:
        query = query.with_for_update()
    paper = query.first()
    if paper is None:
        raise HTTPException(404, "Paper not found")
    return paper


def require_document(db, paper):
    document = db.query(LibraryDocument).filter_by(id=paper.document_id, user_id=paper.user_id).first()
    if document is None:
        raise HTTPException(404, "Document not found")
    return document


def current_artifact(db, paper_id, user_id, document, kind):
    return db.query(LibraryArtifact).filter_by(user_id=user_id, paper_id=paper_id,
        document_id=document.id, kind=kind, source_version=f"{document.sha256}:{document.parse_version}"
    ).order_by(LibraryArtifact.created_at.desc(), LibraryArtifact.id.desc()).first()


def _translation_block_scope():
    data = LibraryArtifact.data
    return and_(LibraryArtifact.user_id == LibraryBlock.user_id,
                LibraryArtifact.document_id == LibraryBlock.document_id,
                data["block_id"].as_string() == LibraryBlock.id,
                data["translation_stale"].as_boolean().is_not(True),
                func.length(func.trim(data["translation"].as_string(), TRANSLATION_WHITESPACE)) > 0)


def translation_block_match(legacy_ids=()):
    data = LibraryArtifact.data
    source = func.coalesce(data["source_block_text"].as_string(), data["source"].as_string())
    matched = source == LibraryBlock.text
    if legacy_ids:
        matched = or_(matched, LibraryArtifact.id.in_(legacy_ids))
    return and_(_translation_block_scope(), matched)


def legacy_translation_ids(db, pairs, language=None):
    """Validate older printed-source receipts only for the requested paper revisions."""
    from open_webui.utils.library.model_gateway import TRANSLATION_VERSION
    from open_webui.utils.library.translation_source import matches_printed_source

    scopes = {(paper.user_id, paper.id, document.id, f"{document.sha256}:{document.parse_version}"): document
              for paper, document in pairs}
    if not scopes:
        return ()
    data = LibraryArtifact.data
    candidates = db.query(LibraryArtifact, LibraryBlock).join(LibraryBlock, _translation_block_scope()).filter(
        tuple_(LibraryArtifact.user_id, LibraryArtifact.paper_id, LibraryArtifact.document_id,
               LibraryArtifact.source_version).in_(scopes),
        LibraryArtifact.kind == "translation", data["version"].as_string() == TRANSLATION_VERSION,
        data["source_block_text"].as_string().is_(None), data["source"].as_string() != LibraryBlock.text,
        tuple_(LibraryArtifact.paper_id, LibraryBlock.parse_version).in_(
            [(paper_id, document.parse_version) for (_, paper_id, _, _), document in scopes.items()]))
    if language is not None:
        candidates = candidates.filter(data["target_language"].as_string() == language)
    pages = {}
    return {row.id: block.text for row, block in candidates if matches_printed_source(
        row.data, block, scopes[(row.user_id, row.paper_id, row.document_id, row.source_version)], pages)}


def guide_translation_stage(db, paper, document, language, *, covered, citation_issues=0):
    version = f"{document.sha256}:{document.parse_version}"
    translated = db.query(LibraryArtifact.id).filter(translation_block_match(legacy_translation_ids(db, [(paper, document)], language)),
        LibraryArtifact.paper_id == paper.id, LibraryArtifact.source_version == version,
        LibraryArtifact.kind == "translation", LibraryArtifact.data["target_language"].as_string() == language).exists()
    source_language = ((paper.metadata_json or {}).get("bib") or {}).get("language")
    required = translation_required(func.coalesce(func.nullif(LibraryBlock.meta["language"].as_string(), ""),
                                                   source_language), language)
    source_rows = db.query(LibraryBlock.id, LibraryBlock.page_index, translated, required).filter_by(
        user_id=paper.user_id, document_id=document.id, parse_version=document.parse_version
    ).filter(LibraryBlock.kind.notin_(("reference", "formula"))).order_by(LibraryBlock.page_index, LibraryBlock.block_index).all()
    rows = [(block_id, page, found) for block_id, page, found, needed in source_rows if needed]
    missing = [(block_id, page) for block_id, page, found in rows if not found]
    not_required = bool(source_rows) and not rows
    if not_required:
        citation_issues = 0
    return {"status": "ready" if covered and not missing and not citation_issues else "partial",
            "translated_blocks": len(rows) - len(missing), "total_blocks": len(rows),
            "not_required": not_required, "source_language": source_language,
            "missing_block_ids": [block for block, _ in missing],
            "missing_pages": sorted({page for _, page in missing}), "citation_issues": citation_issues}


def read_material_items(paper_id: str, user_id: str, index: int | None = None):
    from open_webui.utils.library.geometry import FIGURE_CROP_VERSION, distinct_regions, repair_material_crops, saved_material_crops
    from open_webui.utils.library.guide import _NEXT_PAGE_CAPTION, page_key

    with get_db() as db:
        paper = require_paper(db, user_id, paper_id)
        document = require_document(db, paper)
        row = current_artifact(db, paper_id, user_id, document, "materials")
        saved = (row.data or {}).get("items", []) if row else []
        if index is not None and not 0 <= index < len(saved):
            raise HTTPException(404, "Item not found")
        items, key = saved_material_crops(db, row)
        path = get_document_path(document)
        pages = (document.meta or {}).get("pages", [])
        selected = items if index is None else [items[index]]
        repairable = [item for item in selected if not item.get("manually_edited")]
        if row and (row.data or {}).get("manually_edited"):
            return selected, path
        unresolved = {item["page_index"] for item in repairable if item.get("kind") == "figure"
                      and not item.get("label") and item.get("bbox_source") == "page"
                      and item.get("crop_repair") != FIGURE_CROP_VERSION}
        if unresolved:
            job_id = ((paper.metadata_json or {}).get("guide") or {}).get("job_id")
            original = db.get(LibraryJob, job_id) if job_id else None
            options = (original.options or {}) if original else {}
            if original and original.model_id == row.model_id and options.get("_source_revision") == document.sha256:
                keys = {page_key(document.sha256, original.model_id,
                    str(options.get("target_language") or "zh-CN")[:80], options.get("glossary") or {}, page,
                    str(options.get("instructions") or "").strip()[:8000],
                    reasoning_effort=options.get("_guide_cache_effort")): page for page in unresolved}
                cached = db.query(LibraryArtifact.cache_key, LibraryArtifact.data).filter(
                    LibraryArtifact.kind == "guide_page", LibraryArtifact.cache_key.in_(keys)).order_by(
                    LibraryArtifact.created_at.desc(), LibraryArtifact.id.desc())
                hints = {}
                for identity, data in cached:
                    for region in data.get("regions", []):
                        if region.get("kind") == "figure" and region.get("model_bbox"):
                            hints.setdefault((keys[identity], region.get("region_id")), region["model_bbox"])
                pages = [{**page, "regions": [{**region, "model_bbox": hints[(page["page_index"], region["region_id"])]}
                    if (page["page_index"], region.get("region_id")) in hints else region
                    for region in page.get("regions", [])]} if page.get("page_index") in unresolved else page
                    for page in pages]
        continued = {item["page_index"] for item in repairable
                     if _NEXT_PAGE_CAPTION.fullmatch(item.get("caption", "").strip())}
        if continued:
            needed = continued | {page + 1 for page in continued}
            language = settings_dict(db, user_id)["target_language"]
            captions = db.query(LibraryBlock, LibraryArtifact).outerjoin(LibraryArtifact, and_(
                translation_block_match(), LibraryArtifact.paper_id == paper_id,
                LibraryArtifact.source_version == row.source_version, LibraryArtifact.kind == "translation",
                LibraryArtifact.data["target_language"].as_string() == language,
            )).filter(LibraryBlock.user_id == user_id, LibraryBlock.document_id == document.id,
                LibraryBlock.parse_version == document.parse_version, LibraryBlock.page_index.in_(needed),
                LibraryBlock.kind == "caption").order_by(
                    case((LibraryArtifact.data["manually_edited"].as_boolean().is_(True), 0), else_=1),
                    LibraryArtifact.created_at.desc(), LibraryArtifact.id).all()
            texts = {}
            for block, translation in captions:
                texts.setdefault((block.meta or {}).get("region_id"), {"text": block.text,
                    "translation": (translation.data or {}).get("translation", "") if translation else ""})
            material_ids = {item.get("region_id") for item in items}
            pages = [{**page, "regions": [{"text": "", "translation": "", **region,
                **texts.get(region.get("region_id"), {}),
                "material": region.get("region_id") in material_ids} for region in page.get("regions", [])]}
                if page.get("page_index") in needed else page for page in pages]
    try:
        repaired = repair_material_crops(path, pages, repairable)
    except (OSError, RuntimeError, ValueError):
        repaired = False
    if repaired:
        # Keep the generated material list stable for existing publication revisions.
        changes = {str(position): {name: value for name, value in item.items() if saved[position].get(name) != value}
                   for position, item in enumerate(items) if item != saved[position]}
        with get_db() as db:
            record = db.query(LibraryArtifact).filter_by(user_id=user_id, paper_id=paper_id, cache_key=key).first()
            if record is None:
                db.add(LibraryArtifact(id=str(uuid.uuid4()), paper_id=paper_id, document_id=row.document_id,
                    user_id=user_id, kind="material_crops", cache_key=key, source_version=row.source_version,
                    data={"items": changes}, created_at=int(time.time())))
            else:
                record.data = {**(record.data or {}), "items": {**(record.data or {}).get("items", {}), **changes}}
            try:
                db.commit()
            except IntegrityError:
                db.rollback()  # Another worker saved the same repair first.
    return (distinct_regions(selected) if index is None else selected), path


def paper_scope_for_chat(user_id: str, chat_id: str) -> dict:
    """The owned paper this conversation belongs to: its saved link, or the paper's current draft."""
    from open_webui.models.chats import Chat

    with get_db() as db:
        linked = db.query(Chat.meta["library"]["paper_id"].as_string()).filter_by(
            id=chat_id, user_id=user_id).scalar()
        current = LibraryPaper.metadata_json["library_chat_id"].as_string()
        rows = db.query(LibraryPaper.id).filter(
            LibraryPaper.user_id == user_id, LibraryPaper.deleted_at.is_(None),
            LibraryPaper.id == linked if linked else current == chat_id,
        ).order_by(LibraryPaper.id).limit(1).all()
        return {"paper_ids": [row.id for row in rows]}


def paper_conversations(user_id: str, paper_id: str) -> list[dict]:
    """The reader's own conversations about this paper, newest first."""
    from open_webui.models.chats import Chat

    with get_db() as db:
        rows = db.query(Chat.id, Chat.title, Chat.updated_at, Chat.chat[("models", 0)].as_string().label("model_id")).filter(
            Chat.user_id == user_id, Chat.archived.is_(False),
            Chat.meta["library"]["paper_id"].as_string() == paper_id,
        ).order_by(Chat.updated_at.desc()).limit(100).all()
        return [{"id": row.id, "title": row.title, "updated_at": row.updated_at, "model_id": row.model_id} for row in rows]


def conversation_heading(user_id: str, chat_id: str) -> str | None:
    """The title of the paper or writing project this conversation belongs to."""
    from open_webui.models.library_writing import WritingProject

    link = library_link(user_id, chat_id)
    if link is None:
        return None
    with get_db() as db:
        if "paper_id" in link:
            return db.query(LibraryPaper.title).filter_by(id=link["paper_id"]).scalar()
        return db.query(WritingProject.title).filter_by(id=link["project_id"]).scalar()


def search_text(paper) -> str:
    """Bilingual lookup text: title, translated title, people, venue, keywords, DOI and tags."""
    bib = (paper.metadata_json or {}).get("bib") or {}
    authors = [author if isinstance(author, str) else
               author.get("name") or " ".join(filter(None, (author.get("given"), author.get("family"))))
               for author in bib.get("authors") or [] if isinstance(author, (dict, str))]
    parts = [paper.title, *(bib.get(field) for field in CATALOG_BIB_FIELDS), *authors,
             *(term for field in CATALOG_TERM_LISTS for term in bib.get(field) or []), *(paper.tags or [])]
    return "\n".join(str(part) for part in parts if part).lower()[:20000]


def search_title(paper) -> str:
    """Citation label; a supplementary material names the paper it belongs to."""
    origin = (paper.metadata_json or {}).get("supplement_of") or {}
    return f"{origin['title']}（补充材料：{paper.title}）" if origin.get("title") else paper.title


def refresh_search(paper):
    paper.search_text = search_text(paper)


def paper_tags(paper) -> list[str]:
    """One tag vocabulary, including legacy categories until the next explicit tag edit."""
    return _tag_vocabulary(paper.tags, ((paper.metadata_json or {}).get("bib") or {}).get("categories"))


def _tag_vocabulary(tags, categories) -> list[str]:
    values = [*(tags or []), *(categories or [])]
    return list(dict.fromkeys(value.strip() for value in values if isinstance(value, str) and value.strip()))


def replace_paper_tags(paper, tags: list[str]) -> None:
    """Save a deliberate tag edit, including an empty selection before the AI guide runs."""
    metadata = paper.metadata_json or {}
    bib = metadata.get("bib") or {}
    paper.tags = tags
    paper.metadata_json = {**metadata, "bib": {**bib, "categories": [],
        "edited": list(dict.fromkeys([*(bib.get("edited") or []), "categories"]))}}


def paper_dict(paper, document, *, catalog=False) -> dict:
    # Catalog rows leave out the PDF's per-page geometry and outline, often hundreds of KB per paper.
    metadata = {**({} if catalog else document.meta or {}), **(paper.metadata_json or {})}
    if isinstance(metadata.get("bib"), dict):
        metadata["bib"] = with_metrics(normalize_type_and_month(metadata["bib"]))
    return {
        "id": paper.id, "user_id": paper.user_id, "document_id": paper.document_id,
        "folder_id": paper.folder_id,
        "title": paper.title, "filename": document.filename, "size": document.size,
        "page_count": document.page_count, "status": document.status,
        "parse_version": document.parse_version,
        "source_version": f"{document.sha256}:{document.parse_version}", "tags": paper_tags(paper),
        "favorite": paper.favorite, "read_progress": paper.read_progress,
        "metadata": metadata,
        "created_at": paper.created_at, "updated_at": paper.updated_at,
    }


def record_dict(record) -> dict:
    return {column.name: getattr(record, column.name) for column in record.__table__.columns}


def block_dict(block, *, paper_id: str) -> dict:
    return {
        **record_dict(block), "paper_id": paper_id,
        "source_id": f"library:{paper_id}:{block.id}",
        "page": block.page_index + 1,
    }


def _reuse_processing(db, paper, original, source_entries, document):
    version = f"{document.sha256}:{document.parse_version}"
    metadata = original.metadata_json or {}
    guide = metadata.get("guide") or {}
    paper.title, paper.tags = original.title, list(original.tags or [])
    if "bib" in metadata:
        paper.metadata_json = {**(paper.metadata_json or {}), "bib": metadata["bib"]}
    excluded = {"job_id", "embedding_job_id", "cost", "tokens", "receipt"}
    if guide.get("source_version") == version:
        pipeline = {name: {key: value for key, value in state.items() if key not in excluded}
                    for name, state in (guide.get("pipeline") or {}).items()}
        paper.metadata_json = {**(paper.metadata_json or {}), "guide": {
            **{key: value for key, value in guide.items() if key not in excluded}, "pipeline": pipeline}}
    kinds = ("translation", "layout", "recognition_page", "guide_page", "guide_paper",
             "materials", "references", "graph", "graph_batch")
    artifacts = db.query(LibraryArtifact).filter(
        LibraryArtifact.user_id == paper.user_id, LibraryArtifact.document_id == document.id,
        LibraryArtifact.paper_id.in_(source_entries.with_entities(LibraryPaper.id).filter(LibraryPaper.id != paper.id)),
        LibraryArtifact.source_version == version, LibraryArtifact.kind.in_(kinds),
    ).order_by(LibraryArtifact.created_at.desc(), LibraryArtifact.id.desc())
    copied = set()
    for artifact in artifacts.yield_per(100):
        data = artifact.data or {}
        if artifact.cache_key in copied or data.get("translation_stale"):
            continue
        copied.add(artifact.cache_key)
        db.add(LibraryArtifact(id=str(uuid.uuid4()), user_id=paper.user_id, paper_id=paper.id,
            document_id=document.id, model_id=artifact.model_id, kind=artifact.kind, cache_key=artifact.cache_key,
            source_version=version, data={key: value for key, value in data.items() if key not in excluded | {"shared_from"}},
            created_at=artifact.created_at))


def group_copies(db, user_id: str, sha256: str) -> list[dict]:
    """Where the same PDF already sits in the user's research groups (shared papers and group papers)."""
    from open_webui.utils.library.groups import research_groups

    groups = {group.id: group.name for group in research_groups(db, user_id)}
    if not groups:
        return []
    rows = db.query(LibraryGroupShare).filter(LibraryGroupShare.sha256 == sha256, LibraryGroupShare.revoked_at.is_(None),
                                              LibraryGroupShare.group_id.in_(list(groups))).all()
    names = dict(db.query(User.id, User.name).filter(User.id.in_({row.user_id for row in rows}))) if rows else {}
    return [{"group_id": row.group_id, "group_name": groups[row.group_id], "share_id": row.id, "title": row.title,
             "sharer_name": names.get(row.user_id) or (row.data or {}).get("sharer_name"),
             "collection": (row.data or {}).get("collection") or "shared"}
            for row in rows]


def _add_document(db, user_id: str, stored: StoredPDF):
    """(document, reused): a concurrent upload with the same owner and bytes must share one revision."""
    document = LibraryDocument(
        id=str(uuid.uuid4()), user_id=user_id, sha256=stored.sha256,
        storage_key=stored.storage_key, filename=stored.filename, size=stored.size,
        status="uploaded", meta={}, created_at=int(time.time()),
    )
    try:
        with db.begin_nested():
            db.add(document)
            db.flush()
        return document, False
    except IntegrityError:
        return db.query(LibraryDocument).filter_by(user_id=user_id, sha256=stored.sha256).with_for_update().one(), True


def create_paper(db, user_id: str, stored: StoredPDF, *, source: dict | None = None, folder_id: str | None = None,
                 duplicate_policy: str = "reuse", workspace_path: str | None = None):
    """Retain the copy before advertising it. Deduplication is private to its owner."""
    now = int(time.time())
    document = db.query(LibraryDocument).filter_by(user_id=user_id, sha256=stored.sha256).with_for_update().first()
    reused = document is not None
    if document is None and duplicate_policy == "confirm" and (copies := group_copies(db, user_id, stored.sha256)):
        raise HTTPException(409, {"code": "library_duplicate", "own": False, "groups": copies})
    if document is None:
        document, reused = _add_document(db, user_id, stored)
    if reused:
        discard_staged_pdf(stored)
    entries = db.query(LibraryPaper).filter_by(
        user_id=user_id, document_id=document.id, deleted_at=None,
    )
    if source and source.get("kind") == "group":
        # One private reading entry per publication, even when several groups share the same PDF.
        entries = entries.filter(LibraryPaper.metadata_json["group_share_id"].as_string() == source["share_id"])
    entries = entries.order_by(LibraryPaper.created_at, LibraryPaper.id)
    original = None
    location = None
    if duplicate_policy != "reuse":
        from open_webui.utils.library.workspace import existing_pdf_location, library_folder_id, require_library_folder
        if folder_id is None and workspace_path:
            location = existing_pdf_location(db, user_id, workspace_path)
        folder_id = folder_id or (location["folder_id"] if location else library_folder_id(user_id))
        require_library_folder(db, user_id, folder_id)
        entries = entries.filter(*personal_papers())
        original = entries.first()
        if duplicate_policy == "confirm":
            copies = group_copies(db, user_id, document.sha256)
            if original is not None or copies:
                raise HTTPException(409, {"code": "library_duplicate", "own": original is not None, "groups": copies})
        paper = entries.filter_by(folder_id=folder_id).first()
    else:
        paper = entries.first()
    if paper is None:
        from open_webui.utils.library.workspace import ensure_library_folder, require_library_folder
        folder = require_library_folder(db, user_id, folder_id) if folder_id else ensure_library_folder(db, user_id)
        metadata = {"source": source} if source else {}
        if location and not db.query(LibraryPaper.id).filter_by(user_id=user_id, deleted_at=None).filter(
            LibraryPaper.metadata_json["workspace"]["root"].as_string() == location["root"],
            LibraryPaper.metadata_json["workspace"]["path"].as_string() == location["path"],
        ).first():
            metadata["workspace"] = {**location, "sha256": document.sha256}
        paper = LibraryPaper(
            id=str(uuid.uuid4()), user_id=user_id, document_id=document.id,
            folder_id=folder.id,
            title=stored.filename[:-4], tags=[], favorite=False, read_progress={},
            metadata_json=metadata, created_at=now, updated_at=now,
        )
        refresh_search(paper)
        db.add(paper)
        db.flush()
        if original is not None:
            _reuse_processing(db, paper, original, entries.order_by(None), document)
            refresh_search(paper)
    return paper, document, reused


def group_upload_paper(db, user_id: str, stored: StoredPDF, group_id: str):
    """(paper, document): the paying manager's paper for a PDF added straight to a group, kept off their
    bookshelves. A copy they already have is reused; bytes the Library already keeps are linked, never
    stored twice."""
    document = db.query(LibraryDocument).filter_by(user_id=user_id, sha256=stored.sha256).first()
    existing = document and db.query(LibraryPaper).filter(
        LibraryPaper.user_id == user_id, LibraryPaper.document_id == document.id, LibraryPaper.deleted_at.is_(None),
        func.coalesce(LibraryPaper.metadata_json["group_upload"].as_string(), group_id) == group_id,
        *(func.coalesce(LibraryPaper.metadata_json[key].as_string(), "") == "" for key in ("group_share_id", "supplement_of")),
    ).order_by(LibraryPaper.created_at, LibraryPaper.id).first()
    if existing:
        discard_staged_pdf(stored)
        return existing, document
    kept = None if document else db.query(LibraryDocument).filter_by(sha256=stored.sha256).order_by(LibraryDocument.created_at).first()
    if kept is not None and get_document_path(kept).is_file():
        discard_staged_pdf(stored)
        stored = link_pdf(get_document_path(kept), stored.filename, stored.sha256, stored.size)
    paper, document, _ = create_paper(db, user_id, stored, source={"kind": "group_upload", "group_id": group_id},
                                      duplicate_policy="add")
    paper.metadata_json = {**(paper.metadata_json or {}), "group_upload": group_id}
    return paper, document


def start_auto_guides(user_id: str, document_id: str) -> list[dict]:
    """Enqueue the AI guides asked for at upload (metadata auto_guide) once the document's text is ready.

    Runs after parse/recognition; a queued recognition finishes first. The flag is cleared either way, and
    the idempotency key keeps one guide per paper and PDF.
    """
    from open_webui.models.storage import _begin_sqlite_write

    with get_db() as db:
        _begin_sqlite_write(db)
        _lock_document_jobs(db, document_id)
        jobs = _enqueue_auto_guides(db, user_id, document_id)
        db.commit()
        return jobs


def _enqueue_auto_guides(db, user_id, document_id):
    from open_webui.utils.library.groups import effective_translation

    document = db.query(LibraryDocument).filter_by(id=document_id, user_id=user_id).first()
    papers = db.query(LibraryPaper).filter(
        LibraryPaper.user_id == user_id, LibraryPaper.document_id == document_id, LibraryPaper.deleted_at.is_(None),
        LibraryPaper.metadata_json["auto_guide"]["model_id"].as_string().isnot(None)).with_for_update().all()
    if document is None or not papers or db.query(LibraryJob.id).join(
            LibraryPaper, LibraryPaper.id == LibraryJob.paper_id).filter(
            LibraryJob.user_id == user_id, LibraryPaper.document_id == document_id, LibraryPaper.deleted_at.is_(None),
            LibraryJob.kind.in_(("parse", "recognize")), LibraryJob.status.in_(("queued", "running"))).first():
        return []
    readable = document.parse_version and document.status in {"ready", "partial", "no_text", "needs_ocr"}
    jobs = []
    for paper in papers:
        metadata = dict(paper.metadata_json)
        options = metadata.pop("auto_guide")
        paper.metadata_json = metadata
        if not readable or metadata.get("supplement_of"):
            continue
        key = f"auto-guide:{paper.id}:{document.sha256}"
        job = db.query(LibraryJob).filter_by(user_id=user_id, idempotency_key=key).first()
        if job is None:
            # Terms fixed at upload are the uploader's; requests saved before that use the owner's.
            effective = options if "glossary" in options else effective_translation(db, user_id, paper.id)
            job = enqueue_job(db, user_id, paper.id, "guide", options["model_id"], {
                "target_language": options.get("target_language") or "zh-CN", "mode": options.get("mode") or "parallel",
                "glossary": effective["glossary"], "instructions": effective.get("instructions") or "",
                **({"citation_repair_budget": options["citation_repair_budget"]} if "citation_repair_budget" in options else {})},
                key, reasoning_effort=options.get("reasoning_effort"), payer_id=options.get("payer_id"),
                guide_cache_effort=options.get("guide_cache_effort"), guide_group_id=options.get("share_group_id"))
            jobs.append(record_dict(job))
    return jobs


VERSION_HISTORY = 5


def replace_paper(db, user_id: str, paper_id: str, stored: StoredPDF, *, duplicate_policy: str = "confirm"):
    """Point a paper at new PDF bytes; (paper, document, reused, shared).

    Title, tags, bookshelf, notes, bibliography and conversations stay on the paper. Like the
    document of a deleted paper, the previous one is retained: group shares keep reading it.
    """
    recover_interrupted_jobs(db, user_id, paper_id=paper_id)
    paper = require_paper(db, user_id, paper_id, lock=True)
    previous = require_document(db, paper)
    metadata = paper.metadata_json or {}
    if metadata.get("group_share_id"):
        raise HTTPException(409, "A group reading follows the group's version")
    if stored.sha256 == previous.sha256:
        raise HTTPException(409, "This is the same PDF")
    if db.query(LibraryJob.id).filter(LibraryJob.user_id == user_id, LibraryJob.paper_id == paper_id,
                                      LibraryJob.status.in_(("queued", "running"))).first():
        raise HTTPException(409, "Wait for the current task to finish before replacing the PDF")
    document = db.query(LibraryDocument).filter_by(user_id=user_id, sha256=stored.sha256).with_for_update().first()
    if document is not None and duplicate_policy == "confirm" and db.query(LibraryPaper.id).filter(
            LibraryPaper.user_id == user_id, LibraryPaper.document_id == document.id, LibraryPaper.deleted_at.is_(None),
            *personal_papers()).first():
        raise HTTPException(409, {"code": "library_duplicate", "own": True, "groups": group_copies(db, user_id, stored.sha256)})
    reused = document is not None
    if document is None:
        document, reused = _add_document(db, user_id, stored)
    if reused:
        discard_staged_pdf(stored)
    now = int(time.time())
    versions = [item for item in metadata.get("versions") or [] if item.get("document_id") != document.id]
    versions.append({"document_id": previous.id, "sha256": previous.sha256, "filename": previous.filename,
                     "size": previous.size, "page_count": previous.page_count, "replaced_at": now})
    paper.document_id = document.id
    paper.metadata_json = {**metadata, "versions": versions[-VERSION_HISTORY:]}
    paper.updated_at = now
    if document.parse_version:
        blocks = db.query(LibraryBlock).filter_by(user_id=user_id, document_id=document.id,
                                                 parse_version=document.parse_version)
        reanchor_annotations(db, paper, document, [record_dict(row) for row in blocks])
    shared = db.query(LibraryGroupShare.id).filter_by(paper_id=paper.id, revoked_at=None).first() is not None
    return paper, document, reused, shared


def _searchable(text: str) -> str:
    return re.sub(r"[\W_]+", "", unicodedata.normalize("NFKC", text).casefold())


def _quote_box(blocks: list[dict], quote: str):
    """The bounding box of the page blocks a normalized quote falls in, or None when it is not there."""
    text, spans = "", []
    for block in blocks:
        start = len(text)
        text += _searchable(block["text"])
        spans.append((start, len(text), block.get("bbox")))
    at = text.find(quote) if quote else -1
    boxes = [bbox for start, end, bbox in spans if bbox and start < at + len(quote) and end > at] if at >= 0 else []
    if not boxes:
        return None
    return [min(box[0] for box in boxes), min(box[1] for box in boxes),
            max(box[2] for box in boxes), max(box[3] for box in boxes)]


def reanchor_annotations(db, paper, document, blocks: list[dict]):
    """Annotations made on an earlier PDF follow the current one when their quote is still at the same place.

    The others keep their earlier document_id: the reader lists them as from the previous version.
    """
    rows = db.query(LibraryAnnotation).filter(LibraryAnnotation.user_id == paper.user_id,
        LibraryAnnotation.paper_id == paper.id, LibraryAnnotation.document_id != document.id).all()
    if not rows:
        return
    pages = {}
    for block in sorted(blocks, key=lambda item: (item["page_index"], item["block_index"])):
        pages.setdefault(block["page_index"], []).append(block)
    earlier = {}
    for source in db.query(LibraryDocument).filter(LibraryDocument.user_id == paper.user_id,
            LibraryDocument.id.in_({row.document_id for row in rows})):
        for block in db.query(LibraryBlock).filter_by(user_id=paper.user_id, document_id=source.id,
                parse_version=source.parse_version).order_by(LibraryBlock.page_index, LibraryBlock.block_index):
            earlier.setdefault((source.id, block.page_index), []).append(record_dict(block))
    for row in rows:
        quote = _searchable((row.anchor or {}).get("quote") or "")
        before = _quote_box(earlier.get((row.document_id, row.page_index), []), quote)
        after = _quote_box(pages.get(row.page_index, []), quote)
        if before and after and all(abs(a - b) <= .02 for a, b in zip(before, after)):
            row.document_id = document.id
            row.anchor = {**row.anchor, "source_revision": document.sha256}


def personal_papers(*, supplements: bool = False) -> list:
    """Filters for the member's own bookshelves. Group reading entries and PDFs uploaded straight to a
    group live in the group space; processed supplementary materials sit beside their paper (search
    includes them)."""
    keys = ("group_share_id", "group_upload", *(() if supplements else ("supplement_of",)))
    return [func.coalesce(LibraryPaper.metadata_json[key].as_string(), "") == "" for key in keys]


def paper_filters(db, user_id: str, *, favorite=None, folder_id=None, tag=None, tags=None, supplements=False):
    filters = [LibraryPaper.user_id == user_id, LibraryPaper.deleted_at.is_(None), *personal_papers(supplements=supplements)]
    if favorite is not None:
        filters.append(LibraryPaper.favorite == favorite)
    if folder_id:
        from open_webui.utils.library.workspace import library_tree
        root, by_id, included, _ = library_tree(db, user_id)
        if folder_id not in included:
            raise HTTPException(404, "Library folder not found")
        descendants = {folder_id}
        while True:
            if folder_id == root.id:
                break  # The default bookshelf contains its direct papers; All papers includes the tree.
            children = {item.id for item in by_id.values() if item.parent_id in descendants and item.id in included}
            if children <= descendants:
                break
            descendants.update(children)
        filters.append(LibraryPaper.folder_id.in_(descendants))
    # Zotero's tag selector intersects selected tags. Legacy categories share that vocabulary.
    wanted = list(dict.fromkeys([*([tag] if tag else []), *(tags or [])]))
    if wanted:
        matches = []
        for column in (LibraryPaper.tags, LibraryPaper.metadata_json["bib"]["categories"]):
            if db.get_bind().dialect.name == "sqlite":
                values = func.json_each(column).table_valued("value")
            else:
                array = case((func.json_typeof(column) == "array", column))
                values = func.json_array_elements_text(array).table_valued("value").render_derived()
            matches.append(select(func.trim(values.c.value).label("value")).select_from(values).correlate(LibraryPaper))
        available = matches[0].union_all(matches[1]).subquery()
        matched = select(func.count(func.distinct(available.c.value))).where(available.c.value.in_(wanted))
        filters.append(matched.scalar_subquery() == len(wanted))
    return filters


def list_tags(db, user_id: str, *, folder_id=None):
    counts = Counter()
    rows = db.query(LibraryPaper.tags, LibraryPaper.metadata_json["bib"]["categories"]).filter(
        *paper_filters(db, user_id, folder_id=folder_id))
    for tags, categories in rows.yield_per(500):
        counts.update(set(_tag_vocabulary(tags, categories)))
    return {"items": [{"name": name, "count": counts[name]} for name in sorted(counts, key=str.casefold)]}


def _venue():
    bib = LibraryPaper.metadata_json["bib"]
    return func.nullif(func.lower(func.coalesce(func.nullif(bib["venue_short"].as_string(), ""),
                                                bib["venue"].as_string())), "")


def _publication_month():
    month = func.trim(LibraryPaper.metadata_json["bib"]["month"].as_string())
    return func.coalesce(
        case({str(number): number for number in range(1, 13)}, value=func.ltrim(month, "0")),
        case(MONTH_NAMES, value=func.lower(func.rtrim(month, "."))),
    )


# name → (sort expressions, natural direction). Missing values sort last in both directions.
SORTS = {
    "updated": (lambda: [LibraryPaper.updated_at], "desc"),
    "added": (lambda: [LibraryPaper.created_at], "desc"),
    "title": (lambda: [func.lower(LibraryPaper.title)], "asc"),
    "year": (lambda: [LibraryPaper.metadata_json["bib"]["year"].as_integer(), _publication_month()], "desc"),
    "journal": (lambda: [_venue()], "asc"),
    "impact": (lambda: [LibraryPaper.metadata_json["bib"]["metrics"]["impact_factor"].as_float()], "desc"),
}


def sort_order(sort: str | None):
    """"year", "year:asc" or "year:desc"; ties keep newest first, then a fixed id order."""
    name, _, direction = (sort or "updated").partition(":")
    expressions, natural = SORTS.get(name, SORTS["updated"])
    descending = (direction or natural) == "desc"
    order = [(expression.desc() if descending else expression.asc()).nulls_last() for expression in expressions()]
    return [*order, LibraryPaper.created_at.desc(), LibraryPaper.id]


def paper_query(db, user_id: str, query=None, folder_id=None, tags=None, favorite=None, *, tag=None, article_type=None):
    """Catalog scope, including descendant bookshelves and unprepared papers, for list/graph reuse."""
    rows = db.query(LibraryPaper).join(
        LibraryDocument, LibraryDocument.id == LibraryPaper.document_id,
    ).filter(LibraryDocument.user_id == user_id,
             *paper_filters(db, user_id, favorite=favorite, folder_id=folder_id, tag=tag, tags=tags))
    if article_type:
        rows = rows.filter(LibraryPaper.metadata_json["bib"]["article_type"].as_string() == article_type)
    if query and query.strip():
        rows = rows.filter(catalog_match(db, query, LibraryPaper.metadata_json["bib"],
                                        LibraryPaper.title, LibraryDocument.filename, LibraryPaper.search_text))
    return rows


def shanghai_day_bucket(column):
    shifted = column + 8 * 3600
    return column - shifted % 86400


def shanghai_day_key(epoch):
    return datetime.fromtimestamp(epoch + 8 * 3600, tz=timezone.utc).date().isoformat()


def list_papers(db, user_id: str, *, page=1, page_size=30, query=None, favorite=None, folder_id=None, tag=None,
                tags=None, article_type=None, sort="updated", timeline=False):
    rows = paper_query(db, user_id, query, folder_id, tags, favorite, tag=tag).add_entity(LibraryDocument)
    article_types = {value for value, in rows.with_entities(
        LibraryPaper.metadata_json["bib"]["article_type"].as_string()).distinct()}
    extra = {"article_types": [value for value in ARTICLE_TYPES if value in article_types]}
    if article_type:
        rows = rows.filter(LibraryPaper.metadata_json["bib"]["article_type"].as_string() == article_type)
    if timeline:
        bucket = shanghai_day_bucket(LibraryPaper.created_at)
        ascending = sort == "added:asc"
        sort = "added:asc" if ascending else "added"
        days = rows.with_entities(bucket, func.count()).group_by(bucket).order_by(
            bucket.asc() if ascending else bucket.desc()).all()
        extra["days"] = [{"day": shanghai_day_key(stamp), "count": count} for stamp, count in days]
        total = sum(count for _, count in days)
    else:
        total = rows.count()
    items = rows.options(defer(LibraryDocument.meta)).order_by(*sort_order(sort)).offset(
        (page - 1) * page_size).limit(page_size).all()
    return {"items": items, "total": total, "page": page, "page_size": page_size, **extra}


def delete_paper(db, user_id: str, paper_id: str):
    paper = require_paper(db, user_id, paper_id, lock=True)
    now = int(time.time())
    paper.deleted_at = now
    paper.updated_at = now
    db.query(LibraryJob).filter(
        LibraryJob.paper_id == paper_id, LibraryJob.user_id == user_id,
        LibraryJob.status.in_(("queued", "running")),
    ).update({"status": "cancelled", "lease_token": None, "lease_until": 0, "updated_at": now},
             synchronize_session=False)
    for job in db.query(LibraryJob).filter(LibraryJob.user_id == user_id, LibraryJob.kind == "research",
            LibraryJob.status.in_(("queued", "running"))):
        if paper_id in (job.options or {}).get("paper_ids", []):
            job.status, job.lease_token, job.lease_until, job.updated_at = "cancelled", None, 0, now
    # Personal notes go with the paper; group shares keep their own published snapshot.
    for model in (LibraryNote, LibraryAnnotation):
        db.query(model).filter_by(user_id=user_id, paper_id=paper_id).delete(synchronize_session=False)


SUPPLEMENT_TASKS = {"parse", "embed"}


def enqueue_job(db, user_id: str, paper_id: str, kind: str, model_id=None,
                options=None, idempotency_key=None, *, reasoning_effort=None, payer_id=None,
                guide_cache_effort=None, guide_group_id=None, guide_cache_only=False):
    paper = require_paper(db, user_id, paper_id, lock=True)
    document = require_document(db, paper)
    if kind not in {"parse", "layout", "recognize", "translate", "index", "embed", "render",
                    "metadata", "guide"}:
        raise HTTPException(422, "Unsupported Library task")
    if (paper.metadata_json or {}).get("supplement_of") and kind not in SUPPLEMENT_TASKS:
        raise HTTPException(422, "Supplementary PDFs support only local indexing")
    if kind == "index":
        from open_webui.utils.library import graph_client
        if graph_client.configured():
            model_id = graph_client.MODEL
            if not guide_group_id:
                guide_group_id = (paper.metadata_json or {}).get("group_upload")
                share_id = (paper.metadata_json or {}).get("group_share_id")
                if share_id:
                    from open_webui.models.library import LibraryGroupShare
                    guide_group_id = db.query(LibraryGroupShare.group_id).filter_by(
                        id=share_id, revoked_at=None).scalar()
    if kind in {"translate", "index", "recognize", "guide"} and not model_id:
        raise HTTPException(422, "Choose a model for this task")
    readable_statuses = {"ready", "no_text", "needs_ocr", "partial"} if kind in {"layout", "recognize", "embed", "guide"} else {"ready", "partial"}
    if kind != "parse" and (document.status not in readable_statuses or not document.parse_version):
        raise HTTPException(409, "Parse this PDF before starting this task")
    # The server owns source identity; a client cannot replay another revision.
    supplied_options = {key: value for key, value in (options or {}).items() if not key.startswith("_")}
    requested = {**supplied_options, "_source_revision": document.sha256,
                 "_parse_version": document.parse_version}
    if reasoning_effort is not None:
        requested["_reasoning_effort"] = reasoning_effort
    if guide_cache_effort is not None:
        requested["_guide_cache_effort"] = guide_cache_effort
    if guide_group_id is not None:
        requested["_guide_group_id"] = guide_group_id
    if kind == "guide" and guide_cache_only:
        requested["_guide_cache_only"] = True
    if payer_id is not None:
        # Only the server sets who pays (a group PI for a member's group paper); "_" options never come from clients.
        requested["_payer_id"] = str(payer_id)
    if kind in {"translate", "index", "render", "guide"}:
        scope = [paper_id]
        preparing = db.query(LibraryJob.id).join(LibraryPaper, LibraryPaper.id == LibraryJob.paper_id).join(
            LibraryDocument, LibraryDocument.id == LibraryPaper.document_id).filter(
            LibraryJob.user_id == user_id, LibraryJob.paper_id.in_(scope),
            LibraryJob.kind.in_(("parse", "recognize")), LibraryJob.status.in_(("queued", "running")),
            LibraryJob.options["_parse_version"].as_string() == LibraryDocument.parse_version).first()
        if preparing:
            raise HTTPException(409, "Wait for document recognition to finish before starting this task")
    if idempotency_key:
        previous = db.query(LibraryJob).filter_by(user_id=user_id, idempotency_key=idempotency_key).first()
        if previous is not None:
            previous_public = {k: v for k, v in (previous.options or {}).items() if not k.startswith("_")}
            if (previous.paper_id, previous.kind, previous.model_id, previous_public) != (
                paper_id, kind, model_id, supplied_options,
            ) or bool((previous.options or {}).get("_guide_cache_only")) != guide_cache_only:
                raise HTTPException(409, "This request identifier belongs to a different task")
            return previous
    now = int(time.time())
    job = LibraryJob(id=str(uuid.uuid4()), user_id=user_id, paper_id=paper_id,
                     kind=kind, model_id=model_id, options=requested, status="queued",
                     idempotency_key=idempotency_key, lease_until=0,
                     created_at=now, updated_at=now)
    try:
        with db.begin_nested():
            db.add(job)
            db.flush()
    except IntegrityError:
        if not idempotency_key:
            raise
        # Same-owner submissions can race from separate tabs.
        return enqueue_job(db, user_id, paper_id, kind, model_id, supplied_options, idempotency_key,
                           reasoning_effort=reasoning_effort, payer_id=payer_id, guide_cache_effort=guide_cache_effort,
                           guide_group_id=guide_group_id, guide_cache_only=guide_cache_only)
    return job


def require_job(db, user_id: str, job_id: str):
    job = db.query(LibraryJob).filter_by(id=job_id, user_id=user_id).first()
    if job is None:
        raise HTTPException(404, "Task not found")
    require_paper(db, user_id, job.paper_id)
    if job.kind == "research":
        for paper_id in (job.options or {}).get("paper_ids", []):
            require_paper(db, user_id, paper_id)
    return job


def require_guide_retry_payer(db, paper, document, options):
    from open_webui.utils.library import groups, supplements

    owner = paper.user_id
    payer = options.get("_payer_id") or owner
    metadata = paper.metadata_json or {}
    origin = metadata.get("supplement_of") or {}
    group_upload = metadata.get("group_upload")
    group_id = options.get("_guide_group_id") or group_upload
    if group_upload and group_id != group_upload:
        raise HTTPException(403, "The original guide's group is no longer available")
    if share_id := metadata.get("group_share_id") or origin.get("share_id"):
        share, _ = groups.require_share(db, owner, share_id)
        if group_id and group_id != share.group_id:
            raise HTTPException(403, "The original guide's group is no longer available")
        group_id = share.group_id
        revision = share.sha256
        if origin.get("share_id"):
            revision = supplements.find(supplements.items_of(share), origin.get("supplement_id"))["sha256"]
        if revision != document.sha256:
            raise HTTPException(409, "The original guide's PDF has changed")
    elif options.get("_guide_group_id") and not group_upload:
        share = db.query(LibraryGroupShare.id).filter_by(group_id=group_id, paper_id=paper.id,
                                                         sha256=document.sha256, revoked_at=None).first()
        if share is None:
            raise HTTPException(404, "The original group publication is no longer available")
    if group_id:
        groups.require_member(db, owner, group_id)
    group_funded = options.get("_payer_id") or options.get("_guide_group_id") or group_upload or (
        origin.get("share_id") and not metadata.get("supplement_copy"))
    if group_funded and (not group_id or (groups.funding_manager(db, group_id) or owner) != payer):
        raise HTTPException(403, "The original group payer no longer funds this guide")
    if payer != owner and db.get(User, payer) is None:
        raise HTTPException(403, "The original group payer is unavailable")


def _guide_retry_attempt(db, job):
    options = job.options or {}
    if "_guide_auto_retry_attempt" in options:
        return options["_guide_auto_retry_attempt"]
    key = job.idempotency_key or ""
    stages = options.get("_guide_timeout_retries")
    if stages and key.startswith(GUIDE_RETRY_KEY):
        previous = db.get(LibraryJob, key.removeprefix(GUIDE_RETRY_KEY))
        if previous is not None and (previous.result or {}).get("automatic_retry_id") == job.id:
            return len(stages)
    return 0


_GRAPH_PROGRESS_FIELDS = ("_graph_batch_plan", "graph_batches_done", "graph_batches_total")
_LOCAL_GRAPH_RETRY_ERRORS = {"local_graph_queue_timeout", "local_graph_run_timeout", "graph_queue_expired",
                             "graph_inference_timeout", "graph_process_unavailable", "graph_output_truncated",
                             "invalid_model_result"}


def guide_graph_retry_available(job, document):
    from open_webui.utils.library import graph_client

    if (job.kind != "guide" or job.status != "failed" or not job.model_id
            or job.error not in _LOCAL_GRAPH_RETRY_ERRORS or not graph_client.configured()):
        return False
    options, result = job.options or {}, job.result or {}
    count = document.page_count
    version = f"{document.sha256}:{document.parse_version}"
    translations = (result.get("pipeline") or {}).get("translations") or {}
    if (result.get("stage") != "graph" or options.get("_source_revision") != document.sha256
            or result.get("source_version") != version or translations.get("source_version") != version
            or type(count) is not int or count < 1
            or result.get("total", result.get("total_pages", count)) != count
            or result.get("failed") or result.get("failed_pages")):
        return False
    pages = set(range(count))
    if "done" not in result and isinstance(result.get("missing_pages"), list):
        return not pages.intersection(index for index in result["missing_pages"] if type(index) is int)
    return pages.issubset(index for index in result.get("done", []) if type(index) is int)


def retry_guide_job(db, user_id: str, job_id: str, *, automatic=False):
    from open_webui.models.storage import _begin_sqlite_write
    from open_webui.utils.library import guide

    _begin_sqlite_write(db)
    original = require_job(db, user_id, job_id)
    if not automatic and original.kind == "guide":
        original = db.query(LibraryJob).filter_by(id=job_id, user_id=user_id).populate_existing().with_for_update().one()
        if original.status in {"queued", "running"} and (original.options or {}).get("_guide_resume"):
            return original, False
    if original.kind != "guide" or not original.model_id or original.status not in {"failed", "partial", "completed"}:
        raise HTTPException(409, "This task cannot be retried")
    paper = require_paper(db, user_id, original.paper_id, lock=True)
    if (paper.metadata_json or {}).get("supplement_of"):
        raise HTTPException(422, "Supplementary PDFs support only local indexing")
    document = require_document(db, paper)
    options, result = original.options or {}, original.result or {}
    if document.sha256 != options.get("_source_revision"):
        raise HTTPException(409, "The original guide's PDF has changed")
    from open_webui.utils.library.funding import paper_task_group, require_group_payer, shared_guide_assignment

    if funding := shared_guide_assignment(db, original.id, paper.id):
        options = {**options, "_payer_id": funding["payer_id"], "_guide_group_id": funding["group_id"]}
    elif not options.get("_payer_id") and (paper.metadata_json or {}).get("group_share_id"):
        group_id = paper_task_group(db, paper)
        options = {**options, "_payer_id": require_group_payer(db, group_id).id, "_guide_group_id": group_id}
    require_guide_retry_payer(db, paper, document, options)

    if not automatic and original.status == "completed" and result.get("recognition_complete"):
        version = f"{document.sha256}:{document.parse_version}"
        current = (paper.metadata_json or {}).get("guide") or {}
        if current.get("job_id") != original.id or result.get("source_version") != version:
            raise HTTPException(409, "The original guide's parsed source has changed")
        return retry_missing_translations(db, paper, document, original, options=options)

    identity = f"{GUIDE_RETRY_KEY}{original.id}"
    previous = db.query(LibraryJob).filter_by(user_id=user_id, paper_id=paper.id, kind="guide", model_id=original.model_id).filter(
        or_(LibraryJob.idempotency_key == identity,
            (LibraryJob.idempotency_key == f"{LEGACY_GUIDE_RETRY_KEY}{original.id}")
            & LibraryJob.options["_guide_cache_only"].as_boolean().is_(True)),
        LibraryJob.options["_source_revision"].as_string() == document.sha256).first()
    if previous is not None:
        return previous, False

    attempt = _guide_retry_attempt(db, original)
    if automatic and attempt >= GUIDE_RETRY_LIMIT:
        raise HTTPException(409, "This guide has used all automatic retries")

    expected_version = result.get("parse_version") or options.get("_guide_saved_parse_version") or options.get("_parse_version")
    if document.parse_version != expected_version:
        raise HTTPException(409, "The original guide's parsed source has changed")
    if db.query(LibraryJob.id).filter_by(user_id=user_id, paper_id=paper.id, kind="guide").filter(
            LibraryJob.status.in_(("queued", "running", "paused"))).first():
        raise HTTPException(409, "A guide task already exists for this PDF")
    if original.error in {"interrupted", "library_provider_insufficient_quota"} and not automatic:
        _queue_interrupted_guide(db, original, int(time.time()), automatic=False)
        return original, True

    count = document.page_count
    if type(count) is not int or count < 1 or result.get("total", result.get("total_pages", count)) != count:
        raise HTTPException(409, "The original guide's page range is unavailable")
    pages = set(range(count))
    requested = options.get("page_indices")
    if requested is not None and (not isinstance(requested, list) or not requested
            or any(type(index) is not int or index not in pages for index in requested)):
        raise HTTPException(409, "The original guide's page range is unavailable")
    inherited_errors = options.get("_guide_retry_previous_errors") or {}
    requested = pages if requested is None else set(requested).union(int(index) for index in inherited_errors)
    done = {index for index in result.get("done", []) if type(index) is int and index in pages}
    if "done" not in result and isinstance(result.get("missing_pages"), list):
        done = pages - {index for index in result["missing_pages"] if type(index) is int}

    graph_retry = not automatic and guide_graph_retry_available(original, document)
    split_retry = (not graph_retry and original.error in guide.PAPER_SPLIT_RETRY_ERRORS
                   and result.get("paper_output_policy") != guide.PAPER_OUTPUT_POLICY)
    summary = graph_retry or (original.status == "failed" and result.get("stage") == "paper"
               and (split_retry or original.error in GUIDE_TRANSIENT_SUMMARY_ERRORS | guide.PAPER_SPLIT_RETRY_ERRORS
                    | {"library_task_failed", "task_failed"})
               and done == pages and not result.get("failed") and not result.get("failed_pages"))
    errors = result.get("errors") or {}
    retryable = GUIDE_AUTO_RETRY_PAGE_ERRORS
    if not automatic:
        retryable = retryable | {"recognition_failed", "invalid_model_result",
                                 "model_output_truncated", "model_content_filtered"}
        if attempt >= GUIDE_RETRY_LIMIT:
            retryable -= {GUIDE_PAGE_TRANSLATION_ERROR}
    retry_pages = {index for index in requested - done if errors.get(str(index)) in retryable}
    if not summary and (result.get("stage") not in {None, "pages", "references", "saving_pages"} or not retry_pages
                        or (original.status == "completed" and result.get("status") != "partial")):
        raise HTTPException(409, "This guide has no eligible saved work to retry")

    timeout_stage = "paper" if original.error in GUIDE_TRANSIENT_SUMMARY_ERRORS else "pages" if not summary else None
    timeout_retries = options.get("_guide_timeout_retries") or []
    if automatic and timeout_stage is None:
        raise HTTPException(409, "This guide has no eligible automatic retry")

    language = str(options.get("target_language") or "zh-CN")[:80]
    glossary = options.get("glossary") or {}
    instructions = str(options.get("instructions") or "").strip()[:8000]
    keys = {guide.page_key(document.sha256, original.model_id, language, glossary, index, instructions,
                           reasoning_effort=options.get("_guide_cache_effort")): index
            for index in sorted(pages if summary else retry_pages)}
    cached = set()
    identities = list(keys)
    for offset in range(0, len(identities), 500):
        rows = db.query(LibraryArtifact.cache_key, LibraryArtifact.data).filter(
            LibraryArtifact.kind == "guide_page", LibraryArtifact.cache_key.in_(identities[offset:offset + 500])).yield_per(16)
        cached.update(keys[key] for key, data in rows if data.get("status") == "ready"
                      and isinstance(data.get("regions"), list))

    copied = {key: value for key, value in options.items() if not key.startswith("_")}
    repair_pages = {index for index in retry_pages if errors[str(index)] == GUIDE_PAGE_TRANSLATION_ERROR}
    if summary:
        if cached != pages:
            raise HTTPException(409, "Some saved guide pages are unavailable for a summary retry")
    elif missing := sorted((retry_pages - cached) | repair_pages):
        # A newer result with the exact page key can also fill an old missing translation.
        copied["page_indices"] = missing
    else:
        raise HTTPException(409, "The timed-out pages are already saved")

    job = enqueue_job(db, user_id, paper.id, "guide", original.model_id, copied, identity,
                      reasoning_effort=options.get("_reasoning_effort"), payer_id=options.get("_payer_id"),
                      guide_cache_effort=options.get("_guide_cache_effort"), guide_group_id=options.get("_guide_group_id"),
                      guide_cache_only=summary)
    if graph_retry:
        job.options = {**job.options, "_guide_graph_only": True}
    segmented = (split_retry or (timeout_stage == "paper" and not automatic) or options.get("_guide_segmented")
                 or result.get("paper_output_policy") == guide.PAPER_OUTPUT_POLICY)
    if segmented:
        job.options = {**job.options, "_guide_segmented": True}
    delayed = automatic or bool(repair_pages)
    if delayed:
        job.options = {**job.options, "_guide_auto_retry_attempt": attempt + 1}
        # A queued job uses the indexed lease column as its earliest claim time.
        job.lease_until = math.ceil(time.time() + GUIDE_RETRY_DELAY)
        job.result = {"stage": "paper" if summary else "pages", "total": count, "done": sorted(done),
                      "automatic_retry_attempt": attempt + 1, "automatic_retry_limit": GUIDE_RETRY_LIMIT,
                      "automatic_retry_at": job.lease_until}
    elif timeout_stage or timeout_retries:
        if timeout_stage and timeout_stage not in timeout_retries:
            timeout_retries = [*timeout_retries, timeout_stage]
        job.options = {**job.options, "_guide_timeout_retries": timeout_retries}
    if summary:
        graph_progress = {key: result[key] for key in _GRAPH_PROGRESS_FIELDS if key in result}
        if graph_retry or graph_progress:
            job.result = {"stage": "graph" if graph_retry else "paper", "total": count, "done": sorted(done),
                          **(job.result or {}), **graph_progress}
    if not summary:
        # A partial guide changes the reader's parse version when it saves finished pages.
        # The retry still belongs to the original page recognition checkpoints.
        step_parse_version = options.get("_guide_step_parse_version", options["_parse_version"])
        if step_parse_version != document.parse_version:
            job.options = {**job.options, "_guide_step_parse_version": step_parse_version}
        previous_errors = {str(index): errors[str(index)] for index in requested - done - retry_pages
                           if str(index) in errors}
        if previous_errors:
            job.options = {**job.options, "_guide_retry_previous_errors": previous_errors}
            if not delayed and GUIDE_PAGE_TRANSLATION_ERROR in previous_errors.values():
                job.options = {**job.options, "_guide_auto_retry_attempt": attempt}
    return job, True


def retry_missing_translations(db, paper, document, original, *, options):
    """Resume the current guide using the original funding and only its untranslated blocks."""
    from open_webui.utils.library.model_gateway import cache_key

    language = options.get("target_language") or "zh-CN"
    stage = guide_translation_stage(db, paper, document, language, covered=True)
    missing = stage["missing_block_ids"]
    if not missing:
        raise HTTPException(409, "This guide has no missing translations")
    active = db.query(LibraryJob).filter_by(user_id=paper.user_id, paper_id=paper.id).filter(
        LibraryJob.kind.in_(("translate", "guide")),
        LibraryJob.status.in_(("queued", "running", "paused")),
        LibraryJob.options["_parse_version"].as_string() == document.parse_version,
        LibraryJob.options["target_language"].as_string() == language).all()
    for job in active:
        if (job.options or {}).get("rerecognize_source") and (job.kind == "guide"
                or set(missing).issubset(job.options.get("block_ids", []))):
            return job, False
    if active:
        raise HTTPException(409, "A translation task is already running for this paper")
    key = GUIDE_RETRY_KEY + cache_key("translation-recovery-v1", original.id, document.parse_version, sorted(missing))
    previous = db.query(LibraryJob).filter_by(user_id=paper.user_id, idempotency_key=key).first()
    if previous and previous.status not in {"failed", "cancelled"}:
        return previous, False
    while previous is not None:
        key = GUIDE_RETRY_KEY + cache_key("translation-recovery-v1", previous.id, sorted(missing))
        previous = db.query(LibraryJob).filter_by(user_id=paper.user_id, idempotency_key=key).first()
        if previous and previous.status not in {"failed", "cancelled"}:
            return previous, False
    last_recovery = db.query(LibraryJob).filter_by(user_id=paper.user_id, paper_id=paper.id, kind="translate").filter(
        LibraryJob.options["rerecognize_source"].as_boolean().is_(True),
        LibraryJob.options["_parse_version"].as_string() == document.parse_version,
        LibraryJob.options["target_language"].as_string() == language).order_by(LibraryJob.created_at.desc()).first()
    failures = ((last_recovery.result or {}).get("failed_blocks", [])
                if last_recovery is not None and last_recovery.status == "failed" else [])
    repair_pages = sorted({failure["page_index"] for failure in failures
        if failure["block_id"] in missing and failure["error"] in {
            "translation_source_unconfirmed", "translation_citations_changed", "translation_formula_changed"}})
    # Text-only retries cannot repair a clipped source or untangle PDF math glyphs.
    # Reuse the existing selected-page recognition flow, including its paid-page cache.
    retry_options = {"target_language": language, "rerecognize_source": True,
        "glossary": options.get("glossary") or {}, "instructions": options.get("instructions") or ""}
    if repair_pages:
        key = f"{GUIDE_RETRY_KEY}{original.id}"
        previous = db.query(LibraryJob).filter_by(user_id=paper.user_id, idempotency_key=key).first()
        if previous is not None:
            return previous, False
        retry_options = {**{name: value for name, value in options.items() if not name.startswith("_")},
                         **retry_options, "page_indices": repair_pages}
    else:
        retry_options["block_ids"] = missing
    job = enqueue_job(db, paper.user_id, paper.id, "guide" if repair_pages else "translate", original.model_id,
        retry_options,
        key, payer_id=options.get("_payer_id"),
        guide_group_id=options.get("_guide_group_id") or (paper.metadata_json or {}).get("group_upload"),
        guide_cache_effort=options.get("_guide_cache_effort"),
        reasoning_effort=options.get("_reasoning_effort"))
    return job, True


def _queue_interrupted_guide(db, job, now, *, automatic=True):
    attempt = _guide_retry_attempt(db, job)
    if automatic and attempt >= GUIDE_RETRY_LIMIT:
        job.status, job.error, job.lease_token, job.lease_until = "failed", "interrupted", None, 0
        job.updated_at = now
        return
    job.status, job.error, job.lease_token = "queued", None, None
    job.lease_until = now + GUIDE_RETRY_DELAY if automatic else 0
    job.updated_at = now
    job.options = {**job.options, "_guide_resume": True}
    if automatic:
        job.options = {**job.options, "_guide_auto_retry_attempt": attempt + 1}
        job.result = {**(job.result or {}), "automatic_retry_attempt": attempt + 1,
                      "automatic_retry_limit": GUIDE_RETRY_LIMIT, "automatic_retry_at": job.lease_until}


def interrupt_guide_job(job_id: str, user_id: str, lease_token: str) -> None:
    from open_webui.models.storage import _begin_sqlite_write

    with get_db() as db:
        _begin_sqlite_write(db)
        job = db.query(LibraryJob).filter_by(id=job_id, user_id=user_id, kind="guide",
                                           status="running", lease_token=lease_token).with_for_update().first()
        if job is not None:
            _queue_interrupted_guide(db, job, int(time.time()))
            db.commit()


def recover_interrupted_jobs(db, user_id: str | None = None, *, paper_id=None, now=None):
    """Requeue expired guides and end other abandoned jobs."""
    from open_webui.models.storage import _begin_sqlite_write

    _begin_sqlite_write(db)
    now = int(time.time()) if now is None else now
    rows = db.query(LibraryJob).filter(LibraryJob.status == "running", LibraryJob.lease_until < now)
    if user_id is not None:
        rows = rows.filter_by(user_id=user_id)
    if paper_id:
        rows = rows.filter_by(paper_id=paper_id)
    guides = rows.filter_by(kind="guide").populate_existing().with_for_update(skip_locked=True).all()
    for job in guides:
        _queue_interrupted_guide(db, job, now)
    db.flush()
    return len(guides) + rows.filter(LibraryJob.kind != "guide").update({
        "status": "failed", "error": "interrupted", "lease_token": None,
        "lease_until": 0, "updated_at": now,
    }, synchronize_session=False)


def cancel_job(db, user_id: str, job_id: str):
    from open_webui.models.storage import _begin_sqlite_write

    _begin_sqlite_write(db)
    job = require_job(db, user_id, job_id)
    owned = db.query(LibraryJob).filter_by(user_id=user_id, paper_id=job.paper_id)
    current = owned.filter_by(id=job.id).populate_existing().with_for_update().one()
    while current is not None:
        if current.status in {"queued", "running"}:
            current.status, current.lease_token, current.lease_until = "cancelled", None, 0
            current.updated_at = int(time.time())
        retry_id = (current.result or {}).get("automatic_retry_id")
        if not retry_id:
            break
        current = owned.filter_by(id=retry_id, kind="guide",
                                  idempotency_key=f"{GUIDE_RETRY_KEY}{current.id}").with_for_update().first()
    return job


def scoped_jobs(db):
    share_id = func.coalesce(LibraryPaper.metadata_json["group_share_id"].as_string(),
        LibraryPaper.metadata_json["supplement_of"]["share_id"].as_string())
    group = case(
        (LibraryPaper.metadata_json["supplement_copy"].as_string().is_not(None), None),
        (and_(share_id.is_not(None), LibraryGroupShare.id.is_(None)), None),
        else_=func.coalesce(LibraryGroupShare.group_id, LibraryPaper.metadata_json["group_upload"].as_string(),
                            LibraryJob.options["_guide_group_id"].as_string()))
    scope = func.coalesce("group:" + group, "user:" + LibraryJob.user_id)
    # A guide holds its scope's slot while reading pages; later stages make one call at a time.
    stage = func.coalesce(LibraryJob.result["stage"].as_string(), "pages")
    return db.query(LibraryJob.id, LibraryJob.user_id, LibraryJob.kind, LibraryJob.status,
        LibraryJob.lease_until, LibraryJob.created_at, LibraryJob.updated_at, LibraryPaper.document_id,
        scope.label("scope"), stage.label("stage")).join(LibraryPaper, LibraryPaper.id == LibraryJob.paper_id).outerjoin(
            LibraryGroupShare, and_(LibraryGroupShare.id == share_id, LibraryGroupShare.revoked_at.is_(None)))


def eligible_job_slots(db, now):
    """Serialize writers of one PDF revision and allow readers on its stable source."""
    peer, peer_paper = aliased(LibraryJob), aliased(LibraryPaper)
    same_document = select(1).select_from(peer).join(peer_paper, peer_paper.id == peer.paper_id).where(
        peer.user_id == LibraryJob.user_id, peer_paper.document_id == LibraryPaper.document_id,
        peer_paper.deleted_at.is_(None), peer.id != LibraryJob.id).correlate(LibraryJob, LibraryPaper)
    preparing = ("parse", "recognize")
    changes_source = (*preparing, "guide")
    # A running guide has saved its recognized source; embedding that version may run while the guide
    # continues. A later recognition supersedes it and the embedding's save checks the version.
    embeds_saved_guide_source = case((and_(
        LibraryJob.kind == "embed", peer.kind == "guide",
        peer.options["_guide_saved_parse_version"].as_string() == LibraryJob.options["_parse_version"].as_string(),
        peer.options["_source_revision"].as_string() == LibraryJob.options["_source_revision"].as_string()), 1), else_=0)
    conflicts = same_document.where(peer.status == "running", peer.lease_until >= now, or_(
        and_(peer.kind.in_(changes_source), embeds_saved_guide_source == 0), LibraryJob.kind.in_(changes_source),
        (peer.kind == "embed") == (LibraryJob.kind == "embed"))).exists()
    # Pending recognition precedes work on its output. A guide will enqueue
    # embeddings for the new revision, so give it the same precedence over embedding,
    # including a guide that waits for its scope's slot or its retry time.
    dependencies = same_document.where(peer.status == "queued", or_(
        and_(peer.lease_until <= now, or_(
            and_(LibraryJob.kind.not_in(preparing), peer.kind.in_(preparing)),
            and_(LibraryJob.kind == "recognize", peer.kind == "parse"))),
        and_(LibraryJob.kind == "embed", peer.kind == "guide"))).exists()
    return db.query(LibraryJob.id.label("id")).join(
        LibraryPaper, LibraryPaper.id == LibraryJob.paper_id).filter(
        LibraryJob.status == "queued", LibraryJob.lease_until <= now,
        LibraryPaper.deleted_at.is_(None), LibraryPaper.user_id == LibraryJob.user_id,
        ~conflicts, ~dependencies)


def _lock_document_jobs(db, document_id):
    if db.get_bind().dialect.name == "postgresql":
        lock = func.hashtextextended(f"library-jobs:{document_id}", 0)
        db.execute(select(func.pg_advisory_xact_lock(lock)))


def claim_job(job_id: str, user_id: str, lease_seconds: int = 300):
    from open_webui.models.storage import _begin_sqlite_write

    now = int(time.time())
    token = str(uuid.uuid4())
    with get_db() as db:
        _begin_sqlite_write(db)
        job = require_job(db, user_id, job_id)
        document_id = db.query(LibraryPaper.document_id).filter_by(id=job.paper_id, user_id=user_id).scalar()
        _lock_document_jobs(db, document_id)
        if job.kind == "guide":
            scoped = scoped_jobs(db).subquery()
            scope = db.query(scoped.c.scope).filter(scoped.c.id == job.id).scalar()
            if db.get_bind().dialect.name == "postgresql":
                lock = func.hashtextextended(f"library-guide:{scope}", 0)
                db.execute(select(func.pg_advisory_xact_lock(lock)))
            running = db.query(func.count()).select_from(scoped).filter(
                scoped.c.scope == scope, scoped.c.kind == "guide", scoped.c.status == "running",
                scoped.c.lease_until >= now, scoped.c.stage == "pages").scalar()
            if running >= GUIDE_CONCURRENCY:
                return None
        if eligible_job_slots(db, now).filter(LibraryJob.id == job.id).first() is None:
            return None
        # A lost paid call is not automatically retried: that could charge twice.
        fields = {
            "status": "running", "lease_token": token,
            "lease_until": now + lease_seconds, "updated_at": now,
        }
        if job.kind == "guide":
            result = dict(job.result or {})
            result.pop("automatic_retry_at", None)
            # A page run holds its scope slot from the claim; a summary retry reads only saved pages.
            if not (job.options or {}).get("_guide_cache_only"):
                result["stage"] = "pages"
            result.setdefault("timing", {"started_at": now})
            fields["result"] = result
        changed = db.query(LibraryJob).filter_by(id=job_id, user_id=user_id, status="queued").update(
            fields, synchronize_session=False)
        db.commit()
        if not changed:
            return None
        db.refresh(job)
        return record_dict(job)


def heartbeat_job(job_id: str, user_id: str, lease_token: str, lease_seconds: int = 300) -> bool:
    now = int(time.time())
    with get_db() as db:
        changed = db.query(LibraryJob).filter(
            LibraryJob.id == job_id, LibraryJob.user_id == user_id,
            LibraryJob.status == "running", LibraryJob.lease_token == lease_token,
            LibraryJob.lease_until >= now,
        ).update({"lease_until": now + lease_seconds, "updated_at": now}, synchronize_session=False)
        db.commit()
        return bool(changed)


def checkpoint_job(job_id: str, user_id: str, lease_token: str, apply, *, lease_seconds=300) -> bool:
    return _write_job(job_id, user_id, lease_token, apply=apply, lease_seconds=lease_seconds)


def finish_job(job_id: str, user_id: str, lease_token: str, status: str,
               result=None, error=None, apply=None, retry_guide=False) -> bool:
    if status not in {"completed", "failed", "cancelled"}:
        raise ValueError("Invalid completed task status")
    return _write_job(job_id, user_id, lease_token, status=status, result=result,
                      error=error, apply=apply, retry_guide=retry_guide)


def _write_job(job_id, user_id, lease_token, *, status=None, result=None,
               error=None, apply=None, lease_seconds=300, retry_guide=False):
    from open_webui.models.storage import _begin_sqlite_write

    with get_db() as db:
        _begin_sqlite_write(db)
        job = db.query(LibraryJob).filter(
            LibraryJob.id == job_id, LibraryJob.user_id == user_id,
            LibraryJob.status == "running", LibraryJob.lease_token == lease_token,
        ).with_for_update().first()
        now = int(time.time())
        if job is None or job.lease_until < now:
            return False
        paper = require_paper(db, user_id, job.paper_id)
        start_guide = (status == "completed" and job.kind in {"parse", "recognize"}
                       and not (job.options or {}).get("local_index"))
        if start_guide:
            _lock_document_jobs(db, paper.document_id)
        group_id = None
        funding = None
        publish_guide = status == "completed" and job.kind == "guide" and (result or {}).get("paper_key")
        if status and job.kind == "guide":
            from open_webui.utils.library.funding import shared_guide_assignment

            funding = shared_guide_assignment(db, job.id, paper.id)
        if publish_guide:
            from open_webui.utils.library import groups

            group_id = (job.options or {}).get("_guide_group_id") or (paper.metadata_json or {}).get("group_upload") or (funding or {}).get("group_id")
            if group_id:
                groups._lock_group(db, group_id)
        if status and job.kind == "guide":
            if publish_guide and not group_id:
                # If sharing committed while we waited on the paper, release
                # that lock and take the group and paper locks in order.
                with db.begin_nested() as paper_lock:
                    db.refresh(paper, with_for_update=True)
                    funding = shared_guide_assignment(db, job.id, paper.id)
                    if funding:
                        paper_lock.rollback()
                if funding:
                    group_id = funding["group_id"]
                    groups._lock_group(db, group_id)
                    db.refresh(paper, with_for_update=True)
            else:
                db.refresh(paper, with_for_update=True)
                funding = funding or shared_guide_assignment(db, job.id, paper.id)
        previous = job.result or {}
        timing = previous.get("timing") if job.kind == "guide" else None
        if apply is not None:
            apply(db, job)
        job.updated_at = now
        job.lease_until = 0 if status else now + lease_seconds
        if status:
            job.status = status
            job.lease_token = None
            # Failed/cancelled jobs retain their last actual usage and completed work.
            if result is not None or status == "completed":
                job.result = result
            job.error = error
        if previous.get("_graph_batch_plan") and "_graph_batch_plan" not in (job.result or {}):
            job.result = {**{key: previous[key] for key in _GRAPH_PROGRESS_FIELDS}, **(job.result or {})}
        if timing:
            stage = status or (job.result or {}).get("stage")
            timing = dict(timing)
            if stage:
                timing.setdefault(stage, now)
            job.result = {**(job.result or {}), "timing": timing}
        if job.kind == "guide" and (attempt := _guide_retry_attempt(db, job)):
            job.result = {**(job.result or {}), "automatic_retry_attempt": attempt,
                          "automatic_retry_limit": GUIDE_RETRY_LIMIT}
        if retry_guide:
            try:
                with db.begin_nested():
                    retry, created = retry_guide_job(db, user_id, job.id, automatic=True)
                    if created:
                        job.result = {**(job.result or {}), "automatic_retry_id": retry.id,
                                      "automatic_retry_at": retry.lease_until,
                                      "automatic_retry_limit": GUIDE_RETRY_LIMIT}
            except HTTPException:
                # Preserve the original failure when its saved work or authority changed.
                pass
        if group_id:
            db.flush()
            groups.publish_finished_guide(db, group_id, paper, job)
        if funding:
            from open_webui.utils.library.funding import settle_shared_guide

            settle_shared_guide(db, job, funding)
        if start_guide:
            db.flush()
            _enqueue_auto_guides(db, user_id, paper.document_id)
        db.commit()
        return True


def folder_visible(user_id: str, db=None) -> bool:
    """Whether the Library folder shows among the user's folders; hiding Library used to hide it too."""
    if db is None:
        with get_db() as session:
            return folder_visible(user_id, session)
    data = (record.data or {}) if (record := db.get(LibrarySetting, user_id)) else {}
    return data.get("folder_visible", data.get("enabled", True) is not False) is not False


def settings_dict(db, user_id: str):
    from open_webui.utils.library.workspace import library_folder_id
    record = db.get(LibrarySetting, user_id)
    return {"translation_model_id": None, "guide_reasoning_effort": None,
            "conversation_model_id": None, "index_model_id": None,
            "recognition_model_id": None, "auto_recognize": False,
            "target_language": "zh-CN", "glossary": {}, "translation_instructions": "", "enabled": True,
            "personal_glossary": True,
            **((record.data or {}) if record else {}), "folder_id": library_folder_id(user_id),
            "folder_visible": folder_visible(user_id, db)}


GRAPH_DOCUMENTS = 64
_GRAPH_NAME_BUDGET = 200_000
_graph_name_cache: OrderedDict = OrderedDict()
_graph_name_lock = threading.Lock()


def _graph_names(db, user_id: str, artifacts: list[tuple]) -> dict:
    """Canonical entity names/aliases per graph artifact, cached per worker by (created_at, size)."""
    names, stale = {}, {}
    with _graph_name_lock:
        for identity, signature in artifacts:
            entry = _graph_name_cache.get((user_id, identity))
            if entry and entry[0] == signature:
                _graph_name_cache.move_to_end((user_id, identity))
                names[identity] = entry[1]
            else:
                stale[identity] = signature
    stale_ids = list(stale)
    for offset in range(0, len(stale_ids), 50):
        for identity, data in db.query(LibraryArtifact.id, LibraryArtifact.data).filter(
                LibraryArtifact.id.in_(stale_ids[offset:offset + 50])):
            names[identity] = {entity["id"]: tuple(entity_keys(entity)) for entity in (data or {}).get("entities", [])
                               if isinstance(entity, dict) and entity.get("id")}
    with _graph_name_lock:
        for identity, signature in stale.items():
            _graph_name_cache[(user_id, identity)] = (signature, names.setdefault(identity, {}))
        size = sum(len(entry[1]) for entry in _graph_name_cache.values())
        while size > _GRAPH_NAME_BUDGET and _graph_name_cache:
            size -= len(_graph_name_cache.popitem(last=False)[1][1])
    return names


def _relevant(keys, query_form: str, stems: set) -> int:
    """2: a full name or alias is in the query; 1: a query word is part of a name; 0: unrelated."""
    if any(mentions(key, query_form) for key in keys):
        return 2
    return int(any(not stems.isdisjoint(key.split()) if key.isascii() else any(word in key for word in stems)
                   for key in keys))


def search(db, user_id: str, query: str, *, paper_ids=None, limit=8, folder_id=None, tag=None, tags=None, favorite=None,
           supplement_ids=(), keyword_filter=None, article_type=None):
    """Select bounded, owned current-revision candidates before graph ranking."""
    from open_webui.utils.library.search import search_library
    from open_webui.utils.library import semantic
    from open_webui.utils.user_memory.text import tokenize

    # The catalog sends [] for its unrestricted scope; keep readiness and recall aligned.
    paper_ids = paper_ids or None
    keyword_match = keyword_condition(db, LibraryPaper.metadata_json["bib"], keyword_filter) if keyword_filter else None
    if not paper_ids or folder_id or tag or tags or article_type or favorite is not None:
        selected = db.query(LibraryPaper).filter(*paper_filters(
            db, user_id, folder_id=folder_id, tag=tag, tags=tags, favorite=favorite))
        if paper_ids:
            selected = selected.filter(LibraryPaper.id.in_(paper_ids))
        if article_type:
            selected = selected.filter(LibraryPaper.metadata_json["bib"]["article_type"].as_string() == article_type)
        if keyword_match is not None:
            selected = selected.filter(keyword_match)
        papers = selected.all()
        paper_ids = [paper.id for paper in papers]
        if not paper_ids:
            return {"status": "no_results", "items": [], "results": []}
        from open_webui.utils.library.groups import processed_supplements_for_search

        supplement_ids = processed_supplements_for_search(db, user_id, papers)
        paper_ids.extend(supplement_ids)
    elif keyword_match is not None:
        parents = set(identity for identity, in db.query(LibraryPaper.id).filter(
            LibraryPaper.user_id == user_id, LibraryPaper.deleted_at.is_(None),
            LibraryPaper.id.in_(paper_ids), keyword_match))
        paper_ids = [identity for identity in paper_ids if identity in parents or
                     (identity in supplement_ids and supplement_ids[identity][0] in parents)]
    visible = func.coalesce(LibraryPaper.metadata_json["supplement_of"].as_string(), "") == ""
    paper_ids = [identity for identity, in db.query(LibraryPaper.id).filter(
        LibraryPaper.user_id == user_id, LibraryPaper.deleted_at.is_(None), LibraryPaper.id.in_(paper_ids),
        or_(visible, LibraryPaper.id.in_(supplement_ids)))]
    if not paper_ids:
        return {"status": "no_results", "items": [], "results": []}
    words = list(dict.fromkeys(tokenize(query)))[:24]
    # Stems keep the SQL prefilter aligned with BM25: "estimated" also finds "estimates".
    tokens = list(dict.fromkeys(search_term(stem(word)) for word in words))
    if not tokens:
        semantic_index = semantic.readiness(db, user_id, paper_ids=paper_ids)
        return {"status": "no_results", "items": [], "results": [], "semantic_index": semantic_index}

    def contains(column, value):
        escaped = value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        return column.ilike(f"%{escaped}%", escape="\\")

    scope = [LibraryPaper.user_id == user_id, LibraryDocument.user_id == user_id,
             LibraryPaper.deleted_at.is_(None), LibraryDocument.status.in_(("ready", "partial"))]
    if paper_ids:
        scope.append(LibraryPaper.id.in_(paper_ids))
    # The query embedding runs on the retrieval runtime while the lexical and graph legs read SQL.
    vector_recall, semantic_index = semantic.start_recall(db, user_id, query, paper_ids=paper_ids)
    # Candidate rows carry only identities; a paper's record and the PDF's page geometry are read once below.
    rows = db.query(LibraryBlock, LibraryPaper.id, LibraryDocument.id).join(
        LibraryDocument, LibraryDocument.id == LibraryBlock.document_id,
    ).join(LibraryPaper, LibraryPaper.document_id == LibraryDocument.id).filter(
        *scope, LibraryBlock.user_id == user_id,
        LibraryBlock.parse_version == LibraryDocument.parse_version,
    )
    matches = [contains(LibraryBlock.text, token) for token in tokens]
    # Rank before truncating: rare terms and repeated mentions outweigh one common word.
    total, *frequencies = rows.with_entities(func.count(LibraryBlock.id),
        *(func.coalesce(func.sum(case((match, 1), else_=0)), 0) for match in matches)).one()
    lowered = func.lower(LibraryBlock.text)

    def saturated(token):
        occurrences = (func.length(lowered) - func.length(func.replace(lowered, token, ""))) / float(len(token))
        return occurrences / (occurrences + 1.2)
    relevance = sum(math.log(1 + (total - df + 0.5) / (df + 0.5)) * saturated(token)
                    for token, df in zip(tokens, frequencies) if df)
    candidates = rows.filter(or_(*matches)).order_by(*([relevance.desc()] if any(frequencies) else []),
                                                     LibraryBlock.id).limit(1200).all()
    by_id = {block.id: block for block, _, _ in candidates}
    doc_papers = {document_id: paper_id for _, paper_id, document_id in candidates}
    # Saved translations are a lexical route into the original evidence, never replacement evidence.
    translation_column = LibraryArtifact.data["translation"].as_string()
    translated_matches = [contains(translation_column, token) for token in tokens]
    translated_weight = sum(case((match, 1), else_=0) for match in translated_matches)
    translated_rows = db.query(LibraryArtifact.data["translation"], LibraryBlock, LibraryPaper.id, LibraryDocument.id).join(
        LibraryBlock, LibraryBlock.id == LibraryArtifact.data["block_id"].as_string(),
    ).join(LibraryDocument, LibraryDocument.id == LibraryBlock.document_id).join(
        LibraryPaper, LibraryPaper.id == LibraryArtifact.paper_id,
    ).filter(
        *scope, visible, LibraryArtifact.user_id == user_id, LibraryBlock.user_id == user_id,
        LibraryArtifact.kind == "translation", LibraryArtifact.document_id == LibraryDocument.id,
        LibraryPaper.document_id == LibraryDocument.id,
        LibraryBlock.parse_version == LibraryDocument.parse_version,
        LibraryArtifact.source_version == (LibraryDocument.sha256 + ":" + LibraryDocument.parse_version),
        LibraryArtifact.data["source"].as_string() == LibraryBlock.text,
        LibraryArtifact.data["model_id"].as_string() == LibraryArtifact.model_id,
        or_(*translated_matches),
    ).order_by(translated_weight.desc(), LibraryArtifact.created_at.desc(), LibraryArtifact.id).limit(400).all()
    search_translations = {}
    for text, block, paper_id, document_id in translated_rows:
        if not isinstance(text, str) or not text.strip():
            continue
        by_id[block.id] = block
        doc_papers[document_id] = paper_id
        variants = search_translations.setdefault(block.id, [])
        if text not in variants and len(variants) < 3:
            variants.append(text[:50_000])

    vector_rank = vector_recall()
    semantic_index["retrieval"] = ("used" if vector_rank else "unavailable"
                                    if semantic_index["indexed_blocks"] else "not_used")
    if vector_rank:
        for block, paper_id, document_id in rows.filter(LibraryBlock.id.in_([identity for identity, _ in vector_rank])).all():
            by_id[block.id] = block
            doc_papers[document_id] = paper_id

    # Match entity names and aliases of every in-scope graph in Python (JSON text is escaped
    # and its keys match anything), then read the bounded set of graphs worth navigating.
    query_form = canonical(query)
    stems = {stem(word) for word in words}
    signatures = db.query(LibraryArtifact.id, LibraryArtifact.document_id, LibraryArtifact.created_at,
                          func.length(cast(LibraryArtifact.data, Text))).join(
        LibraryPaper, LibraryPaper.id == LibraryArtifact.paper_id,
    ).join(LibraryDocument, LibraryDocument.id == LibraryArtifact.document_id).filter(
        *scope, LibraryArtifact.user_id == user_id, LibraryArtifact.kind == "graph",
        LibraryPaper.document_id == LibraryDocument.id,
        LibraryArtifact.data["parse_version"].as_string() == LibraryDocument.parse_version,
        LibraryArtifact.source_version == (LibraryDocument.sha256 + ":" + LibraryDocument.parse_version),
    ).order_by(LibraryArtifact.created_at.desc(), LibraryArtifact.id).all()
    current = {}
    for identity, document_id, created_at, size in signatures:
        current.setdefault(document_id, (identity, (created_at, size)))
    names = _graph_names(db, user_id, list(current.values()))
    candidate_counts = Counter(block.document_id for block in by_id.values())
    priority = {}
    for document_id, (identity, _) in current.items():
        found = Counter(_relevant(keys, query_form, stems) for keys in names[identity].values())
        if found[2] or found[1] or document_id in candidate_counts:
            priority[document_id] = (-found[2], -found[1], -candidate_counts.get(document_id, 0), document_id)
    selected = sorted(priority, key=priority.get)[:GRAPH_DOCUMENTS]
    graph_data = dict(db.query(LibraryArtifact.document_id, LibraryArtifact.data).filter(
        LibraryArtifact.id.in_([current[document_id][0] for document_id in selected])).all()) if selected else {}
    missing = [document_id for document_id in selected if document_id not in doc_papers]
    for paper_id, document_id in (db.query(LibraryPaper.id, LibraryDocument.id).join(
            LibraryDocument, LibraryDocument.id == LibraryPaper.document_id).filter(
            *scope, LibraryDocument.id.in_(missing)).all() if missing else []):
        doc_papers.setdefault(document_id, paper_id)
    graphs, named_blocks, word_blocks = [], set(), set()
    for document_id in selected:
        if document_id not in graph_data or document_id not in doc_papers:
            continue
        graph = {**(graph_data[document_id] or {}), "user_id": user_id, "document_id": document_id}
        graphs.append(graph)
        keys, relevant_entities = names[current[document_id][0]], set()
        for entity in graph.get("entities", []):
            match = _relevant(keys.get(entity.get("id"), ()), query_form, stems)
            if match:
                relevant_entities.add(entity.get("id"))
                (named_blocks if match == 2 else word_blocks).update(entity.get("block_ids") or [])
        for relation in graph.get("relations", []):
            if relation.get("source") in relevant_entities or relation.get("target") in relevant_entities:
                word_blocks.update(item.get("block_id") for item in relation.get("evidence", []))
    if named_blocks or word_blocks:
        remaining = max(0, 2000 - len(by_id))
        named_blocks -= set(by_id) | {None}
        wanted = [*sorted(named_blocks), *sorted(word_blocks - named_blocks - set(by_id) - {None})][:remaining]
        for block, paper_id, document_id in rows.filter(LibraryBlock.id.in_(wanted)).limit(remaining).all():
            by_id[block.id] = block
            doc_papers[document_id] = paper_id
    titles = {paper.id: search_title(paper) for paper in db.query(LibraryPaper).filter(
        LibraryPaper.id.in_(set(doc_papers.values())))}
    blocks = [{**block_dict(row, paper_id=doc_papers[row.document_id]),
               "title": titles[doc_papers[row.document_id]],
               "search_translations": search_translations.get(row.id, [])} for row in by_id.values()]
    result = search_library(query, blocks, graphs, user_id=user_id,
                            document_ids=set(doc_papers), limit=20 if vector_rank else limit,
                            token_budget=16000 if vector_rank else 4000, vector_rank=vector_rank)
    if vector_rank:
        from open_webui.utils.user_memory.text import estimate_tokens
        ranked, used = [], 0
        scope = semantic.retrieval_scope(db, user_id, [item["paper_id"] for item in result["results"]])
        for item in semantic.rerank(query, result["results"], **({"scope": scope} if semantic.QUERY_INSTRUCTION else {})):
            cost = estimate_tokens(item["text"])
            if used + cost > 4000:
                continue
            ranked.append(item)
            used += cost
            if len(ranked) >= limit:
                break
        result["results"] = ranked
        result["status"] = "ready" if ranked else "no_results"
    return {**result, "items": result["results"], "semantic_index": semantic_index,
            "retrieval": {"routes": sorted({route for item in result["results"]
                                             for route in item.get("routes", [])}),
                          "graph_documents": len(graphs),
                          "graph_entities": sum(len(graph.get("entities", [])) for graph in graphs),
                          "graph_relations": sum(len(graph.get("relations", [])) for graph in graphs)}}


def library_link(user_id: str, chat_id: str) -> dict | None:
    """The paper or writing project a conversation belongs to, as saved on the chat."""
    from open_webui.utils.library.writing_tools import writing_scope_for_chat

    paper_ids = paper_scope_for_chat(user_id, chat_id)["paper_ids"]
    if paper_ids:
        return {"paper_id": paper_ids[0]}
    project_id = writing_scope_for_chat(user_id, chat_id)
    return {"project_id": project_id} if project_id else None
