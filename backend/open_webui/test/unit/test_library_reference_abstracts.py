"""Public reference abstracts: free sources in order, batched, matched strictly, cached and retried sparingly."""

import json
import re
import time
from collections import OrderedDict

import httpx
import pytest

from open_webui.models import library as models
from open_webui.routers import library_metadata
from open_webui.test.unit.test_library_api import setup  # noqa: F401
from open_webui.test.unit.test_library_metadata import client, lib, parsed  # noqa: F401
from open_webui.utils.library import reference_web, references


def text(name):
    return f"{name} abstract with enough plain words to count as a real one."


@pytest.fixture(autouse=True)
def quiet(monkeypatch):
    """No real waiting, no pause or pacing carried over from another test."""
    slept = []

    async def sleep(seconds):
        slept.append(seconds)
    monkeypatch.setattr(references.asyncio, "sleep", sleep)
    monkeypatch.setattr(references, "_paused", {})
    monkeypatch.setattr(references, "_s2_next", 0.0)
    return slept


def world(calls, *, crossref=None, openalex=None, s2=None, arxiv=None, pubmed=None,
          openalex_search=None, crossref_search=None, s2_match=None, openaire=None):
    """A MockTransport that answers like the five public indexes, from what each one 'knows'."""
    crossref, openalex, s2 = crossref or {}, openalex or {}, s2 or {}
    arxiv, pubmed = arxiv or {}, pubmed or {}

    def handler(request):
        calls.append(request)
        host, params = request.url.host, request.url.params
        if host == "api.crossref.org":
            if "filter" in params:
                dois = [part.split(":", 1)[1] for part in params["filter"].split(",")]
                return httpx.Response(200, json={"message": {"items": [
                    {"DOI": doi.upper(), "abstract": crossref[doi]} for doi in dois if doi in crossref]}})
            return httpx.Response(200, json={"message": {"items": (crossref_search or {}).get(params["query.bibliographic"], [])}})
        if host == "api.openalex.org":
            if params["filter"].startswith("doi:"):
                return httpx.Response(200, json={"results": [{"doi": f"https://doi.org/{doi}", **openalex[doi]}
                                                             for doi in params["filter"][4:].split("|") if doi in openalex]})
            found = (openalex_search or {}).get(params["filter"].split(":", 1)[1])
            return found if isinstance(found, httpx.Response) else httpx.Response(200, json={"results": found or []})
        if host == "api.semanticscholar.org":
            if request.method == "POST":
                answer = s2.get("__response__")
                return answer.pop(0) if answer else httpx.Response(200, json=[s2.get(key) for key in json.loads(request.content)["ids"]])
            found = (s2_match or {}).get(params["query"])
            return httpx.Response(200, json={"data": [found]}) if found else httpx.Response(404, json={"error": "Title match not found"})
        if host == "api.openaire.eu":
            return httpx.Response(200, json={"results": (openaire or {}).get(params["pid"], [])})
        if host == "export.arxiv.org":
            keys = [re.sub(r"v\d+$", "", key) for key in params["id_list"].split(",")]
            entries = "".join(f"<entry><id>http://arxiv.org/abs/{key}v3</id><title>T</title><summary>{arxiv[key]}</summary></entry>"
                              for key in keys if key in arxiv)
            return httpx.Response(200, text=f'<feed xmlns="http://www.w3.org/2005/Atom">{entries}</feed>')
        assert host == "eutils.ncbi.nlm.nih.gov" and params["db"] == "pubmed"
        articles = "".join(f"<PubmedArticle><MedlineCitation><PMID>{pmid}</PMID><Article><Abstract>{pubmed[pmid]}"
                           "</Abstract></Article></MedlineCitation></PubmedArticle>"
                           for pmid in params["id"].split(",") if pmid in pubmed)
        return httpx.Response(200, text=f"<PubmedArticleSet>{articles}</PubmedArticleSet>")
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


def hosts(calls):
    return [request.url.host for request in calls]


@pytest.mark.asyncio
async def test_sources_run_in_order_and_each_is_asked_only_for_what_is_still_missing():
    calls = []
    async with world(calls,
                     crossref={"10.5555/jats": f"<jats:title>Abstract</jats:title><jats:p>{text('Crossref')}</jats:p>"},
                     openalex={"10.5555/oa": {"id": "W1", "abstract_inverted_index": {w: [i] for i, w in enumerate(text('OpenAlex').split())}},
                               "10.5555/pm": {"id": "W2", "ids": {"pmid": "https://pubmed.ncbi.nlm.nih.gov/111"}}},
                     s2={"DOI:10.5555/s2": {"abstract": text("Semantic Scholar"), "externalIds": {"PubMed": "222"}},
                         "DOI:10.5555/ax": {"abstract": None, "externalIds": {"ArXiv": "2401.00001"}}},
                     arxiv={"2401.00001": text("arXiv")},
                     pubmed={"111": f'<AbstractText Label="BACKGROUND">{text("PubMed")}</AbstractText><AbstractText Label="RESULTS">Done.</AbstractText>'}) as http:
        items = await references.with_abstracts([
            {"label": "[1]", "doi": "10.5555/JATS"}, {"label": "[2]", "doi": "https://doi.org/10.5555/oa"},
            {"label": "[3]", "doi": "10.5555/s2"}, {"label": "[4]", "doi": "10.5555/ax"}, {"label": "[5]", "doi": "10.5555/pm"},
            {"label": "[6]", "doi": "10.5555/known", "abstract": "Printed abstract stays."}], client=http)
    assert [item.get("abstract_source") for item in items[:5]] == ["crossref", "openalex", "semanticscholar", "arxiv", "pubmed"]
    assert items[0]["abstract"] == text("Crossref") and items[1]["abstract"] == text("OpenAlex")
    assert items[4]["abstract"] == f"Background: {text('PubMed')}\n\nResults: Done." and items[4]["pmid"] == "111"
    assert items[3]["arxiv_id"] == "2401.00001" and items[5] == {"label": "[6]", "doi": "10.5555/known", "abstract": "Printed abstract stays."}
    # One batched request per source; later sources only see entries still missing an abstract.
    assert hosts(calls) == ["api.crossref.org", "api.openalex.org", "api.semanticscholar.org", "export.arxiv.org",
                            "eutils.ncbi.nlm.nih.gov"]
    assert calls[0].url.params["filter"] == "doi:10.5555/jats,doi:10.5555/oa,doi:10.5555/s2,doi:10.5555/ax,doi:10.5555/pm"
    assert calls[1].url.params["filter"] == "doi:10.5555/oa|10.5555/s2|10.5555/ax|10.5555/pm"
    assert json.loads(calls[2].content) == {"ids": ["DOI:10.5555/s2", "DOI:10.5555/ax", "DOI:10.5555/pm"]}
    assert calls[3].url.params["id_list"] == "2401.00001" and calls[4].url.params["id"] == "111"


@pytest.mark.asyncio
async def test_printed_arxiv_and_pmid_identifiers_go_straight_to_their_sources():
    calls = []
    async with world(calls, arxiv={"1706.03762": text("Attention")}, pubmed={"24695404": f"<AbstractText>{text('Trim')}</AbstractText>"}) as http:
        items = await references.with_abstracts([
            {"title": "Attention is all you need", "venue": "arXiv preprint arXiv:1706.03762v5"},
            {"title": "Trimmomatic", "text": "16. Bolger AM. Trimmomatic. Bioinformatics. 2014. PMID: 24695404."},
            {"title": "Proximal policy optimization algorithms", "doi": "10.48550/arXiv.1707.06347"}], client=http)
    assert items[0]["abstract_source"] == "arxiv" and items[0]["arxiv_id"] == "1706.03762v5"
    assert items[1]["abstract_source"] == "pubmed" and items[1]["pmid"] == "24695404"
    s2 = next(request for request in calls if request.url.host == "api.semanticscholar.org" and request.method == "POST")
    assert json.loads(s2.content)["ids"] == ["ARXIV:1706.03762", "PMID:24695404", "ARXIV:1707.06347"]
    assert next(request for request in calls if request.url.host == "export.arxiv.org").url.params["id_list"] == "1706.03762v5,1707.06347"


@pytest.mark.asyncio
async def test_large_bibliographies_are_batched_per_source_limit():
    calls = []
    dois = [f"10.5555/{index}" for index in range(120)]
    async with world(calls) as http:
        await references.with_abstracts([{"doi": doi} for doi in dois], client=http)
    counted = {host: hosts(calls).count(host) for host in set(hosts(calls))}
    assert counted == {"api.crossref.org": 6, "api.openalex.org": 3, "api.semanticscholar.org": 2}
    assert len(calls[0].url.params["filter"].split(",")) == 20 and calls[6].url.params["per-page"] == "50"


def test_title_matching_needs_title_year_and_first_author():
    item = {"title": "Continuum robots for medical applications: A survey", "authors": "J. Burgner-Kahrs, D. C. Rucker", "year": "2015"}
    same = dict(title="Continuum Robots for Medical Applications: A Survey", year=2016, authors=["Jessica Burgner‐Kahrs"])
    assert references.same_work(item, **same)
    assert not references.same_work(item, **{**same, "year": 2012})
    assert not references.same_work(item, **{**same, "authors": ["Someone Else"]})
    assert not references.same_work(item, **{**same, "title": "Continuum robots for industrial applications"})
    # A dropped subtitle or edition still matches; family names in any printed form are found.
    assert references.same_title("Robotics: Modelling, planning and control", "Robotics: Modelling, Planning and Control — 2nd edition")
    assert not references.same_title("Deep learning", "Deep learning for robots")
    assert references.same_title("Design and kinematic modeling of constant curvature continuum robots",
                                 "Design and Kinematic Modeling of Constant Curvature Continuum Robots: A Review")
    assert [references.first_family(value) for value in ("Y. LeCun et al.", "LeCun Y, Bengio Y", "LeCun, Y., Bengio, Y.",
                                                          "R. J. Webster III and B. A. Jones", "王浩, 李明")] == [
        "lecun", "lecun", "lecun", "webster", "王浩"]
    assert references.same_work({"title": "深度学习综述", "authors": "王浩", "year": "2020"}, title="深度学习综述", year=2020, authors=["Hao Wang"])
    # Without year or author only an exact title is accepted.
    assert references.same_work({"title": "Long short-term memory"}, title="Long Short-Term Memory")
    assert not references.same_work({"title": "Long short-term memory"}, title="Long short-term memory networks")


@pytest.mark.asyncio
async def test_title_search_resolves_doi_prefers_published_record_and_skips_reviews():
    calls = []
    unet = {"title": "U-Net: Convolutional networks for biomedical image segmentation", "authors": "O. Ronneberger", "year": "2015"}
    book = {"title": "Robotics: Modelling, planning and control", "authors": "B. Siciliano", "year": "2009"}
    found = {
        "U-Net  Convolutional networks for biomedical image segmentation": [
            {"id": "W1", "type": "preprint", "doi": "https://doi.org/10.48550/arxiv.1505.04597", "title": unet["title"],
             "publication_year": 2015, "authorships": [{"author": {"display_name": "Olaf Ronneberger"}}],
             "abstract_inverted_index": {w: [i] for i, w in enumerate(text("U-Net").split())}},
            {"id": "W2", "type": "book-chapter", "doi": "https://doi.org/10.1007/978-3-319-24574-4_28", "title": unet["title"],
             "publication_year": 2015, "authorships": [{"author": {"display_name": "Olaf Ronneberger"}}],
             "ids": {"pmid": "https://pubmed.ncbi.nlm.nih.gov/5"}}],
        "Robotics  Modelling  planning and control": [
            {"id": "W3", "type": "book-review", "doi": "https://doi.org/10.5860/choice.46-6226", "title": book["title"],
             "publication_year": 2009, "authorships": [{"author": {"display_name": "Bruno Siciliano"}}],
             "abstract_inverted_index": {"Review": [0]}}]}
    async with world(calls, openalex_search=found) as http:
        items = await references.with_abstracts([unet, book], client=http)
    assert items[0]["doi"] == "10.1007/978-3-319-24574-4_28" and items[0]["doi_source"] == "openalex"
    assert items[0]["abstract"] == text("U-Net") and items[0]["abstract_source"] == "openalex" and items[0]["pmid"] == "5"
    assert "doi" not in items[1] and "abstract" not in items[1]
    # The review was not taken; Crossref matched nothing, Semantic Scholar's title match was the last try.
    assert [request.url.path for request in calls if request.url.host == "api.semanticscholar.org"] == ["/graph/v1/paper/search/match"]


@pytest.mark.asyncio
async def test_rate_limited_openalex_search_is_paused_and_crossref_matches_the_printed_entry(quiet, monkeypatch):
    monkeypatch.setattr(references, "CONCURRENCY", 1)
    calls = []
    printed = '[10] V. Mnih et al., "Human-level control through deep reinforcement learning," Nature, 2015.'
    nature = {"title": "Human-level control through deep reinforcement learning", "authors": "V. Mnih",
              "year": "2015", "text": printed}
    other = {"title": "Mastering the game of Go with deep neural networks and tree search", "authors": "D. Silver", "year": "2016"}
    async with world(calls,
                     openalex_search={"Human-level control through deep reinforcement learning": httpx.Response(
                         429, headers={"retry-after": "40"}, json={"error": "Rate limit exceeded"})},
                     crossref_search={printed: [
                         {"DOI": "10.3410/f.1", "type": "peer-review", "title": [nature["title"]], "issued": {"date-parts": [[2015]]},
                          "author": [{"given": "V", "family": "Mnih"}]},
                         {"DOI": "10.1038/nature14236", "type": "journal-article", "title": [nature["title"]],
                          "issued": {"date-parts": [[2015, 2]]}, "author": [{"given": "Volodymyr", "family": "Mnih"}]}]},
                     s2={"DOI:10.1038/nature14236": {"abstract": None, "externalIds": {"PubMed": "25719670"}}},
                     pubmed={"25719670": f"<AbstractText>{text('Atari')}</AbstractText>"}) as http:
        items = await references.with_abstracts([nature, other], client=http)
    assert items[0]["doi"] == "10.1038/nature14236" and items[0]["doi_source"] == "crossref"
    assert items[0]["abstract_source"] == "pubmed" and items[0]["pmid"] == "25719670"
    # The 40 s pause is not slept through, and the second title skips OpenAlex search while it lasts.
    searches = [request for request in calls if request.url.host == "api.openalex.org" and "title.search" in request.url.params["filter"]]
    assert len(searches) == 1 and 40 not in quiet and references._paused["openalex-search"] > time.monotonic() + 30
    assert items[1]["abstract_retry_at"] - items[1]["abstract_checked_at"] == references.RETRY_SOON


@pytest.mark.asyncio
async def test_semantic_scholar_waits_out_short_rate_limits_and_paces_requests(quiet):
    calls = []
    s2 = {"__response__": [httpx.Response(429, headers={"retry-after": "2"})], "DOI:10.5555/a": {"abstract": text("S2")}}
    async with world(calls, s2=s2) as http:
        first = await references.with_abstracts([{"doi": "10.5555/a"}], client=http)
        await references.with_abstracts([{"doi": "10.5555/b"}], client=http)
    assert first[0]["abstract_source"] == "semanticscholar" and 2.0 in quiet
    assert any(0 < seconds <= references.S2_INTERVAL for seconds in quiet)  # the second batch waited its turn


@pytest.mark.asyncio
async def test_retry_markers_back_off_and_only_due_entries_are_asked_again():
    calls = []
    async with world(calls) as http:
        first = await references.with_abstracts([{"label": "[1]", "doi": "10.5555/none"}], client=http)
        marked = first[0]
        assert marked["abstract_attempts"] == 1 and marked["abstract_retry_at"] - marked["abstract_checked_at"] == references.RETRY_LATER[0]
        asked = len(calls)
        assert await references.with_abstracts(first, client=http) == first and len(calls) == asked
        second = await references.with_abstracts([{**marked, "abstract_retry_at": int(time.time()) - 1}], client=http)
    assert len(calls) > asked and second[0]["abstract_attempts"] == 2
    assert second[0]["abstract_retry_at"] - second[0]["abstract_checked_at"] == references.RETRY_LATER[1]
    # Entries checked before markers existed wait the old hour; found abstracts are never due.
    now = time.time()
    assert not references.due({"abstract_checked_at": int(now) - 60}, now)
    assert references.due({"abstract_checked_at": int(now) - references.MISS_TTL - 1}, now)
    assert not references.due({"abstract": "x", "abstract_retry_at": 0}, now)


@pytest.mark.asyncio
async def test_unreachable_sources_retry_soon_without_counting_a_miss():
    def down(request):
        raise httpx.ConnectError("offline")
    async with httpx.AsyncClient(transport=httpx.MockTransport(down)) as http:
        items = await references.with_abstracts([{"doi": "10.5555/a", "abstract_attempts": 1}], client=http)
    assert items[0]["abstract_attempts"] == 1
    assert items[0]["abstract_retry_at"] - items[0]["abstract_checked_at"] == references.RETRY_SOON


@pytest.mark.asyncio
async def test_cache_answers_repeated_identifiers_without_overwriting_reference_identity():
    calls, cache = [], OrderedDict()
    async with world(calls, openalex={"10.5555/found": {"id": "W1", "abstract_inverted_index": {w: [i] for i, w in enumerate(text("Cached").split())}}}) as http:
        for doi in ["10.5555/found", "10.5555/missing"]:
            await references.with_abstracts([{"doi": doi, "label": "[1]", "title": "First title"}], client=http, cache=cache)
        asked = len(calls)
        repeated = await references.with_abstracts([{"doi": "10.5555/found", "label": "[7]", "title": "This source title"},
                                                    {"doi": "10.5555/missing", "label": "[8]"}], client=http, cache=cache)
    assert len(calls) == asked
    assert repeated[0]["label"] == "[7]" and repeated[0]["title"] == "This source title" and repeated[0]["abstract"] == text("Cached")
    assert repeated[1]["abstract_attempts"] == 1 and "abstract" not in repeated[1]


def test_found_values_fill_gaps_only_and_reruns_keep_earlier_results():
    edited = {"label": "[1]", "title": "A", "doi": "10.5555/edited", "year": "1999", "abstract_retry_at": 5, "abstract_attempts": 2}
    merged = references.merge_found(edited, {"doi": "10.5555/other", "year": "2001", "abstract": "Found", "abstract_source": "pubmed",
                                             "abstract_checked_at": 9})
    assert (merged["doi"], merged["year"], merged["abstract"], merged["abstract_checked_at"]) == ("10.5555/edited", "1999", "Found", 9)
    assert "abstract_retry_at" not in merged and "abstract_attempts" not in merged
    known = [{"label": "[1]", "title": "A", "abstract": "Kept", "abstract_source": "crossref"},
             {"label": "[2]", "title": "B", "abstract_checked_at": 7, "abstract_retry_at": 99, "abstract_attempts": 1, "doi": "10.5555/b"}]
    carried = references.keep_known([{"label": "[1]", "title": "A"}, {"label": "[2]", "title": "B"}, {"label": "[3]", "title": "C"}], known)
    assert carried[0]["abstract"] == "Kept" and carried[1]["abstract_retry_at"] == 99 and carried[1]["doi"] == "10.5555/b"
    assert carried[2] == {"label": "[3]", "title": "C"}


def test_clean_abstract_strips_jats_and_rejects_placeholders():
    assert references.clean_abstract("<jats:title>Abstract</jats:title><jats:p>Soft robots &amp; " + text("JATS") + "</jats:p>") == \
        "Soft robots & " + text("JATS")
    assert references.clean_abstract("Abstract: " + text("Plain")) == text("Plain")
    assert references.clean_abstract("No abstract available.") == ""


@pytest.mark.asyncio
async def test_hover_abstract_endpoint_is_owned_bounded_and_persists_cache(lib, monkeypatch):
    asked = []
    monkeypatch.setattr(library_metadata, "REFERENCE_WAIT", None)

    async def fill(items):
        asked.append(items)
        now = int(time.time())
        return [{**item, "abstract_checked_at": now, **({"abstract": "Free result", "abstract_source": "crossref"}
                 if item.get("number") == 1 else {"abstract_retry_at": now + 3600, "abstract_attempts": 1})} for item in items]

    monkeypatch.setattr(references, "with_abstracts", fill)
    async def no_candidates(client, citation):
        return []
    monkeypatch.setattr(reference_web, "_free_candidates", no_candidates)
    monkeypatch.setattr(library_metadata, "_reference_limiter", references.RateLimiter(3.0))
    async with client(lib) as http:
        paper, _ = await parsed(lib, http)
        with lib.db() as db:
            document = db.get(models.LibraryDocument, paper["document_id"])
            row = models.LibraryArtifact(id="hover-references", user_id="alice", paper_id=paper["id"],
                document_id=document.id, kind="references", source_version=f"{document.sha256}:v1",
                cache_key="hover-public", data={"items": [
                    {"label": "[1]", "number": 1, "title": "First", "doi": "10.1234/first"},
                    {"label": "[2]", "number": 2, "title": "Second"},
                    {"label": "[3]", "number": 3, "abstract": "Already known"}]}, created_at=1)
            db.add(row)
            db.commit()
        base = f"/library/papers/{paper['id']}/references"
        listed = (await http.get(base)).json()["items"]
        assert [item["index"] for item in listed] == [0, 1, 2]
        response = await http.get(base + "/abstracts?indices=0,1,2")
        assert response.status_code == 200, response.text
        body = response.json()
        values = body["items"]
        assert values[0]["abstract"] == "Free result" and values[2]["abstract"] == "Already known" and "retry_after" not in body
        assert len(asked) == 1 and len(asked[0]) == 2
        # Reopening found or waiting cards is a read of the saved markers, including after worker restart.
        assert (await http.get(base + "/abstracts?indices=0,1")).status_code == 200
        assert len(asked) == 1
        assert (await http.get(base + "/abstracts?indices=0,1,2,3,4,5,6,7,8")).status_code == 422
        assert (await http.get(base + "/abstracts?indices=999")).status_code == 404
        assert (await http.get("/library/papers/not-owned/references/abstracts?indices=0")).status_code == 404
        with lib.db() as db:
            saved = db.get(models.LibraryArtifact, "hover-references").data["items"]
            assert saved[0]["abstract"] == "Free result" and saved[1]["abstract_attempts"] == 1 and saved[1]["abstract_retry_at"]


@pytest.mark.asyncio
async def test_hover_scopes_a_shared_first_page_to_the_papers_own_bibliography(lib, monkeypatch):
    from open_webui.utils.library import guide, tools

    prefix = [{"label": f"{number}.", "number": number, "text": f"Previous paper {number}", "page_index": 0}
              for number in (24, 25, 26, 27, 28, 29, 29)]
    own = [{"label": f"{number}.", "number": number, "text": f"This paper {number}", "page_index": 3}
           for number in range(1, 30)]
    rows = prefix + own
    monkeypatch.setattr(references, "printed_references", lambda *args: tuple(own))
    monkeypatch.setattr(library_metadata, "_reference_limiter", references.RateLimiter(0))

    async def fill(items):
        assert [item["text"] for item in items] == ["This paper 1"]
        return [{**items[0], "abstract": text("First"), "abstract_source": "crossref"}]

    monkeypatch.setattr(references, "with_abstracts", fill)
    def page_regions(items):
        return {"regions": [{**item, "kind": "reference"} for item in items]}

    assert [item["number"] for item in guide.references({0: page_regions(prefix), 3: page_regions(own)})] == list(range(1, 30))
    assert guide.references({0: page_regions(prefix)}, path="source.pdf", sha256="digest") == []
    async with client(lib) as http:
        paper, _ = await parsed(lib, http)
        with lib.db() as db:
            document = db.get(models.LibraryDocument, paper["document_id"])
            db.add(models.LibraryArtifact(id="mixed-numbering", user_id="alice", paper_id=paper["id"],
                document_id=document.id, kind="references", source_version=f"{document.sha256}:v1",
                cache_key="mixed-guides", data={"items": rows}, created_at=1))
            db.commit()
        base = f"/library/papers/{paper['id']}/references"
        listed = (await http.get(base)).json()["items"]
        assert [(item["index"], item["number"]) for item in listed] == list(zip(range(7, 36), range(1, 30)))
        assert (await http.get(base + "/abstracts?indices=0")).status_code == 404
        filled = (await http.get(base + "/abstracts?indices=7")).json()["items"]
        assert [(item["index"], item["abstract"]) for item in filled] == [(7, text("First"))]
        with lib.db() as db:
            result = tools.paper_record(db, "alice", paper["id"], ["references"])
            assert [item["index"] for item in result["references"]] == list(range(7, 36))
            saved = db.get(models.LibraryArtifact, "mixed-numbering").data["items"]
            assert saved[:7] == prefix and saved[7]["abstract"] == text("First")
            row = db.get(models.LibraryPaper, paper["id"])
            saved_by_tool = tools.save_reference_abstracts(db, "alice", row, [
                tools.LibraryReferenceAbstract(index=index, abstract=text("Second"), source_url="https://example.org/abstract")
                for index in (1, 8)
            ])
            assert saved_by_tool == [{"index": 1, "saved": False, "reason": "no such reference"},
                                     {"index": 8, "saved": True}]
            current = db.get(models.LibraryArtifact, "mixed-numbering").data["items"]
            assert current[:7] == prefix and current[8]["abstract"] == text("Second")


def test_bibliography_scope_preserves_incomplete_unnumbered_and_edited_entries():
    prefix = [{"number": number, "page_index": 0} for number in (24, 25, 26)]
    sparse = [{"number": number, "page_index": 5} for number in (1, 4, 6)]
    native = tuple({"number": number, "page_index": 5} for number in range(1, 27))
    assert list(references.bibliography_indices(prefix + sparse)) == list(range(6))
    assert list(references.bibliography_indices(prefix + sparse, native)) == [3, 4, 5]
    assert list(references.bibliography_indices(prefix + [{**sparse[0], "page_index": 8}], native)) == list(range(4))
    assert list(references.bibliography_indices([{"number": None, "page_index": 0}] + prefix + sparse, native)) == list(range(7))
    edited = [*prefix[:2], {**prefix[2], "manually_edited": True}, *sparse]
    assert list(references.bibliography_indices(edited, native)) == list(range(6))


@pytest.mark.asyncio
async def test_slow_hover_lookup_answers_with_a_poll_and_still_saves(lib, monkeypatch):
    release = references.asyncio.Event()

    async def fill(items):
        if items[0]["number"] == 34:
            await release.wait()
        else:
            raise RuntimeError("lookup failed")
        return [{**item, "abstract": "Late result", "abstract_source": "pubmed", "abstract_checked_at": int(time.time())} for item in items]

    monkeypatch.setattr(references, "with_abstracts", fill)
    monkeypatch.setattr(library_metadata, "REFERENCE_WAIT", 0.01)
    monkeypatch.setattr(library_metadata, "_reference_limiter", references.RateLimiter(0))
    async with client(lib) as http:
        paper, _ = await parsed(lib, http)
        with lib.db() as db:
            document = db.get(models.LibraryDocument, paper["document_id"])
            db.add(models.LibraryArtifact(id="slow-references", user_id="alice", paper_id=paper["id"], document_id=document.id,
                kind="references", source_version=f"{document.sha256}:v1", cache_key="slow-public",
                data={"items": [{"label": "[34]", "number": 34, "title": "First"},
                                {"label": "[35]", "number": 35, "title": "Second"}]}, created_at=1))
            db.commit()
        body = (await http.get(f"/library/papers/{paper['id']}/references/abstracts?indices=0")).json()
        assert body["retry_after"] == 2 and body["items"][0]["abstract_pending"]
        key = ("alice", paper["id"], f"{document.sha256}:v1", 0)
        task = library_metadata._reference_fills[key]
        body = (await http.get(f"/library/papers/{paper['id']}/references/abstracts?indices=0,1")).json()
        assert body["items"][0]["abstract_pending"]
        failed = library_metadata._reference_fills.get((*key[:-1], 1))
        if failed:
            await failed
        body = (await http.get(f"/library/papers/{paper['id']}/references/abstracts?indices=0,1")).json()
        assert body["items"][0]["abstract_pending"]
        assert "abstract_pending" not in body["items"][1]
        assert body["items"][1]["abstract_retry_at"] > time.time()
        release.set()
        await task
        body = (await http.get(f"/library/papers/{paper['id']}/references/abstracts?indices=0")).json()
    assert body["items"][0]["abstract"] == "Late result" and "retry_after" not in body


@pytest.mark.asyncio
@pytest.mark.parametrize("openalex_available", [True, False])
async def test_aps_reference_34_has_a_free_doi_lookup(monkeypatch, openalex_available):
    doi = "10.1103/revmodphys.77.137"
    title = "The Kuramoto model: A simple paradigm for synchronization phenomena"
    abstract = text("Kuramoto")
    published = "https://journals.aps.org/rmp/abstract/10.1103/RevModPhys.77.137"
    calls = []

    async def public(url):
        return None

    def handler(request):
        calls.append(request.url.host)
        if request.url.host == "api.openalex.org":
            assert str(request.url).endswith(f"/works/https://doi.org/{doi}")
            return httpx.Response(200, json={"doi": doi, "title": title, "id": "https://openalex.org/W1",
                "abstract_inverted_index": {word: [index] for index, word in enumerate(abstract.split())}}) \
                if openalex_available else httpx.Response(429)
        if request.url.host == "doi.org":
            return httpx.Response(302, headers={"location": published})
        return httpx.Response(200, headers={"content-type": "text/html"}, text=(
            f'<meta name="citation_title" content="{title}"><meta name="citation_doi" content="{doi}">'
            f'<div id="abstract-section-content"><p>{abstract}</p></div>'))

    monkeypatch.setattr(reference_web, "assert_public_http_url", public)
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        [item] = await reference_web.aps_abstracts([{"title": title, "doi": doi}], client=http)
    assert item["abstract"] == abstract
    assert item["abstract_source"] == ("openalex" if openalex_available else "aps")
    assert calls == (["api.openalex.org"] if openalex_available else ["api.openalex.org", "doi.org", "journals.aps.org"])


@pytest.mark.asyncio
async def test_semantic_scholar_title_match_is_the_last_resort_and_its_doi_is_followed():
    calls = []
    alexnet = {"title": "ImageNet classification with deep convolutional neural networks", "authors": "A. Krizhevsky", "year": "2012"}
    book = {"title": "Robotics: Modelling, planning and control", "authors": "B. Siciliano", "year": "2009"}
    s2_match = {alexnet["title"]: {"title": alexnet["title"], "year": 2012, "abstract": None, "authors": [{"name": "A. Krizhevsky"}],
                                   "externalIds": {"DOI": "10.1145/3065386"}},
                book["title"]: {"title": book["title"], "year": 2009, "authors": [{"name": "B. Siciliano"}],
                                "externalIds": {"DOI": "10.5860/CHOICE.46-6226"}}}
    async with world(calls, s2_match=s2_match, openalex={"10.1145/3065386": {
            "id": "W9", "abstract_inverted_index": {w: [i] for i, w in enumerate(text("AlexNet").split())}}}) as http:
        items = await references.with_abstracts([alexnet, book], client=http)
    assert items[0]["abstract_source"] == "openalex" and items[0]["doi"] == "10.1145/3065386" and items[0]["doi_source"] == "semanticscholar"
    assert "doi" not in items[1]  # a Choice review is filed under the book's title and authors


@pytest.mark.asyncio
async def test_online_publisher_abstract_is_verbatim_verified_and_deduplicated(monkeypatch):
    source = "This is the original publisher abstract with its specific numerical result of 17."
    published = "https://link.springer.com/article/10.5555/publisher"
    calls = []
    checked = []

    async def public(url):
        checked.append(url)

    def handler(request):
        calls.append(request.url.host)
        if request.url.host == "api.crossref.org":
            return httpx.Response(200, json={"message": {"DOI": "10.5555/publisher", "title": ["Mechanical design"],
                                  "issued": {"date-parts": [[2025]]}, "author": [{"family": "Smith"}]}})
        if request.url.host == "doi.org":
            return httpx.Response(302, headers={"location": published})
        return httpx.Response(200, headers={"content-type": "text/html"}, text=(
            '<meta name="citation_title" content="Mechanical design">'
            '<meta name="citation_doi" content="10.5555/publisher">'
            f'<section id="Abs1"><h2>Abstract</h2><p>{source}</p></section>'))

    completions = []

    async def complete(system, prompt):
        completions.append(json.loads(prompt))
        return {"text": json.dumps({"matches": {"0": 0}, "abstract": "Invented model text", "url": "https://other.example"})}

    monkeypatch.setattr(reference_web, "assert_public_http_url", public)
    citation = {"label": "[1]", "doi": "10.5555/publisher", "abstract_retry_at": int(time.time()) + 120}
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        rows = await reference_web.fill([citation, {**citation, "label": "[2]"}], complete, client=http)
    assert [row["label"] for row in rows] == ["[1]", "[2]"]
    assert all(row["abstract"] == source and row["abstract_url"] == published and row["abstract_source"] == "web"
               and "abstract_retry_at" not in row for row in rows)
    assert calls == ["api.crossref.org", "doi.org", "link.springer.com"]
    assert completions == []
    assert checked == ["https://doi.org/10.5555/publisher", published]


@pytest.mark.asyncio
async def test_online_lookup_ignores_unmatched_candidates_and_respects_negative_cache():
    calls = []

    def handler(request):
        calls.append(request.url.host)
        if request.url.host == "api.crossref.org":
            return httpx.Response(200, json={"message": {"items": [
                {"DOI": "10.1234/unrelated", "title": ["Mechanics of a sample machine"], "abstract": text("Wrong"),
                 "issued": {"date-parts": [[2025]]}, "author": [{"family": "Other"}]}]}})
        return httpx.Response(200, json={"resultList": {"result": []}})

    async def complete(*args):
        pytest.fail("No model call for a mismatched citation")

    printed = {"text": "[1] J. Smith. Mechanics of a sample machine. Journal of Mechanics. 2025."}
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        [missing] = await reference_web.fill([printed], complete, client=http)
        assert "abstract" not in missing and missing["abstract_ai_retry_at"] > time.time()
        assert await reference_web.fill([missing], complete, client=http) == [missing]
    assert calls == ["api.crossref.org", "www.ebi.ac.uk"]


def datapro_hit(title, *, year=2021, doi=None, snippet=None):
    return {"title": title, "authors": ["J Smith", "K Lee"], "journal": None, "year": year, "doi": doi,
            "url": "https://example.org/paper", "snippet": snippet or ("Professional search excerpt words. " * 20)[:500]}


@pytest.mark.asyncio
async def test_professional_search_finds_the_doi_and_free_sources_give_the_full_abstract():
    title = "Magnetic actuation methods in soft robotics"
    calls, queries, completions = [], [], []

    def handler(request):
        calls.append(str(request.url))
        if request.url.path == "/works/10.1002/adfm.202005137":
            return httpx.Response(200, json={"message": {"DOI": "10.1002/adfm.202005137", "title": [title],
                "abstract": text("Full published"), "issued": {"date-parts": [[2021]]}, "author": [{"family": "Smith"}]}})
        if request.url.host == "api.crossref.org":
            return httpx.Response(200, json={"message": {"items": []}})
        return httpx.Response(200, json={"resultList": {"result": []}})

    async def search(query):
        queries.append(query)
        return [datapro_hit("Another magnetic robot", doi="10.1/other"),
                datapro_hit(title, doi="10.1002/adfm.202005137")]

    async def complete(system, prompt):
        completions.append(json.loads(prompt))
        return {"text": json.dumps({"matches": {"0": 0}})}

    printed = {"title": title, "authors": "J. Smith, K. Lee", "year": "2021"}
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        [found] = await reference_web.fill([printed], complete, client=http, search=search)
    assert queries == ["科研学术数据搜索 论文 Magnetic actuation methods in soft robotics smith 2021"]
    assert found["abstract"].startswith("Full published") and found["abstract_source"] == "crossref"
    assert found["abstract_url"] == "https://doi.org/10.1002/adfm.202005137"
    # The model checks the printed citation, never one completed with the search's DOI.
    assert completions[0]["0"]["citation"] == printed and len(completions[0]["0"]["candidates"]) == 1


@pytest.mark.asyncio
async def test_professional_search_excerpt_is_marked_and_mismatches_are_never_sent():
    title = "Magnetic actuation methods in soft robotics"

    def handler(request):
        if request.url.host == "api.crossref.org":
            return httpx.Response(200, json={"message": {"items": []}})
        return httpx.Response(200, json={"resultList": {"result": []}})

    async def search(query):
        return [datapro_hit(title, year=2015), datapro_hit(title + " revisited"), datapro_hit(title)]

    async def complete(system, prompt):
        assert len(json.loads(prompt)["0"]["candidates"]) == 1
        return {"text": json.dumps({"matches": {"0": 0}})}

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        [found] = await reference_web.fill([{"title": title, "year": "2021"}], complete, client=http, search=search)
    assert found["abstract_source"] == "datapro" and found["abstract"].endswith("…")
    assert found["abstract_url"] == "https://example.org/paper"


@pytest.mark.asyncio
async def test_professional_search_waits_for_free_sources_to_answer():
    def handler(request):
        if request.url.host == "api.crossref.org":
            return httpx.Response(503)
        return httpx.Response(200, json={"resultList": {"result": []}})

    async def search(query):
        pytest.fail("Paid search only after the free sources answered")

    async def complete(*args):
        pytest.fail("No candidates to verify")

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        [item] = await reference_web.fill([{"title": "A sample work about robots", "year": "2021"}], complete,
                                          client=http, search=search)
    assert item["abstract_ai_retry_at"] <= time.time() + reference_web.RETRY_SOON


@pytest.mark.asyncio
async def test_printed_reference_old_negative_cache_gets_strictly_matched_abstract_and_persists(lib, monkeypatch):
    from open_webui.utils.library import model_gateway

    printed = {"text": "A. Smith, A survey of mechanized systems. 2020. doi:10.1234/survey",
               "number": 1, "label": "[1]", "page_index": 0}
    calls = []
    old_retry = int(time.time()) + references.RETRY_LATER[-1]

    def handler(request):
        return httpx.Response(200, json={"message": {"DOI": "10.1234/survey", "title": ["A survey of mechanized systems"],
                              "abstract": text("Online"), "author": [{"family": "Smith"}]}})

    async def verify(model, system, prompt):
        calls.append(json.loads(prompt))
        return {"text": '{"matches":{"0":0}}'}

    def gateway(request, user, **options):
        assert str(user.id) == "alice" and options["purpose"] == "reference_abstract"
        return verify

    original_fill = reference_web.fill

    async def fill(items, complete, **options):
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            return await original_fill(items, complete, client=client, **options)

    monkeypatch.setattr(reference_web, "fill", fill)
    monkeypatch.setattr(references, "printed_references", lambda *args: (printed,))
    monkeypatch.setattr(model_gateway, "library_model_catalog", lambda *args: {"text-model": {}})
    monkeypatch.setattr(model_gateway, "openwebui_complete", gateway)
    monkeypatch.setattr(library_metadata, "_reference_limiter", references.RateLimiter(3.0))
    async with client(lib) as http:
        paper, _ = await parsed(lib, http)
        base = f"/library/papers/{paper['id']}/references"
        [item] = (await http.get(base)).json()["items"]
        assert item["doi"] == "10.1234/survey" and item["index"] == 0
        with lib.db() as db:
            document = db.get(models.LibraryDocument, paper["document_id"])
            db.add(models.LibraryArtifact(id="printed-cache", user_id="alice", paper_id=paper["id"],
                document_id=document.id, kind="printed_references", source_version=f"{document.sha256}:v1",
                cache_key="legacy-failure", data={"items": [{**item, "abstract_retry_at": old_retry,
                                                             "abstract_ai_retry_at": old_retry}]}, created_at=1))
            db.commit()
        [legacy] = (await http.get(base)).json()["items"]
        assert "abstract_lookup_after" not in legacy
        response = await http.get(base + "/abstracts?indices=0")
        assert response.status_code == 200, response.text
        saved = response.json()["items"][0]
        assert saved["abstract"] == text("Online") and saved["abstract_url"] == "https://doi.org/10.1234/survey"
        assert (await http.get(base)).json()["items"] == [saved]
        assert (await http.get(base + "/abstracts?indices=0")).json()["items"] == [saved]
    assert calls == []


@pytest.mark.asyncio
async def test_reference_professional_search_charges_the_payer_per_answered_query(lib, monkeypatch):
    from decimal import Decimal

    from open_webui.models import credits
    from open_webui.utils import professional_search
    from open_webui.utils.credit import utils as credit_utils

    charges, answers = [], [{"items": [{"title": "x"}], "total": 1}, {"items": [], "total": 0}]
    config = professional_search.ProfessionalSearchConfig(enabled=True, key="secret", price=Decimal("0.075"))
    monkeypatch.setattr(professional_search, "load_professional_search", lambda: config)

    async def query(value, text):
        return answers.pop(0)

    monkeypatch.setattr(professional_search, "query_professional_search", query)
    monkeypatch.setattr(credit_utils, "ensure_sufficient_credit", lambda user_id, **options: None)
    monkeypatch.setattr(credits.Credits, "add_credit_by_user_id_once", lambda form: charges.append(form))
    async with client(lib) as http:
        paper, _ = await parsed(lib, http)
    search = library_metadata._reference_search(lib.user, paper["id"])
    assert await search("found") == [{"title": "x"}]
    assert await search("nothing") == []
    # A new caller reuses the durable answer and settles with the original idempotency key.
    reopened = library_metadata._reference_search(lib.user, paper["id"])
    assert await reopened("found") == [{"title": "x"}]
    assert await reopened("nothing") == []
    charge, replay = charges
    assert (charge.user_id, charge.amount) == ("alice", Decimal("-0.075"))
    assert replay.idempotency_key == charge.idempotency_key
    assert replay.occurred_at == charge.occurred_at
    assert answers == []
    monkeypatch.setattr(professional_search, "load_professional_search", lambda: professional_search.ProfessionalSearchConfig())
    assert library_metadata._reference_search(lib.user, paper["id"]) is None


@pytest.mark.asyncio
@pytest.mark.parametrize("status,payload", [(403, {}), (200, {}), (503, {})])
async def test_incomplete_public_lookup_cannot_trigger_professional_search(status, payload):
    doi = "10.5555/public-template"
    item = {"doi": doi, "title": "Mechanical design and rare cases"}

    def handler(request):
        if request.url.host == "api.openalex.org":
            return httpx.Response(status, json=payload)
        if request.url.host == "api.crossref.org":
            return httpx.Response(404)
        if request.url.host == "api.semanticscholar.org":
            return httpx.Response(200, json=[None])
        if request.url.host == "api.openaire.eu":
            return httpx.Response(200, json={"results": []})
        return httpx.Response(200, json={"resultList": {"result": []}})

    async def unexpected(*args):
        pytest.fail("Incomplete free results must not trigger a paid lookup")

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        [public] = await references.with_abstracts([item], client=http)
        assert references.public_lookup_unavailable(public)
        [unresolved] = await reference_web.fill([public], unexpected, client=http, search=unexpected)
    assert unresolved["abstract_ai_retry_at"] - unresolved["abstract_web_checked_at"] == reference_web.RETRY_SOON


def test_science_reference_25_matches_compound_surname_and_journal_locator():
    row = {"text": "25. G. De Schutter, G. Theraulaz, J. L. Deneubourg, Ann. Math. Artif. Intell. 31, 223 (2001).",
           "authors": "G. De Schutter, G. Theraulaz, J. L. Deneubourg", "venue": "Ann. Math. Artif. Intell."}
    work = {"DOI": "10.1023/a:1016638723526", "title": ["Animal–robots collective intelligence"],
            "type": "journal-article", "author": [{"family": "De Schutter"}],
            "container-title": ["Annals of Mathematics and Artificial Intelligence"],
            "volume": "31", "page": "223-238", "issued": {"date-parts": [[2001, 10]]}}
    assert references.journal_match(row, [work]) == work
    assert references.journal_match(row, [{**work, "author": [{"family": "Schutter"}]}]) is None

@pytest.mark.asyncio
async def test_missing_printed_title_resolves_by_unique_journal_locator_and_stays_saved():
    item = {"number": 27, "page_index": 3, "label": "27.", "authors": "R. Vaughan, N. Sumpter",
            "venue": "Robot. Auton. Syst.", "text": "27. R. Vaughan, N. Sumpter, Robot. Auton. Syst. 31, 109 (2000).",
            "abstract_retry_at": int(time.time()) + 86400, "abstract_checked_at": 42}
    title, doi = "Experiments in automatic flock control", "10.1016/s0921-8890(99)00084-6"
    match = {"type": "journal-article", "page": "109-117", "volume": "31", "issued": {"date-parts": [[2000]]},
             "author": [{"family": "Vaughan"}], "container-title": ["Robotics and Autonomous Systems"], "DOI": doi, "title": [title]}
    wrong = {**match, "DOI": "10.5555/other"}
    assert references.journal_match(item, [match, wrong]) is None
    for field, value in (("page", "110"), ("volume", "3"), ("author", [{"family": "Jones"}]),
                         ("issued", {"date-parts": [[2001]]}), ("container-title", ["Science"])):
        assert references.journal_match(item, [{**wrong, field: value}]) is None
    record = {"pids": [{"scheme": "doi", "value": doi}], "mainTitle": title, "descriptions": ["Abstract " + text("repository")]}
    calls = []
    async with world(calls, crossref_search={item["text"]: [{**wrong, "page": "111"},match]},
                     openaire={doi: [{**record, "mainTitle": "Another paper"}, record]}) as http:
        found, = await references.with_abstracts([item], client=http)
        assert (found["title"], found["doi"], found["abstract_source"]) == (title, doi, "openaire")
        assert found["abstract"] == text("repository")
        persisted, = references.keep_known([item], [found, item])
        count = len(calls)
        assert (await references.with_abstracts([persisted], client=http))[0] == found and len(calls) == count
