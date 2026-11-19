"""Offline coverage check: recorded public-index answers for 30 printed references of common kinds.

fixtures/library_reference_abstracts.json holds the cases as AI 导读 parses them and the answers
Crossref, OpenAlex, Semantic Scholar, arXiv and PubMed gave (abstracts shortened to 40 words). Each
case records the abstract source the previous OpenAlex-only lookup reached ("before") and what the
current lookup must reach ("expect"), including any DOI it resolves from the title. "before_wrong"
marks an earlier hit that belonged to another record.
"""

import json
from collections import Counter
from pathlib import Path

import httpx
import pytest

from open_webui.utils.library import references

FIXTURE = Path(__file__).with_name("fixtures") / "library_reference_abstracts.json"


def _key(method, url, body):
    url = httpx.URL(url)
    return method, url.host, url.path, tuple(sorted(url.params.multi_items())), body or ""


@pytest.mark.asyncio
async def test_recorded_bibliography_coverage_by_reference_kind(monkeypatch):
    data = json.loads(FIXTURE.read_text())
    answers = {}
    for raw, value in data["responses"].items():
        method, rest = raw.split(" ", 1)
        url, _, body = rest.partition(" ")
        answers[_key(method, url, body)] = value

    def replay(request):
        key = _key(request.method, str(request.url), request.content.decode() if request.content else "")
        if key not in answers:
            raise httpx.ConnectError("not recorded")
        value = answers[key]
        return httpx.Response(value["status"], headers={"content-type": value["content_type"]}, content=value["body"].encode())

    async def no_wait(seconds):
        return None
    monkeypatch.setattr(references.asyncio, "sleep", no_wait)
    monkeypatch.setattr(references, "_paused", {})
    cases = data["cases"]
    items = [{key: value for key, value in case.items() if key not in {"category", "before", "before_wrong", "expect"}}
             for case in cases]
    async with httpx.AsyncClient(transport=httpx.MockTransport(replay)) as http:
        found = await references.with_abstracts(items, client=http)

    got = [{"source": item.get("abstract_source"), "doi": item.get("doi") if item.get("doi_source") else None} for item in found]
    assert got == [case["expect"] for case in cases]
    before = Counter(case["category"] for case in cases if case["before"] and not case.get("before_wrong"))
    after = Counter(case["category"] for case, item in zip(cases, found) if item.get("abstract"))
    assert sum(after.values()) > sum(before.values())
    assert all(after[kind] >= before[kind] for kind in before)
    # A reference no index knows stays empty and is not asked again for a day.
    unknown = found[-1]
    assert "abstract" not in unknown and unknown["abstract_retry_at"] - unknown["abstract_checked_at"] == references.RETRY_LATER[0]
