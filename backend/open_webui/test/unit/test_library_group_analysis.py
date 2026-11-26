import json
import time
from datetime import date, datetime
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException

from open_webui.models import library as models
from open_webui.test.unit.test_library_api import setup  # noqa: F401  (fixture reuse)
from open_webui.test.unit.test_library_groups import act, client, lab, parsed_paper  # noqa: F401  (fixture reuse)
from open_webui.utils.library import group_analysis as analysis
from open_webui.utils.library import groups, model_gateway


def at(month):
    return int(datetime.fromisoformat(f"{month}-15T12:00:00+08:00").timestamp())


def paper(identity, when, *entities, output=True, role="led", sharer="alice", bib=None, members=(0,), references=()):
    return {"id": identity, "title": f"Paper {identity}", "output": output, "at": at(when if len(when) > 4 else f"{when}-01"),
            "sharer": sharer, "role": role if output else None, "when": when, "bib": bib or {},
            "members": [mark for mark in groups.author_marks(bib or {}) if mark["index"] in members],
            "entities": set(entities), "terms": set(entities), "references": list(references)}


def graph(*papers):
    """Each paper's entities share one passage, so a paper is one theme unless papers overlap."""
    return {"passages": {(p["id"], "s"): set(p["entities"]) for p in papers}, "relations": []}


def statuses(result):
    return [(t["kind"], t["from"], t["to"]) for t in result["transitions"]]


def test_trajectory_detects_continuing_emerging_fading_and_split():
    papers = [paper("p1", "2022-03", "a1", "a2", "a3"), paper("p2", "2022-06", "c1", "c2"),
              paper("p3", "2023-02", "a1", "a2", "a4"), paper("p4", "2023-09", "b1", "b2"),
              paper("p5", "2024-01", "a1", "a2"), paper("p6", "2024-04", "a4", "x1")]
    result = analysis.trajectory(papers, graph(*papers))
    themes = {p["period"]: {t["community"]: set(t["entities"]) for t in p["themes"]} for p in result["periods"]}
    ident = {period: {frozenset(names): key for key, names in found.items()} for period, found in themes.items()}
    a22, c22 = ident["2022"][frozenset({"a1", "a2", "a3"})], ident["2022"][frozenset({"c1", "c2"})]
    a23, b23 = ident["2023"][frozenset({"a1", "a2", "a4"})], ident["2023"][frozenset({"b1", "b2"})]
    a24, x24 = ident["2024"][frozenset({"a1", "a2"})], ident["2024"][frozenset({"a4", "x1"})]
    found = statuses(result)
    assert ("continuing", [a22], [a23]) in found and ("emerging", [], [b23]) in found and ("fading", [c22], []) in found
    split = next(t for t in result["transitions"] if t["kind"] == "split")
    assert split["from"] == [a23] and set(split["to"]) == {a24, x24} and sorted(split["jaccard"]) == [0.25, 0.67]
    assert ("fading", [b23], []) in found
    assert {t["community"]: t.get("status") for p in result["periods"][1:] for t in p["themes"]} == {
        a23: "continuing", b23: "emerging", a24: "split", x24: "split"}


def test_trajectory_merges_and_reads_busy_years_in_halves():
    papers = [paper("m", "2022-02", "m1", "m2"), paper("n", "2022-05", "n1", "n2"),
              paper("mn", "2023-02", "m1", "m2", "n1", "n2")]
    merged = next(t for t in analysis.trajectory(papers, graph(*papers))["transitions"] if t["kind"] == "merged")
    assert len(merged["from"]) == 2 and merged["jaccard"] == [0.5, 0.5]
    busy = [paper(f"b{i}", f"2025-{i + 1:02d}", f"e{i}", f"f{i}") for i in range(9)]
    assert [label for label, _ in analysis.periods(busy)] == ["2025-H1", "2025-H2"]
    assert [label for label, _ in analysis.periods(busy[:7])] == ["2025"]


def test_led_vs_participated_finds_collaboration_that_became_our_direction():
    papers = [paper("p", "2022-03", "eye tracking", "workload", role="participated"),
              paper("l", "2023-05", "eye tracking", "fatigue", role="led"),
              paper("x", "2023-05", "takeover", role="led"), paper("y", "2024-01", "takeover", role="participated")]
    result = analysis.led_vs_participated(papers, papers, graph(*papers), 0)
    pair, = result["participated_to_led"]
    assert pair["from"]["share_id"] == "p" and pair["to"]["share_id"] == "l" and pair["lag_months"] == 14
    assert pair["entities"] == ["eye tracking"]
    assert [item["entities"] for item in result["led_to_participated"]] == [["takeover"]]
    assert {item["entity"] for item in result["led_only"]} == {"fatigue"}
    assert {item["entity"] for item in result["both"]} == {"eye tracking", "takeover"}
    # Only target papers inside the window count.
    assert analysis.led_vs_participated(papers, papers, graph(*papers), at("2023-12"))["participated_to_led"] == []


def test_reading_vs_publishing_compares_available_graphs_without_dates_or_citations():
    shared = [paper("s1", "2022-01", "workload", "nasa tlx", output=False, bib={"doi": "10.1145/ABC.1"}),
              paper("s2", "2022-02", "trust", output=False, bib={"title": "Trust in Automation: A Review"}),
              paper("s3", "2024-06", "fatigue", output=False)]
    outputs = [paper("o1", "2023-04", "workload", "fatigue", references=[{"doi": "https://doi.org/10.1145/abc.1"},
                                                                          {"title": "trust in automation a review"}])]
    result = analysis.reading_vs_publishing(shared, outputs, graph(*shared, *outputs))
    assert result["shared_graph_papers"] == 3 and result["output_graph_papers"] == 1
    assert {row["entity"]: row["share_ids"] for row in result["shared_entities"]} == {
        "fatigue": ["s3", "o1"], "nasa tlx": ["s1"], "trust": ["s2"], "workload": ["s1", "o1"]}
    assert "cited" not in result and "read_to_publish" not in result
    assert result["opportunities"] == [] and result["bridges"]


def test_collaboration_excludes_group_leads_primary_affiliations_and_marks_new_partners():
    def bib(*authors):
        return {"authors": [{"name": name, "affiliation": [place]} for name, place in authors]}
    papers = [paper("o1", "2022-03", bib=bib(("Ada", "Wang Lab, Tsinghua"), ("Bo", "MIT"))),
              paper("o2", "2023-03", role="participated", bib=bib(("Cy", "Stanford"), ("Ada", "Wang Lab, Tsinghua"), ("Bo", "MIT")),
                    members=(1,))]
    result = analysis.collaboration(papers, papers, groups._keyword_terms(["wang lab"]))
    assert [(item["institution"], item["papers"], item["led"], item["participated"]) for item in result["institutions"]] == [
        ("MIT", 2, 1, 1), ("Stanford", 1, 0, 1), ("Wang Lab, Tsinghua", 1, 0, 1)]
    assert [(p["period"], p["new_institutions"]) for p in result["periods"]] == [
        ("2022", ["MIT"]), ("2023", ["Stanford", "Wang Lab, Tsinghua"])]
    assert result["recurring_institutions"] == 1 and "Ada" not in json.dumps(result)


def test_collaboration_counts_evidenced_author_variants_once():
    affiliation = ["Massachusetts Institute of Technology"]
    papers = [paper("a", "2022-02", bib={"authors": [{"name": "Ada"}, {"name": "Lin Yue", "affiliation": affiliation}]}),
              paper("b", "2023-02", bib={"authors": [{"name": "Ada"}, {"name": "Yue Lin", "affiliation": affiliation}]})]
    result = analysis.collaboration(papers, papers, [])
    assert [(author["name"], author["papers"], author["share_ids"]) for author in result["authors"]] == [
        ("Lin Yue", 2, ["a", "b"])]


def test_progress_compares_earlier_and_recent_years(monkeypatch):
    monkeypatch.setattr(analysis.metadata, "with_metrics", lambda bib: {**bib, "metrics": bib["m"]} if "m" in bib else bib)
    q1 = {"m": {"impact_factor": 8.0, "jcr_quartile": "Q1", "cas_quartile": "1区"}}
    papers = [paper("a", "2021-03", role="participated", bib={"item_type": "conferencePaper"}),
              paper("b", "2021-09", role="participated", bib={"m": {"impact_factor": 2.0, "jcr_quartile": "Q3"}}),
              paper("c", "2023-02", bib=q1), paper("d", "2023-06", bib={"m": {"impact_factor": 4.0, "jcr_quartile": "Q2"}})]
    partners = {"by_year": [{"year": "2021", "institutions": 1, "new_institutions": 1},
                            {"year": "2023", "institutions": 3, "new_institutions": 2}]}
    result = analysis.progress(papers, partners)
    years = {row["year"]: row for row in result["years"]}
    assert list(years) == ["2021", "2022", "2023"] and years["2022"]["papers"] == 0
    assert (years["2023"]["led"], years["2023"]["jcr_q1"], years["2023"]["cas_1"], years["2023"]["median_impact_factor"]) == (2, 1, 1, 6.0)
    assert years["2023"]["share_ids"] == ["c", "d"] and years["2023"]["new_institutions"] == 2
    assert years["2021"]["types"] == {"conferencePaper": 1, "other": 1}
    assert result["earlier"] == {"years": "2021–2021", "papers_per_year": 2.0, "led_share": 0.0, "jcr_q1_share": 0.0,
                                 "median_impact_factor": 2.0}
    assert result["recent"] == {"years": "2022–2023", "papers_per_year": 1.0, "led_share": 1.0, "jcr_q1_share": 0.5,
                                "median_impact_factor": 6.0}


def test_citations_track_reference_age_foundations_and_lineage():
    base = {"doi": "10.1000/base", "title": "A foundational study of operator workload", "year": 2015}
    outputs = [paper("o1", "2020-04", "workload", bib={"doi": "10.1000/o1"},
                     references=[base, {"title": "Older survey of supervisory control systems", "year": 2000}]),
               paper("o2", "2023-05", "workload", "fatigue", bib={"doi": "10.1000/o2"},
                     references=[{"title": base["title"]}, {"doi": "https://doi.org/10.1000/O1"},
                                 {"title": "Recent large models for driver monitoring", "year": 2022}])]
    shared = [paper("s1", "2024-01", output=False, bib={"doi": "10.1000/base"})]
    result = analysis.citations(outputs, outputs, shared)
    assert result["coverage"] == {"papers": 2, "with_references": 2, "distinct_works": 4}
    foundation, = result["foundations"]
    assert (foundation["work"], foundation["papers"], foundation["share_ids"], foundation["shared_copy"]) == (
        "doi:10.1000/base", 2, ["o1", "o2"], "s1")
    first, second = result["periods"]
    assert (first["period"], first["median_age"], first["recent_share"]) == ("2020", 12.5, 0.0)
    # o1 is dated by its publication year when cited: ages 8, 3 and 1.
    assert (second["median_age"], second["recent_share"], second["own_citations"]) == (3, 0.67, 1)
    assert [item["work"] for item in second["new_works"]] == ["doi:10.1000/o1", "title:recent large models for driver monitoring"]
    assert second["new_works"][0]["group_paper"] == "o1"
    link, = result["lineage"]
    assert (link["from"]["share_id"], link["to"]["share_id"], link["lag_months"], link["entities"]) == ("o1", "o2", 37, ["workload"])
    refs = analysis.references(result, {})
    assert refs["work"]["doi:10.1000/base"] == base["title"] and {"o1", "o2", "s1"} <= set(refs["share"])
    # Only citing papers inside the window count; earlier papers still set when a work was first cited.
    later = analysis.citations(outputs[1:], outputs, shared)
    assert later["foundations"] == [] and later["periods"][0]["new_works"][0]["work"] == "doi:10.1000/o1"


def test_member_topics_and_changes_since_previous():
    shared = [paper("s1", "2024-01", "eye tracking", "workload", output=False, sharer="alice"),
              paper("s2", "2024-02", "eye tracking", output=False, sharer="alice"),
              paper("s3", "2024-03", "workload", "trust", output=False, sharer="bob")]
    result = analysis.member_topics(shared, shared, {"out:0": {"workload"}}, {"alice": "Alice", "bob": "Bob"})
    alice = result["members"][0]
    assert (alice["member"], alice["shared"], alice["entities"][0]) == ("alice", 2, "eye tracking")
    assert alice["toward_outputs"] == {"overlap": 0.5, "entities": ["workload"], "communities": ["out:0"]}
    assert [item["entity"] for item in alice["distinctive"]] == ["eye tracking"]
    previous = {"created_at": 1, "snapshot": {"range": {"kind": "all"}, "counts": {"led": 1, "participated": 1},
                "themes": [{"label": "Old", "entities": ["radar", "sonar"]}, {"label": "Kept", "entities": ["a", "b"]}],
                "institutions": ["MIT"], "entities": ["radar"]}}
    current = {"counts": {"led": 3, "participated": 1}, "institutions": ["MIT", "ETH"], "entities": ["a", "trust"],
               "foundations": [{"work": "doi:10.1/old", "title": "Old"}, {"work": "doi:10.1/new", "title": "New"}]}
    themes = [{"community": "out:0", "label": "Kept"}, {"community": "out:1", "label": "New"}]
    diff = analysis.changes(current, themes, {"out:0": {"a", "b", "c"}, "out:1": {"trust", "x"}}, previous)
    assert [t["community"] for t in diff["new_themes"]] == ["out:1"] and [t["label"] for t in diff["ended_themes"]] == ["Old"]
    assert diff["new_institutions"] == ["ETH"] and diff["led_share"] == {"before": 0.5, "now": 0.75}
    # A report from before the citations section has no foundations to compare with.
    assert diff["new_foundations"] is None
    previous["snapshot"]["foundations"] = [{"work": "doi:10.1/old", "title": "Old"}]
    assert analysis.changes(current, themes, {"out:0": set(), "out:1": set()}, previous)["new_foundations"] == [
        {"work": "doi:10.1/new", "title": "New"}]
    assert analysis.changes(current, themes, {}, None) is None


def test_findings_keep_only_cited_ids_and_signals_stay_bounded():
    refs = analysis.references({"themes": [{"community": "2024:0", "label": "Workload", "entities": ["workload"],
                                            "paper_ids": ["s1"]}], "members": [{"member": "alice", "name": "Alice"}]},
                               {"s1": "Paper one"})
    assert refs["share"] == {"s1": "Paper one"} and refs["community"] == {"2024:0": "Workload"}
    assert refs["member"] == {"alice": "Alice"} and refs["entity"] == {"workload": "workload"}
    kept = analysis.findings([
        {"text": "Cited.", "evidence": [{"type": "share", "id": "s1", "label": "wrong"}, {"type": "share", "id": "ghost"}]},
        {"text": "Invented.", "evidence": [{"type": "entity", "id": "quantum"}]}, {"text": "No evidence."}], refs)
    assert kept == [{"text": "Cited.", "evidence": [{"type": "share", "id": "s1", "label": "Paper one"}]}]
    value = {"items": [{"entity": f"entity {i}" * 5} for i in range(2000)]}
    assert analysis.estimate_tokens(json.dumps(analysis._bound(value, 3000))) <= 3000


def test_window_kinds_use_beijing_days():
    today = date(2026, 5, 31)
    assert analysis.window("all", today=today) == {"kind": "all", "start": None, "end": "2026-05-31"}
    assert analysis.window("3m", today=today)["start"] == "2026-02-28"
    assert analysis.window("year", year=2025, today=today) == {"kind": "year", "start": "2025-01-01", "end": "2025-12-31", "year": 2025}
    with pytest.raises(HTTPException):
        analysis.window("custom", start=date(2026, 2, 1), end=date(2026, 1, 1), today=today)


# ---------------------------------------------------------------- stored reports and the API

def add_share(db, identity, when, *, collection="shared", user_id="alice", group_id="lab", **data):
    stamp = at(when)
    db.add(models.LibraryGroupShare(id=identity, group_id=group_id, user_id=user_id, paper_id=identity, document_id=identity,
                                    sha256=identity, title=f"Paper {identity}", note="", created_at=stamp, updated_at=stamp,
                                    data={**({"collection": "output", "dated_at": stamp, "published": when} if collection == "output" else {}),
                                          **data}))


@pytest.mark.asyncio
async def test_author_filters_and_contribution_counts_share_frozen_byline_evidence(lab):
    from open_webui.models.users import User

    variants = ("Lin Yue", "Yue Lin")
    with lab.db() as db:
        member = db.get(User, "alice")
        member.name = variants[0]
        member.aliases = "林月; Private account note"
        assert dict(groups.group_author_roster(db, "lab"))[member.id] == (variants[0],)
        for identity, name, institution, lead in (
            ("first", variants[0], "Massachusetts Institute of Technology", True),
            ("second", variants[1], "Massachusetts Institute of Technology, Cambridge, Massachusetts, USA", False),
            ("homonym", variants[0], "Stanford University", True),
            ("outside", variants[1], "MIT", True),
            ("revoked", variants[1], "MIT", True),
        ):
            bib = {"authors": [{"name": name, "affiliation": [institution]}]}
            if not lead:
                bib["authors"].insert(0, {"name": "Mica Endsley"})
            add_share(db, identity, "2024-01", collection="output", group_id="other" if identity == "outside" else "lab",
                      role="led" if lead else "participated", bib=bib,
                      member_authors=[] if identity == "homonym" else groups.author_marks(bib)[-1:])
        db.flush()
        db.get(models.LibraryGroupShare, "revoked").revoked_at = at("2024-02")
        db.commit()

    act(lab, "bob")
    async with client(lab) as http:
        shares = "/library/groups/lab/shares"
        response = await http.get(shares, params={"collection": "output", "author": variants[1]})
        assert response.status_code == 200, response.text
        listing = response.json()
        assert {row["id"] for row in listing["items"]} == {"first", "second"}
        assert listing["authors"] == [{"name": variants[0], "count": 3}, {"name": "Mica Endsley", "count": 1}]
        assert (await http.get(shares, params={"author": "林月"})).json()["items"] == []
        assert (await http.get(shares, params={"author": "Private account note"})).json()["items"] == []
        graph = await http.post("/library/graph", json={"group_id": "lab", "collection": "output", "author": variants[1]})
        assert {row["id"] for row in graph.json()["papers"]} == {"first", "second"}
        stats = await http.get("/library/groups/lab/outputs/stats")
        assert [(row["name"], row["led"], row["participated"]) for row in stats.json()["authors"]] == [(variants[0], 1, 1)]
    with lab.db() as db:
        selection = analysis.conditions({"authors": [variants[1]]})
        papers, _ = analysis._rows(db, "lab", selection)
        assert {paper["id"] for paper in papers} == {"first", "second"}
        db.get(models.LibraryGroupShare, "first").revoked_at = at("2024-02")
        db.get(User, "alice").name = "林月"
        db.commit()
        names, _ = groups.group_author_index(db, "lab", "output")
        assert names["林月"] == {"second"}
        assert names["yue lin"] == {"second"}
        assert names["lin yue"] == {"second", "homonym"}


def model(calls, *, first="valid", fail=None):
    async def complete(model_id, system, prompt, **_):
        calls.append((system, json.loads(prompt)))
        if fail:
            raise fail
        body = json.loads(prompt)
        if "sections" in body:
            value = {"title": "Group report", "summary": "Summary.",
                     "strengths": [{"text": "Steady.", "evidence": [{"type": "share", "id": "s1"}]}],
                     "gaps": [{"text": "Invented.", "evidence": [{"type": "work", "id": "doi:elsewhere"}]}],
                     "recommendations": [{"text": "Read more.", "horizon": "near", "evidence": [{"type": "share", "id": "s1"}]},
                                         {"text": "Outside synthesis.", "evidence": [{"type": "share", "id": "elsewhere"}]}]}
        elif first == "broken" and len(calls) == 1:
            return {"text": "not json", "usage": {"total_cost": 0.01, "total_tokens": 5}}
        else:
            shares = list(body["papers"]) or ["s1"]
            value = {"findings": [{"text": f"About {body['section']}.", "evidence": [{"type": "share", "id": shares[0]}]},
                                  {"text": "Made up.", "evidence": [{"type": "share", "id": "elsewhere"}]}]}
            if body["section"] == "collaboration":
                value["findings"].append({"text": "From another section.", "evidence": [{"type": "share", "id": "s1"}]})
        return {"text": json.dumps(value), "usage": {"total_cost": 0.01, "prompt_tokens": 10, "completion_tokens": 5}}
    return lambda *args, **kwargs: complete


@pytest.fixture
def reports(lab, monkeypatch):
    monkeypatch.setattr(analysis, "get_db", lab.db)
    monkeypatch.setattr(analysis, "balance", lambda _user_id: 100.0)
    monkeypatch.setattr(model_gateway, "library_model_catalog", lambda _request, _user: {"m1": {}})
    with lab.db() as db:
        groups.set_main_manager(db, "lab", "alice", "root")
        add_share(db, "s1", "2024-01", tags=["hf"], bib={"doi": "10.1145/x.1"})
        add_share(db, "s2", "2024-02", user_id="bob")
        add_share(db, "o1", "2024-05", collection="output", role="led",
                  bib={"authors": [{"name": "External Example", "affiliation": ["MIT"]}], "references": [{"doi": "10.1145/x.1"}]})
        setting = db.get(models.LibraryGroupSetting, "lab")
        setting.data = {**setting.data, "glossary": {"workload": "负荷"}}
        db.commit()
    return lab


START = {"conditions": {"range": {"kind": "all"}}, "model_id": "m1"}


@pytest.mark.asyncio
async def test_analysis_runs_sections_bills_and_drops_uncited_findings(reports, monkeypatch):
    calls = []
    monkeypatch.setattr(analysis, "openwebui_complete", model(calls))
    async with client(reports) as http:
        act(reports, "alice")
        preview = (await http.post("/library/groups/lab/analyses/preview", json=START)).json()
        assert preview["counts"] == {"total": 3, "outputs": 1, "led": 1, "participated": 0, "shared": 2}
        assert "led_vs_participated" in preview["sections"] and "changes" not in preview["sections"]
        response = await http.post("/library/groups/lab/analyses", json=START)
        assert response.status_code == 200, response.text
        listed = (await http.get("/library/groups/lab/analyses")).json()["items"]
        item, = listed
        assert item["status"] == "done" and item["title"] == "Group report" and "report" not in item
        assert item["created_by_name"] == "Alice" and item["conditions"]["collection"] == "all"
        report = (await http.get(f"/library/groups/lab/analyses/{item['id']}")).json()
    sections = {part["key"]: part for part in report["report"]["sections"]}
    assert [finding["text"] for finding in sections["collaboration"]["findings"]] == ["About collaboration."]
    assert all(f["evidence"][0]["id"] != "elsewhere" for part in sections.values() for f in part.get("findings", []))
    assert report["report"]["changes_since_previous"]["skipped"]
    recommendation, = report["report"]["recommendations"]
    assert recommendation["evidence"][0]["id"] == "s1" and recommendation["horizon"] == "near"
    assert report["cost"] == pytest.approx(0.01 * len(calls)) and "snapshot" not in report
    assert "read_to_publish" not in report["signals"] and "cited" not in report["signals"]
    assert sections["reading_vs_publishing"]["insufficient_data"] and report["pack_summary"]["total"] == 3
    assert [part["key"] for part in report["report"]["sections"]][:3] == ["trajectory", "progress", "citations"]
    assert report["signals"]["citations"]["coverage"]["with_references"] == 1
    assert report["signals"]["progress"]["years"][0]["year"] == "2024"
    assert any(body.get("section") == "citations" and "s1" in body["papers"] for _, body in calls)
    assert report["report"]["position"]["strengths"][0]["evidence"][0]["id"] == "s1"
    assert report["report"]["position"]["gaps"] == []
    with reports.db() as db:
        assert groups.group_settings(db, "lab")["glossary"] == {"workload": "负荷"}
    # The same conditions over another range compare against this report.
    calls.clear()
    async with client(reports) as http:
        await http.post("/library/groups/lab/analyses", json={**START, "conditions": {"range": {"kind": "year", "year": 2024}}})
    assert any(body.get("section") == "changes" for _, body in calls)


@pytest.mark.asyncio
async def test_invalid_json_is_repaired_once(reports, monkeypatch):
    calls = []
    monkeypatch.setattr(analysis, "openwebui_complete", model(calls, first="broken"))
    monkeypatch.setattr(analysis, "SECTION_CONCURRENCY", 1)
    async with client(reports) as http:
        act(reports, "alice")
        await http.post("/library/groups/lab/analyses", json=START)
        item, = (await http.get("/library/groups/lab/analyses")).json()["items"]
    assert item["status"] == "done"
    assert calls[0][1] == calls[1][1] and "not valid JSON" in calls[1][0]


@pytest.mark.asyncio
async def test_insufficient_credit_fails_the_run_like_the_guide(reports, monkeypatch):
    from open_webui.utils.credit.utils import DEFAULT_NO_CREDIT_MESSAGE_ZH

    monkeypatch.setattr(analysis, "openwebui_complete", model([], fail=HTTPException(403, DEFAULT_NO_CREDIT_MESSAGE_ZH)))
    async with client(reports) as http:
        act(reports, "alice")
        await http.post("/library/groups/lab/analyses", json=START)
        item, = (await http.get("/library/groups/lab/analyses")).json()["items"]
    assert (item["status"], item["error"]) == ("failed", "insufficient_credit")


@pytest.mark.asyncio
async def test_budget_confirmation_and_one_running_analysis(reports, monkeypatch):
    from open_webui.utils import model_prices

    monkeypatch.setattr(model_prices, "published_price", lambda _id: {"mode": "tokens", "input": 1000.0, "output": 1000.0})
    monkeypatch.setattr(analysis, "balance", lambda _user_id: 0.5)
    monkeypatch.setattr(analysis, "openwebui_complete", model([]))
    async with client(reports) as http:
        act(reports, "alice")
        refused = await http.post("/library/groups/lab/analyses", json=START)
        assert refused.status_code == 409 and refused.json()["detail"]["code"] == "over_budget"
        assert refused.json()["detail"]["estimate"]["high"] > 0.5
        preview = (await http.post("/library/groups/lab/analyses/preview", json=START)).json()
        assert preview["estimate"]["available"] and preview["balance"] == 0.5
        assert (await http.post("/library/groups/lab/analyses", json={**START, "confirm": True})).status_code == 200
        with reports.db() as db:
            pack = analysis.evidence_pack(db, "alice", "lab", analysis.conditions({}))
            analysis.begin(db, "lab", "bob", selection=analysis.conditions({}), model_id="m1", pack=pack, payer_id="bob")
            db.commit()
        busy = await http.post("/library/groups/lab/analyses", json={**START, "confirm": True})
        assert busy.status_code == 409 and "already running" in busy.json()["detail"]
        assert (await http.post("/library/groups/lab/analyses/preview", json=START)).json()["running"]
    later = int(time.time()) + analysis.STALE_SECONDS + 5
    monkeypatch.setattr(analysis.time, "time", lambda: later)
    with reports.db() as db:
        assert not analysis.running(db, "lab")
        assert analysis.summary(analysis.records(db, "lab")[0])["error"] == "interrupted"


@pytest.mark.asyncio
async def test_members_analysis_debits_the_pi_and_keeps_the_creator(reports, monkeypatch):
    from open_webui.models import credits
    from open_webui.routers import openai
    from open_webui.utils import model_prices
    from open_webui.utils.credit import utils as credit_utils

    monkeypatch.setattr(credits, "get_db", reports.db)
    monkeypatch.setattr(analysis, "balance", lambda uid: float(credits.Credits.get_credit_by_user_id(uid).credit))
    monkeypatch.setattr(model_prices, "published_price", lambda _id: {"mode": "tokens", "input": 1000.0, "output": 1000.0})
    monkeypatch.setattr("open_webui.models.subscriptions.UserSubscriptions.get_subscription_by_user_id", lambda **_: None)
    monkeypatch.setattr(openai.Models, "get_model_by_id", lambda _id: None)
    monkeypatch.setattr(openai, "get_headers_and_cookies", AsyncMock(return_value=({}, {})))
    monkeypatch.setattr(openai, "cleanup_response", AsyncMock())
    with reports.db() as db:
        for table in (credits.Credit, credits.CreditLog):
            table.__table__.create(db.get_bind())
        groups.set_main_manager(db, "lab", "root", "root")
        db.add_all(credits.Credit(id=uid, user_id=uid, credit=amount, created_at=1, updated_at=1)
                   for uid, amount in (("root", Decimal("0.50")), ("alice", Decimal(0))))
        db.commit()

    catalog = {"m1": {"id": "m1", "urlIdx": 0}}
    reports.app.state.MODELS = reports.app.state.OPENAI_MODELS = catalog
    reports.app.state.config = SimpleNamespace(OPENAI_API_CONFIGS={"0": {"api_type": "openai"}},
                                               OPENAI_API_BASE_URLS=["https://gateway.test/v1"],
                                               OPENAI_API_KEYS=["fixture-key"])
    calls = []

    async def upstream(**kwargs):
        payload = json.loads(kwargs["data"])
        content = json.loads(payload["messages"][-1]["content"])
        call_id = f"req-{len(calls) + 1}"
        calls.append(content)
        return SimpleNamespace(status=200, headers={"X-Oneapi-Request-Id": call_id}, json=AsyncMock(return_value={
            "id": call_id, "choices": [{"message": {"content": "{}"}}],
            "usage": {"prompt_tokens": 3, "completion_tokens": 3, "total_tokens": 6}}))

    async def receipt(usage, *, request_id, **_):
        return {**usage, "new_api_billing_source": "new_api", "new_api_request_id": request_id, "new_api_quota": 5000}, None

    monkeypatch.setattr(openai.aiohttp, "ClientSession", lambda **_: SimpleNamespace(request=upstream))
    monkeypatch.setattr(openai, "resolve_new_api_usage", receipt)
    async with client(reports) as http:
        act(reports, "alice")
        preview = (await http.post("/library/groups/lab/analyses/preview", json=START)).json()
        assert preview["paid_by_name"] == "Root" and preview["balance"] is None and preview["over_budget"]
        refused = await http.post("/library/groups/lab/analyses", json=START)
        assert refused.status_code == 409 and refused.json()["detail"]["balance"] is None
        assert not calls
        started = await http.post("/library/groups/lab/analyses", json={**START, "confirm": True})
        assert started.status_code == 200, started.text
        ident = started.json()["id"]
        item, = (await http.get("/library/groups/lab/analyses")).json()["items"]
        assert item["status"] == "done" and item["created_by"] == "alice" and item["paid_by"] == "root", item
        assert len(calls) > 1 and "sections" in calls[-1]
        act(reports, "root", "admin")
        own_preview = (await http.post("/library/groups/lab/analyses/preview", json=START)).json()
        assert own_preview["balance"] == pytest.approx(0.50 - item["cost"])
        assert "paid_by_name" not in own_preview
        with reports.db() as db:
            logs = db.query(credits.CreditLog).all()
            assert len(logs) == len(calls)
            assert {log.user_id for log in logs} == {"root"}
            assert {log.detail["api_params"]["library_job_id"] for log in logs} == {f"group-analysis:{ident}"}
            assert db.query(credits.Credit).filter_by(user_id="alice").one().credit == Decimal(0)
            db.query(credits.Credit).filter_by(user_id="root").one().credit = credit_utils.MINIMUM_CHAT_BALANCE
            db.commit()
        act(reports, "alice")
        assert (await http.post("/library/groups/lab/analyses", json={**START, "confirm": True})).status_code == 200
        failed = (await http.get("/library/groups/lab/analyses")).json()["items"][0]
        assert failed["error"] == "insufficient_credit" and failed["paid_by"] == "root"
        assert len(calls) == len(logs)


@pytest.mark.asyncio
async def test_analysis_model_must_be_available_to_member_and_payer(reports, monkeypatch):
    with reports.db() as db:
        groups.set_main_manager(db, "lab", "root", "root")
        db.commit()
    monkeypatch.setattr(model_gateway, "library_model_catalog", lambda _request, user: {
        "member-only" if user.id == "alice" else "pi-only": {}, "m1": {},
    })
    async with client(reports) as http:
        act(reports, "alice")
        for model_id in ("pi-only", "member-only"):
            form = {**START, "model_id": model_id, "confirm": True}
            assert (await http.post("/library/groups/lab/analyses/preview", json=form)).status_code == 403
            assert (await http.post("/library/groups/lab/analyses", json=form)).status_code == 403
        assert (await http.get("/library/groups/lab/analyses")).json()["items"] == []


@pytest.mark.asyncio
async def test_analysis_requires_pi_and_can_restart_a_legacy_interrupted_run(lab, monkeypatch):
    from open_webui.utils.library.funding import GROUP_PAYER_UNAVAILABLE

    monkeypatch.setattr(analysis, "get_db", lab.db)
    monkeypatch.setattr(analysis, "balance", lambda _user_id: 100.0)
    monkeypatch.setattr(model_gateway, "library_model_catalog", lambda _request, _user: {"m1": {}})
    monkeypatch.setattr(analysis, "openwebui_complete", model([]))
    with lab.db() as db:
        add_share(db, "s1", "2024-01", tags=["hf"])
        analysis._write(db, "lab", lambda _: [{"id": "legacy", "status": "running", "created_at": int(time.time()),
                                               "created_by": "alice"}])
        db.commit()
    async with client(lab) as http:
        act(lab, "alice")
        for path in ("/library/groups/lab/analyses/preview", "/library/groups/lab/analyses"):
            response = await http.post(path, json={**START, "confirm": True})
            assert response.status_code == 409 and response.json()["detail"] == GROUP_PAYER_UNAVAILABLE
        item, = (await http.get("/library/groups/lab/analyses")).json()["items"]
        assert item["id"] == "legacy" and item["status"] == "failed" and item["error"] == "interrupted"
        with lab.db() as db:
            groups.set_main_manager(db, "lab", "root", "root")
            db.commit()
        response = await http.post("/library/groups/lab/analyses", json=START)
        assert response.status_code == 200, response.text
        assert response.json()["paid_by"] == "root"


@pytest.mark.asyncio
async def test_conditions_select_papers_and_skip_sections_that_do_not_apply(reports):
    async with client(reports) as http:
        act(reports, "bob")
        shared = {"conditions": {"collection": "shared", "members": ["alice"], "tags": ["hf"]}, "model_id": "m1"}
        result = (await http.post("/library/groups/lab/analyses/preview", json=shared)).json()
        assert result["counts"]["total"] == 1 and result["sections"] == ["trajectory", "member_topics"]
        led = {"conditions": {"collection": "output", "role": "led"}, "model_id": "m1"}
        result = (await http.post("/library/groups/lab/analyses/preview", json=led)).json()
        assert result["counts"]["outputs"] == 1 and "led_vs_participated" not in result["sections"]
        none = {"conditions": {"range": {"kind": "year", "year": 2020}}, "model_id": "m1"}
        assert (await http.post("/library/groups/lab/analyses", json=none)).status_code == 422
        act(reports, "carol")
        assert (await http.post("/library/groups/lab/analyses/preview", json=START)).status_code == 404
        assert (await http.get("/library/groups/lab/analyses")).status_code == 404


@pytest.mark.asyncio
async def test_reports_are_capped_newest_first_and_deleted_by_author_or_manager(reports, monkeypatch):
    monkeypatch.setattr(analysis, "openwebui_complete", model([]))
    with reports.db() as db:
        analysis._write(db, "lab", lambda items: [*({"id": f"r{i}", "status": "done", "created_at": i,
                                                       "created_by": "alice"} for i in range(40, 0, -1)), *items])
        db.commit()
        stored = analysis.records(db, "lab")
        assert len(stored) == analysis.MAX_REPORTS and stored[0]["id"] == "r40"
    async with client(reports) as http:
        act(reports, "alice")
        await http.post("/library/groups/lab/analyses", json=START)
        newest = (await http.get("/library/groups/lab/analyses")).json()["items"]
        assert len(newest) == analysis.MAX_REPORTS and newest[0]["status"] == "done" and newest[1]["id"] == "r40"
        act(reports, "bob")
        assert (await http.get(f"/library/groups/lab/analyses/{newest[0]['id']}")).status_code == 200
        assert (await http.delete(f"/library/groups/lab/analyses/{newest[0]['id']}")).status_code == 403
        act(reports, "root", "admin")
        assert (await http.delete(f"/library/groups/lab/analyses/{newest[0]['id']}")).status_code == 200
        assert (await http.get(f"/library/groups/lab/analyses/{newest[0]['id']}")).status_code == 404


@pytest.mark.asyncio
async def test_pack_reads_only_published_graphs_and_filters_by_entities(lab):
    async with client(lab) as http:
        act(lab, "alice")
        uploaded = await parsed_paper(lab, http, translated=False)
        with lab.db() as db:
            document = db.get(models.LibraryDocument, uploaded["document_id"])
            db.get(models.LibraryBlock, "b0").text = "Attention shapes workload in control rooms."

            def artifact(identity, entities, created_at):
                db.add(models.LibraryArtifact(id=identity, user_id=document.user_id, paper_id=uploaded["id"],
                    document_id=document.id, kind="graph", cache_key=identity, model_id="m", created_at=created_at,
                    source_version=f"{document.sha256}:{document.parse_version}",
                    data={"user_id": document.user_id, "document_id": document.id, "parse_version": document.parse_version,
                          "entities": entities, "relations": []}))
            artifact("published", [{"id": "a", "label": "Attention", "type": "concept", "block_ids": ["b0"]},
                                   {"id": "w", "label": "Workload", "type": "metric", "block_ids": ["b0"]}], 1)
            db.commit()
        share = (await http.post("/library/groups/lab/shares", json={"paper_id": uploaded["id"]})).json()
        with lab.db() as db:
            artifact("private-later", [{"id": "p", "label": "Private idea", "type": "concept", "block_ids": ["b1"]}], 2)
            db.commit()
    with lab.db() as db:
        pack = analysis.evidence_pack(db, "bob", "lab", analysis.conditions({}))
        chosen = analysis.selected(db, "bob", "lab", analysis.conditions({"entities": ["workload"]}))[0]
        missing = analysis.selected(db, "bob", "lab", analysis.conditions({"entities": ["Private idea"]}))[0]
    text = json.dumps(pack, ensure_ascii=False)
    assert "Private idea" not in text and uploaded["id"] not in text
    assert set(pack["refs"]["entity"]) >= {"Attention", "Workload"} and share["id"] in pack["refs"]["share"]
    assert [p["id"] for p in chosen] == [share["id"]] and missing == []
