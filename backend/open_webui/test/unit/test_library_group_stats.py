from datetime import date, datetime
from types import SimpleNamespace

import pytest

from open_webui.models import library as models
from open_webui.test.unit.test_library_api import setup  # noqa: F401  (fixture reuse)
from open_webui.test.unit.test_library_groups import act, client, lab  # noqa: F401  (fixture reuse)
from open_webui.utils.library import groups


def stamp(value):
    return int(datetime.fromisoformat(value).timestamp())


def test_windows_are_beijing_days_and_calendar_months():
    today = date(2026, 3, 4)
    assert groups.stats_window(today, "7d") == (date(2026, 2, 26), date(2026, 3, 5))
    assert groups.stats_window(today, "30d") == (date(2026, 2, 3), date(2026, 3, 5))
    assert groups.stats_window(date(2026, 1, 1), "last_month") == (date(2025, 12, 1), date(2026, 1, 1))
    assert groups.stats_window(date(2024, 3, 31), "last_month") == (date(2024, 2, 1), date(2024, 3, 1))


def test_last_week_rolls_over_at_beijing_monday_midnight():
    sunday = groups._beijing_day(stamp("2026-01-04T15:59:59+00:00"))
    monday = groups._beijing_day(stamp("2026-01-04T16:00:00+00:00"))
    assert groups.stats_window(sunday, "last_week") == (date(2025, 12, 22), date(2025, 12, 29))
    assert groups.stats_window(monday, "last_week") == (date(2025, 12, 29), date(2026, 1, 5))


def author(name, *affiliations, **marks):
    return {"name": name, "affiliation": list(affiliations), **marks}


@pytest.mark.parametrize(("authors", "expected"), [
    ([author("A", "Dept. of IE, Tsinghua University"), author("B", "MIT")], "led"),
    ([author("A", "MIT"), author("B", "tsinghua  university", co_first=True)], "led"),
    ([author("A", "MIT"), author("B", "MIT"), author("C", "Wang Lab, Tsinghua University", corresponding=True)], "led"),
    ([author("A", "MIT"), author("B", "Tsinghua University, Beijing")], "participated"),
    ([author("A", "MIT"), author("B", "Stanford")], None),
    ([], None),
])
def test_role_suggestion_from_author_affiliations(authors, expected):
    assert groups.suggest_role({"authors": authors}, ["Tsinghua University"]) == expected
    assert groups.suggest_role({"authors": authors}, []) is None


def test_role_suggestion_reads_numbered_affiliations():
    bib = {"affiliations": [{"id": "1", "name": "MIT"}, {"id": "2", "name": "Wang Lab, Tsinghua University"}],
           "authors": [{"name": "A", "affiliation_ids": ["1"]}, {"name": "B", "affiliation_ids": ["2"]}]}
    assert groups.suggest_role(bib, ["wang lab"]) == "participated"
    bib["authors"][1]["corresponding"] = True
    assert groups.suggest_role(bib, ["wang lab"]) == "led"


def test_collaborators_use_the_papers_primary_affiliations_and_printed_aliases():
    kim = {"index": 0, "name": "Kim"}
    bib = {"affiliations": [{"id": "1", "name": "School of Engineering, Metro Science University, Metro City"}],
           "authors": [author("Kim", "Independent Research Institute", "MSU", affiliation_ids=["1"]),
                       author("Lee", "Department of Medicine Metro Science University Metro City",
                              "Teaching Hospital, Metro Science University"),
                       author("Rao", "College of Engineering, Lakeside University, Lakeside City", "Lakeside University")]}
    assert list(groups._output_institutions(bib, [kim], ["metro science university"]).values()) == [
        "Independent Research Institute", "Lakeside University"]

    bib = {"authors": [author("Kim", "Department of Robotics, Lakeside University, Lakeside City", "Lakeside University",
                             "Independent Research Institute"),
                       author("Lee", "LU Robotics Institute LU Lakeside City", "Lakeside University"),
                       author("Rao", "Metro Science University")]}
    assert list(groups._output_institutions(bib, [kim], ["metro science university"]).values()) == [
        "Independent Research Institute", "Metro Science University"]


def test_collaborating_hospital_and_its_university_count_once():
    bib = {"authors": [author("Kim", "Department of Engineering, Metro University, Metro City", "Metro University"),
                       author("Lee", "Department of Surgery Affiliated Hospital of Dentistry River Medical University River City",
                              "Affiliated Dental Hospital of River Medical University"),
                       author("Rao", "River Medical University")]}
    assert groups._output_institutions(bib, [{"index": 0, "name": "Kim"}], []) == {
        "river medical university": "River Medical University"}


def test_only_group_lead_authors_primary_institutions_are_excluded():
    bib = {"authors": [
        author("Kim", "Department of Engineering, Metro University", "Outside Institute"),
        author("Lee", "School of Medicine, Lakeside University", "Outside Hospital", co_first=True),
        author("Rao", "Independent University", "Outside University", corresponding=True),
        author("Avery", "Collaborating University"),
        author("Marin", "Other University", "Metro University", corresponding=True),
    ]}
    members = [{"index": index, "name": name} for index, name in enumerate(("Kim", "Lee", "Rao", "Avery"))]
    assert set(groups._output_institutions(bib, members, ["university"]).values()) == {
        "Outside Institute", "Outside Hospital", "Outside University", "Collaborating University", "Other University"}


def test_legacy_unselected_authors_need_an_unambiguous_group_member_name():
    bib = {"authors": [
        author("Alice Lee", "Home University"),
        author("Chris Kim", "First Outside University", co_first=True),
        author("Chris Kim", "Second Outside University", corresponding=True),
        author("Noah Rao", "Third Outside University", corresponding=True),
        author("Marin Wu", "Fourth Outside University", corresponding=True),
    ]}
    roster = ["ALICE  LEE", "Chris Kim", "Noah Rao", "Noah Rao"]
    result = groups._output_institutions(bib, [], ["university"], roster_names=roster)
    assert set(result.values()) == {"First Outside University", "Second Outside University", "Third Outside University",
                                    "Fourth Outside University"}
    stale_members = [{"index": 0, "name": "Different Author"}]
    assert set(groups._output_institutions(bib, stale_members, [], roster_names=roster).values()) == {
        "Home University", *result.values()}


def test_collaborators_keep_unresolved_homonyms_and_other_campuses():
    bib = {"authors": [
        author("Kim", "Southeast University"),
        author("Lee", "Department of Engineering, Southeast University, Dhaka, Bangladesh"),
    ]}
    assert set(groups._output_institutions(bib, [{"index": 0, "name": "Kim"}], [])) == {
        "ambiguous:southeast university", "https://ror.org/00cf0ab87"}


def test_year_histogram_fills_gaps_and_folds_older_years():
    pairs = [(2026, "count"), (2023, "count"), (2023, "count"), (2016, "count"), (1999, "count")]
    assert groups._year_rows(pairs, 2026) == [
        {"label": "earlier", "count": 2}, {"label": "2023", "count": 2}, {"label": "2024", "count": 0},
        {"label": "2025", "count": 0}, {"label": "2026", "count": 1}]
    assert groups._year_rows([], 2026) == []


def test_topics_merge_keywords_and_tags_case_insensitively():
    share = SimpleNamespace(data={"tags": ["driving", " Eye   Tracking ", "眼动追踪"], "category": "Automation", "bib": {
        "keywords_en": ["Eye Tracking", "Driving"], "keywords_zh": ["眼动追踪", "驾驶"]}})
    assert groups._share_topics(share) == {"eye tracking": ("Eye Tracking", "眼动追踪"), "driving": ("Driving", "驾驶"),
                                           "automation": ("Automation", "")}
    # A mixed legacy list counts its English terms only, never pairing them by position.
    legacy = SimpleNamespace(data={"bib": {"keywords": "Situation awareness; 工作负荷"}})
    assert groups._share_topics(legacy) == {"situation awareness": ("Situation awareness", "")}
    chinese = SimpleNamespace(data={"bib": {"keywords_zh": ["工作负荷"]}})
    assert groups._share_topics(chinese) == {"工作负荷": ("工作负荷", "")}


def test_bilingual_topic_index_counts_each_paper_once():
    rows = [
        SimpleNamespace(id="1", data={"bib": {"keywords_en": ["Collective behavior", "Magnetic actuation"],
            "keywords_zh": ["集体行为", "磁驱动"]}}),
        SimpleNamespace(id="2", data={"bib": {"keywords_en": ["Collective behaviors", "Magnetic actuation"],
            "keywords_zh": ["集体行为", "磁驱动"]}, "tags": ["磁驱动", "Collective behavior"]}),
        SimpleNamespace(id="3", data={"tags": ["磁驱动"]}),
    ]
    keys, labels = groups._topic_index(rows)
    assert keys["1"] == keys["2"] == {"collective behavior", "magnetic actuation"}
    assert keys["3"] == {"magnetic actuation"}
    assert labels["collective behavior"][1] == "集体行为"


@pytest.fixture
def activity(lab, monkeypatch):
    now = stamp("2026-03-04T10:00:00+08:00")  # Wednesday; the digest covers 2 Feb - 1 Mar
    monkeypatch.setattr(groups.time, "time", lambda: now)

    def share(identity, user_id, at, *, group_id="lab", revoked=False, published_artifacts=None, **data):
        return models.LibraryGroupShare(id=identity, group_id=group_id, user_id=user_id, paper_id=identity,
            document_id=identity, sha256=identity, title=f"Paper {identity}", note="", data=data,
            published={"published_artifacts": published_artifacts} if published_artifacts else None,
            created_at=stamp(at), updated_at=now, revoked_at=now if revoked else None)

    def comment(identity, share_id, user_id, at, *, deleted=False):
        return models.LibraryGroupComment(id=identity, share_id=share_id, group_id="lab", user_id=user_id,
            content="", created_at=stamp(at), updated_at=now, deleted_at=now if deleted else None)

    with lab.db() as db:
        db.add(models.LibraryGroupSetting(group_id="lab", data={"affiliation_keywords": ["Tsinghua University"]}, updated_at=now))
        db.add_all([
            share("old", "alice", "2025-11-10T12:00:00+08:00", bib={"keywords_en": ["Workload"]}),
            share("s1", "alice", "2026-02-20T09:00:00+08:00", bib={
                "keywords_en": ["Eye Tracking", "Workload"], "keywords_zh": ["眼动追踪", "工作负荷"],
                "item_type": "journal_article", "venue": "Applied Ergonomics", "year": 2024, "doi": "10.1000/S1"}),
            share("s2", "bob", "2026-02-26T00:00:00+08:00", tags=["workload", "Driving"], bib={
                "keywords_en": ["eye  tracking", "Workload"], "item_type": "journalArticle",
                "venue": "applied  ergonomics", "year": "2025"}),
            share("s3", "bob", "2026-02-25T23:59:59+08:00", bib={
                "keywords": "Situation awareness; Workload", "item_type": "conferencePaper", "venue_short": "HF", "year": "2023"}),
            share("s4", "alice", "2026-03-04T09:00:00+08:00", category="Automation", bib={
                "keywords_en": ["Workload", "Trust"], "item_type": "preprint"}),
            # Group papers are a separate collection: never counted as sharing.
            share("o1", "alice", "2026-03-02T09:00:00+08:00", collection="output", role="led", published="2024-05",
                  dated_at=stamp("2024-05-01T00:00:00+08:00"),
                  member_authors=[{"index": 0, "name": "A", "first": True, "co_first": False, "corresponding": True}],
                  bib={"item_type": "journalArticle", "venue": "ergonomics", "keywords_en": ["Own", "Workload"],
                       "references": [{"doi": "https://doi.org/10.1000/S1"}, {"title": "Paper  S3!"}, {"title": "Unknown"}, "Legacy text reference"],
                       "authors": [author("A", "Tsinghua University"), author("B", " mit", "Peking University")]},
                  include_translations=True, parse_version="v1",
                  guide={"sections": [{"title": "Aim", "content": "x"}], "pipeline": {
                      "translations": {"status": "ready", "source_version": "o1:v1"}}},
                  published_artifacts=[{"kind": "translation", "data": {}}]),
            share("o2", "bob", "2026-03-02T10:00:00+08:00", collection="output", role="participated", published="2025",
                  member_authors=[{"index": 1, "name": "B", "first": False, "co_first": False, "corresponding": False}],
                  bib={"item_type": "conferencePaper", "venue": "CHI", "year": 2025, "keywords_en": ["Own"],
                       "references": [{"doi": "10.1000/s1"}],
                       "authors": [author("A", "Stanford"), author("B", "Dept. IE, Tsinghua University", "MIT")]}),
            share("o3", "alice", "2026-03-02T11:00:00+08:00", collection="output", role="led",
                  bib={"item_type": "journal-article", "venue": "Ergonomics", "year": 2024, "month": "November",
                       "authors": [author("A", "MIT")]}),
            share("o4", "alice", "2026-03-02T11:00:00+08:00", collection="output", role="led", published="2012-01",
                  bib={"item_type": "preprint"}),
            share("future", "alice", "2026-03-04T10:01:00+08:00", bib={"keywords_en": ["Future"]}),
            share("withdrawn", "bob", "2026-03-01T09:00:00+08:00", revoked=True, bib={"keywords_en": ["Withdrawn"]}),
            share("elsewhere", "root", "2026-03-01T09:00:00+08:00", group_id="other", bib={"keywords_en": ["Elsewhere"]}),
            comment("c1", "s1", "bob", "2026-02-27T08:00:00+08:00"),
            comment("c2", "s1", "alice", "2026-03-03T08:00:00+08:00"),
            comment("c3", "s1", "root", "2026-02-21T08:00:00+08:00"),
            comment("c4", "s2", "bob", "2026-02-28T08:00:00+08:00"),
            comment("deleted", "s2", "root", "2026-02-28T09:00:00+08:00", deleted=True),
            comment("on-withdrawn", "withdrawn", "alice", "2026-03-02T09:00:00+08:00"),
        ])
        db.commit()
    return lab


async def stats_for(lab, period=None):
    async with client(lab) as http:
        response = await http.get("/library/groups/lab/stats", params={"period": period} if period else None)
    assert response.status_code == 200, response.text
    return response.json()


def test_legacy_translation_coverage_uses_one_language_and_the_frozen_blocks(activity):
    with activity.db() as db:
        share = db.get(models.LibraryGroupShare, "o2")
        share.data = {**share.data, "include_translations": True, "parse_version": "old", "published_complete": True}
        def translation(i, lang, text):
            return {"kind": "translation", "source_version": "o2:old", "data": {
                "block_id": f"b{i}", "source": f"text {i}", "target_language": lang, "translation": text}}
        for i in range(2):
            db.add(models.LibraryBlock(id=f"b{i}", document_id=share.document_id, user_id="bob",
                parse_version="old", page_index=0, block_index=i, text=f"text {i}"))
        items = [translation(0, "zh-CN", "甲"), translation(1, "fr", "texte"), translation(1, "zh-CN", " ")]
        share.published = {"published_artifacts": items}
        db.flush()
        assert groups._fully_translated_outputs(db, [share]) == 0
        share.published = {"published_artifacts": [*items, translation(1, "zh-CN", "乙")]}
        db.flush()
        assert groups._fully_translated_outputs(db, [share]) == 1


@pytest.mark.asyncio
async def test_seven_days_of_sharing(activity):
    act(activity, "bob")
    stats = await stats_for(activity, "7d")
    assert stats["period"] == "7d" and (stats["shares"], stats["sharers"]) == (2, 2)
    assert [(item["rank"], item["name"], item["count"]) for item in stats["sharing_members"]] == [(1, "Alice", 1), (1, "Bob", 1)]
    assert stats["range"] == {"start_date": "2026-02-26", "end_date": "2026-03-04", "days": 7}
    assert [day["date"] for day in stats["daily"]][::6] == ["2026-02-26", "2026-03-04"]
    assert [day["shares"] for day in stats["daily"]] == [1, 0, 0, 0, 0, 0, 1]
    pairs = {frozenset((edge["source"], edge["target"])): edge["count"] for edge in stats["keyword_edges"]}
    assert pairs[frozenset(("Trust", "Workload"))] == 1
    assert frozenset(("Trust", "Driving")) not in pairs
    assert stats["keywords"] == [
        {"name": "Workload", "translation": "工作负荷", "count": 2},
        {"name": "Automation", "translation": "", "count": 1},
        {"name": "Driving", "translation": "", "count": 1},
        {"name": "eye tracking", "translation": "眼动追踪", "count": 1},
        {"name": "Trust", "translation": "", "count": 1},
    ]
    assert stats["types"] == [{"type": "journalArticle", "count": 1, "share": 0.5}, {"type": "conferencePaper", "count": 0, "share": 0},
                              {"type": "preprint", "count": 1, "share": 0.5}, {"type": "other", "count": 0, "share": 0}]
    assert stats["journals"] == [{"name": "applied ergonomics", "count": 1, "share": 0.5}] and stats["conferences"] == []
    assert stats["years"] == [{"label": "2025", "count": 1, "share": 0.5}]
    assert all(word not in str(stats) for word in ("Withdrawn", "Elsewhere", "Future", "Own", "Paper o1", "comments"))


@pytest.mark.asyncio
async def test_last_month(activity):
    stats = await stats_for(activity, "last_month")
    assert stats["range"] == {"start_date": "2026-02-01", "end_date": "2026-02-28", "days": 28}
    assert len(stats["daily"]) == 28 and sum(day["shares"] for day in stats["daily"]) == 3
    assert (stats["shares"], stats["sharers"]) == (3, 2)
    assert stats["sharing_members"] == [{"name": "Bob", "count": 2, "share": 0.6667, "rank": 1},
                                        {"name": "Alice", "count": 1, "share": 0.3333, "rank": 2}]
    assert [(item["name"], item["count"]) for item in stats["keywords"]] == [
        ("Workload", 3), ("eye tracking", 2), ("Driving", 1), ("Situation awareness", 1)]
    assert [(item["type"], item["count"], item["share"]) for item in stats["types"]] == [
        ("journalArticle", 2, 0.6667), ("conferencePaper", 1, 0.3333), ("preprint", 0, 0), ("other", 0, 0)]
    assert stats["journals"] == [{"name": "applied ergonomics", "count": 2, "share": 0.6667}]
    assert stats["conferences"] == [{"name": "HF", "count": 1, "share": 0.3333}]
    assert [(row["label"], row["count"]) for row in stats["years"]] == [("2023", 1), ("2024", 1), ("2025", 1)]


@pytest.mark.asyncio
async def test_default_and_longer_periods(activity):
    stats = await stats_for(activity)
    assert stats["period"] == "1w" and stats["range"] == {"start_date": "2026-03-02", "end_date": "2026-03-08", "days": 7}
    assert len(stats["daily"]) == 3 and stats["shares"] == 1
    last_week = await stats_for(activity, "last_week")
    assert last_week["range"] == {"start_date": "2026-02-23", "end_date": "2026-03-01", "days": 7}
    assert [item["shares"] for item in last_week["daily"]] == [0, 0, 1, 1, 0, 0, 0]
    assert last_week["shares"] == 2
    two_weeks = await stats_for(activity, "2w")
    assert two_weeks["range"] == {"start_date": "2026-02-23", "end_date": "2026-03-08", "days": 14}
    assert two_weeks["shares"] == 3
    assert groups.stats_window(date(2026, 1, 1), "2w") == (date(2025, 12, 22), date(2026, 1, 5))
    assert groups.stats_window(date(2026, 1, 4), "4w") == (date(2025, 12, 8), date(2026, 1, 5))
    all_time = await stats_for(activity, "all")
    assert all_time["shares"] == sum(week["shares"] for week in all_time["weekly"]) == 5
    async with client(activity) as http:
        query = {"period": "custom_weeks", "start_week": "2026-W01", "end_week": "2026-W02"}
        custom = (await http.get("/library/groups/lab/stats", params=query)).json()
        assert custom["range"] == {"start_date": "2025-12-29", "end_date": "2026-01-11", "days": 14}
        assert len(custom["weekly"]) == 2
        assert (await http.get("/library/groups/lab/stats", params={**query, "start_week": "2025-W53"})).status_code == 422
    fortnight = await stats_for(activity, "14d")
    assert fortnight["shares"] == 4
    assert fortnight["keywords"][0] == {"name": "Workload", "translation": "工作负荷", "count": 4}
    async with client(activity) as http:
        assert (await http.get("/library/groups/lab/stats", params={"period": "90d"})).status_code == 422
        for bad in ({}, {"start": "2026-03-02", "end": "2026-03-01"}, {"start": "2025-01-01", "end": "2026-03-01"}):
            assert (await http.get("/library/groups/lab/stats", params={"period": "custom", **bad})).status_code == 422
        act(activity, "carol")
        assert (await http.get("/library/groups/lab/stats")).status_code == 404


@pytest.mark.asyncio
async def test_custom_range_includes_both_dates(activity):
    async with client(activity) as http:
        response = await http.get("/library/groups/lab/stats",
                                  params={"period": "custom", "start": "2026-02-24", "end": "2026-02-26"})
    stats = response.json()
    assert stats["range"] == {"start_date": "2026-02-24", "end_date": "2026-02-26", "days": 3}
    assert [day["date"] for day in stats["daily"]] == ["2026-02-24", "2026-02-25", "2026-02-26"]
    assert stats["shares"] == 2


async def output_stats_for(lab, year=None):
    async with client(lab) as http:
        response = await http.get("/library/groups/lab/outputs/stats", params={"year": year} if year else None)
    assert response.status_code == 200, response.text
    return response.json()


@pytest.mark.asyncio
async def test_group_overview_uses_its_roster_without_affiliation_settings(lab):
    now = stamp("2026-03-04T10:00:00+08:00")
    with lab.db() as db:
        db.add(models.LibraryGroupShare(id="legacy-output", group_id="lab", user_id="alice", paper_id="legacy",
            document_id="legacy", sha256="legacy", title="Legacy output", note="", created_at=now, updated_at=now,
            data={"collection": "output", "role": "led", "published": "2024", "bib": {"authors": [
                author("Alice", "Department of Engineering, Home University", "Secondary Institute"),
                author("Bob", "Coauthor Institute"),
                author("Carol", "Visiting University", corresponding=True),
            ]}}))
        db.commit()

    stats = await output_stats_for(lab)
    assert stats["configured"] is False
    assert {item["name"] for item in stats["institutions"]} == {
        "Secondary Institute", "Coauthor Institute", "Visiting University"}


@pytest.mark.asyncio
async def test_group_papers_by_year_month_venue_and_collaborators(activity):
    stats = await output_stats_for(activity)
    assert (stats["total"], stats["led"], stats["participated"], stats["configured"]) == (4, 3, 1, True)
    assert stats["years"] == [2025, 2024, 2012] and stats["by_month"] == []
    assert stats["by_year"] == [{"label": "earlier", "led": 1, "participated": 0}, {"label": "2024", "led": 2, "participated": 0},
                                {"label": "2025", "led": 0, "participated": 1}]
    assert [(item["type"], item["count"]) for item in stats["types"]] == [
        ("journalArticle", 2), ("conferencePaper", 1), ("preprint", 1), ("other", 0)]
    assert stats["venues"] == [{"name": "Ergonomics", "count": 2, "share": 0.5}, {"name": "CHI", "count": 1, "share": 0.25}]
    # Only a confirmed group lead author's primary institution is excluded on that paper.
    assert [(item["name"], item["count"]) for item in stats["institutions"]] == [
        ("MIT", 3), ("Peking University", 1), ("Stanford", 1), ("Tsinghua University", 1)]
    assert stats["coverage"] == {"translated": 1, "guided": 1}
    assert stats["positions"] == {"first": 1, "co_first": 0, "corresponding": 1, "other": 1, "co_author": 1}
    led, participated = stats["by_role"]["led"], stats["by_role"]["participated"]
    assert (led["total"], participated["total"]) == (3, 1)
    assert [(item["type"], item["share"]) for item in led["types"] if item["count"]] == [("journalArticle", 0.6667), ("preprint", 0.3333)]
    assert led["positions"] == {"first": 1, "co_first": 0, "corresponding": 1, "other": 0}
    assert participated["positions"] == {"first": 0, "co_first": 0, "corresponding": 0, "other": 1}
    assert [item["name"] for item in led["institutions"]] == ["MIT", "Peking University"]
    assert [item["name"] for item in participated["institutions"]] == ["MIT", "Stanford", "Tsinghua University"]
    assert [(item["name"], item["count"]) for item in led["keywords"]] == [("Own", 1), ("Workload", 1)]
    assert [item["name"] for item in led["venues"]] == ["Ergonomics"] and [item["name"] for item in participated["venues"]] == ["CHI"]
    assert stats["authors"] == [{"name": "A", "led": 1, "participated": 0, "first": 1, "corresponding": 1},
                                {"name": "B", "led": 0, "participated": 1, "first": 0, "corresponding": 0}]
    assert [(item["share_id"], item["published"]) for item in stats["latest"]] == [
        ("o2", "2025"), ("o3", None), ("o1", "2024-05"), ("o4", "2012-01")]

    year = await output_stats_for(activity, 2024)
    assert (year["year"], year["total"], year["led"]) == (2024, 2, 2) and year["years"] == [2025, 2024, 2012]
    assert [(row["month"], row["led"]) for row in year["by_month"] if row["led"]] == [(5, 1), (11, 1)]
    assert len(year["by_month"]) == 12 and [item["share_id"] for item in year["latest"]] == ["o3", "o1"]


@pytest.mark.asyncio
async def test_sharing_and_group_papers_relation(activity):
    async with client(activity) as http:
        response = await http.get("/library/groups/lab/outputs/relation")
    assert response.status_code == 200, response.text
    relation = response.json()
    assert [(item["name"], item["shared"], item["ours"]) for item in relation["overlap"]] == [("Workload", 5, 1)]
    assert [(item["name"], item["ours"], item["shared"]) for item in relation["unread"]] == [("Own", 2, 0)]
    assert set(relation) == {"overlap", "unread"}

@pytest.mark.asyncio
async def test_member_contributions_use_the_same_beijing_weeks_as_overview(activity):
    async with client(activity) as http:
        for query in ({"period": "last_week"}, {"period": "1w"}, {"period": "2w"}, {"period": "4w"}, {"period": "all"},
                      {"period": "custom_weeks", "start_week": "2026-W09", "end_week": "2026-W09"}):
            overview = (await http.get("/library/groups/lab/stats", params=query)).json()
            result = await http.get("/library/groups/lab/members", params=query)
            assert result.status_code == 200, result.text
            assert sum(row["contributions"]["shares"] for row in result.json()["items"]) == overview["shares"]
        bad = await http.get("/library/groups/lab/members", params={"period": "custom_weeks", "start_week": "2026-W10", "end_week": "2026-W09"})
        assert bad.status_code == 422
