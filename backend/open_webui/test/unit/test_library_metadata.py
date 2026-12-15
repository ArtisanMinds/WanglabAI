import time

import httpx
import pytest

from open_webui.models import library as models
from open_webui.routers import library_metadata
from open_webui.test.unit.test_library_api import setup, upload  # noqa: F401  (fixture reuse)
from open_webui.utils.library import metadata

DOI = "10.1038/s42256-026-01252-6"


def test_manual_article_type_and_clear_survive_ai_metadata_refresh():
    generated = metadata.merge({}, {"item_type": "journalArticle", "article_type": "Brief Report"}, source="ai")
    assert generated["article_type"] == "report"
    edited = metadata.user_edit(generated, {**generated, "article_type": "review"})
    assert metadata.merge(edited, generated, source="ai")["article_type"] == "review"
    cleared = metadata.user_edit(edited, {**edited, "article_type": None})
    assert "article_type" not in metadata.merge(cleared, generated, source="ai")
    assert "article_type" in cleared["edited"]



def test_publisher_author_evidence_follows_unique_names_and_keeps_roles_and_reader_edits():
    entry = {"page_index": 0, "region_id": "p1-note", "text": "A. Smith contributed equally.", "role": "co_first"}
    names = ["A. Smith", "Bo Li", "Bo Li", "Shengming Luo"]
    saved = {"authors": [{"name": n, "corresponding": True} for n in names], "provenance": {"authors": "crossref"}}
    new = {"authors": [{"name": n, "evidence": [entry]} for n in ["Bo Li", "Shengbing Luo", "A. Smith"]]}
    merged = metadata.merge(saved, new, source="ai")
    assert [a["name"] for a in merged["authors"]] == names
    assert merged["authors"][0] == {**saved["authors"][0], "evidence": [entry]}
    assert merged["authors"][1:] == saved["authors"][1:]
    assert metadata.with_author_evidence(merged, new) == merged
    assert metadata.merge({**saved, "edited": ["authors"]}, new, source="ai")["authors"] == saved["authors"]


def test_publisher_byline_retains_roles_only_with_bound_source_evidence():
    proof = {"page_index": 1, "region_id": "correspondence", "text": "*Corresponding Authors", "role": "corresponding"}
    saved = {"authors": [{"name": name} for name in ("Ada Moore", "Bo Li", "Bo Li", "Jules Vega")],
             "provenance": {"authors": "crossref"}}
    incoming = {"authors": [{"name": "Ada Moore", "corresponding": True, "co_first": True, "evidence": [proof]},
                            {"name": "Bo Li", "corresponding": True, "evidence": [proof]},
                            {"name": "Jules Vega", "corresponding": True, "evidence": [{**proof, "page_index": -1}]}]}
    merged = metadata.merge(saved, incoming, source="ai")
    assert merged["authors"] == [{"name": "Ada Moore", "corresponding": True, "evidence": [proof]}, *saved["authors"][1:]]
    assert metadata.merge({**saved, "edited": ["authors"]}, incoming, source="ai")["authors"] == saved["authors"]


def test_guide_keyword_types_follow_bilingual_pairs_and_reader_edits():
    from open_webui.utils.library import groups, guide

    method = {"en": "Transformer", "zh": "变换器", "type": "method"}
    task = {"en": "Translation", "zh": "机器翻译", "type": "task"}
    value = {"keywords_en": ["Transformer", "Translation"], "keywords_zh": ["变换器", "机器翻译"],
             "keywords_typed": [method, task, {**method, "zh": "机器翻译"}, {**task, "type": "unknown"}]}
    record = guide.paper_record(value)["bib"]
    assert record["keywords_typed"] == [method, task]
    assert "keywords_typed" in guide.PAPER_SECTIONS["paper_guide"]
    bib = metadata.merge({}, record, source="ai")
    assert groups.shared_bib_fields(bib)["keywords_typed"] == [method, task]
    edited = metadata.user_edit(bib, {**bib, "keywords_zh": ["变换器", "术语"]})
    assert edited["keywords_typed"] == [method]
    assert metadata.merge(edited, record, source="ai")["keywords_typed"] == [method]
    assert metadata.clean({**value, "keywords_typed": [method, {**method, "type": "concept"}, task]})["keywords_typed"] == [task]
    assert "keywords_typed" not in metadata.clean({"keywords": ["Transformer"]})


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


@pytest.mark.parametrize(("doi", "embedded", "title"), [
    ("10.1021/acsnano.4c16917", "nn4c16917 1..18", "Nanoparticle-Driven Tendon Repair: Role of Vasoactive "
     "Intestinal Peptide in Immune Modulation and Stem Cell Enhancement"),
    ("10.1021/acsnano.3c05328", "nn3c05328 1..29", "Untethered Small-Scale Machines for Microrobotic "
     "Manipulation: From Individual and Multiple to Collective Machines"),
])
@pytest.mark.asyncio
async def test_pdf_download_filename_does_not_replace_publication_title(lib, monkeypatch, doi, embedded, title):
    async def lookup(identifier, client=None):
        assert identifier["doi"] == doi
        return {"title": title, "doi": doi}, "crossref"

    monkeypatch.setattr(metadata, "lookup", lookup)
    code = embedded.split()[0]
    header = title.replace(" Repair: ", " Repair:\n").replace(" Manipulation: ", " Manipulation:\n")
    first_page = f"{header}\nhttps://doi.org/{doi}\nAbstract\nDownloaded from example.org/article-pdf/{code}.pdf"
    async with client(lib) as http:
        paper, blocks = await parsed(lib, http, first_page=first_page)
        with lib.db() as db:
            row = db.get(models.LibraryPaper, paper["id"])
            document = db.get(models.LibraryDocument, row.document_id)
            document.meta = {"title": embedded}
            metadata.store_parsed_title(db, row, document, blocks)
            assert row.title == paper["title"]
            assert not (row.metadata_json.get("bib") or {}).get("title")
            db.commit()

        job = {"user_id": "alice", "paper_id": paper["id"]}
        result, apply = await metadata.run_metadata(job, {"meta": {"title": embedded}}, blocks)
        assert result["status"] == "found"
        apply_to(lib, apply)
        path = f"/library/papers/{paper['id']}"
        saved = (await http.get(path)).json()
        assert saved["title"] == saved["metadata"]["bib"]["title"] == title
        edited = await http.put(f"{path}/bibliography", json={"bib": {"title": "My paper title"}})
        assert edited.status_code == 200, edited.text
        apply_to(lib, apply)
        saved = (await http.get(path)).json()
        assert saved["title"] == saved["metadata"]["bib"]["title"] == "My paper title"


@pytest.mark.parametrize(("title", "text", "matches"), [
    ("AI", "Research Article\nAI\nAbstract", True),
    ("AI in 3D", "Research Article\nAI in\n3D\nAbstract", True),
    ("X-Ray", "Research Article\nX-\nRay\nAbstract", True),
    ("AI", "Research Article\nBrain activity\nAbstract", False),
    ("DNA Repair", "Research Article\nDNA damage and cellular repair\nAbstract", False),
    ("Adaptive interfaces for human-machine teaming", "Adaptive interfaces for man-machine teaming", True),
])
def test_title_matches_short_titles_by_complete_words(title, text, matches):
    assert metadata.title_matches(title, text) == matches


@pytest.mark.parametrize("title,protected", [
    ("IEEE ROBIO 2017 Conference Paper", {}),
    ("IEEE ROBIO 2017 Conference Paper", {"edited": ["title"]}),
    ("IEEE ROBIO 2017 Conference Paper", {"provenance": {"title": "crossref"}}),
    ("My reading notes", {}),
])
def test_automatic_pdf_title_yields_to_article_headline(title, protected):
    embedded = "IEEE ROBIO 2017 Conference Paper"
    doc = models.LibraryDocument(filename="paper.pdf", meta={"title": embedded})
    paper = models.LibraryPaper(title=title, metadata_json={"bib": {"title": embedded, **protected}})
    metadata.store(paper, doc, {"title": "The printed headline"})
    assert paper.title == ("The printed headline" if title == embedded and not protected else title)


def test_native_doi_uses_current_printed_article_and_preserves_protected_fields(tmp_path):
    import pymupdf

    title = "Adaptive interfaces for human-machine teaming"
    masthead = f"Original article\nExample Journal\nDOI: {DOI}\nAdaptive interfaces for\nhuman-machine teaming\nAbstract\nWe tested interfaces."
    path = tmp_path / "publication.pdf"
    with pymupdf.open() as pdf:
        pdf.new_page().insert_text((50, 50), masthead)
        pdf.save(path)
    assert metadata.native_publication_doi(path, title) == DOI
    assert metadata.native_publication_doi(path, "A different article on interfaces") is None
    old = {"doi": "10.1038/s42256-026-01253-6", "source": "ai"}
    assert metadata.apply_native_doi(old, DOI) == {**old, "doi": DOI, "provenance": {"doi": "pdf"}}
    assert metadata.apply_native_doi({**old, "edited": ["doi"]}, DOI)["doi"] == old["doi"]
    assert metadata.apply_native_doi({**old, "provenance": {"doi": "crossref"}}, DOI)["doi"] == old["doi"]


def test_publication_doi_ignores_co_located_articles_and_conflicting_identifiers():
    from open_webui.utils.library.bibliography import publication_doi

    title = "Adaptive interfaces for human-machine teaming"
    article = f"{title}\nhttps://doi.org/{DOI}\nAbstract\nWe tested interfaces."
    assert publication_doi(article, title) == DOI
    assert publication_doi(f"Nature Machine Intelligence\nPerspective\nhttps://doi.org/{DOI}\n{title}", title) == DOI
    assert publication_doi(f"Other article\nDOI: 10.1000/other\n{article}", title) is None
    assert publication_doi(f"Previous study text.\nDOI: 10.1000/other\n{title}\nAbstract\nOur work.", title) is None
    assert publication_doi(f"{title}\nAbstract\nCompare DOI: 10.1000/other.", title) is None


def test_funding_survives_metadata_normalization_and_reader_edits_are_protected():
    grant = {"funder": "Example Foundation", "award_numbers": ["GRANT-12345678901234567890"],
             "recipient": "Ada Lovelace", "text": "Supported by Example Foundation."}
    other = {"funder": "Another Foundation", "award_numbers": ["GRANT-2"]}
    cleaned = metadata.clean({"funding": [grant, other]})
    assert cleaned["funding"] == [grant, other]
    corrected = {**grant, "award_numbers": ["reader-correction"]}
    saved = metadata.user_edit(cleaned, {"funding": [other, corrected]})
    assert "funding" in saved["edited"]
    reordered = metadata.user_edit(cleaned, {"funding": [other, grant]})
    assert metadata.merge(reordered, {"funding": [grant, other]}, source="ai")["funding"] == [other, grant]
    merged = metadata.merge(saved, {"funding": [grant, other]}, source="ai")
    assert merged["funding"] == [other, corrected]
    cleared = metadata.user_edit(saved, {"funding": []})
    assert "funding" not in metadata.merge(cleared, {"funding": [grant]}, source="ai")


@pytest.mark.asyncio
async def test_metadata_task_fills_record_and_respects_reader_edits(lib, monkeypatch):
    calls = []

    async def lookup(identifier, client=None):
        calls.append(identifier)
        return dict(RECORD), "crossref"

    monkeypatch.setattr(metadata, "lookup", lookup)
    monkeypatch.setattr(metadata.bibliography, "openalex_lookup",
                        lambda *args, **kwargs: pytest.fail("unexpected author lookup"))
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
        assert all(not author.get("orcid") for author in bib["authors"])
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


@pytest.mark.parametrize("separator", ["&#x2013;", "&#8211;", "&ndash;", "–", "-"])
@pytest.mark.asyncio
async def test_title_entities_are_plain_text_in_saved_records_and_reader_edits(lib, separator):
    encoded = f"Human{separator}Robot &amp; Control"
    title = f"Human{'-' if separator == '-' else '–'}Robot & Control"
    async with client(lib) as http:
        paper, _ = await parsed(lib, http)
        with lib.db() as db:
            row = db.get(models.LibraryPaper, paper["id"])
            row.title = encoded
            bib = metadata.merge({}, {"title": encoded}, source="crossref")
            metadata.store(row, db.get(models.LibraryDocument, row.document_id), bib)
            db.commit()
        saved = (await http.get(f"/library/papers/{paper['id']}")).json()
        assert saved["title"] == saved["metadata"]["bib"]["title"] == title
        bib = {**saved["metadata"]["bib"], "title": encoded, "title_translation": "人&#x2013;机控制"}
        edited = await http.put(f"/library/papers/{paper['id']}/bibliography", json={"bib": bib})
        assert edited.status_code == 200, edited.text
        assert edited.json()["title"] == title
        assert edited.json()["metadata"]["bib"]["title_translation"] == "人–机控制"
        with lib.db() as db:
            row = db.get(models.LibraryPaper, paper["id"])
            row.title = "My reading title"
            metadata.store(row, db.get(models.LibraryDocument, row.document_id), bib)
            assert row.title == "My reading title"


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
async def test_related_links_only_save_the_url(lib):
    async with client(lib) as http:
        paper, _ = await parsed(lib, http)
        path = f"/library/papers/{paper['id']}/links"
        url = "https://mp.weixin.qq.com/s/example"
        response = await http.post(path, json={"url": url})
        assert response.status_code == 200
        saved = response.json()["link"]
        assert saved["kind"] == "wechat" and saved["title"] == url
        assert "fetched_at" not in saved
        assert (await http.get(f"{path}/{saved['id']}/article")).status_code == 404
        assert (await http.post(f"{path}/{saved['id']}/cleanup", json={})).status_code == 404
        assert (await http.post(path, json={"url": url})).status_code == 409
        assert (await http.delete(f"{path}/{saved['id']}")).json()["links"] == []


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
async def test_material_routes_recover_saved_figures_with_clipped_images(lib, monkeypatch):
    import xml.etree.ElementTree as ET

    import pymupdf

    with pymupdf.open() as pdf, pymupdf.open() as artwork:
        for color in ((255, 0, 0), (0, 0, 255)):
            source = artwork.new_page(width=260, height=120)
            pixels = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 52, 24), False)
            pixels.set_rect(pixels.irect, color)
            source.insert_image(source.rect, stream=pixels.tobytes("png"))
            source.draw_circle((130, 40), 13, color=(0, 0, 0), width=2)
        pdf.new_page(width=400, height=500)
        page = pdf.new_page(width=400, height=500)
        for n, left in enumerate((20, 220), start=1):
            page.show_pdf_page(pymupdf.Rect(left, 60, left + 140, 160), artwork, n - 1,
                               keep_proportion=False, clip=pymupdf.Rect(60, 0, 200, 100))
            page.insert_text((left, 180), f"Fig. {n}. Original image.")
        content = pdf.tobytes()

    structure = [{"kind": "figure", "bbox": [left, .12, left + .35, .32]} for left in (.05, .55)]
    saved = [
        {"index": index, "region_id": f"saved-region-{index}", "label": f"Fig. {index + 1}",
         "page_index": 1, "kind": "figure", "bbox": [0, 0, 1, 1], "bbox_source": "page",
         "crop_available": False, "geometry_version": "source-geometry-v2", "geometry_status": "page_only",
         "caption_page_index": 1, "caption_bbox": [left, .33, left + .35, .37],
         "caption": f"Fig. {index + 1}. Original image.", "caption_translation": f"Original translation {index + 1}"}
        for index, left in enumerate((.05, .55))
    ]
    async with client(lib) as http:
        paper, _ = await parsed(lib, http, content=content, filename="clipped-figures.pdf")
        with lib.db() as db:
            document = db.get(models.LibraryDocument, paper["document_id"])
            document.meta = {"pages": [{"page_index": 1, "structure_regions": structure}]}
            db.add(models.LibraryArtifact(id="old-materials", user_id=lib.user.id, paper_id=paper["id"],
                document_id=document.id, kind="materials", cache_key="old-geometry", model_id="vision",
                source_version=f"{document.sha256}:{document.parse_version}", data={"items": saved}, created_at=1))
            db.commit()
        path = f"/library/papers/{paper['id']}/materials"
        response = await http.get(path)
        assert response.status_code == 200
        figures = response.json()["items"]
        for index, (figure, original) in enumerate(zip(figures, saved, strict=True)):
            assert figure["index"] == index and figure["region_id"] == original["region_id"]
            assert figure["caption_translation"] == original["caption_translation"]
            assert figure["bbox"] == structure[index]["bbox"]
            assert figure["crop_available"] and figure["geometry_status"] == "verified"
            response = await http.get(f"{path}/{index}/image", params={"original": "true"})
            assert response.status_code == 200 and response.headers["content-type"] == "image/svg+xml"
            tags = {element.tag.rsplit("}", 1)[-1] for element in ET.fromstring(response.content).iter()}
            assert {"image", "path"} <= tags
        with lib.db() as db:
            assert db.get(models.LibraryArtifact, "old-materials").data["items"] == saved
        # The repair is kept beside the saved list, so later reads skip the page analysis.
        from open_webui.utils.library import geometry

        with monkeypatch.context() as same_list:
            same_list.setattr(geometry, "_source_candidates", lambda *args, **kwargs: pytest.fail("repair repeated"))
            again = (await http.get(path)).json()["items"]
        assert [figure["bbox"] for figure in again] == [figure["bbox"] for figure in figures]
        with lib.db() as db:
            db.get(models.LibraryArtifact, "old-materials").data = {"items": list(reversed(saved))}
            db.commit()
        reordered = (await http.get(path)).json()["items"]
        assert [figure["bbox"] for figure in reordered] == [figure["bbox"] for figure in reversed(figures)]
        lib.user.id = "bob"
        assert (await http.get(path)).status_code == 404
        assert (await http.get(f"{path}/0/image")).status_code == 404


@pytest.mark.asyncio
async def test_material_routes_locate_saved_algorithms_by_number_and_native_rules(lib):
    from copy import deepcopy

    import pymupdf

    from open_webui.utils.library.geometry import ALGORITHM_CROP_VERSION, GEOMETRY_VERSION

    with pymupdf.open() as pdf:
        pdf.new_page(width=400, height=500)
        page = pdf.new_page(width=400, height=500)
        for number, x in ((3, 22), (4, 212), (5, 22)):
            top = 60 if number < 5 else 240
            page.insert_text((x + 4, top + 13), f"Algorithm {number}: Search", fontsize=10)
            for y in (top, top + 18, top + 70):
                if number != 5 or y < top + 70:
                    page.draw_line((x, y), (x + 165, y))
            for step in range(1, 4):
                page.insert_text((x + 2, top + 28 + step * 12), str(step), fontsize=9)
                page.insert_text((x + 14, top + 28 + step * 12), f"Step {step} of algorithm {number}", fontsize=9)
        page.insert_text((22, 160), "Algorithm 4 describes the neighboring procedure.", fontsize=10)
        content = pdf.tobytes()

    saved = [{"index": index, "region_id": f"saved-{number}", "label": f"Algorithm {number}", "page_index": 1,
              "kind": "algorithm", "bbox": [0, 0, 1, 1], "bbox_source": "page", "crop_available": False,
              "geometry_version": GEOMETRY_VERSION, "geometry_status": "page_only",
              "text": f"Algorithm {number}: Original", "translation": f"Algorithm {number}: Translation"}
             for index, number in enumerate((4, 3, 5))]
    async with client(lib) as http:
        paper, _ = await parsed(lib, http, content=content, filename="ruled-algorithms.pdf")
        with lib.db() as db:
            document = db.get(models.LibraryDocument, paper["document_id"])
            db.add(models.LibraryArtifact(id="old-material-algorithms", user_id=lib.user.id, paper_id=paper["id"], document_id=document.id,
                kind="materials", cache_key="old-algorithms", source_version=f"{document.sha256}:{document.parse_version}",
                data={"items": deepcopy(saved)}, created_at=1))
            db.commit()

        path = f"/library/papers/{paper['id']}/materials"
        response = await http.get(path)
        assert response.status_code == 200
        items = response.json()["items"]
        assert len(items) == 3
        bounds = ([.53, .12, .9425, .26], [.055, .12, .4675, .26])
        for item, expected, original in zip(items[:2], bounds, saved[:2], strict=True):
            assert item == {**original, "bbox": expected, "bbox_source": "structure", "crop_available": True,
                            "geometry_status": "verified", "crop_repair": ALGORITHM_CROP_VERSION}
            response = await http.get(f"{path}/{item['index']}/image", params={"original": "true"})
            assert response.status_code == 200 and response.headers["content-type"].startswith("image/")
            image = pymupdf.Pixmap(response.content)
            assert image.width > image.height * 2

        assert items[2] == {**saved[2], "crop_repair": ALGORITHM_CROP_VERSION}
        assert (await http.get(f"{path}/2/image")).status_code == 404
        assert (await http.get(path)).json()["items"] == items
        with lib.db() as db:
            assert db.get(models.LibraryArtifact, "old-material-algorithms").data["items"] == saved


@pytest.mark.asyncio
async def test_material_routes_replace_old_half_width_figure_crop(lib):
    import xml.etree.ElementTree as ET

    import pymupdf

    from open_webui.utils.library.geometry import FIGURE_CROP_VERSION, GEOMETRY_VERSION
    from open_webui.utils.library.model_gateway import cache_key

    left, right = [.05, .12, .47, .32], [.53, .12, .95, .32]
    left_caption, right_caption = [.05, .34, .47, .37], [.53, .34, .95, .37]
    structure = [*({"kind": "figure", "bbox": bbox} for bbox in (left, right)),
                 *({"kind": "caption", "label": "figure_caption", "bbox": bbox}
                   for bbox in (left_caption, right_caption))]
    caption = "Fig. 2. With the rotors aligned"
    with pymupdf.open() as pdf:
        page = pdf.new_page(width=400, height=500)
        page.draw_rect(pymupdf.Rect(22, 62, 184, 158), fill=(1, 0, 0))
        page.draw_rect(pymupdf.Rect(214, 62, 378, 158), fill=(0, 0, 1))
        page.insert_text((20, 182), caption)
        page.insert_text((212, 182), "across the gap, both sides rotate.")
        content = pdf.tobytes()
    figure = {"index": 0, "region_id": "half-figure", "label": "Fig. 2", "page_index": 0,
              "kind": "figure", "bbox": left, "bbox_source": "structure", "crop_available": True,
              "geometry_version": "source-geometry-v3", "geometry_status": "verified",
              "caption_page_index": 0, "caption_bbox": left_caption, "caption": caption}
    async with client(lib) as http:
        paper, _ = await parsed(lib, http, content=content, filename="split-figure.pdf")
        with lib.db() as db:
            document = db.get(models.LibraryDocument, paper["document_id"])
            document.meta = {"pages": [{"page_index": 0, "structure_regions": structure}]}
            version = f"{document.sha256}:{document.parse_version}"
            common = {"user_id": lib.user.id, "paper_id": paper["id"], "document_id": document.id,
                      "source_version": version, "created_at": 1}
            db.add(models.LibraryArtifact(id="saved-figure", kind="materials",
                cache_key="old-materials", model_id="vision", data={"items": [figure]}, **common))
            old_key = f"material_crops:{cache_key('saved-figure', 'source-geometry-v3', [figure])}"
            db.add(models.LibraryArtifact(id="cached-half", kind="material_crops", cache_key=old_key,
                data={"items": {"0": {"bbox": left, "crop_repair": "source-geometry-v3"}}}, **common))
            db.commit()
        path = f"/library/papers/{paper['id']}/materials"
        image = await http.get(f"{path}/0/image", params={"original": "true"})
        assert image.status_code == 200
        assert float(ET.fromstring(image.content).attrib["width"]) == pytest.approx(360)
        current, = (await http.get(path)).json()["items"]
        assert current["bbox"] == [.05, .12, .95, .32]
        assert current["region_id"] == figure["region_id"] and current["index"] == figure["index"]
        assert current["crop_repair"] == FIGURE_CROP_VERSION
        assert current["geometry_version"] == GEOMETRY_VERSION
        with lib.db() as db:
            assert db.get(models.LibraryArtifact, "saved-figure").data["items"] == [figure]
            assert db.query(models.LibraryArtifact).filter_by(kind="material_crops").count() == 2


@pytest.mark.asyncio
async def test_reference_cards_use_printed_pdf_entries_without_a_guide(lib):
    import pymupdf

    with pymupdf.open() as pdf:
        pdf.new_page().insert_text((72, 72), "The method uses the earlier result [1].")
        bibliography_page = pdf.new_page()
        bibliography_page.insert_text((72, 72), "References\n[1] A. Author, Example study.\nhttps://doi.org/10.1234/study\n"
                                                "[2] B. Author, Follow-up study.")
        bibliography_page.insert_text((72, 160), "A. Author (Student Member, IEEE) re-\nceived the B.S. degree in engineering.")
        content = pdf.tobytes()

    async with client(lib) as http:
        paper, _ = await parsed(lib, http, content=content, filename="printed-references.pdf")
        path = f"/library/papers/{paper['id']}/references"
        response = await http.get(path)
        assert response.status_code == 200
        assert response.json()["items"] == [
            {"label": "[1]", "number": 1, "page_index": 1, "text": "A. Author, Example study. https://doi.org/10.1234/study",
             "doi": "10.1234/study", "index": 0},
            {"label": "[2]", "number": 2, "page_index": 1, "text": "B. Author, Follow-up study.", "index": 1},
        ]
        lib.user.id = "bob"
        assert (await http.get(path)).status_code == 404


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
