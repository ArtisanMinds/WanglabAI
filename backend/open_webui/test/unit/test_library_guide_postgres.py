"""Exercise guide cache estimates using the release gate's PostgreSQL fixture."""

import os
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine import URL
from sqlalchemy.orm import Session

from open_webui.models.library import LibraryArtifact, LibraryGroupShare, LibraryJob, LibraryPaper
from open_webui.routers.library_metadata import _estimate
from open_webui.utils.library import guide


@pytest.fixture(scope="module")
def guide_database():
    socket_dir = os.environ.get("LIBRARY_GATE_POSTGRES_SOCKET")
    if socket_dir is None:
        pytest.skip("The Library release gate provisions the PostgreSQL fixture")
    assert (Path(socket_dir) / ".s.PGSQL.5432").is_socket()
    engine = create_engine(URL.create(
        "postgresql+psycopg2", username="postgres", database="postgres", port=5432,
        query={"host": socket_dir, "hostaddr": "", "connect_timeout": "5"},
    ))
    try:
        with engine.begin() as connection:
            assert connection.execute(text("SELECT inet_server_addr() IS NULL")).scalar_one()
            assert connection.execute(text("SHOW unix_socket_directories")).scalar_one() == "/fixture-socket"
            assert connection.execute(text("SHOW cluster_name")).scalar_one() == "wanglab-library-gate"
            LibraryArtifact.__table__.create(connection)
            LibraryJob.__table__.create(connection)
        yield engine
    finally:
        engine.dispose()


def test_group_guide_slots_are_atomic_across_workers_and_independent_of_payer(guide_database, monkeypatch):
    from open_webui.utils.library import service

    LibraryPaper.__table__.create(guide_database, checkfirst=True)
    LibraryGroupShare.__table__.create(guide_database, checkfirst=True)

    @contextmanager
    def sessions():
        with Session(guide_database, expire_on_commit=False) as db:
            yield db

    monkeypatch.setattr(service, 'get_db', sessions)
    scopes = ('group-a', 'group-b', 'personal')
    with sessions() as db:
        for scope in scopes:
            for index in range(4):
                identity = f'slot-{scope}-{index}'
                owner = 'pi' if scope == 'personal' or index % 2 == 0 else 'member'
                db.add(LibraryPaper(id=identity, user_id=owner, document_id=identity, title=identity,
                    metadata_json={}, created_at=1, updated_at=1))
                db.add(LibraryJob(id=identity, user_id=owner, paper_id=identity, kind='guide', status='queued',
                    options={'_guide_group_id': scope} if scope != 'personal' else {},
                    created_at=index + 1, updated_at=1, lease_until=0))
        db.commit()
    try:
        for scope in scopes:
            with ThreadPoolExecutor(max_workers=4) as pool:
                claims = list(pool.map(lambda index: service.claim_job(f'slot-{scope}-{index}',
                    'pi' if scope == 'personal' or index % 2 == 0 else 'member'), range(4)))
            assert sum(claim is not None for claim in claims) == 3
    finally:
        with sessions() as db:
            db.query(LibraryJob).filter(LibraryJob.id.like('slot-%')).delete(synchronize_session=False)
            db.query(LibraryPaper).filter(LibraryPaper.id.like('slot-%')).delete(synchronize_session=False)
            db.commit()


@pytest.mark.parametrize("cached_pages", [16, 17], ids=["partial-cache", "full-cache"])
def test_guide_estimate_reuses_postgres_cache_containing_nul(guide_database, cached_pages):
    paper = SimpleNamespace(id="paper", user_id="test-user", metadata_json={})
    document = SimpleNamespace(id="document", page_count=17, sha256="test-pdf")
    model_id, language = "vision", "en"
    original_regions = [{"text": "PDF line with NUL \x00 from a legacy extraction"}]
    cached_fingerprints = []
    with Session(guide_database) as db:
        for index in range(cached_pages):
            data = {"regions": [{"text": f"Test page {index + 1}"}], "recognition_key": f"page-{index}"}
            if index == 0:
                data["regions"] = original_regions
            if index == 1:
                # Older pages omit the fingerprint, which must use the raw stored regions.
                data = {"regions": original_regions}
            cached_fingerprints.append(data.get("recognition_key") or guide.cache_key(data["regions"]))
            db.add(LibraryArtifact(
                id=f"page-{index}", paper_id=paper.id, document_id=document.id, user_id=paper.user_id,
                kind="guide_page", cache_key=guide.page_key(document.sha256, model_id, language, {}, index),
                model_id=model_id, source_version="test-revision", data=data, created_at=1,
            ))
        db.add(LibraryJob(
            id="pricing-example", paper_id=paper.id, user_id=paper.user_id, kind="guide", model_id=model_id,
            status="completed", created_at=1, updated_at=1,
            result={"pages": 1, "pages_cost": 0.05, "paper_cost": 0.10, "graph_mode": "guide"},
        ))
        if cached_pages == document.page_count:
            db.add(LibraryArtifact(
                id="summary", paper_id=paper.id, document_id=document.id, user_id=paper.user_id,
                kind="guide_paper", cache_key=guide.paper_key(document.sha256, model_id, language, cached_fingerprints),
                model_id=model_id, source_version="test-revision", data={}, created_at=1,
            ))
        db.flush()
        assert db.get(LibraryArtifact, "page-0").data["regions"] == original_regions
        estimate = _estimate(db, paper, document, model_id, language, terms={"glossary": {}, "instructions": ""})

    assert estimate["available"]
    assert (estimate["pages"], estimate["reusable"]) == (document.page_count, cached_pages)
    assert estimate["total"] == (0.15 if cached_pages < document.page_count else 0)
