"""Paper metadata, related links and citation export under /api/v1/library; included by routers.library."""

import asyncio
import logging
import re
import time
import uuid
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import Response
from pydantic import BaseModel, Field

from open_webui.internal.db import get_db
from open_webui.models.library import LibraryArtifact, LibraryPaper
from open_webui.utils.auth import get_verified_user
from open_webui.utils.library import bibliography, metadata, service, wechat

router = APIRouter()
log = logging.getLogger(__name__)
# One explicit article per request and per user; never an account crawl.
_article_limiter = wechat.RateLimiter(20.0)
_reference_limiter = wechat.RateLimiter(3.0)
_reference_fills: dict[str, asyncio.Task] = {}
REFERENCE_WAIT = 8
ARTICLE_ERRORS = {
    "unsupported_article_url": (400, "Use the article link copied from WeChat"),
    "article_unavailable": (404, "This WeChat article was deleted or is no longer available"),
    "article_too_large": (413, "This WeChat article is too large to save"),
    "article_verification_required": (502, "WeChat asked for verification. Open the link in WeChat, then try again later."),
    "article_redirect_rejected": (502, "WeChat redirected this link elsewhere; it was not followed"),
    "article_fetch_failed": (502, "Could not reach WeChat. Try again later."),
}
MAX_LINKS = 20


class LinkCreate(BaseModel):
    url: str = Field(min_length=8, max_length=2000)
    title: str = Field("", max_length=300)


def _links(paper) -> list[dict]:
    return list((paper.metadata_json or {}).get("links") or [])


def _save_links(paper, links):
    paper.metadata_json = {**(paper.metadata_json or {}), "links": links}
    paper.updated_at = int(time.time())


def _image_base(paper_id: str, link_id: str) -> str:
    return f"/api/v1/library/papers/{paper_id}/links/{link_id}/images/"


async def _local_article(article: dict, paper_id: str, link_id: str) -> tuple[str, list[str], int]:
    """Download the article's pictures once and point its Markdown at the stored copies."""
    from open_webui.utils.library import articles

    downloaded = await wechat.fetch_images(article.get("images") or [])
    names = {index: await asyncio.to_thread(articles.save_image, item["sha256"], item["type"], item["data"])
             for index, item in downloaded.items()}
    base = _image_base(paper_id, link_id)

    def local(match):
        name = names.get(int(match.group(2)))
        return f"![{match.group(1)}]({base}{name})" if name else ""
    markdown = re.sub(r"!\[([^\]\n]*)\]\(" + re.escape(wechat.IMAGE_REF) + r"(\d+)\)", local, article.get("markdown") or "")
    return markdown, list(dict.fromkeys(names.values())), len(article.get("images") or []) - len(names)


@router.post("/papers/{paper_id}/links")
async def add_link(paper_id: str, form: LinkCreate, user=Depends(get_verified_user)):
    from open_webui.utils.library import articles

    url = form.url.strip()
    if urlsplit(url).scheme not in {"http", "https"} or not urlsplit(url).netloc:
        raise HTTPException(400, "Enter an http(s) link")
    with get_db() as db:
        paper = service.require_paper(db, str(user.id), paper_id)
        if len(_links(paper)) >= MAX_LINKS:
            raise HTTPException(409, "A paper can keep up to 20 links")
        if any(item["url"] in {url, url.split("#", 1)[0]} for item in _links(paper)):
            raise HTTPException(409, "This link is already attached")
        doi = ((paper.metadata_json or {}).get("bib") or {}).get("doi")
    link = {"id": str(uuid.uuid4()), "url": url, "kind": "web", "title": form.title.strip() or url,
            "added_at": int(time.time())}
    article = None
    if urlsplit(url).netloc.endswith("mp.weixin.qq.com"):
        try:
            link["url"] = wechat.validate_url(url)
        except ValueError as error:
            raise HTTPException(400, "Use the article link copied from WeChat") from error
        with get_db() as db:
            if any(item["url"] == link["url"] for item in _links(service.require_paper(db, str(user.id), paper_id))):
                raise HTTPException(409, "This link is already attached")
        wait = _article_limiter.acquire(str(user.id))
        if wait > 0:
            raise HTTPException(429, "Wait a moment before fetching another article")
        try:
            article = await wechat.fetch_article(link["url"])
        except ValueError as error:
            status, detail = ARTICLE_ERRORS.get(str(error), ARTICLE_ERRORS["article_fetch_failed"])
            raise HTTPException(status, detail) from error
        markdown, images, missing = await _local_article(article, paper_id, link["id"])
        dois = [item.lower() for item in article.get("dois") or []]
        link.update(kind="wechat", title=article["title"] or link["title"], account=article.get("account"),
                    author=article.get("author"), published_at=article.get("published_at"),
                    summary=(article.get("summary") or "")[:500], cover_url=article.get("cover_url"),
                    dois=dois[:10], doi_match=(doi.lower() in dois) if doi else None,
                    fetched_at=article.get("fetched_at"), images=len(images), images_missing=missing,
                    cleaned=False)
    with get_db() as db:
        paper = service.require_paper(db, str(user.id), paper_id, lock=True)
        links = _links(paper)
        if any(item["url"] == link["url"] for item in links):
            raise HTTPException(409, "This link is already attached")
        if article is not None:
            # Kept with the paper: read locally, cleaned on request and searched with the paper.
            db.add(LibraryArtifact(id=str(uuid.uuid4()), paper_id=paper.id, document_id=paper.document_id,
                user_id=str(user.id), kind="link_article", cache_key=f"link:{link['id']}", model_id=None,
                source_version="link", data={"link_id": link["id"], "url": link["url"], "title": link["title"],
                                             "text": article.get("text", ""), "markdown": markdown,
                                             "original_markdown": markdown, "images": images,
                                             "passages": articles.passages(markdown),
                                             "links": article.get("links", [])},
                created_at=int(time.time())))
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


def _article_row(db, user_id: str, paper_id: str, link_id: str):
    service.require_paper(db, user_id, paper_id)
    row = db.query(LibraryArtifact).filter_by(user_id=user_id, paper_id=paper_id, kind="link_article",
                                              cache_key=f"link:{link_id}").first()
    if row is None:
        raise HTTPException(404, "Article text not found")
    return row


@router.get("/papers/{paper_id}/links/{link_id}/article")
def link_article(paper_id: str, link_id: str, user=Depends(get_verified_user)):
    with get_db() as db:
        data = dict(_article_row(db, str(user.id), paper_id, link_id).data or {})
        data.pop("passages", None)
        return data


@router.get("/papers/{paper_id}/links/{link_id}/images/{name}")
def link_image(paper_id: str, link_id: str, name: str, user=Depends(get_verified_user)):
    from open_webui.utils.library import articles

    with get_db() as db:
        if name not in (_article_row(db, str(user.id), paper_id, link_id).data or {}).get("images", []):
            raise HTTPException(404, "Picture not found")
    try:
        path = articles.image_path(name)
        data = path.read_bytes()
    except (ValueError, FileNotFoundError) as error:
        raise HTTPException(404, "Picture not found") from error
    return Response(data, media_type=articles.IMAGE_TYPES[name.rsplit(".", 1)[1]],
                    headers={"Cache-Control": "private, max-age=86400", "X-Content-Type-Options": "nosniff"})


class CleanupForm(BaseModel):
    model_id: str | None = Field(None, max_length=200)
    restore: bool = False


@router.post("/papers/{paper_id}/links/{link_id}/cleanup")
async def cleanup_link_article(request: Request, paper_id: str, link_id: str, form: CleanupForm,
                               user=Depends(get_verified_user)):
    """Drop ads and boilerplate paragraphs with the user's model (paid), or restore the original."""
    from open_webui.utils.library import articles
    from open_webui.utils.library.guide import cost_of
    from open_webui.utils.library.model_gateway import json_response, openwebui_complete

    with get_db() as db:
        data = dict(_article_row(db, str(user.id), paper_id, link_id).data or {})
        settings = service.settings_dict(db, str(user.id))
    original = data.get("original_markdown") or data.get("markdown") or ""
    if not original:
        raise HTTPException(409, "Fetch this article again before cleaning it")
    cost, removed, reason = 0.0, 0, ""
    if form.restore:
        markdown = original
    else:
        model_id = form.model_id or settings.get("translation_model_id") or settings.get("index_model_id")
        if not model_id:
            raise HTTPException(409, "Choose a model in Library settings first")
        complete = openwebui_complete(request, user, job_id=f"link-cleanup:{link_id}:{uuid.uuid4().hex[:8]}",
                                      purpose="metadata")
        try:
            receipt = await complete(model_id, articles.cleanup_prompt(), articles.numbered(original))
            value = json_response(receipt["text"])
        except ValueError as error:
            raise HTTPException(502, "The model could not clean this article. Try again.") from error
        cost = cost_of(receipt)
        markdown, removed = articles.remove_paragraphs(original, value.get("remove"))
        reason = str(value.get("reason") or "")[:200]
    with get_db() as db:
        paper = service.require_paper(db, str(user.id), paper_id, lock=True)
        row = _article_row(db, str(user.id), paper_id, link_id)
        row.data = {**(row.data or {}), "markdown": markdown, "original_markdown": original,
                    "passages": articles.passages(markdown), "cleaned": not form.restore,
                    "removed": removed, "cleanup_cost": round(cost, 6)}
        links = [{**item, "cleaned": not form.restore, "removed": removed} if item["id"] == link_id else item
                 for item in _links(paper)]
        _save_links(paper, links)
        db.commit()
    return {"markdown": markdown, "removed": removed, "reason": reason, "cost": round(cost, 6),
            "cleaned": not form.restore, "links": links}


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

def _estimate(db, paper, document, model_id: str | None, target_language: str, pages: int | None = None,
              *, terms=None, page_indices=None) -> dict:
    """Price from what this model actually cost per page before (all libraries, anonymous)."""
    from open_webui.models.library import LibraryJob
    from open_webui.utils.library import guide

    pages = pages or document.page_count or 0
    selected = set(range(pages) if page_indices is None else page_indices)
    if any(index < 0 or index >= pages for index in selected):
        raise HTTPException(422, "Invalid page selection")
    base = {"pages": len(selected), "available": False}
    if not model_id or not pages:
        return base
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
    from open_webui.utils.library.groups import effective_translation

    # The same terms the job will use, so the reuse count matches what the run reuses.
    if terms is None:
        terms = effective_translation(db, paper.user_id, paper.id)
    keys = [guide.page_key(document.sha256, model_id, target_language, terms["glossary"], i, terms["instructions"])
            for i in range(pages)]
    cached = dict(db.query(LibraryArtifact.cache_key, LibraryArtifact.data["recognition_key"].as_string())
                  .filter(LibraryArtifact.kind == "guide_page", LibraryArtifact.cache_key.in_(keys)).all())
    new_pages = sum(keys[i] not in cached for i in selected)
    needs_record = len(cached) + new_pages == pages
    if needs_record and not new_pages:
        fingerprints = [cached[key] or guide.cache_key(guide.find_shared(key)["regions"]) for key in keys]
        record_key = guide.paper_key(document.sha256, model_id, target_language, fingerprints)
        needs_record = db.query(LibraryArtifact.id).filter_by(kind="guide_paper", cache_key=record_key).first() is None
    base.update(reusable=len(selected) - new_pages)
    paper_cost = sum(papers) / len(papers) if papers else None
    if page_cost is None or (needs_record and paper_cost is None):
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
            paper_cost = paper_cost if paper_cost is not None else rate(1500 * pages + 3000, 6000)
        elif page_cost is not None and paper_cost is None:
            paper_cost = page_cost * 2
    if (new_pages and page_cost is None) or (needs_record and paper_cost is None):
        return base
    paper_cost = paper_cost if needs_record else 0
    total = (page_cost or 0) * new_pages + paper_cost
    return {**base, "available": True, "page_cost": round(page_cost or 0, 6),
            "paper_cost": round(paper_cost, 6), "graph_cost": 0,
            "total": round(total, 6), "low": round(total * 0.8, 6), "high": round(total * 1.3, 6),
            "samples": len(page_samples)}


class GuideEstimateOptions(BaseModel):
    model_id: str = Field(min_length=1, max_length=300)
    target_language: str = Field(min_length=2, max_length=40)
    glossary_tables_off: list[str] = Field(default_factory=list, max_length=400)
    personal_glossary: bool = True
    page_indices: list[int] | None = Field(None, min_length=1)


@router.post("/papers/{paper_id}/guide/estimate")
def estimate_guide(paper_id: str, form: GuideEstimateOptions, user=Depends(get_verified_user)):
    from open_webui.utils.library.group_analysis import balance
    from open_webui.utils.library.groups import effective_translation

    with get_db() as db:
        reader = str(user.id)
        paper = service.require_paper(db, reader, paper_id)
        terms = effective_translation(db, reader, paper_id, tables_off=form.glossary_tables_off,
                                      personal_glossary=form.personal_glossary)
        estimate = _estimate(db, paper, service.require_document(db, paper), form.model_id, form.target_language,
                             terms=terms, page_indices=form.page_indices)
        return {"estimate": estimate, "balance": balance(reader)}


@router.get("/papers/{paper_id}/guide")
def guide_status(paper_id: str, model_id: str | None = None, user=Depends(get_verified_user),
                 request: Request = None):
    from open_webui.models.library import LibraryJob
    from open_webui.utils.library.model_gateway import default_library_model, library_model_catalog

    with get_db() as db:
        paper = service.require_paper(db, str(user.id), paper_id)
        document = service.require_document(db, paper)
        settings = service.settings_dict(db, str(user.id))
        language = settings.get("target_language") or "zh-CN"
        model_id = model_id or settings.get("translation_model_id")
        if not model_id and request is not None:
            model_id = default_library_model(library_model_catalog(request, user), "guide")
        latest = {}
        for kind in ("guide", "index"):
            row = db.query(LibraryJob).filter_by(user_id=str(user.id), paper_id=paper_id, kind=kind).order_by(
                LibraryJob.created_at.desc()).first()
            latest[kind] = {key: getattr(row, key) for key in ("id", "status", "result", "error", "model_id",
                                                                "created_at", "updated_at")} if row else None
        from open_webui.models.credits import Credits

        # The balance lets the reader be warned before a run the estimate says it cannot afford.
        credit = Credits.get_credit_by_user_id(user_id=str(user.id))
        try:
            balance = float(credit.credit) if credit is not None else 0.0
        except (TypeError, ValueError):
            balance = None
        return {"guide": (paper.metadata_json or {}).get("guide"), "job": latest["guide"], "graph": latest["index"],
                "summary": ((paper.metadata_json or {}).get("bib") or {}).get("summary"),
                "estimate": _estimate(db, paper, document, model_id, language), "model_id": model_id,
                "target_language": language, "balance": balance}


def _items(paper_id: str, user_id: str, kind: str) -> list[dict]:
    with get_db() as db:
        paper = service.require_paper(db, user_id, paper_id)
        document = service.require_document(db, paper)
        row = db.query(LibraryArtifact).filter_by(user_id=user_id, paper_id=paper_id,
            document_id=document.id, kind=kind, source_version=f"{document.sha256}:{document.parse_version}").order_by(
                LibraryArtifact.created_at.desc()).first()
        return list((row.data or {}).get("items", [])) if row else []


@router.get("/papers/{paper_id}/materials")
def list_materials(paper_id: str, user=Depends(get_verified_user)):
    from open_webui.utils.library.material_sources import native_table
    from open_webui.utils.library.storage import get_document_path
    items = _items(paper_id, str(user.id), "materials")
    tables = [item for item in items if item.get("kind") == "table" and item.get("crop_available")
              and item.get("bbox_source") in {"text_layer", "structure", "ocr"}]
    if tables:
        with get_db() as db:
            path = get_document_path(service.require_document(db, service.require_paper(db, str(user.id), paper_id)))
        for table in tables:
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
    from open_webui.utils.library.storage import get_document_path

    items = _items(paper_id, str(user.id), "materials")
    if not 0 <= index < len(items):
        raise HTTPException(404, "Item not found")
    item = items[index]
    if item.get("crop_available") is False or item.get("bbox_source") == "page":
        raise HTTPException(404, "Material region is not available; view the original page")
    with get_db() as db:
        path = get_document_path(service.require_document(db, service.require_paper(db, str(user.id), paper_id)))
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
    return {"items": [{**item, "index": index} for index, item in enumerate(_items(paper_id, str(user.id), "references"))]}


@router.get("/papers/{paper_id}/references/abstracts")
async def reference_abstracts(paper_id: str, indices: str = "", user=Depends(get_verified_user)):
    """Fill only the currently viewed cards from free public indexes; found abstracts and retry markers
    are saved with the references, so reopening a card never fetches again until its marker expires.

    The lookup is a task that saves its own results: the card waits a few seconds, then polls, and a
    closed card or slow source loses nothing.
    """
    from open_webui.utils.library import references

    if len(indices) > 100 or not re.fullmatch(r"\d+(?:,\d+){0,7}", indices):
        raise HTTPException(422, "Choose up to eight reference cards")
    selected = list(dict.fromkeys(int(value) for value in indices.split(",")))
    user_id = str(user.id)
    items = _items(paper_id, user_id, "references")
    if any(index >= len(items) for index in selected):
        raise HTTPException(404, "Reference not found")
    reply = lambda: [{**items[index], "index": index} for index in selected]
    missing = [index for index in selected if references.due(items[index])]
    if not missing:
        return {"items": reply()}
    key = f"{user_id}:{paper_id}"
    task = _reference_fills.get(key)
    if task is None:
        wait = _reference_limiter.acquire(user_id)
        if wait > 0:
            return {"items": reply(), "retry_after": max(1, int(wait) + 1)}
        task = asyncio.create_task(_fill_references(user_id, paper_id, {index: items[index] for index in missing}))
        _reference_fills[key] = task
        task.add_done_callback(lambda done: _reference_fills.pop(key, None) if _reference_fills.get(key) is done else None)
    try:
        await asyncio.wait_for(asyncio.shield(task), REFERENCE_WAIT)
    except asyncio.TimeoutError:
        return {"items": reply(), "retry_after": 2}
    items = _items(paper_id, user_id, "references")
    # Cards that another card's lookup did not cover are asked for on the next poll.
    pending = any(index < len(items) and references.due(items[index]) for index in selected)
    return {"items": [{**items[index], "index": index} for index in selected if index < len(items)],
            **({"retry_after": 1} if pending else {})}


async def _fill_references(user_id: str, paper_id: str, wanted: dict[int, dict]):
    from open_webui.utils.library import references

    try:
        filled = await references.with_abstracts(list(wanted.values()))
        await asyncio.to_thread(_save_references, user_id, paper_id, list(zip(wanted, wanted.values(), filled)))
    except Exception:
        log.exception("Reference abstracts for paper %s failed", paper_id)


def _save_references(user_id: str, paper_id: str, results: list[tuple[int, dict, dict]]):
    """Re-read after the network call so concurrent guide runs, source updates or edits keep ownership."""
    from open_webui.utils.library import references

    with get_db() as db:
        paper = service.require_paper(db, user_id, paper_id, lock=True)
        document = service.require_document(db, paper)
        row = db.query(LibraryArtifact).filter_by(user_id=user_id, paper_id=paper_id,
            document_id=document.id, kind="references", source_version=f"{document.sha256}:{document.parse_version}").order_by(
                LibraryArtifact.created_at.desc()).first()
        current = list((row.data or {}).get("items", [])) if row else []
        changed = False
        for index, asked, result in results:
            if index < len(current) and all(current[index].get(key) == asked.get(key) for key in ("label", "title", "doi")):
                current[index] = references.merge_found(current[index], result)
                changed = True
        if changed:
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
