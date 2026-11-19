import time

import httpx
import pytest

from open_webui.models import library as models
from open_webui.routers import library_metadata
from open_webui.test.unit.test_library_api import setup, upload  # noqa: F401  (fixture reuse)
from open_webui.utils.library import metadata, wechat

DOI = "10.1038/s42256-026-01252-6"
RECORD = {"item_type": "journalArticle", "title": "Adaptive interfaces for human-machine teaming",
          "authors": [{"given": "Ada", "family": "Lovelace"}, {"given": "Wei", "family": "Wang"}],
          "venue": "Nature Machine Intelligence", "venue_short": "Nat Mach Intell", "issn": ["2522-5839"],
          "year": 2026, "month": 5, "volume": "8", "doi": DOI,
          "references": [{"doi": "10.1000/cited", "title": "Cited work"}]}


@pytest.fixture
def lib(setup, monkeypatch):
    monkeypatch.setattr(library_metadata, "get_db", setup.db)
    return setup


def client(lib):
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=lib.app), base_url="http://library")


async def parsed(lib, http, *, filename="paper.pdf", content=None, first_page=None):
    paper = await (upload(http, filename=filename) if content is None else upload(http, content=content, filename=filename))
    with lib.db() as db:
        document = db.get(models.LibraryDocument, paper["document_id"])
        document.status, document.parse_version, document.page_count = "ready", "v1", 2
        texts = [first_page or f"Adaptive interfaces for human-machine teaming\nhttps://doi.org/{DOI}", "Methods"]
        for index, text in enumerate(texts):
            db.add(models.LibraryBlock(id=f"{paper['id'][:8]}-b{index}", document_id=document.id, user_id="alice",
                                       page_index=index, block_index=0, text=text, kind="text", meta={}, parse_version="v1"))
        db.query(models.LibraryJob).delete()
        db.commit()
        blocks = [{"page_index": i, "text": t} for i, t in enumerate(texts)]
    return paper, blocks


def apply_to(lib, apply):
    with lib.db() as db:
        job = models.LibraryJob(id="j", user_id="alice", paper_id="", kind="metadata", status="running",
                                options={}, created_at=0, updated_at=0, lease_until=0)
        apply(db, job)
        db.commit()
        return job.result


def test_funding_survives_metadata_normalization_and_reader_edits_are_protected():
    grant = {"funder": "Example Foundation", "award_numbers": ["GRANT-12345678901234567890"],
             "recipient": "Ada Lovelace", "text": "Supported by Example Foundation."}
    cleaned = metadata.clean({"funding": [grant]})
    assert cleaned["funding"] == [grant]
    saved = metadata.user_edit(cleaned, {"funding": [{**grant, "award_numbers": ["reader-correction"]}]})
    assert "funding" in saved["edited"]
    merged = metadata.merge(saved, {"funding": [grant]}, source="ai")
    assert merged["funding"][0]["award_numbers"] == ["reader-correction"]
    cleared = metadata.user_edit(saved, {"funding": []})
    assert "funding" not in metadata.merge(cleared, {"funding": [grant]}, source="ai")


@pytest.mark.asyncio
async def test_metadata_task_fills_record_and_respects_reader_edits(lib, monkeypatch):
    calls = []

    async def lookup(identifier, client=None):
        calls.append(identifier)
        return dict(RECORD), "crossref"

    monkeypatch.setattr(metadata, "lookup", lookup)
    async with client(lib) as http:
        paper, blocks = await parsed(lib, http)
        job = {"user_id": "alice", "paper_id": paper["id"]}
        result, apply = await metadata.run_metadata(job, {"meta": {}}, blocks)
        assert result["status"] == "found" and calls == [{"doi": DOI, "arxiv_id": None}]
        apply_to(lib, apply)
        saved = (await http.get(f"/library/papers/{paper['id']}")).json()
        bib = saved["metadata"]["bib"]
        # A filename title gives way to the published title; journal metrics come from the local table.
        assert saved["title"] == RECORD["title"] and bib["source"] == "crossref"
        assert bib["metrics"]["impact_factor"] and bib["metrics"]["jcr_quartile"] == "Q1"

        bib["venue_short"] = "NMI"
        bib["keywords_translation"] = ["人机协同"]
        response = await http.put(f"/library/papers/{paper['id']}/bibliography", json={"bib": bib})
        assert response.status_code == 200, response.text
        assert set(response.json()["metadata"]["bib"]["edited"]) == {"venue_short", "keywords_translation", "keywords_zh"}
        listed = (await http.get("/library/papers", params={"query": "人机协同"})).json()
        assert [item["id"] for item in listed["items"]] == [paper["id"]]

        _, apply = await metadata.run_metadata(job, {"meta": {}}, blocks)
        apply_to(lib, apply)
        bib = (await http.get(f"/library/papers/{paper['id']}")).json()["metadata"]["bib"]
        assert bib["venue_short"] == "NMI" and bib["keywords_translation"] == ["人机协同"]


@pytest.mark.asyncio
async def test_doi_from_another_paper_is_not_accepted(lib, monkeypatch):
    async def lookup(identifier, client=None):
        return {**RECORD, "title": "A completely different study of soil microbes"}, "crossref"

    monkeypatch.setattr(metadata, "lookup", lookup)
    async with client(lib) as http:
        paper, blocks = await parsed(lib, http)
        result, apply = await metadata.run_metadata({"user_id": "alice", "paper_id": paper["id"]}, {"meta": {}}, blocks)
        assert result["status"] == "unverified" and apply is None
        result, apply = await metadata.run_metadata({"user_id": "alice", "paper_id": paper["id"]}, {"meta": {}},
                                                    [{"page_index": 0, "text": "No identifier here"}])
        assert result == {"status": "no_identifier"} and apply is None


def test_explicit_keyword_languages_and_manual_clearing_survive_refreshes():
    old = {"language": "en", "keywords": ["robotics"], "keywords_translation": ["机器人"]}
    current = metadata.clean(old)
    assert current["keywords_en"] == ["robotics"] and current["keywords_zh"] == ["机器人"]
    edited = metadata.user_edit(current, {**current, "keywords_zh": []})
    merged = metadata.merge(edited, {"keywords_zh": ["自动化"], "keywords_en": ["automation"],
                                     "keywords_translation": ["自动化"]}, source="ai")
    assert merged["keywords_zh"] == [] and merged["keywords_en"] == ["automation"]
    # A save from an old client also protects the explicit language field.
    legacy = metadata.user_edit(current, {**current, "keywords_translation": ["手动术语"]})
    assert metadata.merge(legacy, {"keywords_zh": ["自动化"]}, source="ai")["keywords_zh"] == ["手动术语"]
    assert "keywords_en" not in metadata.clean({"language": "fr", "keywords": ["apprentissage"]})
    french = metadata.user_edit({"language": "fr", "keywords": ["apprentissage"]},
                                {"language": "fr", "keywords": ["apprentissage"], "keywords_en": ["learning"]})
    assert french["keywords"] == ["apprentissage"] and french["keywords_en"] == ["learning"]
    identities = metadata.user_edit({"authors": [{"name": "Ada"}]}, {"authors": [{"id": "ada-stable", "name": "Ada"}]})
    assert identities["authors"][0]["id"] == "ada-stable" and "authors" not in identities.get("edited", [])


@pytest.mark.asyncio
async def test_author_identity_and_evidence_survive_edit_reorder_and_reload(lib):
    async with client(lib) as http:
        paper, _ = await parsed(lib, http)
        base = f"/library/papers/{paper['id']}"
        evidence = [{"page_index": 0, "region_id": "author-note", "text": "Corresponding author: Ada", "role": "corresponding"}]
        authors = [{"id": "ada-stable", "name": "Ada", "corresponding": True, "email": "ada@example.edu", "evidence": evidence},
                   {"id": "wei-stable", "name": "Wei", "affiliation": ["Lab B"]}]
        saved = await http.put(f"{base}/bibliography", json={"bib": {"authors": authors}})
        assert saved.status_code == 200, saved.text
        bib = saved.json()["metadata"]["bib"]
        bib["authors"] = [bib["authors"][1], {**bib["authors"][0], "name": "Ada Lovelace"}]
        assert (await http.put(f"{base}/bibliography", json={"bib": bib})).status_code == 200
        reloaded = (await http.get(base)).json()["metadata"]["bib"]["authors"]
        assert [author["id"] for author in reloaded] == ["wei-stable", "ada-stable"]
        assert reloaded[1]["name"] == "Ada Lovelace" and reloaded[1]["evidence"] == evidence
        assert reloaded[1]["email"] == "ada@example.edu" and reloaded[1]["corresponding"]


@pytest.mark.asyncio
@pytest.mark.asyncio
@pytest.mark.asyncio
@pytest.mark.asyncio
async def test_related_papers_and_citation_export(lib):
    async with client(lib) as http:
        citing, _ = await parsed(lib, http)
        cited = await upload(http, content=b"%PDF-1.4\n% cited\n%%EOF\n", filename="cited.pdf")
        await http.put(f"/library/papers/{citing['id']}/bibliography", json={"bib": RECORD})
        await http.put(f"/library/papers/{cited['id']}/bibliography",
                       json={"bib": {"title": "Cited work", "doi": "10.1000/cited", "year": 2020,
                                     "authors": [{"name": "王伟"}]}})
        related = (await http.get(f"/library/papers/{citing['id']}/related")).json()
        assert [item["id"] for item in related["cites"]] == [cited["id"]] and related["references"] == 1
        back = (await http.get(f"/library/papers/{cited['id']}/related")).json()
        assert [item["id"] for item in back["cited_by"]] == [citing["id"]]

        response = await http.post("/library/export", json={"paper_ids": [citing["id"], cited["id"]], "format": "bibtex"})
        assert response.status_code == 200
        assert 'filename="library-' in response.headers["content-disposition"]
        assert "@article{lovelace2026adaptive" in response.text and "王伟" in response.text
        gbt = await http.post("/library/export", json={"paper_ids": [citing["id"]], "format": "gbt7714"})
        assert gbt.text.startswith("[1] LOVELACE A") and "Nature Machine Intelligence" in gbt.text
        missing = await http.post("/library/export", json={"paper_ids": ["nope"], "format": "ris"})
        assert missing.status_code == 404


@pytest.mark.asyncio
async def test_wechat_link_is_fetched_once_and_other_links_are_only_saved(lib, monkeypatch):
    fetched = []

    async def fetch(url, client=None):
        fetched.append(url)
        return {"title": "论文解读", "account": "人因实验室", "author": "", "published_at": 1760000000,
                "summary": "摘要", "cover_url": None, "text": "正文 doi: " + DOI, "dois": [DOI], "links": [],
                "fetched_at": int(time.time())}

    monkeypatch.setattr(wechat, "fetch_article", fetch)
    monkeypatch.setattr(library_metadata, "_article_limiter", wechat.RateLimiter(0))
    async with client(lib) as http:
        paper, _ = await parsed(lib, http)
        await http.put(f"/library/papers/{paper['id']}/bibliography", json={"bib": RECORD})
        url = "https://mp.weixin.qq.com/s/VWjcSGmLaXtaAK-oC4wJSA"
        response = await http.post(f"/library/papers/{paper['id']}/links", json={"url": url})
        assert response.status_code == 200, response.text
        link = response.json()["link"]
        assert link["kind"] == "wechat" and link["doi_match"] is True and fetched == [url]
        article = (await http.get(f"/library/papers/{paper['id']}/links/{link['id']}/article")).json()
        assert article["text"].startswith("正文")
        assert (await http.post(f"/library/papers/{paper['id']}/links", json={"url": url})).status_code == 409
        web = (await http.post(f"/library/papers/{paper['id']}/links", json={"url": "https://example.org/a"})).json()
        assert web["link"]["kind"] == "web" and fetched == [url]
        remaining = (await http.delete(f"/library/papers/{paper['id']}/links/{link['id']}")).json()["links"]
        assert [item["kind"] for item in remaining] == ["web"]
        assert (await http.get(f"/library/papers/{paper['id']}/links/{link['id']}/article")).status_code == 404


@pytest.mark.asyncio
@pytest.mark.asyncio
@pytest.mark.asyncio
async def test_guide_estimate_materials_and_reference_cards(lib, monkeypatch):
    from open_webui.internal import db as internal

    import pymupdf

    monkeypatch.setattr(internal, "get_db", lib.db)
    pdf = pymupdf.open()
    pdf.new_page().insert_text((72, 72), "Fig. 1 setup")
    pdf.new_page()
    async with client(lib) as http:
        paper, _ = await parsed(lib, http, content=pdf.tobytes(), filename="real.pdf")
        with lib.db() as db:
            now = int(time.time())
            for index, result in enumerate([{"pages": 10, "reused_pages": 0, "pages_cost": 0.4, "paper_cost": 0.05, "graph_mode": "guide"},
                                            {"pages": 10, "reused_pages": 5, "pages_cost": 0.2, "paper_cost": 0.03, "graph_mode": "guide"}]):
                db.add(models.LibraryJob(id=f"g{index}", user_id=f"someone{index}", paper_id="x", kind="guide",
                                         model_id="vision", status="completed", options={}, result=result,
                                         lease_until=0, created_at=now, updated_at=now))
            for identity, kind, result in (("legacy-guide", "guide", {"pages": 0, "pages_cost": 0, "paper_cost": 500}),
                                           ("legacy-index", "index", {"cost": 500})):
                db.add(models.LibraryJob(id=identity, user_id="someone", paper_id="x", kind=kind,
                                         model_id="vision", status="completed", options={}, result=result,
                                         lease_until=0, created_at=now, updated_at=now))
            document = db.get(models.LibraryDocument, paper["document_id"])
            db.add(models.LibraryArtifact(id="stale-materials", paper_id=paper["id"], document_id=document.id,
                user_id="alice", kind="materials", cache_key="old-materials", model_id="vision",
                source_version=f"{document.sha256}:old", data={"items": [{"label": "Obsolete crop"}]}, created_at=now - 1))
            for kind, items in (("materials", [{"index": 0, "page_index": 0, "kind": "figure", "label": "Fig. 1",
                                                "bbox": [0.1, 0.1, 0.6, 0.5], "text": "", "caption": "Fig. 1. Setup"}]),
                                ("references", [{"label": "[1]", "number": 1, "text": "A. Author, Title.", "title": "Title"}])):
                db.add(models.LibraryArtifact(id=kind, paper_id=paper["id"], document_id=document.id, user_id="alice",
                                              kind=kind, cache_key=f"guide-{kind}", model_id="vision",
                                              source_version=f"{document.sha256}:{document.parse_version}",
                                              data={"items": items}, created_at=now))
            db.commit()
        status = (await http.get(f"/library/papers/{paper['id']}/guide", params={"model_id": "vision"})).json()
        estimate = status["estimate"]
        # 0.6 credits over 15 newly read pages; this PDF has 2 pages.
        assert estimate["available"] and estimate["page_cost"] == 0.04 and estimate["pages"] == 2
        # The paper call includes its graph, with no standalone full-paper index charge.
        assert estimate["graph_cost"] == 0 and estimate["total"] == 0.12
        assert estimate["low"] < estimate["total"] < estimate["high"]
        assert (await http.get(f"/library/papers/{paper['id']}/materials")).json()["items"][0]["label"] == "Fig. 1"
        image = await http.get(f"/library/papers/{paper['id']}/materials/0/image")
        assert image.status_code == 200 and image.headers["content-type"].startswith("image/")
        assert (await http.get(f"/library/papers/{paper['id']}/materials/3/image")).status_code == 404
        assert (await http.get(f"/library/papers/{paper['id']}/references")).json()["items"][0]["number"] == 1
        with lib.db() as db:
            material = db.get(models.LibraryArtifact, "materials")
            material.data = {"items": [{**material.data["items"][0], "crop_available": False}]}
            db.commit()
        assert (await http.get(f"/library/papers/{paper['id']}/materials/0/image")).status_code == 404


@pytest.mark.asyncio
async def test_reference_abstracts_come_from_openalex_by_doi_or_checked_title(monkeypatch):
    from open_webui.utils.library import references

    monkeypatch.setattr(references, "_paused", {})
    words = lambda name: {word: [index] for index, word in enumerate(f"{name} abstract long enough to be kept as one.".split())}

    def handler(request):
        query = request.url.params.get("filter", "")
        if request.url.host != "api.openalex.org":
            return httpx.Response(404)
        if query == "doi:10.1234/a":
            return httpx.Response(200, json={"results": [{"id": "W1", "doi": "https://doi.org/10.1234/A",
                                                          "abstract_inverted_index": words("Hello")}]})
        if query == "title.search:Shape sensing of continuum robots":
            return httpx.Response(200, json={"results": [{"id": "W2", "title": "Shape sensing of continuum robots",
                                                          "publication_year": 2020, "abstract_inverted_index": words("Text")}]})
        if query == "title.search:Biologically inspired robots":
            # Same short title, different work: another year and another author.
            return httpx.Response(200, json={"results": [{"id": "W4", "title": "Biologically inspired robots",
                "publication_year": 2008, "authorships": [{"author": {"display_name": "Someone Else"}}],
                "abstract_inverted_index": words("Wrong")}]})
        return httpx.Response(200, json={"results": [{"id": "W3", "title": "Something else entirely"}]})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        items = await references.with_abstracts([{"doi": "https://doi.org/10.1234/A"}, {"title": "Shape sensing of continuum robots"},
                                                 {"title": "Unrelated"},
                                                 {"title": "Biologically inspired robots", "authors": "S. Hirose", "year": "1993"}],
                                                client=http)
    assert items[0]["abstract"].startswith("Hello") and items[1]["abstract"].startswith("Text") and items[1]["year"] == "2020"
    assert "abstract" not in items[2] and "abstract" not in items[3]


@pytest.mark.asyncio
async def test_refresh_corrects_published_details_keeps_edits_and_records_citations(lib, monkeypatch):
    from open_webui.utils.library import bibliography

    published = {**RECORD, "pages": "412-425", "issue": "4", "abstract": "Publisher abstract.",
                 "authors": [{"given": "A.", "family": "Lovelace"}]}
    asked = []

    async def crossref_lookup(doi, client=None, mailto=None):
        asked.append(("crossref", doi))
        return dict(published)

    async def openalex_lookup(doi=None, title=None, client=None):
        asked.append(("openalex", doi, title))
        return {"title": RECORD["title"], "volume": "99"}, {"cited_by_count": 12, "references_count": 40}

    monkeypatch.setattr(bibliography, "crossref_lookup", crossref_lookup)
    monkeypatch.setattr(bibliography, "openalex_lookup", openalex_lookup)
    async with client(lib) as http:
        paper, _ = await parsed(lib, http)
        with lib.db() as db:  # what AI guide read from the manuscript: a preprint-style record
            row = db.get(models.LibraryPaper, paper["id"])
            row.metadata_json = {**(row.metadata_json or {}), "bib": metadata.merge({}, {
                "item_type": "preprint", "title": RECORD["title"], "doi": DOI, "venue": "arXiv", "year": 2025,
                "abstract": "Printed abstract.", "keywords": ["teaming"],
                "authors": [{"name": "Ada Lovelace", "co_first": True, "corresponding": True}]}, source="ai")}
            db.commit()
        await http.put(f"/library/papers/{paper['id']}/bibliography", json={"bib": {
            **metadata.clean(db_bib(lib, paper["id"])), "year": 2024}})
        response = await http.post(f"/library/papers/{paper['id']}/bibliography/refresh")
        assert response.status_code == 200, response.text
        body = response.json()
        bib = body["paper"]["metadata"]["bib"]
        assert asked == [("crossref", DOI), ("openalex", DOI, None)] and body["source"] == "crossref"
        assert (bib["item_type"], bib["venue"], bib["pages"], bib["issue"]) == (
            "journalArticle", "Nature Machine Intelligence", "412-425", "4")
        assert bib["year"] == 2024 and bib["edited"] == ["year"]  # the reader's edit stays
        assert bib["abstract"] == "Printed abstract." and bib["keywords"] == ["teaming"]
        assert bib["authors"] == [{"name": "Ada Lovelace", "co_first": True, "corresponding": True}]
        assert bib["provenance"]["venue"] == "crossref" and "year" not in bib["provenance"]
        assert bib["citations"]["cited_by_count"] == 12 and bib["citations"]["references_count"] == 40
        assert bib["citations"]["checked_at"] > 0 and bib["metrics"]["impact_factor"] == 29.8
        assert {"venue", "pages", "item_type"} <= set(body["changed"])
        # A later AI guide run does not put the manuscript's values back over the publisher's.
        again = metadata.merge(bib, {"venue": "arXiv", "item_type": "preprint", "volume": "1"}, source="ai")
        assert again["venue"] == "Nature Machine Intelligence" and again["item_type"] == "journalArticle"
        assert again["citations"] == bib["citations"]

        formats = (await http.get(f"/library/papers/{paper['id']}/citation")).json()["formats"]
        assert set(formats) == {"bibtex", "ris", "csljson", "gbt7714", "apa"}
        assert formats["gbt7714"].startswith("Ada Lovelace. Adaptive") and "412–425" in formats["apa"]


def db_bib(lib, paper_id):
    with lib.db() as db:
        return dict((db.get(models.LibraryPaper, paper_id).metadata_json or {}).get("bib") or {})


@pytest.mark.asyncio
async def test_refresh_finds_the_published_version_of_a_preprint_by_title(monkeypatch):
    from open_webui.utils.library import bibliography

    asked = []

    async def crossref_lookup(doi, client=None, mailto=None):
        raise AssertionError("an arXiv DOI is not looked up as the published record")

    async def crossref_search(title, client=None):
        asked.append(("crossref", title))
        return dict(RECORD)

    async def openalex_lookup(doi=None, title=None, client=None):
        asked.append(("openalex", doi, title))
        return None, {"cited_by_count": 3}

    monkeypatch.setattr(bibliography, "crossref_lookup", crossref_lookup)
    monkeypatch.setattr(bibliography, "crossref_search", crossref_search)
    monkeypatch.setattr(bibliography, "openalex_lookup", openalex_lookup)
    current = {"title": RECORD["title"], "doi": "10.48550/arxiv.2501.00001", "item_type": "preprint"}
    record, source, counts = await metadata.refresh(current, "paper.pdf")
    assert asked == [("crossref", RECORD["title"]), ("openalex", DOI, None)]
    assert source == "crossref" and counts == {"cited_by_count": 3}
    bib = metadata.apply_refresh(current, record, source=source, counts=counts)
    assert bib["doi"] == DOI and bib["item_type"] == "journalArticle" and bib["volume"] == "8"

    async def unavailable(*args, **kwargs):
        raise ValueError("bibliography_unavailable")

    monkeypatch.setattr(bibliography, "crossref_search", unavailable)
    monkeypatch.setattr(bibliography, "openalex_lookup", unavailable)
    with pytest.raises(ValueError, match="bibliography_unavailable"):
        await metadata.refresh(current, "paper.pdf")


@pytest.mark.asyncio
async def test_wechat_article_keeps_pictures_locally_cleans_ads_by_paragraph_and_is_searchable(lib, monkeypatch):
    from open_webui.utils.library import model_gateway

    png = b"\x89PNG\r\n\x1a\n" + b"picture"
    sha = __import__("hashlib").sha256(png).hexdigest()
    markdown = ("模型在微机器人集群导航中取得突破。\n\n![图片](wechat-image:0)\n\n图1 集群路径规划结果。\n\n"
                "扫码关注本公众号，加入读者群！\n\n![图片](wechat-image:1)")

    async def fetch(url, client=None):
        return {"title": "论文解读", "account": "人因实验室", "author": "", "published_at": 1760000000, "summary": "",
                "cover_url": None, "text": "正文", "markdown": markdown,
                "images": ["https://mmbiz.qpic.cn/a.png", "https://mmbiz.qpic.cn/qr.png"],
                "dois": [], "links": [], "fetched_at": int(time.time())}

    async def images(urls, client=None):
        assert urls == ["https://mmbiz.qpic.cn/a.png", "https://mmbiz.qpic.cn/qr.png"]
        return {0: {"sha256": sha, "type": "png", "data": png}, 1: {"sha256": sha, "type": "png", "data": png}}

    prompts = []

    def gateway(request, user, *, job_id, purpose):
        async def complete(model_id, system, prompt, images=None):
            prompts.append((model_id, system, prompt))
            return {"text": '{"remove": [3, 4], "reason": "关注引导"}', "usage": {"total_cost": 0.002}}
        return complete

    monkeypatch.setattr(wechat, "fetch_article", fetch)
    monkeypatch.setattr(wechat, "fetch_images", images)
    monkeypatch.setattr(library_metadata, "_article_limiter", wechat.RateLimiter(0))
    monkeypatch.setattr(model_gateway, "openwebui_complete", gateway)
    async with client(lib) as http:
        paper, _ = await parsed(lib, http)
        url = "https://mp.weixin.qq.com/s/VWjcSGmLaXtaAK-oC4wJSA"
        link = (await http.post(f"/library/papers/{paper['id']}/links", json={"url": url})).json()["link"]
        assert link["images"] == 1 and link["images_missing"] == 0
        base = f"/library/papers/{paper['id']}/links/{link['id']}"
        article = (await http.get(base + "/article")).json()
        assert article["images"] == [f"{sha}.png"] and f"{base}/images/{sha}.png" in article["markdown"].replace("/api/v1", "")
        picture = await http.get(f"{base}/images/{sha}.png")
        assert picture.status_code == 200 and picture.content == png and picture.headers["content-type"] == "image/png"
        assert (await http.get(f"{base}/images/{'0' * 64}.png")).status_code == 404

        assert (await http.post(base + "/cleanup", json={})).status_code == 409  # no model chosen yet
        cleaned = (await http.post(base + "/cleanup", json={"model_id": "text"})).json()
        assert "[3] 扫码关注本公众号" in prompts[0][2] and "img:0" in prompts[0][2] and "remove" in prompts[0][1]
        assert cleaned["removed"] == 2 and cleaned["cost"] == 0.002 and "扫码" not in cleaned["markdown"]
        assert "图1 集群路径规划结果。" in cleaned["markdown"] and sha in cleaned["markdown"]

        hits = (await http.post("/library/search", json={"query": "集群路径规划", "paper_ids": [paper["id"]]})).json()["items"]
        article_hits = [item for item in hits if item.get("source") == "article"]
        assert article_hits and article_hits[0]["link_id"] == link["id"] and article_hits[0]["page"] == 0
        assert not [item for item in hits if "扫码" in item["text"]]
        restored = (await http.post(base + "/cleanup", json={"restore": True})).json()
        assert restored["removed"] == 0 and "扫码" in restored["markdown"] and len(prompts) == 1


@pytest.mark.asyncio
async def test_reference_lookup_waits_out_rate_limits_and_keeps_earlier_abstracts(monkeypatch):
    from open_webui.utils.library import references

    calls = []
    async def no_wait(seconds):
        calls.append(seconds)
    monkeypatch.setattr(references.asyncio, "sleep", no_wait)
    monkeypatch.setattr(references, "_paused", {})
    answers = iter([httpx.Response(429, headers={"retry-after": "1"}),
                    httpx.Response(200, json={"message": {"items": [{"DOI": "10.1234/a",
                                                                     "abstract": "Fine abstract with words enough to be kept."}]}})])
    async with httpx.AsyncClient(transport=httpx.MockTransport(lambda request: next(answers))) as http:
        items = await references.with_abstracts([{"doi": "10.1234/a"}], client=http)
    assert items[0]["abstract"].startswith("Fine") and calls == [1.0]

    known = [{"label": "[2]", "title": "Old", "abstract": "Kept", "doi": "10.1/b"}]
    merged = references.keep_known([{"label": "[2]", "title": "Old"}, {"label": "[3]", "title": "New"}], known)
    assert merged[0]["abstract"] == "Kept" and merged[0]["doi"] == "10.1/b" and "abstract" not in merged[1]


@pytest.mark.asyncio
async def test_local_wechat_images_keep_original_alt_text(monkeypatch):
    from open_webui.utils.library import articles

    async def fetched(urls):
        return {0: {"sha256": "a" * 64, "type": "png", "data": b"png"}}
    monkeypatch.setattr(wechat, "fetch_images", fetched)
    monkeypatch.setattr(articles, "save_image", lambda sha, kind, data: f"{sha}.{kind}")
    markdown, names, missing = await library_metadata._local_article({
        "images": ["https://mmbiz.qpic.cn/image.png"],
        "markdown": "![Figure 1](wechat-image:0)\n\nFigure 1. Original caption."}, "paper", "link")
    assert markdown.startswith("![Figure 1](/api/v1/library/papers/paper/links/link/images/")
    assert markdown.endswith("Figure 1. Original caption.") and missing == 0
