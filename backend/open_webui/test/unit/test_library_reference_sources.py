"""Reference index keys: admin-managed, sent only to their own index, masked in logs and responses."""
import asyncio
import logging
from collections import OrderedDict

import httpx

from open_webui.test.unit.test_web_tools import runtime  # noqa: F401
from open_webui.utils.library import reference_sources, references


def test_keys_are_saved_masked_kept_on_blank_edits_and_removable(runtime):
    saved = reference_sources.save(reference_sources.ReferenceSourcesUpdate(openalex_key="alex-secret"))
    assert saved == {"openalex_key_saved": True, "semantic_scholar_key_saved": False}
    assert "alex-secret" not in str(saved)
    reference_sources.save(reference_sources.ReferenceSourcesUpdate(semantic_scholar_key="s2-secret"))
    assert reference_sources.load_keys() == {"openalex": "alex-secret", "semantic_scholar": "s2-secret"}
    reference_sources.save(reference_sources.ReferenceSourcesUpdate(clear=["openalex"]))
    assert reference_sources.load_keys() == {"semantic_scholar": "s2-secret"}


def test_each_key_goes_only_to_its_own_index(monkeypatch):
    monkeypatch.setattr(references.asyncio, "sleep", lambda seconds: asyncio.sleep(0))
    monkeypatch.setattr(references, "_paused", {})
    monkeypatch.setattr(references, "_s2_next", 0.0)
    seen = []

    def handler(request):
        seen.append((request.url.host, dict(request.url.params), request.headers.get("x-api-key")))
        if request.url.host == "api.semanticscholar.org":
            return httpx.Response(200, json=[None])
        return httpx.Response(200, json={"results": [], "message": {"items": []}})

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            await references.with_abstracts([{"label": "1", "title": "A", "doi": "10.1/x"}], client=client,
                                            cache=OrderedDict(), keys={"openalex": "alex-secret", "semantic_scholar": "s2-secret"})
    asyncio.run(run())
    for host, params, header in seen:
        assert (params.get("api_key") == "alex-secret") == (host == "api.openalex.org")
        assert (header == "s2-secret") == (host == "api.semanticscholar.org")
    assert {host for host, *_ in seen} >= {"api.openalex.org", "api.semanticscholar.org", "api.crossref.org"}


def test_request_logs_never_show_the_openalex_key():
    record = logging.LogRecord("httpx", logging.INFO, __file__, 1, 'HTTP Request: %s %s "%s"',
                               ("GET", httpx.URL("https://api.openalex.org/works?filter=doi:x&api_key=alex-secret&per-page=5"), "200"), None)
    for item in logging.getLogger("httpx").filters:
        item.filter(record)
    assert "alex-secret" not in record.getMessage() and "api_key=***&per-page=5" in record.getMessage()
