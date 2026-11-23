import json
import time
from datetime import date, datetime

import pytest
from fastapi import HTTPException

from open_webui.models import library as models
from open_webui.test.unit.test_library_api import setup  # noqa: F401  (fixture reuse)
from open_webui.test.unit.test_library_groups import act, client, lab, parsed_paper  # noqa: F401  (fixture reuse)
from open_webui.utils.library import group_analysis as analysis
from open_webui.utils.library import groups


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


def test_collaboration_excludes_group_affiliations_and_marks_new_partners():
    def bib(*authors):
        return {"authors": [{"name": name, "affiliation": [place]} for name, place in authors]}
    papers = [paper("o1", "2022-03", bib=bib(("Ada", "Wang Lab, Tsinghua"), ("Bo", "MIT"))),
              paper("o2", "2023-03", role="participated", bib=bib(("Cy", "Stanford"), ("Ada", "Wang Lab, Tsinghua"), ("Bo", "MIT")),
                    members=(1,))]
    result = analysis.collaboration(papers, papers, groups._keyword_terms(["wang lab"]))
    assert [(item["institution"], item["papers"], item["led"], item["participated"]) for item in result["institutions"]] == [
        ("MIT", 2, 1, 1), ("Stanford", 1, 0, 1)]
    assert [(p["period"], p["new_institutions"]) for p in result["periods"]] == [("2022", ["MIT"]), ("2023", ["Stanford"])]
    assert result["recurring_institutions"] == 1 and "Ada" not in json.dumps(result)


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
    current = {"counts": {"led": 3, "participated": 1}, "institutions": ["MIT", "ETH"], "entities": ["a", "trust"]}
    themes = [{"community": "out:0", "label": "Kept"}, {"community": "out:1", "label": "New"}]
    diff = analysis.changes(current, themes, {"out:0": {"a", "b", "c"}, "out:1": {"trust", "x"}}, previous)
    assert [t["community"] for t in diff["new_themes"]] == ["out:1"] and [t["label"] for t in diff["ended_themes"]] == ["Old"]
    assert diff["new_institutions"] == ["ETH"] and diff["led_share"] == {"before": 0.5, "now": 0.75}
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


def model(calls, *, first="valid", fail=None):
    async def complete(model_id, system, prompt, **_):
        calls.append((system, json.loads(prompt)))
        if fail:
            raise fail
        body = json.loads(prompt)
        if "sections" in body:
            value = {"title": "Group report", "summary": "Summary.",
                     "recommendations": [{"text": "Read more.", "evidence": [{"type": "share", "id": "s1"}]},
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
    with lab.db() as db:
        add_share(db, "s1", "2024-01", tags=["hf"], bib={"doi": "10.1145/x.1"})
        add_share(db, "s2", "2024-02", user_id="bob")
        add_share(db, "o1", "2024-05", collection="output", role="led",
                  bib={"authors": [{"name": "External Example", "affiliation": ["MIT"]}], "references": [{"doi": "10.1145/x.1"}]})
        db.add(models.LibraryGroupSetting(group_id="lab", data={"glossary": {"workload": "负荷"}}, updated_at=1))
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
    assert recommendation["evidence"][0]["id"] == "s1"
    assert report["cost"] == pytest.approx(0.01 * len(calls)) and "snapshot" not in report
    assert "read_to_publish" not in report["signals"] and "cited" not in report["signals"]
    assert sections["reading_vs_publishing"]["insufficient_data"] and report["pack_summary"]["total"] == 3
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
            analysis.begin(db, "lab", "bob", selection=analysis.conditions({}), model_id="m1", pack=pack)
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
