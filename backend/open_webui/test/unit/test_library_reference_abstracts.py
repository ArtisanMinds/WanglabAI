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
from open_webui.utils.library import references, wechat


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
          openalex_search=None, crossref_search=None, s2_match=None):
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

    async def fill(items):
        asked.append(items)
        now = int(time.time())
        return [{**item, "abstract_checked_at": now, **({"abstract": "Free result", "abstract_source": "crossref"}
                 if item.get("number") == 1 else {"abstract_retry_at": now + 3600, "abstract_attempts": 1})} for item in items]

    monkeypatch.setattr(references, "with_abstracts", fill)
    monkeypatch.setattr(library_metadata, "_reference_limiter", wechat.RateLimiter(3.0))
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
async def test_slow_hover_lookup_answers_with_a_poll_and_still_saves(lib, monkeypatch):
    release = references.asyncio.Event()

    async def fill(items):
        await release.wait()
        return [{**item, "abstract": "Late result", "abstract_source": "pubmed", "abstract_checked_at": int(time.time())} for item in items]

    monkeypatch.setattr(references, "with_abstracts", fill)
    monkeypatch.setattr(library_metadata, "REFERENCE_WAIT", 0.01)
    monkeypatch.setattr(library_metadata, "_reference_limiter", wechat.RateLimiter(3.0))
    async with client(lib) as http:
        paper, _ = await parsed(lib, http)
        with lib.db() as db:
            document = db.get(models.LibraryDocument, paper["document_id"])
            db.add(models.LibraryArtifact(id="slow-references", user_id="alice", paper_id=paper["id"], document_id=document.id,
                kind="references", source_version=f"{document.sha256}:v1", cache_key="slow-public",
                data={"items": [{"label": "[1]", "number": 1, "title": "First"}]}, created_at=1))
            db.commit()
        body = (await http.get(f"/library/papers/{paper['id']}/references/abstracts?indices=0")).json()
        assert body["retry_after"] == 2 and "abstract" not in body["items"][0]
        task = library_metadata._reference_fills[f"alice:{paper['id']}"]
        release.set()
        await task
        body = (await http.get(f"/library/papers/{paper['id']}/references/abstracts?indices=0")).json()
    assert body["items"][0]["abstract"] == "Late result" and "retry_after" not in body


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
