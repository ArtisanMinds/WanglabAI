import asyncio
import json

import httpx
import pytest

from open_webui.utils.library import bibliography as bib

DOI = "10.1038/s42256-026-01252-6"


@pytest.mark.parametrize("printed,expected", [
    ("Original Article", "research"), ("Research article", "research"),
    ("REVIEW", "review"), ("Systematic Review", "review"),
    ("B R I E F R E P O R T", "report"), ("Research Report", "report"),
    ("Commentary", "comment"), ("other", "other"), ("journal-article", None),
    ("unknown", None), ("", None), (None, None),
])
def test_article_type_keeps_genre_separate_from_bibliographic_item_type(printed, expected):
    normalized = bib.normalize({"item_type": "journalArticle", "article_type": printed})
    assert normalized["item_type"] == "journalArticle"
    assert normalized.get("article_type") == expected
    assert bib.normalize({"item_type": "report"}) == {"item_type": "report"}


CROSSREF = {"status": "ok", "message-type": "work", "message": {
    "DOI": DOI, "type": "journal-article", "publisher": "Springer Science and Business Media LLC",
    "title": ["Foundation models for autonomous protein design"], "subtitle": [],
    "container-title": ["Nature Machine Intelligence"], "short-container-title": ["Nat Mach Intell"],
    "ISSN": ["2522-5839"], "volume": "8", "issue": "4", "page": "412-425", "language": "en",
    "URL": f"https://doi.org/{DOI}",
    "published-online": {"date-parts": [[2026, 3, 18]]}, "published-print": {"date-parts": [[2026, 4]]},
    "issued": {"date-parts": [[2026, 3, 18]]},
    "abstract": "<jats:title>Abstract</jats:title><jats:p>Protein design &amp; <jats:italic>in silico</jats:italic> "
                "screening.</jats:p>",
    "subject": ["Artificial Intelligence", "Software", "artificial intelligence"],
    "author": [
        {"given": "Mei", "family": "Chen", "sequence": "first", "ORCID": "https://orcid.org/0000-0002-1825-0097",
         "authenticated-orcid": True, "affiliation": [{"name": "Department of Computer Science, Tsinghua University"}]},
        {"given": "Jonathan R.", "family": "Miller", "sequence": "additional",
         "affiliation": [{"name": "Broad Institute"}, {"name": "MIT"}]},
        {"name": "DeepFold Consortium", "sequence": "additional", "affiliation": []},
    ],
    "reference": [
        {"key": "ref1", "DOI": "10.1038/S41586-021-03819-2", "article-title": "Highly accurate protein structure "
         "prediction with AlphaFold", "year": "2021"},
        {"key": "ref2", "unstructured": "Vaswani, A. et al. Attention is all you need. NeurIPS (2017)."},
        {"key": "ref3"},
    ],
}}

ARXIV_ATOM = b"""<?xml version="1.0" encoding="UTF-8"?>
<feed xmlns="http://www.w3.org/2005/Atom" xmlns:arxiv="http://arxiv.org/schemas/atom">
  <entry>
    <id>http://arxiv.org/abs/1706.03762v7</id>
    <published>2017-06-12T17:57:34Z</published>
    <title>Attention Is All
      You Need</title>
    <summary>  The dominant sequence transduction models...  </summary>
    <author><name>Ashish Vaswani</name><arxiv:affiliation>Google Brain</arxiv:affiliation></author>
    <author><name>Noam Shazeer</name></author>
    <category term="cs.CL"/><category term="cs.LG"/>
  </entry>
</feed>"""


def run(coro):
    return asyncio.run(coro)


def client(handler):
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


ARTICLE = {
    "item_type": "journalArticle", "title": "Learning 100% of R&D_tasks with {braces}",
    "authors": [{"given": "Jane Anne", "family": "Smith"}, {"given": "Jean-Pierre", "family": "Dupont"},
                {"given": "Wei", "family": "Zhang"}, {"given": "B.", "family": "Doe"}],
    "venue": "Nature Machine Intelligence", "venue_short": "Nat Mach Intell", "publisher": "Springer Nature",
    "issn": ["2522-5839"], "year": 2026, "month": 3, "day": 18, "volume": "8", "issue": "4", "pages": "412-425",
    "doi": DOI, "keywords": ["AI", "proteins"],
}
CHINESE = {
    "item_type": "journalArticle", "title": "基于深度学习的蛋白质结构预测",
    "authors": ["张三", "李四", "王五", "赵六"], "venue": "计算机学报", "year": 2024, "volume": "47",
    "issue": "3", "pages": "512–530", "doi": "10.11897/SP.J.1016.2024.00512",
}


def test_identifiers_prefer_page_one_doi_and_trim_punctuation():
    page1 = (f"Nature Machine Intelligence | https://doi.org/{DOI.upper()}.\n"
             "as shown before (doi:10.1016/S0140-6736(20)30183-5).\n"
             f"Received: 2 May 2025; Article {DOI};\f References 10.9999/elsewhere 10.9999/elsewhere")
    assert bib.find_identifiers(page1) == {"doi": DOI, "arxiv_id": None}
    assert bib.find_identifiers("see (doi:10.1016/S0140-6736(20)30183-5).")["doi"] == "10.1016/s0140-6736(20)30183-5"
    assert bib.find_identifiers("https://doi.org/10.1000%2Fabc-123],")["doi"] == "10.1000/abc-123"
    assert bib.find_identifiers("{10.1145/3292500.3330701}")["doi"] == "10.1145/3292500.3330701"
    assert bib.find_identifiers("", {"subject": "doi:10.1021/acs.jcim.5b00559"})["doi"] == "10.1021/acs.jcim.5b00559"
    assert bib.find_identifiers("page one\f10.1000/later")["doi"] is None


def test_identifiers_arxiv_new_old_and_doi_forms():
    assert bib.find_identifiers("arXiv:2301.12345v2 [cs.LG] 30 Jan 2023") == {"doi": None, "arxiv_id": "2301.12345v2"}
    assert bib.find_identifiers("Preprint arXiv: hep-th/9901001.")["arxiv_id"] == "hep-th/9901001"
    assert bib.find_identifiers("https://arxiv.org/abs/1706.03762")["arxiv_id"] == "1706.03762"
    found = bib.find_identifiers("https://doi.org/10.48550/arXiv.1706.03762")
    assert found == {"doi": None, "arxiv_id": "1706.03762"}
    assert bib.find_identifiers("Table 2301.12345 shows")["arxiv_id"] is None


def test_metadata_doi_drops_tex_wrappers_and_author_links_are_bounded():
    assert bib.clean_doi(r"\url{https://doi.org/10.1000/ABC}") == "10.1000/abc"
    assert bib.clean_doi(r"$10.1000/ABC$\text{artifact}") == "10.1000/abc"
    author = bib.normalize({"authors": [{"id": "author-stable", "name": "Ada", "email": "ada@example.edu",
                                         "url": "https://example.edu/ada", "orcid": "https://orcid.org/0000-0002-1825-0097",
                                         "affiliation_ids": ["lab"], "markers": ["*"],
                                         "evidence": [{"page_index": 0, "region_id": "author-note", "text": "Corresponding author Ada", "role": "corresponding"}]}]})["authors"][0]
    assert author["id"] == "author-stable" and author["email"] == "ada@example.edu"
    assert author["url"] == "https://example.edu/ada" and author["evidence"][0]["role"] == "corresponding"
    bad = bib.normalize({"url": "javascript:alert(1)", "authors": [{"name": "Ada", "email": "a@b.edu?subject=bad",
                         "url": "javascript:alert(1)", "orcid": "javascript:0000-0002-1825-0097"}]})
    assert bad == {"authors": [{"name": "Ada"}]}


def test_affiliation_references_normalize_to_names_without_losing_links():
    original = {"affiliations": [{"id": "aff-3", "name": "National University of Singapore"}],
                "authors": [{"name": "Zhiqiang Tang", "affiliation": ["aff-3", "National University of Singapore"],
                             "affiliation_ids": ["aff-3"]}]}
    result = bib.normalize(original)
    assert result["authors"][0]["affiliation"] == ["National University of Singapore"]
    assert result["authors"][0]["affiliation_ids"] == ["aff-3"]
    assert bib.normalize(result) == result
    assert original["authors"][0]["affiliation"][0] == "aff-3"


def test_crossref_lookup_maps_nature_machine_intelligence_record():
    seen = {}

    def handler(request):
        seen["url"], seen["agent"] = request.url, request.headers["user-agent"]
        return httpx.Response(200, json=CROSSREF)

    meta = run(bib.crossref_lookup(f"https://doi.org/{DOI}", client=client(handler), mailto="lab@example.edu"))
    assert seen["url"].path == f"/works/{DOI}" and seen["url"].params["mailto"] == "lab@example.edu"
    assert "mailto:lab@example.edu" in seen["agent"]
    assert meta["item_type"] == "journalArticle" and meta["title"] == "Foundation models for autonomous protein design"
    assert (meta["venue"], meta["venue_short"], meta["issn"]) == ("Nature Machine Intelligence", "Nat Mach Intell",
                                                                  ["2522-5839"])
    assert (meta["year"], meta["month"], meta.get("day")) == (2026, 4, None)  # print date wins over online
    assert (meta["volume"], meta["issue"], meta["pages"], meta["doi"]) == ("8", "4", "412-425", DOI)
    assert meta["authors"][0] == {"given": "Mei", "family": "Chen", "name": "Mei Chen", "orcid": "0000-0002-1825-0097",
                                  "affiliation": ["Department of Computer Science, Tsinghua University"]}
    assert meta["authors"][1]["affiliation"] == ["Broad Institute", "MIT"]
    assert meta["authors"][2] == {"name": "DeepFold Consortium"}
    assert meta["abstract"] == "Protein design & in silico screening."
    assert meta["keywords"] == ["Artificial Intelligence", "Software"]
    assert meta["references"] == [
        {"doi": "10.1038/s41586-021-03819-2", "title": "Highly accurate protein structure prediction with AlphaFold",
         "year": 2021},
        {"title": "Vaswani, A. et al. Attention is all you need. NeurIPS (2017)."}]
    assert bib.journal_metrics(meta["issn"], meta["venue"])["impact_factor"] == 29.8


def test_crossref_missing_and_unavailable():
    assert run(bib.crossref_lookup(DOI, client=client(lambda r: httpx.Response(404)))) is None
    assert run(bib.crossref_lookup("not a doi")) is None
    with pytest.raises(ValueError, match="bibliography_unavailable"):
        run(bib.crossref_lookup(DOI, client=client(lambda r: httpx.Response(503))))

    def offline(request):
        raise httpx.ConnectError("offline", request=request)

    with pytest.raises(ValueError, match="bibliography_unavailable"):
        run(bib.crossref_lookup(DOI, client=client(offline)))


def test_arxiv_lookup_maps_atom_entry():
    def handler(request):
        assert request.url.host == "export.arxiv.org" and request.url.params["id_list"] == "1706.03762"
        return httpx.Response(200, content=ARXIV_ATOM)

    meta = run(bib.arxiv_lookup("arXiv:1706.03762", client=client(handler)))
    assert meta["item_type"] == "preprint" and meta["title"] == "Attention Is All You Need"
    assert meta["authors"][0] == {"given": "Ashish", "family": "Vaswani", "name": "Ashish Vaswani",
                                  "affiliation": ["Google Brain"]}
    assert (meta["year"], meta["month"], meta["day"]) == (2017, 6, 12)
    assert meta["doi"] == "10.48550/arxiv.1706.03762" and meta["keywords"] == ["cs.CL", "cs.LG"]
    empty = b'<feed xmlns="http://www.w3.org/2005/Atom"></feed>'
    assert run(bib.arxiv_lookup("1706.03762", client=client(lambda r: httpx.Response(200, content=empty)))) is None


def test_normalize_bounds_and_drops_unknown_keys():
    meta = bib.normalize({
        "title": "  A " + "x" * 2000, "year": 3000, "month": "13", "day": "7", "unknown": "drop",
        "item_type": "blogPost", "doi": "https://doi.org/10.1000/ABC.", "issn": "25225839 2522-5839",
        "authors": [{"family": "李", "given": "雷", "orcid": "https://orcid.org/0000-0001-2345-678x"}, 5, {}],
        "keywords": "a; b; A", "references": [{"doi": f"10.1000/{i}"} for i in range(600)],
        "volume": 12, "abstract": None, "isbn": "978-3-16-148410-0",
    })
    assert len(meta["title"]) == 1000 and "unknown" not in meta and "year" not in meta and "month" not in meta
    assert meta["day"] == 7 and meta["item_type"] == "other" and meta["doi"] == "10.1000/abc"
    assert meta["issn"] == ["2522-5839"] and meta["volume"] == "12" and meta["isbn"] == "9783161484100"
    assert meta["authors"] == [{"family": "李", "given": "雷", "name": "李雷", "orcid": "0000-0001-2345-678X"}]
    assert meta["keywords"] == ["a", "b"] and len(meta["references"]) == 500
    assert bib.normalize(None) == {} and bib.normalize({"year": True, "authors": "x" * 5}) == {
        "authors": [{"name": "xxxxx"}]}


def test_exports_english_journal_article():
    bibtex = bib.to_bibtex("ignored", ARTICLE)
    assert bibtex.startswith("@article{smith2026learning,\n")
    assert "  author = {Smith, Jane Anne and Dupont, Jean-Pierre and Zhang, Wei and Doe, B.}," in bibtex
    assert r"  title = {Learning 100\% of R\&D\_tasks with \{braces\}}," in bibtex
    assert "  month = mar,\n" in bibtex and "  pages = {412--425}," in bibtex and f"  doi = {{{DOI}}}," in bibtex

    ris = bib.to_ris("ignored", ARTICLE, key="k1")
    assert ris.startswith("TY  - JOUR\r\nID  - k1\r\nAU  - Smith, Jane Anne\r\n") and ris.endswith("ER  - \r\n")
    assert "DA  - 2026/03/18/\r\n" in ris and "SP  - 412\r\nEP  - 425\r\n" in ris and "KW  - proteins\r\n" in ris

    csl = bib.to_csl_json("ignored", ARTICLE)
    assert csl["type"] == "article-journal" and csl["issued"] == {"date-parts": [[2026, 3, 18]]}
    assert csl["author"][1] == {"family": "Dupont", "given": "Jean-Pierre"} and csl["DOI"] == DOI

    assert bib.format_gbt7714("ignored", ARTICLE) == (
        "SMITH J A, DUPONT J P, ZHANG W, et al. Learning 100% of R&D_tasks with {braces}[J]. "
        f"Nature Machine Intelligence, 2026, 8(4): 412-425. DOI:{DOI}.")
    assert bib.format_apa("ignored", ARTICLE) == (
        "Smith, J. A., Dupont, J.-P., Zhang, W., & Doe, B. (2026). Learning 100% of R&D_tasks with {braces}. "
        f"Nature Machine Intelligence, 8(4), 412–425. https://doi.org/{DOI}")


def test_legacy_item_types_and_months_are_canonical_in_citations():
    record = {**ARTICLE, "item_type": "journal_article", "month": "September"}
    assert bib.to_csl_json("ignored", record)["type"] == "article-journal"
    assert bib.to_csl_json("ignored", record)["issued"] == {"date-parts": [[2026, 9, 18]]}
    assert "  month = sep,\n" in bib.to_bibtex("ignored", record)
    assert bib.normalize({"item_type": "CONFERENCE-PAPER", "month": " Sept. "}) == {
        "item_type": "conferencePaper", "month": 9}
    assert bib.normalize({"item_type": " Book Section ", "month": "09"}) == {
        "item_type": "bookSection", "month": 9}
    assert bib.normalize({"month": "fall"}) == bib.normalize({"month": True}) == {}


def test_exports_chinese_author_paper():
    bibtex = bib.to_bibtex("", CHINESE)
    assert "  author = {{张三} and {李四} and {王五} and {赵六}}," in bibtex
    assert bibtex.split("{", 1)[1].split(",", 1)[0].startswith("anon2024")
    assert "AU  - 张三\r\nAU  - 李四\r\n" in bib.to_ris("", CHINESE) and "DA  - 2024///\r\n" in bib.to_ris("", CHINESE)
    assert bib.to_csl_json("", CHINESE)["author"][0] == {"literal": "张三"}
    assert bib.format_gbt7714("", CHINESE) == ("张三, 李四, 王五, 等. 基于深度学习的蛋白质结构预测[J]. 计算机学报, "
                                               "2024, 47(3): 512-530. DOI:10.11897/sp.j.1016.2024.00512.")
    assert bib.format_apa("", CHINESE) == ("张三, 李四, 王五, & 赵六. (2024). 基于深度学习的蛋白质结构预测. 计算机学报, "
                                           "47(3), 512–530. https://doi.org/10.11897/sp.j.1016.2024.00512")
    split = {**CHINESE, "authors": [{"family": "张", "given": "三"}]}
    assert bib.format_gbt7714("", split).startswith("张三. ") and bib.format_apa("", split).startswith("张三. (2024).")


def test_other_item_types_and_title_fallback():
    preprint = {"item_type": "preprint", "authors": ["OpenAI"], "venue": "arXiv", "year": 2023,
                "arxiv_id": "2303.08774", "url": "https://arxiv.org/abs/2303.08774"}
    assert bib.format_gbt7714("GPT-4 Technical Report", preprint) == (
        "OpenAI. GPT-4 Technical Report[EB/OL]. arXiv:2303.08774, 2023. https://arxiv.org/abs/2303.08774.")
    assert bib.to_bibtex("GPT-4 Technical Report", preprint).startswith("@misc{openai2023gpt,")
    assert bib.to_csl_json("GPT-4 Technical Report", preprint)["number"] == "arXiv:2303.08774"
    paper = {"item_type": "conferencePaper", "authors": [{"given": "A", "family": "Lee"}], "venue": "Proc. CVPR",
             "publisher": "IEEE", "year": 2024, "pages": "1-10"}
    assert bib.format_gbt7714("Seeing", paper) == "LEE A. Seeing[C]//Proc. CVPR. IEEE, 2024: 1-10."
    assert bib.format_apa("Seeing", paper) == "Lee, A. (2024). Seeing. In Proc. CVPR (pp. 1–10). IEEE."


def test_export_formats_and_unique_keys():
    papers = [("", ARTICLE), ("", ARTICLE), ("", CHINESE)]
    text, mime, ext = bib.export(papers, "bibtex")
    assert (mime, ext) == ("application/x-bibtex", "bib")
    assert "@article{smith2026learning," in text and "@article{smith2026learningb," in text
    text, mime, ext = bib.export(papers, "csljson")
    assert ext == "json" and len({item["id"] for item in json.loads(text)}) == 3
    assert bib.export(papers, "ris")[0].count("ER  - ") == 3
    text, _, ext = bib.export(papers, "gbt7714")
    assert ext == "txt" and text.splitlines()[2].startswith("[3] 张三")
    assert bib.export(papers, "apa")[0].splitlines()[0].startswith("Smith, J. A.")
    with pytest.raises(ValueError, match="unsupported_citation_format"):
        bib.export(papers, "docx")


def test_journal_metrics_lookup():
    nmi = bib.journal_metrics(["25225839"], "Nature Machine Intelligence")
    assert nmi == {"journal": "Nature Machine Intelligence", "impact_factor": 29.8, "jcr_quartile": "Q1",
                   "cas_quartile": "1区", "cas_year": 2025, "year": 2026}
    assert bib.journal_metrics("1474-1776", None)["cas_quartile"] == "1区"
    by_name = bib.journal_metrics([], "IEEE Transactions on Pattern Analysis & Machine Intelligence")
    assert by_name["impact_factor"] == 20.4
    assert bib.journal_metrics([], None, "Nat Mach Intell")["journal"] == "Nature Machine Intelligence"
    assert bib.journal_metrics(["0000-0000"], "Journal of Imaginary Results") is None
    ral = bib.journal_metrics("23773766")
    assert ral == bib.journal_metrics([], "IEEE Robotics and Automation Letters")
    assert (ral["impact_factor"], ral["jcr_quartile"], ral["cas_quartile"]) == (5.3, "Q2", "2区")
    no_cas = bib.journal_metrics([], "IEEE Access")
    assert no_cas["jcr_quartile"] == "Q2" and no_cas["cas_quartile"] is no_cas["cas_year"] is None


def test_title_search_prefers_the_published_record_and_openalex_gives_citation_counts():
    title = "Foundation models for autonomous protein design"
    preprint = {**CROSSREF["message"], "DOI": "10.48550/arxiv.2601.00001", "type": "posted-content"}
    other = {**CROSSREF["message"], "DOI": "10.1000/other", "title": ["Protein design with reinforcement learning"]}

    def crossref(request):
        assert request.url.params["query.bibliographic"] in {title, "An unrelated manuscript title"}
        return httpx.Response(200, json={"message": {"items": [other, preprint, CROSSREF["message"]]}})

    found = run(bib.crossref_search(title, client=client(crossref)))
    assert found["doi"] == DOI and found["item_type"] == "journalArticle"
    assert run(bib.crossref_search("An unrelated manuscript title", client=client(crossref))) is None

    work = {"title": title, "doi": f"https://doi.org/{DOI}", "type": "article", "publication_year": 2026,
            "publication_date": "2026-04-02", "cited_by_count": 37, "referenced_works_count": 61, "language": "en",
            "primary_location": {"source": {"display_name": "Nature Machine Intelligence", "issn": ["2522-5839"],
                                            "type": "journal"}},
            "biblio": {"volume": "8", "issue": "4", "first_page": "412", "last_page": "425"},
            "abstract_inverted_index": {"design": [1], "Protein": [0]}}
    seen = []

    def openalex(request):
        seen.append(request.url.path)
        return httpx.Response(200, json=work if "doi:" in request.url.path else {"results": [work]})

    record, counts = run(bib.openalex_lookup(DOI, client=client(openalex)))
    assert seen == [f"/works/doi:{DOI}"] and counts == {"cited_by_count": 37, "references_count": 61}
    assert (record["venue"], record["volume"], record["pages"], record["month"]) == (
        "Nature Machine Intelligence", "8", "412-425", 4)
    assert record["abstract"] == "Protein design" and record["doi"] == DOI
    assert run(bib.openalex_lookup(None, title, client=client(openalex)))[1]["cited_by_count"] == 37
    assert run(bib.openalex_lookup(None, "Another title entirely", client=client(openalex))) == (None, {})
    assert run(bib.openalex_lookup(DOI, client=client(lambda r: httpx.Response(404)))) == (None, {})


def test_one_paper_citation_in_every_format():
    texts = bib.citations(ARTICLE["title"], ARTICLE)
    assert set(texts) == {"bibtex", "ris", "csljson", "gbt7714", "apa"}
    assert texts["gbt7714"].startswith("SMITH J A") and texts["bibtex"].startswith("@article{")
    assert texts["apa"].startswith("Smith, J. A.") and json.loads(texts["csljson"])[0]["DOI"] == DOI
