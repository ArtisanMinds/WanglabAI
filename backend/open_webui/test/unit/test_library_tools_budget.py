"""AI guide status carries the balance the reader compares with the estimate before a run."""
from contextlib import nullcontext
from types import SimpleNamespace


class _Rows:
    def filter_by(self, **_):
        return self

    def order_by(self, *_):
        return self

    def first(self):
        return None


def test_guide_status_reports_the_balance_next_to_the_estimate(monkeypatch):
    from open_webui.models.credits import Credits
    from open_webui.routers import library_metadata
    from open_webui.utils.library import service

    paper = SimpleNamespace(metadata_json={"bib": {"summary": "总结"}})
    monkeypatch.setattr(library_metadata, "get_db", lambda: nullcontext(SimpleNamespace(query=lambda *_: _Rows())))
    monkeypatch.setattr(service, "require_paper", lambda db, user_id, paper_id: paper)
    monkeypatch.setattr(service, "require_document", lambda db, value: SimpleNamespace(page_count=3))
    monkeypatch.setattr(service, "settings_dict", lambda db, user_id: {"target_language": "zh-CN",
                                                                       "translation_model_id": "vision"})
    monkeypatch.setattr(library_metadata, "_estimate", lambda *args: {"available": True, "low": 0.8, "high": 1.3})
    monkeypatch.setattr(Credits, "get_credit_by_user_id", lambda user_id: SimpleNamespace(credit="0.5"))
    status = library_metadata.guide_status("paper", user=SimpleNamespace(id="user-a"))
    assert status["balance"] == 0.5 and status["estimate"]["high"] == 1.3 and status["model_id"] == "vision"
    monkeypatch.setattr(Credits, "get_credit_by_user_id", lambda user_id: None)
    assert library_metadata.guide_status("paper", user=SimpleNamespace(id="user-a"))["balance"] == 0.0
