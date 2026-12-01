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
                  published_artifacts=[{"kind": "translation", "source_version": "o1:v1", "data": {
                      "block_id": "o1-block", "target_language": "zh-CN", "source": "Paper text", "translation": "论文"}}]),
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
            models.LibraryBlock(id="o1-block", document_id="o1", user_id="alice", parse_version="v1",
                page_index=0, block_index=0, text="Paper text"),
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
        assert groups._output_coverage(db, [share])["translated"] == 0
        share.published = {"published_artifacts": [*items, translation(1, "zh-CN", "乙")]}
        db.flush()
        assert groups._output_coverage(db, [share])["translated"] == 1


@pytest.mark.parametrize("mixed", [False, True])
def test_chinese_original_counts_as_not_required_but_english_abstract_needs_translation(activity, mixed):
    with activity.db() as db:
        share = db.get(models.LibraryGroupShare, "o2")
        share.data = {**share.data, "bib": {"language": "zh"}, "include_translations": True, "parse_version": "zh-v1",
            "guide": {"source_version": "o2:zh-v1", "target_language": "zh-CN", "sections": [{"title": "导读", "content": "已保存导读"}]}}
        share.published = {"published_parse": {"parse_version": "zh-v1", "status": "ready"}}
        db.add(models.LibraryBlock(id="original-zh", document_id=share.document_id, user_id="bob", parse_version="zh-v1",
            page_index=0, block_index=0, kind="paragraph", text="磁吸附爬壁机器人研究进展。"))
        db.add(models.LibraryBlock(id="original-formula", document_id=share.document_id, user_id="bob", parse_version="zh-v1",
            page_index=0, block_index=1, kind="formula", text="F=ma"))
        if mixed:
            db.add(models.LibraryBlock(id="original-en", document_id=share.document_id, user_id="bob", parse_version="zh-v1",
                page_index=0, block_index=2, kind="paragraph", text="A review of climbing robots.", meta={"language": "en"}))
        db.flush()
        coverage = groups._output_coverage(db, [share])
        assert coverage["not_required"] == int(not mixed) and coverage["translated"] == 0
        assert coverage["both"] == int(not mixed) and coverage["guided_only"] == int(mixed)
        if mixed:
            share.published = {**share.published, "published_artifacts": [{"kind": "translation", "source_version": "o2:zh-v1", "data": {
                "block_id": "original-en", "source": "A review of climbing robots.", "translation": "爬壁机器人综述。", "target_language": "zh-CN"}}]}
            db.flush()
            coverage = groups._output_coverage(db, [share])
            assert coverage["translated"] == coverage["both"] == 1 and coverage["not_required"] == 0


@pytest.mark.asyncio
async def test_output_coverage_compares_the_same_frozen_publication(activity):
    sections = [{"title": "Aim", "content": "Text"}]
    translation = {"kind": "translation", "source_version": "o3:frozen", "data": {
        "block_id": "o3-block", "source": "Text", "target_language": "zh-CN", "translation": "正文"}}
    with activity.db() as db:
        guide_only = db.get(models.LibraryGroupShare, "o2")
        guide_only.data = {**guide_only.data, "parse_version": "v1", "include_translations": True,
            "settled_guide_job": "ready-personal-job", "guide": {"source_version": "o2:v1", "sections": sections}}
        db.add(models.LibraryJob(id="ready-personal-job", paper_id="o2", user_id="bob", kind="guide", status="completed",
            result={"pipeline": {"translations": {"status": "ready", "source_version": "o2:v1"}}}, created_at=0, updated_at=0))
        db.add(models.LibraryBlock(id="o2-block", document_id="o2", user_id="bob", parse_version="v1",
            page_index=0, block_index=0, text="Text"))
        translation_only = db.get(models.LibraryGroupShare, "o3")
        translation_only.data = {**translation_only.data, "parse_version": "old", "include_translations": True,
            "settled_guide_job": "partial-before-repair", "guide": {"source_version": "o3:old", "sections": sections}}
        db.add(models.LibraryJob(id="partial-before-repair", paper_id="o3", user_id="alice", kind="guide", status="completed",
            result={"pipeline": {"translations": {"status": "partial", "source_version": "o3:frozen"}}},
            created_at=0, updated_at=0))
        frozen_parse = {"parse_version": "frozen", "status": "ready"}
        translation_only.published = {"published_parse": frozen_parse, "published_artifacts": [translation]}
        db.add(models.LibraryBlock(id="o3-block", document_id="o3", user_id="alice", parse_version="frozen",
            page_index=0, block_index=0, text="Text"))
        db.add(models.LibraryBlock(id="o3-reference", document_id="o3", user_id="alice", parse_version="frozen",
            page_index=0, block_index=1, kind="reference", text="Reference"))
        db.commit()
    coverage = (await output_stats_for(activity))["coverage"]
    assert coverage == {"translated": 2, "not_required": 0, "guided": 2, "both": 1, "translated_only": 1, "guided_only": 1, "neither": 1}
    with activity.db() as db:
        share = db.get(models.LibraryGroupShare, "o3")
        issues = {"pages": [{"guide": {"quality": {"citation_issues": [{"region_id": "o3-block"}]}}}]}
        share.published = {**share.published, "published_parse": {**frozen_parse, "meta": issues}}
        db.commit()
    coverage = (await output_stats_for(activity))["coverage"]
    assert coverage == {"translated": 1, "not_required": 0, "guided": 2, "both": 1, "translated_only": 0, "guided_only": 1, "neither": 2}


@pytest.mark.asyncio
async def test_seven_days_of_sharing(activity):
    act(activity, "bob")
    stats = await stats_for(activity, "7d")
    assert stats["period"] == "7d" and (stats["shares"], stats["sharers"]) == (2, 2)
    assert [(item["rank"], item["name"], item["count"]) for item in stats["sharing_members"]] == [(1, "Alice", 1), (1, "Bob", 1)]
    assert stats["range"] == {"start_date": "2026-02-26", "end_date": "2026-03-04", "days": 7}
    assert [day["date"] for day in stats["daily"]][::6] == ["2026-02-26", "2026-03-04"]
    assert [day["shares"] for day in stats["daily"]] == [1, 0, 0, 0, 0, 0, 1]
    assert stats['trend'] == {'granularity': 'day', 'items': [
        {'start': row['date'], 'end': row['date'], 'shares': row['shares']} for row in stats['daily']]}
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
    assert stats["journals"] == [{"name": "applied ergonomics", "short_name": "Appl Ergon", "count": 1, "share": 0.5}]
    assert stats["conferences"] == []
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
    assert stats["journals"] == [{"name": "applied ergonomics", "short_name": "Appl Ergon", "count": 2, "share": 0.6667}]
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


@pytest.mark.asyncio
@pytest.mark.parametrize('start,granularity', [('2026-02-19', 'day'), ('2026-02-18', 'week'),
                                               ('2025-12-05', 'week'), ('2025-12-04', 'month')])
async def test_share_trend_adapts_to_selected_span_and_clips_calendar_edges(activity, start, granularity):
    async with client(activity) as http:
        response = await http.get('/library/groups/lab/stats',
            params={'period': 'custom', 'start': start, 'end': '2026-03-04'})
    assert response.status_code == 200, response.text
    stats = response.json()
    trend = stats['trend']
    assert trend['granularity'] == granularity
    assert trend['items'][0]['start'] == start and trend['items'][-1]['end'] == '2026-03-04'
    assert sum(item['shares'] for item in trend['items']) == stats['shares']
    for previous, following in zip(trend['items'], trend['items'][1:]):
        assert (date.fromisoformat(following['start']) - date.fromisoformat(previous['end'])).days == 1


@pytest.mark.asyncio
async def test_long_share_trend_uses_actual_beijing_months_with_empty_months_and_type_filter(lab, monkeypatch):
    monkeypatch.setattr(groups.time, 'time', lambda: stamp('2026-03-04T10:00:00+08:00'))
    dates = ['2024-01-31T15:59:59+00:00', '2024-01-31T16:00:00+00:00',
             '2024-02-29T23:59:59+08:00', '2025-01-01T00:00:00+08:00', '2026-03-04T09:00:00+08:00']
    with lab.db() as db:
        for index, when in enumerate(dates):
            db.add(models.LibraryGroupShare(id=f'trend-{index}', group_id='lab', user_id='alice',
                paper_id=f'trend-{index}', document_id=f'trend-{index}', sha256=f'trend-{index}', title='Paper',
                note='', created_at=stamp(when), updated_at=stamp(when),
                data={'bib': {'article_type': 'review' if index < 2 else 'research'}}))
        db.commit()
    stats = await stats_for(lab, 'all')
    trend = stats['trend']
    assert trend['granularity'] == 'month' and len(trend['items']) == 27
    months = {item['start'][:7]: item for item in trend['items']}
    assert months['2024-01'] == {'start': '2024-01-29', 'end': '2024-01-31', 'shares': 1}
    assert months['2024-02'] == {'start': '2024-02-01', 'end': '2024-02-29', 'shares': 2}
    assert months['2024-03']['shares'] == months['2024-12']['shares'] == 0
    assert months['2025-01']['shares'] == 1
    assert months['2026-03'] == {'start': '2026-03-01', 'end': '2026-03-04', 'shares': 1}
    assert sum(item['shares'] for item in trend['items']) == stats['shares'] == 5
    assert sum(item['shares'] for item in stats['weekly']) == 5
    async with client(lab) as http:
        filtered = (await http.get('/library/groups/lab/stats',
            params={'period': 'all', 'article_type': 'review'})).json()
    assert filtered['trend']['granularity'] == 'month'
    assert sum(item['shares'] for item in filtered['trend']['items']) == filtered['shares'] == 2
    assert [item['shares'] for item in filtered['trend']['items'][:2]] == [1, 1]


@pytest.mark.asyncio
@pytest.mark.parametrize('first,granularity,length', [('2024-01-01', 'month', 36), ('2023-12-25', 'year', 4)])
async def test_share_trend_switches_from_calendar_months_to_years(lab, monkeypatch, first, granularity, length):
    monkeypatch.setattr(groups.time, 'time', lambda: stamp('2026-12-31T12:00:00+08:00'))
    with lab.db() as db:
        for index, day in enumerate((first, '2026-12-31')):
            db.add(models.LibraryGroupShare(id=f'year-{index}', group_id='lab', user_id='alice',
                paper_id=f'year-{index}', document_id=f'year-{index}', sha256=f'year-{index}', title='Paper',
                note='', created_at=stamp(day + 'T10:00:00+08:00'), updated_at=1, data={}))
        db.commit()
    stats = await stats_for(lab, 'all')
    assert stats['trend']['granularity'] == granularity and len(stats['trend']['items']) == length
    assert [item['shares'] for item in stats['trend']['items']] == [1, *([0] * (length - 2)), 1]
    assert stats['trend']['items'][-1]['end'] == '2026-12-31'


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
    assert stats["unattributed"] == 0 and stats["led"] == 1
    assert stats["positions"]["first"] == 1 and stats["positions"]["corresponding"] == 0
    assert {item["name"] for item in stats["authors"]} == {"Alice", "Bob"}
    assert {item["name"] for item in stats["latest"][0]["member_authors"]} == {"Alice", "Bob"}
    with lab.db() as db:
        assert not db.get(models.LibraryGroupShare, "legacy-output").data.get("member_authors")
    assert {item["name"] for item in stats["institutions"]} == {
        "Secondary Institute", "Coauthor Institute", "Visiting University"}


def test_author_positions_restore_explicit_correspondence_without_overriding_edits():
    note = "This article was recommended by Associate Editor H. Han. (Corresponding authors: Li Zhang; Qianqian Wang; Tiantian Xu.)"
    bib = {"authors": [{"name": name, "corresponding": False, "evidence": [
        {"page_index": 0, "region_id": "first-page-note", "text": note, "role": "corresponding"}
    ]} for name in ("Li Zhang", "Qianqian Wang", "Tiantian Xu", "Ada Moore")]}
    marks = groups.author_marks(bib)
    assert [mark["corresponding"] for mark in marks] == [True, True, True, False]
    assert all(mark["corresponding_count"] == 3 for mark in marks)
    assert not any(author["corresponding"] for author in bib["authors"])
    bib["authors"][0]["evidence"].append({"page_index": 0, "text": "Legacy unanchored quotation"})
    assert groups.author_marks(bib) == marks
    assert not any(mark["corresponding"] for mark in groups.author_marks(bib, edited=["authors"]))
    bib["edited"] = ["authors"]
    assert not any(mark["corresponding"] for mark in groups.author_marks(bib))


@pytest.mark.parametrize(("members", "expected"), [
    ([], set()),
    ([{"first": False}], {"other"}),
    ([{"corresponding": True}, {"first": True, "co_first": True}], {"co_first"}),
    ([{"first": True}, {"co_first": True, "corresponding": True}], {"first"}),
    ([{"corresponding": True}, {"corresponding": True}], {"corresponding"}),
])
def test_publication_position_uses_the_highest_group_byline(members, expected):
    assert groups.publication_positions(members) == expected


def test_pending_output_waits_for_a_bibliography(lab):
    with lab.db() as db:
        assert groups.output_author_index(db, "lab", candidate={"id": "pending"})["pending"] == []


def test_list_pages_reuse_the_output_author_index_until_a_byline_changes(activity):
    with activity.db() as db:
        first = groups.output_author_index(db, "lab")
        assert groups.output_author_index(db, "lab") is first
        share = db.get(models.LibraryGroupShare, "o1")
        bib = (share.data or {}).get("bib") or {}
        share.data = {**(share.data or {}), "bib": {**bib, "authors": [*(bib.get("authors") or []), {"name": "Newly Added Author"}]}}
        db.commit()
        changed = groups.output_author_index(db, "lab")
        assert changed is not first and set(changed) == set(first)


def test_missing_member_selections_use_existing_public_roster_spellings():
    data = {"member_authors": [], "bib": {"authors": [
        author("Outside first", co_first=True), author("Qianqian Wang", co_first=True, corresponding=True)]}}
    roster = [("pi", ("王乾乾",))]
    marks = groups.output_author_positions(data, roster)
    assert [mark["index"] for mark in marks] == [1]
    assert groups.publication_positions(marks) == {"co_first"}
    assert data["member_authors"] == []
    assert groups.output_author_positions(data, [*roster, ("homonym", ("王乾乾",))]) == []
    data["member_authors"] = [groups.author_marks(data["bib"])[0]]
    assert [mark["index"] for mark in groups.output_author_positions(data, roster)] == [0]


@pytest.mark.asyncio
async def test_output_filters_show_unique_papers_and_preserve_year_choices(activity):
    async with client(activity) as http:
        path = "/library/groups/lab/outputs/stats"
        led = (await http.get(path, params={"role": "led"})).json()
        assert (led["total"], led["led"], led["participated"]) == (3, 3, 0)
        for position in ("first",):
            result = (await http.get(path, params={"role": "led", "position": position, "year": 2024})).json()
            assert result["total"] == 1 and [p["share_id"] for p in result["latest"]] == ["o1"]
            assert result["years"] == [2025, 2024, 2012]
            assert sum(row["total"] for row in result["by_month"]) == 1
        assert (await http.get(path, params={"position": "corresponding"})).json()["total"] == 0
        missing = (await http.get(path, params={"position": "unattributed"})).json()
        assert missing["total"] == missing["unattributed"] == 2
        assert (await http.get(path, params={"role": "participated", "position": "first"})).json()["total"] == 0
        assert (await http.get(path, params={"position": "unknown"})).status_code == 422
        combined = (await http.get(path, params=[("position", "first"), ("position", "other"), ("position", "first")])).json()
        assert combined["total"] == 2
        assert {paper["share_id"] for paper in combined["latest"]} == {"o1", "o2"}
        assert sum(combined["positions"][key] for key in groups.OUTPUT_POSITIONS) == 2
        selected = (await http.get(path, params=[("position", "first"), ("position", "other"), ("role", "led")])).json()
        assert selected["total"] == 1 and selected["latest"][0]["share_id"] == "o1"
        missing_and_other = (await http.get(path, params=[("position", "unattributed"), ("position", "other")])).json()
        assert missing_and_other["total"] == 3 and missing_and_other["unattributed"] == 2


@pytest.mark.asyncio
async def test_article_type_combines_with_overview_period_role_and_positions(activity):
    with activity.db() as db:
        for identity, article_type in (("o1", "review"), ("o2", "research"), ("o3", "review"),
                                       ("s1", "review"), ("s2", "research"), ("elsewhere", "review"),
                                       ("withdrawn", "review")):
            share = db.get(models.LibraryGroupShare, identity)
            share.data = {**share.data, "bib": {**share.data.get("bib", {}), "article_type": article_type}}
        db.commit()
    async with client(activity) as http:
        path = "/library/groups/lab/outputs/stats"
        review = (await http.get(path, params={"article_type": "review"})).json()
        assert review["total"] == review["led"] == 2
        assert {item["share_id"] for item in review["latest"]} == {"o1", "o3"}
        assert sum(row["total"] for row in review["by_year"]) == 2
        assert review["years"] == [2025, 2024, 2012]
        assert sum(item["count"] for item in review["venues"]) == 2
        selected = (await http.get(path, params=[("article_type", "review"), ("role", "led"),
            ("year", 2024), ("position", "first"), ("position", "corresponding")])).json()
        assert selected["total"] == 1 and selected["latest"][0]["share_id"] == "o1"
        assert sum(row["total"] for row in selected["by_month"]) == 1
        assert selected["positions"]["first"] == 1 and selected["positions"]["corresponding"] == 0
        assert selected["coverage"]["both"] == 1
        assert sum(item["count"] for item in selected["venues"]) == 1
        assert (await http.get(path, params={"article_type": "comment"})).json()["total"] == 0
        assert (await http.get(path, params={"article_type": "invalid"})).status_code == 422
        sharing = (await http.get("/library/groups/lab/stats", params={"period": "all", "article_type": "review"})).json()
        assert sharing["shares"] == sharing["sharers"] == 1
        assert sum(row["shares"] for row in sharing["weekly"]) == 1
        assert sharing["sharing_members"][0]["name"] == "Alice"
        assert sharing["journals"][0]["count"] == 1
        assert (await http.get("/library/groups/lab/stats", params={"article_type": "review"})).json()["shares"] == 0


@pytest.mark.asyncio
async def test_output_paper_details_paginate_without_duplicates(lab):
    with lab.db() as db:
        for i in range(23):
            identity = f"page-paper-{i:02d}"
            db.add(models.LibraryGroupShare(id=identity, group_id="lab", user_id="alice", paper_id=identity,
                document_id=identity, sha256=identity, title=identity, note="", created_at=i, updated_at=i,
                data={"collection": "output", "role": "led", "published": "2024", "bib": {"authors": [author("Alice")]}}))
        db.commit()
    async with client(lab) as http:
        path = "/library/groups/lab/outputs/stats"
        first = (await http.get(path, params={"page": 1, "role": "led"})).json()
        second = (await http.get(path, params={"page": 2, "role": "led"})).json()
        assert first["total"] == second["total"] == 23
        assert len(first["latest"]) == first["page_size"] == 20 and len(second["latest"]) == 3
        assert len({p["share_id"] for p in first["latest"] + second["latest"]}) == 23


@pytest.mark.asyncio
async def test_group_papers_by_year_month_venue_and_collaborators(activity):
    stats = await output_stats_for(activity)
    assert (stats["total"], stats["led"], stats["participated"], stats["configured"]) == (4, 3, 1, True)
    assert stats["years"] == [2025, 2024, 2012] and stats["by_month"] == []
    assert stats["by_year"] == [
        {"label": "earlier", "total": 1, "led": 1, "participated": 0, "unattributed": 1,
         "positions": {"first": 0, "co_first": 0, "corresponding": 0, "other": 0}},
        {"label": "2024", "total": 2, "led": 2, "participated": 0, "unattributed": 1,
         "positions": {"first": 1, "co_first": 0, "corresponding": 0, "other": 0}},
        {"label": "2025", "total": 1, "led": 0, "participated": 1, "unattributed": 0,
         "positions": {"first": 0, "co_first": 0, "corresponding": 0, "other": 1}},
    ]
    assert [(item["type"], item["count"]) for item in stats["types"]] == [
        ("journalArticle", 2), ("conferencePaper", 1), ("preprint", 1), ("other", 0)]
    assert stats["venues"] == [{"name": "Ergonomics", "count": 2, "share": 0.5}, {"name": "CHI", "count": 1, "share": 0.25}]
    # Only a confirmed group lead author's primary institution is excluded on that paper.
    assert [(item["name"], item["count"]) for item in stats["institutions"]] == [
        ("MIT", 3), ("Peking University", 1), ("Stanford", 1), ("Tsinghua University", 1)]
    assert stats["coverage"] == {"translated": 1, "not_required": 0, "guided": 1, "both": 1, "translated_only": 0, "guided_only": 0, "neither": 3}
    assert stats["positions"] == {"first": 1, "co_first": 0, "corresponding": 0, "other": 1, "co_author": 1}
    assert stats["unattributed"] == 2
    led, participated = stats["by_role"]["led"], stats["by_role"]["participated"]
    assert (led["total"], participated["total"]) == (3, 1)
    assert [(item["type"], item["share"]) for item in led["types"] if item["count"]] == [("journalArticle", 0.6667), ("preprint", 0.3333)]
    assert led["positions"] == {"first": 1, "co_first": 0, "corresponding": 0, "other": 0}
    assert participated["positions"] == {"first": 0, "co_first": 0, "corresponding": 0, "other": 1}
    assert [item["name"] for item in led["institutions"]] == ["MIT", "Peking University"]
    assert [item["name"] for item in participated["institutions"]] == ["MIT", "Stanford", "Tsinghua University"]
    acronyms = {item["name"]: item["short_name"] for item in stats["institutions"] if "short_name" in item}
    assert acronyms == {"Peking University": "PKU", "Tsinghua University": "THU"}
    assert [(item["name"], item["count"]) for item in led["keywords"]] == [("Own", 1), ("Workload", 1)]
    assert [item["name"] for item in led["venues"]] == ["Ergonomics"] and [item["name"] for item in participated["venues"]] == ["CHI"]
    assert stats["authors"] == [{"name": "A", "led": 1, "participated": 0, "first": 1, "co_first": 0, "corresponding": 0},
                                {"name": "B", "led": 0, "participated": 1, "first": 0, "co_first": 0, "corresponding": 0}]
    assert [(item["share_id"], item["published"]) for item in stats["latest"]] == [
        ("o2", "2025"), ("o3", "2024-11"), ("o1", "2024-05"), ("o4", "2012-01")]

    year = await output_stats_for(activity, 2024)
    assert (year["year"], year["total"], year["led"]) == (2024, 2, 2) and year["years"] == [2025, 2024, 2012]
    assert [(row["month"], row["led"]) for row in year["by_month"] if row["led"]] == [(5, 1), (11, 1)]
    assert year["by_month"][4]["positions"] == {"first": 1, "co_first": 0, "corresponding": 0, "other": 0}
    assert year["by_month"][10]["unattributed"] == 1
    assert len(year["by_month"]) == 12 and [item["share_id"] for item in year["latest"]] == ["o3", "o1"]
    year_only = await output_stats_for(activity, 2025)
    assert year_only["total"] == 1 and sum(row["total"] for row in year_only["by_month"]) == 0


@pytest.mark.asyncio
async def test_position_counts_are_per_member_and_per_paper_and_preserve_a_chosen_role(lab):
    authors = [author("Ann", co_first=True, corresponding=True), author("Bo", co_first=True),
               author("Cal", corresponding=True), author("Di")]
    byline = {"authors": authors}
    confirmed = groups.author_marks(byline)
    with lab.db() as db:
        for identity, period, role, bib, members in (
            ("multiple", "2024-05", "participated", byline, [*confirmed, confirmed[0]]),
            ("only-other", "2024-05", "led", {"authors": [author("Outside"), author("Eli")]},
                [{"index": 1, "name": "Eli", "first": False, "co_first": False, "corresponding": False}]),
            ("stale-member", "2024-05", "led", {"authors": [author("Outside")]},
                [{"index": 0, "name": "Former byline", "first": True, "co_first": False, "corresponding": False}]),
        ):
            db.add(models.LibraryGroupShare(id=identity, group_id="lab", user_id="alice", paper_id=identity,
                document_id=identity, sha256=identity, title=identity, created_at=1, updated_at=1,
                data={"collection": "output", "role": role, "published": period, "bib": bib, "member_authors": members}))
        db.commit()

    stats = await output_stats_for(lab, 2024)
    positions = {"first": 0, "co_first": 1, "corresponding": 0, "other": 1}
    assert stats["positions"] == {**positions, "co_author": 1}
    assert stats["total"] == 3 and stats["unattributed"] == 1
    year = next(row for row in stats["by_year"] if row["label"] == "2024")
    assert year == {"label": "2024", "total": 3, "led": 2, "participated": 1, "positions": positions, "unattributed": 1}
    assert stats["by_month"][4] == {"month": 5, **{key: value for key, value in year.items() if key != "label"}}
    scores = {row["name"]: (row["first"], row["co_first"], row["corresponding"], row["led"], row["participated"])
              for row in stats["authors"]}
    assert scores == {"Ann": (0, 1, 0, 1, 0), "Bo": (0, 1, 0, 1, 0), "Cal": (0, 0, 1, 1, 0),
                      "Di": (0, 0, 0, 0, 1), "Eli": (0, 0, 0, 0, 1)}
    assert {paper["share_id"]: paper["role"] for paper in stats["latest"]} == {
        "multiple": "participated", "only-other": "led", "stale-member": "led"}


@pytest.mark.asyncio
async def test_latest_uses_precise_bibliography_dates_and_retains_venue_names(activity):
    with activity.db() as db:
        older = db.get(models.LibraryGroupShare, "o1")
        older.data = {**older.data, "published": "2024-11", "bib": {
            **older.data["bib"], "year": 2024, "month": 11, "day": 26,
            "venue": "Applied Ergonomics", "issn": ["0003-6870"],
        }}
        newer = db.get(models.LibraryGroupShare, "o3")
        newer.created_at = older.created_at - 1
        newer.data = {**newer.data, "published": "2024", "bib": {
            **newer.data["bib"], "day": "27", "venue": "Appl Ergon", "issn": ["0003-6870"],
        }}
        db.commit()

    stats = await output_stats_for(activity, 2024)
    assert [(row["share_id"], row["published"]) for row in stats["latest"]] == [
        ("o3", "2024-11-27"), ("o1", "2024-11-26"),
    ]
    assert all(row["venue"].casefold() == "applied ergonomics" and row["short_name"] == "Appl Ergon"
               for row in stats["latest"])
    assert stats["venues"] == [
        {"name": stats["latest"][0]["venue"], "short_name": "Appl Ergon", "count": 2, "share": 1},
    ]
    assert stats["by_month"][10]["led"] == 2

    with activity.db() as db:
        newer = db.get(models.LibraryGroupShare, "o3")
        newer.data = {**newer.data, "published": "2024-12"}
        older = db.get(models.LibraryGroupShare, "o1")
        older.data = {**older.data, "bib": {**older.data["bib"], "day": 31}}
        db.commit()
    stats = await output_stats_for(activity, 2024)
    assert [row["published"] for row in stats["latest"]] == ["2024-12", "2024-11"]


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


@pytest.mark.asyncio
async def test_alumni_status_preserves_overview_papers_and_sharers(activity):
    with activity.db() as db:
        groups.update_profile(db, "lab", "bob", {"status": "alumni"})
        db.commit()
    stats = await stats_for(activity, "7d")
    assert (stats["shares"], stats["sharers"]) == (2, 2)
    assert {member["name"] for member in stats["sharing_members"]} == {"Alice", "Bob"}
    with activity.db() as db:
        bob = next(member for member in groups.list_members(db, "lab", viewer_role="member") if member["user_id"] == "bob")
        assert bob["profile"]["status"] == "alumni"
        groups.update_profile(db, "lab", "bob", {"status": "active"})
        db.commit()
    assert len((await stats_for(activity, "7d"))["sharing_members"]) == 2
