"""Paper metadata, related links and citation export under /api/v1/library; included by routers.library."""

import asyncio
import hashlib
import logging
import re
import time
import uuid
from decimal import Decimal
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import Response
from pydantic import BaseModel, Field
from sqlalchemy import case, func

from open_webui.internal.db import get_db
from open_webui.models.library import LibraryArtifact, LibraryPaper
from open_webui.utils.auth import get_verified_user
from open_webui.utils.library import bibliography, metadata, references, service
from open_webui.utils.library.references import RateLimiter

router = APIRouter()
log = logging.getLogger(__name__)
_reference_limiter = RateLimiter(3.0)
_reference_fills: dict[tuple[str, str, str, int], asyncio.Task] = {}
REFERENCE_WAIT = 0.35
REFERENCE_LOOKUP_TIMEOUT = 60
REFERENCE_RECEIPT_LEASE = 120
MAX_LINKS = 20


class LinkCreate(BaseModel):
    url: str = Field(min_length=8, max_length=2000)
    title: str = Field("", max_length=300)


def _links(paper) -> list[dict]:
    return list((paper.metadata_json or {}).get("links") or [])


def _save_links(paper, links):
    paper.metadata_json = {**(paper.metadata_json or {}), "links": links}
    paper.updated_at = int(time.time())


@router.post("/papers/{paper_id}/links")
def add_link(paper_id: str, form: LinkCreate, user=Depends(get_verified_user)):
    url = form.url.strip()
    parts = urlsplit(url)
    if parts.scheme not in {"http", "https"} or not parts.netloc:
        raise HTTPException(400, "Enter an http(s) link")
    link = {"id": str(uuid.uuid4()), "url": url, "title": form.title.strip() or url,
            "kind": "wechat" if parts.hostname == "mp.weixin.qq.com" else "web", "added_at": int(time.time())}
    with get_db() as db:
        paper = service.require_paper(db, str(user.id), paper_id, lock=True)
        links = _links(paper)
        if any(item["url"] == url for item in links):
            raise HTTPException(409, "This link is already attached")
        if len(links) >= MAX_LINKS:
            raise HTTPException(409, "A paper can keep up to 20 links")
        _save_links(paper, [*links, link])
        db.commit()
        return {"link": link, "links": _links(paper)}


@router.delete("/papers/{paper_id}/links/{link_id}")
def delete_link(paper_id: str, link_id: str, user=Depends(get_verified_user)):
    with get_db() as db:
        paper = service.require_paper(db, str(user.id), paper_id, lock=True)
        links = _links(paper)
        if not any(item["id"] == link_id for item in links):
            raise HTTPException(404, "Link not found")
        # Pictures are content-addressed and may be shared by other saved articles; they stay.
        db.query(LibraryArtifact).filter_by(user_id=str(user.id), paper_id=paper.id, kind="link_article",
                                            cache_key=f"link:{link_id}").delete(synchronize_session=False)
        _save_links(paper, [item for item in links if item["id"] != link_id])
        db.commit()
        return {"links": _links(paper)}


class BibliographyForm(BaseModel):
    bib: dict = Field(default_factory=dict)


class ExportForm(BaseModel):
    paper_ids: list[str] = Field(min_length=1, max_length=1000)
    format: str = Field("bibtex", pattern="^(bibtex|ris|csljson|gbt7714|apa)$")


def _bib(paper) -> dict:
    return metadata.clean((paper.metadata_json or {}).get("bib") or {})


@router.put("/papers/{paper_id}/bibliography")
def save_bibliography(paper_id: str, form: BibliographyForm, user=Depends(get_verified_user)):
    with get_db() as db:
        paper = service.require_paper(db, str(user.id), paper_id, lock=True)
        current, submitted = _bib(paper), dict(form.bib)
        # An untouched display title is not a bibliographic edit.
        if submitted.get("title") == paper.title and not current.get("title"):
            submitted.pop("title")
        bib = metadata.user_edit(current, submitted)
        if bib.get("title"):
            paper.title = bib["title"][:1000]
        paper.metadata_json = {**(paper.metadata_json or {}), "bib": bib}
        paper.updated_at = int(time.time())
        service.refresh_search(paper)
        db.commit()
        return service.paper_dict(paper, service.require_document(db, paper))


@router.get("/papers/{paper_id}/related")
def related_papers(paper_id: str, user=Depends(get_verified_user)):
    """Citation lineage inside this reader's library, matched by DOI."""
    with get_db() as db:
        paper = service.require_paper(db, str(user.id), paper_id)
        bib = _bib(paper)
        references = {item.get("doi") for item in bib.get("references") or [] if item.get("doi")}
        own = bib.get("doi")
        rows = db.query(LibraryPaper.id, LibraryPaper.title, LibraryPaper.metadata_json).filter(
            LibraryPaper.user_id == str(user.id), LibraryPaper.deleted_at.is_(None),
            LibraryPaper.id != paper.id).limit(5000).all() if references or own else []
    cites, cited_by = [], []
    for identity, title, data in rows:
        other = (data or {}).get("bib") or {}
        item = {"id": identity, "title": title, "year": other.get("year"), "venue": other.get("venue_short") or other.get("venue")}
        if other.get("doi") and other["doi"] in references:
            cites.append(item)
        if own and any(ref.get("doi") == own for ref in other.get("references") or []):
            cited_by.append(item)
    return {"cites": cites, "cited_by": cited_by, "references": len(bib.get("references") or [])}


@router.post("/export")
def export_citations(form: ExportForm, user=Depends(get_verified_user)):
    with get_db() as db:
        order = list(dict.fromkeys(form.paper_ids))
        rows = {row.id: row for row in db.query(LibraryPaper).filter(
            LibraryPaper.user_id == str(user.id), LibraryPaper.deleted_at.is_(None), LibraryPaper.id.in_(order))}
        if len(rows) != len(order):
            raise HTTPException(404, "Paper not found")
        papers = [(rows[i].title, {**_bib(rows[i]), "title": _bib(rows[i]).get("title") or rows[i].title})
                  for i in order]
    text, mime, extension = bibliography.export(papers, form.format)
    name = f"library-{time.strftime('%Y%m%d')}.{extension}"
    return Response(text.encode("utf-8"), media_type=mime if "charset" in mime else f"{mime}; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="{name}"'})


# ---------------------------------------------------------------- AI 导读

def _guide_cost_estimates(db, model_id: str, work: list[tuple[int, int, bool]]) -> list[dict]:
    """Price (pages, new pages, needs paper summary) using prior runs or the model's published rates."""
    from open_webui.models.library import LibraryJob

    if not work:
        return []
    jobs = db.query(LibraryJob.result).filter(LibraryJob.kind == "guide", LibraryJob.model_id == model_id,
                                              LibraryJob.status == "completed").order_by(
        LibraryJob.updated_at.desc()).limit(200).all()
    page_samples, papers = [], []
    for (result,) in jobs:
        result = result or {}
        read = result.get("pages", 0) - result.get("reused_pages", 0)
        cost = result.get("pages_cost", result.get("cost", 0) - result.get("paper_cost", 0))
        if read > 0 and cost > 0:
            page_samples.append((read, cost))
        if result.get("graph_mode") == "guide" and (result.get("paper_cost") or 0) > 0:
            papers.append(result["paper_cost"])
    page_cost = sum(cost for _, cost in page_samples) / sum(n for n, _ in page_samples) if page_samples else None
    paper_cost = sum(papers) / len(papers) if papers else None
    paper_rate = None
    if page_cost is None or (paper_cost is None and any(needs_record for _, _, needs_record in work)):
        # No finished run for this model yet: price typical token counts with the published rates
        # (per million tokens). A page image is about 3k input tokens and 5k output tokens.
        from open_webui.utils.model_prices import published_price

        price = published_price(model_id)
        if price.get("mode") == "tokens":
            from open_webui.utils.billing_policy import billing_model_metadata, model_cost_multiplier
            from open_webui.utils.billing_settings import load_billing_settings

            settings, revision = load_billing_settings()
            multiplier = float(model_cost_multiplier(model_id, billing_model_metadata(model_id, revision=revision), settings=settings))
            def rate(prompt, output):
                return multiplier * (prompt * price["input"] + output * price["output"]) / 1_000_000
            page_cost = page_cost if page_cost is not None else rate(3000, 5000)
            if paper_cost is None:
                paper_rate = rate
        elif page_cost is not None and paper_cost is None:
            paper_cost = page_cost * 2
    estimates = []
    for pages, new_pages, needs_record in work:
        record_cost = paper_cost
        if needs_record and paper_rate is not None:
            record_cost = paper_rate(1500 * pages + 3000, 6000)
        if (new_pages and page_cost is None) or (needs_record and record_cost is None):
            estimates.append({"available": False})
            continue
        record_cost = record_cost if needs_record else 0
        total = (page_cost or 0) * new_pages + record_cost
        estimates.append({"available": True, "page_cost": round(page_cost or 0, 6),
                          "paper_cost": round(record_cost, 6), "graph_cost": 0,
                          "total": round(total, 6), "low": round(total * 0.8, 6), "high": round(total * 1.3, 6),
                          "samples": len(page_samples)})
    return estimates


def _estimate(db, paper, document, model_id: str | None, target_language: str, pages: int | None = None,
              *, terms=None, page_indices=None, reasoning_effort=None, group_id: str | None = None,
              citation_repair_limit: float | None = None) -> dict:
    from open_webui.utils.library import guide
    from open_webui.utils.library.groups import effective_translation, guide_vocabulary

    pages = pages or document.page_count or 0
    selected = set(range(pages) if page_indices is None else page_indices)
    if any(index < 0 or index >= pages for index in selected):
        raise HTTPException(422, "Invalid page selection")
    base = {"pages": len(selected), "available": False}
    if not model_id or not pages:
        return base
    # The same terms the job will use, so the reuse count matches what the run reuses.
    if terms is None:
        terms = effective_translation(db, paper.user_id, paper.id)
    keys = [guide.page_key(document.sha256, model_id, target_language, terms["glossary"], i, terms["instructions"],
                           reasoning_effort=reasoning_effort)
            for i in range(pages)]
    cached = dict(db.query(LibraryArtifact.cache_key, func.min(LibraryArtifact.id)).filter(
        LibraryArtifact.kind == "guide_page", LibraryArtifact.cache_key.in_(keys)).group_by(LibraryArtifact.cache_key).all())
    new_pages = sum(keys[i] not in cached for i in selected)
    needs_record = len(cached) + new_pages == pages
    if len(cached) == pages:
        # Legacy page JSON can contain an escaped NUL in PDF text. Decode it in Python.
        fingerprints = {key: data.get("recognition_key") or guide.cache_key(data["regions"])
                        for key, data in db.query(LibraryArtifact.cache_key, LibraryArtifact.data)
                        .filter(LibraryArtifact.id.in_(cached.values())).yield_per(16)}
        if len(fingerprints) == pages:
            vocabulary = guide_vocabulary(db, paper, group_id=group_id) if group_id else guide_vocabulary(db, paper)
            record_key = guide.paper_key(document.sha256, model_id, target_language, [fingerprints[key] for key in keys],
                                         reasoning_effort=reasoning_effort, vocabulary=vocabulary)
            needs_record = db.query(LibraryArtifact.id).filter_by(kind="guide_paper", cache_key=record_key).first() is None
        else:
            new_pages = sum(keys[i] not in fingerprints for i in selected)
            needs_record = len(fingerprints) + new_pages == pages
    estimate = {**base, "reusable": len(selected) - new_pages,
                **_guide_cost_estimates(db, model_id, [(pages, new_pages, needs_record)])[0]}
    if citation_repair_limit is not None and estimate["available"] and new_pages:
        from open_webui.utils.library.guide_citation_repair import quote

        if (cost := quote(model_id)) is not None and cost <= citation_repair_limit:
            estimate.update(citation_repair_cost=cost, high=round(estimate["high"] + cost, 6))
    return estimate


class GuideEstimateOptions(BaseModel):
    model_id: str = Field(min_length=1, max_length=300)
    target_language: str = Field(min_length=2, max_length=40)
    glossary_tables_off: list[str] = Field(default_factory=list, max_length=400)
    personal_glossary: bool = True
    page_indices: list[int] | None = Field(None, min_length=1)
    reasoning_effort: str | None = Field(None, max_length=16)


@router.post("/papers/{paper_id}/guide/estimate")
def estimate_guide(request: Request, paper_id: str, form: GuideEstimateOptions, user=Depends(get_verified_user)):
    from open_webui.utils.library.funding import paper_task_group, require_group_payer
    from open_webui.utils.library.group_analysis import balance, over_budget
    from open_webui.utils.library.groups import effective_translation
    from open_webui.utils.library.model_gateway import funded_model_catalog, guide_reasoning_selection

    with get_db() as db:
        reader = str(user.id)
        paper = service.require_paper(db, reader, paper_id)
        group_id = paper_task_group(db, paper)
        payer = require_group_payer(db, group_id) if group_id else user
        catalog = funded_model_catalog(request, user, payer)
        if group_id and form.model_id not in catalog:
            raise HTTPException(403, "Model not found")
        terms = effective_translation(db, reader, paper_id, tables_off=form.glossary_tables_off,
                                      personal_glossary=form.personal_glossary)
        _, cache_effort = guide_reasoning_selection(catalog, service.settings_dict(db, reader), form.model_id,
            form.reasoning_effort, inherit_saved="reasoning_effort" not in form.model_fields_set)
        estimate = _estimate(db, paper, service.require_document(db, paper), form.model_id, form.target_language,
                             terms=terms, page_indices=form.page_indices, reasoning_effort=cache_effort, group_id=group_id,
                             citation_repair_limit=float("inf"))
        credit = balance(str(payer.id))
        return {"estimate": estimate, "balance": credit if payer.id == reader else None,
                "over_budget": over_budget(estimate, credit),
                **({"paid_by_name": payer.name} if payer.id != reader else {})}


@router.get("/papers/{paper_id}/guide")
def guide_status(paper_id: str, model_id: str | None = None, user=Depends(get_verified_user),
                 request: Request = None):
    from open_webui.models.library import LibraryJob
    from open_webui.utils.library.model_gateway import default_library_model, guide_reasoning_selection, library_model_catalog

    catalog = library_model_catalog(request, user) if request is not None else {}
    with get_db() as db:
        paper = service.require_paper(db, str(user.id), paper_id)
        document = service.require_document(db, paper)
        settings = service.settings_dict(db, str(user.id))
        language = settings.get("target_language") or "zh-CN"
        model_id = model_id or settings.get("translation_model_id") or default_library_model(catalog, "guide")
        _, cache_effort = guide_reasoning_selection(catalog, settings, model_id) if model_id else (None, None)
        latest = {}
        for kind in ("guide", "index"):
            row = db.query(LibraryJob).filter_by(user_id=str(user.id), paper_id=paper_id, kind=kind).order_by(
                LibraryJob.created_at.desc(), LibraryJob.updated_at.desc(),
                case((LibraryJob.result["automatic_retry_id"].as_string().is_not(None), 1), else_=0),
                LibraryJob.id.desc()).first()
            latest[kind] = {key: getattr(row, key) for key in ("id", "status", "result", "error", "model_id",
                                                                "created_at", "updated_at")} if row else None
            if row and service.guide_graph_retry_available(row, document):
                latest[kind]["retry_graph"] = True
        from open_webui.utils.library.group_analysis import balance

        metadata = paper.metadata_json or {}
        private = not (metadata.get("group_share_id") or metadata.get("group_upload"))
        return {"guide": (paper.metadata_json or {}).get("guide"), "job": latest["guide"], "graph": latest["index"],
                "summary": ((paper.metadata_json or {}).get("bib") or {}).get("summary"),
                "estimate": _estimate(db, paper, document, model_id, language,
                                      **({"reasoning_effort": cache_effort} if cache_effort else {})),
                "model_id": model_id,
                "target_language": language, "balance": balance(str(user.id)) if private else None}


def _artifact_items(db, paper_id: str, user_id: str, document, kind: str) -> list[dict]:
    row = service.current_artifact(db, paper_id, user_id, document, kind)
    return [dict(item) for item in (row.data or {}).get("items", [])] if row else []


def _items(paper_id: str, user_id: str, kind: str) -> list[dict]:
    with get_db() as db:
        paper = service.require_paper(db, user_id, paper_id)
        document = service.require_document(db, paper)
        return _artifact_items(db, paper_id, user_id, document, kind)


@router.get("/papers/{paper_id}/materials")
def list_materials(paper_id: str, user=Depends(get_verified_user)):
    from open_webui.utils.library.material_sources import native_table
    items, path = service.read_material_items(paper_id, str(user.id))
    for table in items:
        if (table.get("kind") != "table" or not table.get("crop_available")
                or table.get("bbox_source") not in {"text_layer", "structure", "ocr"}):
            continue
        try:
            source = native_table(str(path), table["page_index"], tuple(table["bbox"]))
        except (OSError, RuntimeError, ValueError):
            continue
        if source:
            table.update(text=source, text_source="pdf_cells")
    return {"items": items}


@router.get("/papers/{paper_id}/materials/{index}/image")
async def material_image(paper_id: str, index: int, original: bool = False, user=Depends(get_verified_user)):
    import base64

    from open_webui.utils.library.layout import crop_page

    items, path = await asyncio.to_thread(service.read_material_items, paper_id, str(user.id), index)
    item = items[0]
    if item.get("crop_available") is False or item.get("bbox_source") == "page":
        raise HTTPException(404, "Material region is not available; view the original page")
    box = item["bbox"]
    if original and item.get("kind") == "figure":
        from open_webui.utils.library.material_sources import original_figure
        svg = await asyncio.to_thread(original_figure, path, item["page_index"], box)
        return Response(svg, media_type="image/svg+xml", headers={"Cache-Control": "private, max-age=86400",
            "Content-Security-Policy": "default-src 'none'; img-src data:; style-src 'unsafe-inline'; sandbox"})
    # A small margin keeps axis labels and equation numbers that sit on the box edge.
    margin = [max(0, box[0] - 0.01), max(0, box[1] - 0.01), min(1, box[2] + 0.01), min(1, box[3] + 0.01)]
    crop = await asyncio.to_thread(crop_page, path, item["page_index"], margin, max_pixels=1600)
    data = base64.b64decode(crop["image"].split(",", 1)[1])
    media = crop["image"].split(";", 1)[0].removeprefix("data:")
    return Response(data, media_type=media, headers={"Cache-Control": "private, max-age=86400"})


@router.get("/papers/{paper_id}/references")
def list_references(paper_id: str, user=Depends(get_verified_user)):
    from open_webui.utils.library import storage
    from open_webui.utils.library.citation_style import citation_styles

    with get_db() as db:
        paper = service.require_paper(db, str(user.id), paper_id)
        document = service.require_document(db, paper)
        items = references.visible_items(db, paper, document)
        styles = citation_styles(str(storage.get_document_path(document)), document.sha256)
    return {"items": [references.reader_item(item, index) for index, item in items.items()], "citation_styles": styles}


def _reference_items(paper_id, user_id):
    with get_db() as db:
        paper = service.require_paper(db, user_id, paper_id)
        document = service.require_document(db, paper)
        version = f"{document.sha256}:{document.parse_version}"
        return references.visible_items(db, paper, document), version


@router.get("/papers/{paper_id}/references/abstracts")
async def reference_abstracts(paper_id: str, request: Request, indices: str = "", user=Depends(get_verified_user)):
    """Fill and persist abstracts for the currently viewed citation cards."""
    from open_webui.utils.library import references

    if len(indices) > 100 or not re.fullmatch(r"\d+(?:,\d+){0,7}", indices):
        raise HTTPException(422, "Choose up to eight reference cards")
    selected = list(dict.fromkeys(int(value) for value in indices.split(",")))
    user_id = str(user.id)
    items, version = await asyncio.to_thread(_reference_items, paper_id, user_id)
    if any(index not in items for index in selected):
        raise HTTPException(404, "Reference not found")
    def pending(item):
        return references.due(item) or references.ai_due(item)

    def reply(items, waiting=(), retry_after=2):
        return {"items": [{**references.reader_item(items[index], index), **({"abstract_pending": True} if index in waiting else {})}
                          for index in selected if index in items],
                **({"retry_after": retry_after} if waiting else {})}

    keys = {index: (user_id, paper_id, version, index) for index in selected if pending(items[index])}
    if not keys:
        return reply(items)
    tasks = {index: _reference_fills[key] for index, key in keys.items() if key in _reference_fills}
    missing = [index for index in keys if index not in tasks]
    retry_after = 2
    if missing:
        wait = _reference_limiter.acquire(user_id)
        if wait > 0:
            retry_after = max(1, int(wait) + 1)
        else:
            task = asyncio.create_task(_fill_references(
                request, user, paper_id, version, {index: items[index] for index in missing}))
            for index in missing:
                key = keys[index]
                tasks[index] = _reference_fills[key] = task
                task.add_done_callback(lambda done, key=key: _reference_fills.pop(key, None)
                                       if _reference_fills.get(key) is done else None)
    if tasks:
        await asyncio.wait(set(tasks.values()), timeout=REFERENCE_WAIT, return_when=asyncio.FIRST_COMPLETED)
    current, current_version = await asyncio.to_thread(_reference_items, paper_id, user_id)
    if version != current_version:
        return {"items": []}
    waiting = {index for index in keys if index in current and pending(current[index])
               and (index not in tasks or not tasks[index].done())}
    return reply(current, waiting, retry_after)


def _claim_reference_receipt(user, paper_id, kind, identity, *, payer_id=None, version=None, check_credit=None):
    with get_db() as db:
        paper = service.require_paper(db, str(user.id), paper_id, lock=True)
        document = service.require_document(db, paper)
        current_version = f"{document.sha256}:{document.parse_version}"
        if version is not None and version != current_version:
            raise HTTPException(409, "Document version changed")
        payer = _reference_payer(db, paper, user)
        if payer_id is not None and payer.id != payer_id:
            raise HTTPException(409, "Group payer changed")
        key = hashlib.sha256(f"{current_version}\n{payer.id}\n{identity}".encode()).hexdigest()
        cache_key = f"reference-{kind}:{key}"
        row = db.query(LibraryArtifact).filter_by(user_id=paper.user_id, paper_id=paper.id, cache_key=cache_key).first()
        now = int(time.time())
        if row is not None and ("answer" in row.data or row.data["claimed_at"] + REFERENCE_RECEIPT_LEASE > now):
            return payer, row.id, row.data, False
        if check_credit is not None:
            check_credit(str(payer.id))
        if row is None:
            row = LibraryArtifact(id=str(uuid.uuid4()), user_id=paper.user_id, paper_id=paper.id,
                document_id=document.id, kind=f"reference_{kind}", source_version=current_version,
                cache_key=cache_key, data={}, created_at=now)
            db.add(row)
        row.data = {"claimed_at": now}
        row_id, data = row.id, row.data
        db.commit()
        return payer, row_id, data, True


def _save_reference_receipt(row_id, claim, **answer):
    with get_db() as db:
        row = db.query(LibraryArtifact).filter_by(id=row_id).with_for_update().first()
        if row is None or row.data != claim:
            raise HTTPException(409, "Reference lookup changed")
        row.data = {**claim, **answer}
        db.commit()
        return row.data


def _reference_payer(db, paper, user):
    from open_webui.utils.library import groups
    from open_webui.utils.library.funding import share_payer

    share_id = (paper.metadata_json or {}).get("group_share_id")
    if not share_id:
        return user
    groups.require_share(db, str(user.id), share_id)
    payer_id = share_payer(db, share_id, str(user.id))
    if payer_id:
        from open_webui.models.users import Users

        payer = Users.get_user_by_id(payer_id, db=db)
        if payer is None:
            raise HTTPException(404, "Group payer not found")
        return payer
    return user


def _reference_completion(request, user, paper_id, version=None):
    from open_webui.routers.dsh_web import _initial_authorized_model_id
    from open_webui.utils.library import model_gateway

    with get_db() as db:
        payer = _reference_payer(db, service.require_paper(db, str(user.id), paper_id), user)
        settings = service.settings_dict(db, str(user.id))
    catalog = model_gateway.library_model_catalog(request, user)
    if payer.id != user.id:
        allowed = model_gateway.library_model_catalog(request, payer)
        catalog = {model_id: model for model_id, model in catalog.items() if model_id in allowed}
    if not catalog:
        return None
    model_id = settings.get("translation_model_id")
    if model_id not in catalog:
        model_id = (model_gateway.default_library_model(catalog, "translate")
                    or _initial_authorized_model_id(request, catalog))
    if not model_id:
        return None

    async def verify(system, prompt):
        current, receipt_id, data, claimed = await asyncio.to_thread(
            _claim_reference_receipt, user, paper_id, "verification", f"{model_id}\n{system}\n{prompt}",
            payer_id=payer.id, version=version)
        if not claimed:
            if "answer" in data:
                return {"text": data["answer"]}
            raise HTTPException(409, "Reference verification in progress")
        complete = model_gateway.openwebui_complete(request, current, job_id=f"reference-{receipt_id}",
                                                    purpose="reference_abstract", reasoning_effort="off", timeout_seconds=20)
        verified = await complete(model_id, system, prompt)
        await asyncio.to_thread(_save_reference_receipt, receipt_id, data, answer=verified["text"])
        return verified

    return verify


def _reference_search(user, paper_id, version=None):
    """Professional search for abstracts the free sources lack, charged to the reference payer per answered query."""
    from open_webui.utils.professional_search import load_professional_search

    config = load_professional_search()
    if not config.enabled or not config.key.get_secret_value():
        return None

    async def search(query):
        import aiohttp

        from open_webui.models.credits import AddCreditForm, Credits, SetCreditFormDetail
        from open_webui.utils.credit.utils import ensure_sufficient_credit
        from open_webui.utils.professional_search import query_professional_search

        try:
            payer, receipt_id, data, claimed = await asyncio.to_thread(
                _claim_reference_receipt, user, paper_id, "search", query, version=version,
                check_credit=ensure_sufficient_credit)
            if claimed:
                result = await query_professional_search(config, query)
                data = await asyncio.to_thread(_save_reference_receipt, receipt_id, data,
                    answer=result["items"], price=str(config.price if result["total"] else 0), occurred_at=int(time.time()))
        except (HTTPException, aiohttp.ClientError, TimeoutError):
            return None
        if "answer" not in data:
            return None
        price = Decimal(data["price"])
        if price:
            receipt = f"library-reference-search:{receipt_id}"
            usage = {"configured_tool_request_id": receipt, "configured_tool_billing_source": "configured_tool",
                     "wanglab_credit_model_id": "web_research", "wanglab_web_tool": {"tool": "web_research", "quantity": 1},
                     "total_cost": str(price), "total_price": str(price), "price_source": "configured_tool"}
            await asyncio.to_thread(Credits.add_credit_by_user_id_once, AddCreditForm(
                user_id=payer.id, amount=-price, idempotency_key=receipt, occurred_at=data["occurred_at"],
                detail=SetCreditFormDetail(api_path=f"/api/v1/library/papers/{paper_id}/references/abstracts",
                    api_params={"model": {"id": "web_research", "name": "web_research"}},
                    usage=usage, desc="Professional search")))
        return data["answer"]

    return search


async def _fill_references(request, user, paper_id: str, version: str, wanted: dict[int, dict]):
    from open_webui.utils.library import reference_web, references

    async def save(results):
        await asyncio.to_thread(_save_references, str(user.id), paper_id, version, results)

    async def save_found(items):
        found = [(index, asked, result) for (index, asked), result in zip(wanted.items(), items) if result.get("abstract")]
        if found:
            await save(found)

    try:
        async with asyncio.timeout(REFERENCE_LOOKUP_TIMEOUT):
            filled = await reference_web.aps_abstracts(list(wanted.values()))
            await save_found(filled)
            filled = await references.with_abstracts(filled)
            await save_found(filled)
            if any(references.ai_due(item) for item in filled):
                try:
                    complete = await asyncio.to_thread(_reference_completion, request, user, paper_id, version)
                except HTTPException:
                    complete = None
                search = await asyncio.to_thread(_reference_search, user, paper_id, version) if complete else None
                filled = await reference_web.fill(filled, complete, search=search)
            await save(list(zip(wanted, wanted.values(), filled)))
    except Exception:
        log.exception("Reference abstracts for paper %s failed", paper_id)
        retry = int(time.time()) + reference_web.RETRY_SOON
        try:
            await save([(index, asked, {**asked, "locator_checked_at": int(time.time()), "abstract_retry_at": retry,
                                        "abstract_ai_retry_at": retry, "abstract_web_checked_at": int(time.time())})
                        for index, asked in wanted.items()])
        except Exception:
            log.exception("Could not defer reference abstracts for paper %s", paper_id)


def _save_references(user_id: str, paper_id: str, version: str, results: list[tuple[int, dict, dict]]):
    """Re-read after the network call so concurrent guide runs, source updates or edits keep ownership."""
    from open_webui.utils.library import references

    with get_db() as db:
        paper = service.require_paper(db, user_id, paper_id, lock=True)
        document = service.require_document(db, paper)
        if version != f"{document.sha256}:{document.parse_version}":
            return
        row, current, visible = references.reference_rows(db, paper, document)
        changed = False
        for index, asked, result in results:
            if (index in visible and not current[index].get("abstract")
                    and all(current[index].get(key) == asked.get(key)
                            for key in ("label", "number", "page_index", "title", "doi", "text", "authors", "year"))):
                current[index] = references.merge_found(current[index], result)
                changed = True
        if changed:
            if row is None:
                row = LibraryArtifact(id=str(uuid.uuid4()), user_id=user_id, paper_id=paper_id,
                    document_id=document.id, kind="printed_references", source_version=version,
                    cache_key=f"printed-references:{version}", data={}, created_at=int(time.time()))
                db.add(row)
            row.data = {**row.data, "items": current}
            db.commit()


# ---------------------------------------------------------------- citation formats and refresh

@router.get("/papers/{paper_id}/citation")
def paper_citation(paper_id: str, user=Depends(get_verified_user)):
    """The paper's citation in every export format, ready to copy."""
    with get_db() as db:
        paper = service.require_paper(db, str(user.id), paper_id)
        bib = _bib(paper)
        return {"formats": bibliography.citations(paper.title, {**bib, "title": bib.get("title") or paper.title})}


@router.post("/papers/{paper_id}/bibliography/refresh")
async def refresh_bibliography(paper_id: str, user=Depends(get_verified_user)):
    """Free publisher refresh by the paper's own DOI or title: published details and citation counts."""
    with get_db() as db:
        paper = service.require_paper(db, str(user.id), paper_id)
        current, title = _bib(paper), paper.title
    try:
        record, source, counts = await metadata.refresh(current, title)
    except ValueError as error:
        raise HTTPException(502, "The publisher lookup is unavailable. Try again later.") from error
    with get_db() as db:
        paper = service.require_paper(db, str(user.id), paper_id, lock=True)
        document = service.require_document(db, paper)
        before = _bib(paper)
        bib = metadata.apply_refresh(before, record, source=source, counts=counts)
        changed = sorted(field for field in metadata.REFRESH_FIELDS if before.get(field) != bib.get(field))
        metadata.store(paper, document, bib)
        paper.updated_at = int(time.time())
        db.commit()
        return {"found": record is not None, "source": source, "changed": changed,
                "paper": service.paper_dict(paper, document)}
