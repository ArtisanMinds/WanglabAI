"""Library folder/tag management uses only the isolated API test database."""

import httpx
import pytest
import json
import os
import subprocess
from datetime import datetime
from types import SimpleNamespace
from sqlalchemy import select
from sqlalchemy.dialects import postgresql

from open_webui.models import library as models
from open_webui.models.folders import Folder
from open_webui.test.unit.test_library_api import PDF, setup  # shared isolated fixtures
from open_webui.utils.library import service, workspace


async def _folder(client, name, parent_id=None):
    response = await client.post('/library/folders', json={"name": name, **({"parent_id": parent_id} if parent_id else {})})
    assert response.status_code == 200, response.text
    return response.json()


async def _paper(client, state, name, *, folder_id=None, tags=(), favorite=False):
    response = await client.post('/library/papers', params={"folder_id": folder_id} if folder_id else {},
        files={"file": (name + '.pdf', PDF + b'\n%' + name.encode(), 'application/pdf')})
    assert response.status_code == 200, response.text
    paper = response.json()
    response = await client.patch(f"/library/papers/{paper['id']}", json={"tags": list(tags), "favorite": favorite})
    assert response.status_code == 200, response.text
    with state.db() as db:
        document = db.get(models.LibraryDocument, paper['document_id'])
        document.status, document.parse_version = 'ready', 'management-fixture'
        db.add(models.LibraryBlock(id='block-' + paper['id'], document_id=document.id, user_id=str(state.user.id),
            page_index=0, block_index=0, text='Synthetic retrieval evidence for ' + name,
            kind='paragraph', bbox=[.1, .1, .8, .2], meta={}, parse_version=document.parse_version))
        db.commit()
    return response.json()


def _ids(response):
    assert response.status_code == 200, response.text
    return {paper['id'] for paper in response.json()['items']}


@pytest.mark.asyncio
async def test_catalog_matches_saved_bibliography_before_document_indexing(setup):
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=setup.app), base_url='http://library') as client:
        shelf = await _folder(client, 'Bibliography shelf')
        first = await _paper(client, setup, 'project file one', folder_id=shelf['id'], favorite=True)
        second = await _paper(client, setup, 'project file two', folder_id=shelf['id'], favorite=True)
        hidden = await _paper(client, setup, 'group reading copy', folder_id=shelf['id'], favorite=True)
        other_shelf = await _paper(client, setup, 'elsewhere', favorite=True)
        setup.user.id = 'bob'
        foreign = await _paper(client, setup, 'foreign record', favorite=True)
        setup.user.id = 'alice'
        with setup.db() as db:
            for stamp, item in enumerate((first, second, hidden, other_shelf, foreign), start=1):
                paper = db.get(models.LibraryPaper, item['id'])
                paper.metadata_json = {'bib': {
                    'title': 'Phase‑Field Optimization', 'title_translation': '相场优化',
                    'venue': 'Journal of Synthetic Textile Physics', 'venue_short': 'J. Synth. Text. Phys.',
                    'authors': [{'given': 'Amelia', 'family': 'Quinn'}, {'name': '张晓'}, 'Lillian Legacy'],
                    'doi': '10.1234/Textile_100', 'keywords_zh': ['织物设计'],
                }}
                paper.created_at = stamp
                paper.search_text = 'stale original label' if item is first else None
                document = db.get(models.LibraryDocument, item['document_id'])
                document.status, document.parse_version = 'uploaded', None
                if item is hidden:
                    paper.metadata_json = {**paper.metadata_json, 'group_share_id': 'synthetic-share'}
            db.commit()

        scoped = {'folder_id': shelf['id'], 'favorite': True}
        expected = {first['id'], second['id']}
        for term in ('optiMIZATION', 'Textile', 'Quinn', 'phase-field optimization', '相场优化', 'Journal of Synthetic Textile Physics',
                     'J Synth Text Phys', 'Quinn, Amelia', '张晓', 'Lillian Legacy', '织物设计',
                     'https://doi.org/10.1234/Textile_100', 'doi: 10.1234/Textile_100'):
            assert _ids(await client.get('/library/papers', params={**scoped, 'query': term})) == expected
        assert _ids(await client.get('/library/papers', params={'query': '相场优化'})) == expected | {other_shelf['id']}
        assert _ids(await client.get('/library/papers', params={**scoped, 'query': '10.1234/Textile%100'})) == set()

        filters = {**scoped, 'query': 'Quinn Synthetic', 'page_size': 1, 'timeline': True, 'sort': 'added:asc'}
        page_one = (await client.get('/library/papers', params=filters)).json()
        second_response = await client.post('/library/papers/search', json={**filters, 'page': 2})
        assert _ids(second_response) == {second['id']}
        page_two = second_response.json()
        assert [item['id'] for item in page_one['items']] == [first['id']]
        assert page_one['total'] == page_two['total'] == 2
        assert page_one['days'] == page_two['days'] == [{'day': '1970-01-01', 'count': 2}]

        passage_search = await client.post('/library/search', json={'query': '相场优化', **scoped})
        assert passage_search.status_code == 200, passage_search.text
        assert passage_search.json()['items'] == []


@pytest.mark.asyncio
async def test_timeline_counts_filtered_days_across_pages_in_shanghai(setup):
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=setup.app), base_url='http://library') as client:
        midnight = int(datetime.fromisoformat('2026-11-18T00:00:00+08:00').timestamp())
        for title, stamp in [('before', midnight - 1), ('boundary', midnight), ('later', midnight + 1), ('other', midnight)]:
            paper = await _paper(client, setup, title, favorite=title != 'other')
            with setup.db() as db:
                db.get(models.LibraryPaper, paper['id']).created_at = stamp
                db.commit()

        params = {'timeline': True, 'favorite': True, 'page_size': 1, 'page': 2}
        response = await client.get('/library/papers', params=params)
        assert response.status_code == 200, response.text
        result = response.json()
        assert result['total'] == 3
        days = [{'day': '2026-11-18', 'count': 2}, {'day': '2026-11-17', 'count': 1}]
        assert result['days'] == days and result['items'][0]['created_at'] == midnight
        result = (await client.get('/library/papers', params={**params, 'page': 1, 'sort': 'added:asc'})).json()
        assert result['days'] == days[::-1] and result['items'][0]['created_at'] == midnight - 1


@pytest.mark.asyncio
async def test_one_root_descendant_folder_scope_and_foreign_owner_denial(setup):
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=setup.app), base_url='http://library') as client:
        first = (await client.get('/library/folders')).json()
        root = first['root_id']
        assert first == (await client.get('/library/folders')).json()
        assert len(first['items']) == 1 and first['items'][0]['is_default']
        parent = await _folder(client, 'Methods')
        child = await _folder(client, 'Nested', parent['id'])
        sibling = await _folder(client, 'Other')
        at_root = await _paper(client, setup, 'at-root')
        at_parent = await _paper(client, setup, 'at-parent', folder_id=parent['id'])
        at_child = await _paper(client, setup, 'at-child', folder_id=child['id'])
        at_sibling = await _paper(client, setup, 'at-sibling', folder_id=sibling['id'])
        setup.user.id = 'bob'
        foreign_root = (await client.get('/library/folders')).json()['root_id']
        foreign = await _paper(client, setup, 'foreign', tags=['foreign-only'])
        setup.user.id = 'alice'
        folders = {folder['id']: folder for folder in (await client.get('/library/folders')).json()['items']}
        assert folders[root]['paper_count'] == 4
        assert folders[root]['direct_paper_count'] == 1
        assert folders[parent['id']]['paper_count'] == 2
        assert folders[child['id']]['paper_count'] == 1
        assert folders[sibling['id']]['paper_count'] == 1
        assert _ids(await client.get('/library/papers', params={'folder_id': parent['id']})) == {at_parent['id'], at_child['id']}
        assert _ids(await client.get('/library/papers', params={'folder_id': root})) == {at_root['id']}
        assert _ids(await client.get('/library/papers')) == {at_root['id'], at_parent['id'], at_child['id'], at_sibling['id']}
        search = await client.post('/library/search', json={'query': 'retrieval evidence', 'folder_id': root})
        assert search.status_code == 200
        assert {item['paper_id'] for item in search.json()['items']} == {at_root['id']}
        assert foreign['id'] not in _ids(await client.get('/library/papers'))
        assert (await client.get('/library/papers', params={'folder_id': foreign_root})).status_code == 404
        assert (await client.get('/library/tags', params={'folder_id': foreign_root})).status_code == 404
        assert (await client.post('/library/search', json={'query': 'retrieval', 'folder_id': foreign_root})).status_code == 404
        with setup.db() as db:
            owned = db.query(Folder).filter_by(user_id='alice').all()
            assert sum(workspace.is_library_folder(folder) for folder in owned) == 1


@pytest.mark.asyncio
async def test_exact_unicode_quoted_tags_counts_and_favorite_combinations(setup):
    unicode_tag, quote_tag, wildcard_tag = '图检索🧪', 'O\'Reilly "研究"', '100%_literal'
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=setup.app), base_url='http://library') as client:
        parent = await _folder(client, 'Tagged')
        child = await _folder(client, 'Child', parent['id'])
        favorite = await _paper(client, setup, 'favorite', folder_id=parent['id'],
            tags=[unicode_tag, quote_tag, quote_tag, wildcard_tag], favorite=True)
        ordinary = await _paper(client, setup, 'ordinary', folder_id=child['id'], tags=[unicode_tag])
        prefix = await _paper(client, setup, 'prefix', tags=[unicode_tag + '-extra', quote_tag + '-extra'])
        deleted = await _paper(client, setup, 'deleted', tags=[unicode_tag, 'deleted-only'])
        assert (await client.delete('/library/papers/' + deleted['id'])).status_code == 200
        setup.user.id = 'bob'
        await _paper(client, setup, 'foreign-tags', tags=[unicode_tag, 'foreign-only'])
        setup.user.id = 'alice'
        counts = {item['name']: item['count'] for item in (await client.get('/library/tags')).json()['items']}
        assert counts == {unicode_tag: 2, quote_tag: 1, wildcard_tag: 1, unicode_tag + '-extra': 1, quote_tag + '-extra': 1}
        scoped = (await client.get('/library/tags', params={'folder_id': parent['id']})).json()
        assert {item['name']: item['count'] for item in scoped['items']} == {unicode_tag: 2, quote_tag: 1, wildcard_tag: 1}
        for tag, expected in [(unicode_tag, {favorite['id'], ordinary['id']}), (quote_tag, {favorite['id']}),
                              (wildcard_tag, {favorite['id']}), ('图检索', set()), ('O\'Reilly', set())]:
            assert _ids(await client.get('/library/papers', params={'tag': tag})) == expected
        assert _ids(await client.get('/library/papers', params={'folder_id': parent['id'], 'tag': unicode_tag, 'favorite': True})) == {favorite['id']}
        assert _ids(await client.get('/library/papers', params={'tag': unicode_tag, 'favorite': False})) == {ordinary['id']}
        assert prefix['id'] not in _ids(await client.get('/library/papers', params={'tag': unicode_tag}))
        search = await client.post('/library/search', json={'query': 'retrieval evidence',
            'folder_id': parent['id'], 'tag': quote_tag, 'favorite': True})
        assert search.status_code == 200, search.text
        assert {item['paper_id'] for item in search.json()['items']} == {favorite['id']}


@pytest.mark.asyncio
async def test_empty_filter_search_never_falls_back_and_root_cannot_be_deleted(setup):
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=setup.app), base_url='http://library') as client:
        root = (await client.get('/library/folders')).json()['root_id']
        empty = await _folder(client, 'Empty')
        populated = await _paper(client, setup, 'existing', tags=['actual'], favorite=True)
        assert (await client.post('/library/search', json={'query': 'retrieval'})).json()['items']
        for filters in [{'folder_id': empty['id']}, {'tag': 'absent'}, {'favorite': False},
                        {'folder_id': root, 'tag': 'absent'},
                        {'tag': 'absent', 'paper_ids': [populated['id']]}]:
            response = await client.post('/library/search', json={'query': 'retrieval', **filters})
            assert response.status_code == 200, response.text
            assert response.json()['status'] == 'no_results' and response.json()['items'] == []
        assert (await client.get('/library/tags', params={'folder_id': empty['id']})).json()['items'] == []
        response = await client.delete('/library/folders/' + root)
        assert response.status_code == 409 and 'root' in response.json()['detail'].lower()
        assert (await client.get('/library/folders')).json()['root_id'] == root


@pytest.mark.asyncio
async def test_move_preserves_tags_favorite_identity_and_source(setup):
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=setup.app), base_url='http://library') as client:
        source = await _folder(client, 'Source')
        target = await _folder(client, 'Target')
        paper = await _paper(client, setup, 'move-me', folder_id=source['id'], tags=['原标签', 'quoted "value"'], favorite=True)
        response = await client.patch('/library/papers/' + paper['id'], json={'folder_id': target['id']})
        assert response.status_code == 200, response.text
        moved = response.json()
        assert moved['id'] == paper['id'] and moved['document_id'] == paper['document_id']
        assert moved['folder_id'] == target['id'] and moved['tags'] == paper['tags'] and moved['favorite'] is True
        assert (await client.get('/library/papers/' + paper['id'] + '/content')).content == PDF + b'\n%move-me'
        assert (await client.get('/library/tags', params={'folder_id': source['id']})).json()['items'] == []
        assert {item['name'] for item in (await client.get('/library/tags', params={'folder_id': target['id']})).json()['items']} == set(paper['tags'])


@pytest.mark.asyncio
async def test_sort_directions_keep_missing_values_last(setup):
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=setup.app), base_url='http://library') as client:
        papers = {name: await _paper(client, setup, name) for name in ('beta', 'alpha', 'gamma', 'blank')}
        records = {'beta': {'year': 2021, 'venue': 'Science Robotics', 'metrics': {'impact_factor': 26.1}},
                   'alpha': {'year': 2024, 'venue': 'IEEE TRO', 'metrics': {'impact_factor': 9.4}},
                   'gamma': {'year': 2019, 'venue_short': 'ICRA'}}
        with setup.db() as db:
            for at, name in enumerate(('beta', 'alpha', 'gamma', 'blank')):
                row = db.get(models.LibraryPaper, papers[name]['id'])
                row.created_at = 1000 + at * 100
                row.updated_at = 9000 - at * 100
            for name, bib in records.items():
                row = db.get(models.LibraryPaper, papers[name]['id'])
                row.metadata_json = {**(row.metadata_json or {}), 'bib': bib}
            db.commit()

        async def order(sort):
            response = await client.get('/library/papers', params={'sort': sort})
            assert response.status_code == 200, response.text
            names = {paper['id']: name for name, paper in papers.items()}
            return [names[item['id']] for item in response.json()['items']]

        assert await order('title') == ['alpha', 'beta', 'blank', 'gamma']
        assert await order('title:desc') == ['gamma', 'blank', 'beta', 'alpha']
        assert await order('year') == ['alpha', 'beta', 'gamma', 'blank']
        assert await order('year:asc') == ['gamma', 'beta', 'alpha', 'blank']
        assert (await order('impact'))[:2] == ['beta', 'alpha']
        assert (await order('impact:asc'))[:2] == ['alpha', 'beta']
        assert await order('journal') == ['gamma', 'alpha', 'beta', 'blank']
        assert await order('journal:desc') == ['beta', 'alpha', 'gamma', 'blank']
        assert await order('added') == ['blank', 'gamma', 'alpha', 'beta']
        assert await order('added:asc') == ['beta', 'alpha', 'gamma', 'blank']
        assert await order('updated') == ['beta', 'alpha', 'gamma', 'blank']
        assert (await client.get('/library/papers', params={'sort': 'status'})).status_code == 422
        assert (await client.get('/library/papers', params={'sort': 'year:sideways'})).status_code == 422


@pytest.mark.asyncio
async def test_legacy_months_sort_with_numeric_months_and_read_as_canonical_metadata(setup):
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=setup.app), base_url='http://library') as client:
        months = {'september': 'September', 'october': 10, 'february': '02', 'unknown': 'fall'}
        papers = {name: await _paper(client, setup, name) for name in months}
        with setup.db() as db:
            for name, month in months.items():
                row = db.get(models.LibraryPaper, papers[name]['id'])
                row.metadata_json = {**row.metadata_json, 'bib': {
                    'year': 2026, 'month': month, 'item_type': 'journal_article',
                    'provenance': {'item_type': 'crossref'}, 'edited': ['year']}}
            db.commit()

        for sort, expected in [('year', ['october', 'september', 'february', 'unknown']),
                               ('year:asc', ['february', 'september', 'october', 'unknown'])]:
            response = await client.get('/library/papers', params={'sort': sort})
            assert response.status_code == 200, response.text
            items = response.json()['items']
            assert [item['id'] for item in items] == [papers[name]['id'] for name in expected]
            record = next(item['metadata']['bib'] for item in items if item['id'] == papers['september']['id'])
            assert record == {'year': 2026, 'month': 9, 'item_type': 'journalArticle',
                              'provenance': {'item_type': 'crossref'}, 'edited': ['year']}
            assert 'month' not in items[-1]['metadata']['bib']


@pytest.mark.asyncio
async def test_bookshelf_multiple_tags_and_legacy_categories_share_search_scope(setup):
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=setup.app), base_url='http://library') as client:
        shelf = await _folder(client, 'Synthetic bookshelf')
        child = await _folder(client, 'Nested shelf', shelf['id'])
        chosen = await _paper(client, setup, 'chosen', folder_id=child['id'], tags=['reader tag'], favorite=True)
        await _paper(client, setup, 'one-tag', folder_id=shelf['id'], tags=['reader tag'], favorite=True)
        await _paper(client, setup, 'outside-shelf', tags=['reader tag', '旧分类'], favorite=True)
        shared = await _paper(client, setup, 'group-entry', tags=['reader tag', '旧分类'], favorite=True)
        with setup.db() as db:
            paper = db.get(models.LibraryPaper, chosen['id'])
            paper.metadata_json = {'bib': {'categories': ['旧分类', 'reader tag'], 'year': 2024}}
            service.refresh_search(paper)
            db.get(models.LibraryPaper, shared['id']).metadata_json = {'group_share_id': 'synthetic-share'}
            db.commit()
        filters = {'folder_id': shelf['id'], 'tags': ['reader tag', '旧分类'], 'favorite': True}
        assert _ids(await client.get('/library/papers', params=filters)) == {chosen['id']}
        response = await client.post('/library/search', json={'query': 'retrieval', **filters})
        assert response.status_code == 200, response.text
        assert {item['paper_id'] for item in response.json()['items']} == {chosen['id']}
        assert shared['id'] not in {item['paper_id'] for item in (await client.post('/library/search', json={'query': 'retrieval'})).json()['items']}
        item = (await client.get('/library/papers/' + chosen['id'])).json()
        assert item['tags'] == ['reader tag', '旧分类']
        counts = (await client.get('/library/tags', params={'folder_id': shelf['id']})).json()['items']
        assert {item['name']: item['count'] for item in counts} == {'reader tag': 2, '旧分类': 1}
        with setup.db() as db:
            rows = service.paper_query(db, 'alice', query='旧分类', **filters).all()
            assert [row.id for row in rows] == [chosen['id']]
        # Editing the unified list preserves user tags and prevents deleted categories returning.
        edited = await client.patch('/library/papers/' + chosen['id'], json={'tags': ['reader tag', 'new tag']})
        assert edited.status_code == 200, edited.text
        assert edited.json()['tags'] == ['reader tag', 'new tag']
        assert edited.json()['metadata']['bib']['year'] == 2024
        assert _ids(await client.get('/library/papers', params=filters)) == set()
        assert (await client.post('/library/search', json={'query': 'retrieval', **filters})).json()['items'] == []
        assert (await client.get('/library/papers', params=[('tags', 'x' * 101)])).status_code == 422
        assert (await client.post('/library/search', json={'query': 'retrieval', 'tags': ['']})).status_code == 422


@pytest.mark.asyncio
async def test_large_personal_tag_filter_is_consistent_across_list_search_and_graph(setup):
    exact = "A,B / + & 中文"
    tags = [exact, *[f"{'中文' * 45}{index}" for index in range(97)], "旧分类"]
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=setup.app), base_url='http://library') as client:
        shelf = await _folder(client, 'Large tag shelf')
        child = await _folder(client, 'Child shelf', shelf['id'])
        chosen = await _paper(client, setup, 'chosen', folder_id=child['id'], tags=tags[:-1], favorite=True)
        await _paper(client, setup, 'missing exact tag', folder_id=child['id'], tags=[*tags[1:], exact + '-extra'], favorite=True)
        await _paper(client, setup, 'other bookshelf', tags=tags, favorite=True)
        await _paper(client, setup, 'not a favorite', folder_id=child['id'], tags=tags, favorite=False)
        shared = await _paper(client, setup, 'group copy', folder_id=child['id'], tags=tags, favorite=True)
        with setup.db() as db:
            db.get(models.LibraryPaper, chosen['id']).metadata_json = {'bib': {'categories': ['旧分类', exact]}}
            db.get(models.LibraryPaper, shared['id']).metadata_json = {'group_share_id': 'synthetic-group'}
            db.commit()

        filters = {'folder_id': shelf['id'], 'tags': tags, 'favorite': True}
        listed = await client.post('/library/papers/search', json={**filters, 'timeline': True, 'sort': 'added:asc'})
        assert _ids(listed) == {chosen['id']} and listed.json()['days'][0]['count'] == 1
        searched = await client.post('/library/search', json={**filters, 'query': 'retrieval'})
        assert searched.status_code == 200, searched.text
        assert {item['paper_id'] for item in searched.json()['items']} == {chosen['id']}
        graph = await client.post('/library/graph', json=filters)
        assert graph.status_code == 200, graph.text
        assert {item['id'] for item in graph.json()['papers']} == {chosen['id']}
        short = {**filters, 'tags': [exact, '旧分类']}
        get = await client.get('/library/papers', params=short)
        post = await client.post('/library/papers/search', json=short)
        assert get.json() == post.json()
        assert (await client.post('/library/graph', json={'tags': ['']})).status_code == 422


@pytest.mark.asyncio
async def test_reading_position_does_not_create_reading_classification(setup):
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=setup.app), base_url='http://library') as client:
        paper = await _paper(client, setup, 'bookmark-only')
        response = await client.patch('/library/papers/' + paper['id'], json={'read_progress': {'page': 1, 'scale': 'page-width'}})
        assert response.status_code == 200, response.text
        assert response.json()['read_progress']['page'] == 1
        assert 'reading_status' not in response.json()['metadata']


@pytest.mark.asyncio
async def test_unified_tags_preserve_full_legacy_lists_and_retired_research_cannot_enqueue(setup):
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=setup.app), base_url='http://library') as client:
        reader_tags = [f'reader-{index}' for index in range(50)]
        categories = [f'legacy-{index}' for index in range(20)]
        paper = await _paper(client, setup, 'full-tag-list', tags=reader_tags)
        with setup.db() as db:
            db.get(models.LibraryPaper, paper['id']).metadata_json = {'bib': {'categories': categories}}
            db.commit()
        combined = (await client.get('/library/papers/' + paper['id'])).json()['tags']
        assert combined == [*reader_tags, *categories]
        response = await client.patch('/library/papers/' + paper['id'], json={'tags': combined})
        assert response.status_code == 200, response.text
        assert response.json()['tags'] == combined
        untagged = await _paper(client, setup, 'untagged')
        response = await client.patch('/library/papers/' + untagged['id'], json={'tags': []})
        assert response.status_code == 200 and response.json()['tags'] == []
        from open_webui.utils.library import metadata

        with setup.db() as db:
            row = db.get(models.LibraryPaper, untagged['id'])
            bib = metadata.merge(row.metadata_json['bib'], {'categories': ['导读标签']}, source='ai')
            assert 'categories' in bib['edited'] and not bib.get('categories')
        response = await client.post('/library/papers/' + paper['id'] + '/jobs', json={'kind': 'research', 'model_id': 'synthetic'})
        assert response.status_code == 422
        assert (await client.post('/library/research', json={'paper_ids': [paper['id']]})).status_code == 404
        with setup.db() as db:
            assert db.query(models.LibraryJob).filter_by(kind='research').count() == 0


@pytest.mark.asyncio
async def test_deleting_a_folder_moves_its_papers_folders_and_conversations_to_the_parent(setup, monkeypatch):
    from open_webui.models.chats import Chat
    moved_chats = []

    async def move_chat(_request, _user, chat_id, folder_id):
        with setup.db() as db:
            db.get(Chat, chat_id).folder_id = folder_id
            db.commit()
        moved_chats.append((chat_id, folder_id))
    monkeypatch.setattr(workspace, 'move_chat', move_chat)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=setup.app), base_url='http://library') as client:
        parent = await _folder(client, 'Parent')
        doomed = await _folder(client, 'Doomed', parent['id'])
        child = await _folder(client, 'Child', doomed['id'])
        inside = await _paper(client, setup, 'inside', folder_id=doomed['id'])
        nested = await _paper(client, setup, 'nested', folder_id=child['id'])
        with setup.db() as db:
            db.add(Chat(id='draft-chat', user_id='alice', title='Q&A', chat={}, meta={}, folder_id=doomed['id'],
                        created_at=1, updated_at=1))
            db.commit()
        response = await client.delete('/library/folders/' + doomed['id'])
        assert response.status_code == 200, response.text
        folders = {folder['id']: folder for folder in (await client.get('/library/folders')).json()['items']}
        assert doomed['id'] not in folders and folders[child['id']]['parent_id'] == parent['id']
        assert (await client.get('/library/papers/' + inside['id'])).json()['folder_id'] == parent['id']
        assert (await client.get('/library/papers/' + nested['id'])).json()['folder_id'] == child['id']
        assert moved_chats == [('draft-chat', parent['id'])]


@pytest.mark.asyncio
async def test_moving_a_paper_moves_its_conversation_unless_it_was_filed_elsewhere(setup, monkeypatch):
    from open_webui.models.chats import Chat
    moved_chats = []

    async def move_chat(_request, _user, chat_id, folder_id):
        moved_chats.append((chat_id, folder_id))
    monkeypatch.setattr(workspace, 'move_chat', move_chat)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=setup.app), base_url='http://library') as client:
        source = await _folder(client, 'Source')
        target = await _folder(client, 'Target')
        followed = await _paper(client, setup, 'followed', folder_id=source['id'])
        elsewhere = await _paper(client, setup, 'elsewhere', folder_id=source['id'])
        foreign = await _paper(client, setup, 'foreign-conversation', folder_id=source['id'])
        stale = await _paper(client, setup, 'stale-association', folder_id=source['id'])
        with setup.db() as db:
            for paper, chat_id, owner, folder_id, meta in (
                (followed, 'legacy-followed', 'alice', source['id'], {}),
                (elsewhere, 'legacy-elsewhere', 'alice', 'outside', {}),
                (foreign, 'legacy-foreign', 'bob', source['id'], {}),
                (stale, 'legacy-stale', 'alice', source['id'], {'library': {'paper_id': followed['id']}}),
            ):
                db.add(Chat(id=chat_id, user_id=owner, title='Q&A', chat={}, meta=meta, folder_id=folder_id, created_at=1, updated_at=1))
                row = db.get(models.LibraryPaper, paper['id'])
                row.metadata_json = {**(row.metadata_json or {}), 'library_chat_id': chat_id}
            db.add(Chat(id='modern-foreign', user_id='bob', title='Q&A', chat={},
                        meta={'library': {'paper_id': followed['id']}}, folder_id=source['id'], created_at=1, updated_at=1))
            db.commit()
        for paper in (stale, foreign, elsewhere):
            response = await client.patch('/library/papers/' + paper['id'], json={'folder_id': target['id']})
            assert response.status_code == 200, response.text
        assert moved_chats == []

        response = await client.patch('/library/papers/' + followed['id'], json={'folder_id': target['id']})
        assert response.status_code == 200, response.text
        assert sorted(moved_chats) == [('legacy-followed', target['id']), ('legacy-stale', target['id'])]


def test_postgres_exact_tag_predicate_in_isolated_temporary_table():
    """Optional real dialect execution; temp relation shadows, never edits, app data.

    Enable only with an explicitly selected preview app container. The actual
    service builds every predicate; the container supplies its own connection
    credentials internally and returns only synthetic fixture row IDs.
    """
    container = os.environ.get('LIBRARY_TEST_POSTGRES_CONTAINER')
    if not container:
        pytest.skip('Set LIBRARY_TEST_POSTGRES_CONTAINER for isolated PostgreSQL execution')
    assert container == 'wanglabai-library-webui', 'Use only the isolated Library preview'
    dialect = postgresql.dialect(paramstyle='pyformat')
    db = SimpleNamespace(get_bind=lambda: SimpleNamespace(dialect=dialect))
    fixtures = [
        {'id': 'favorite', 'user_id': 'alice', 'tags': ['图检索🧪', 'O\'Reilly "研究"', '100%_literal'], 'favorite': True, 'deleted_at': None},
        {'id': 'ordinary', 'user_id': 'alice', 'tags': ['图检索🧪'], 'favorite': False, 'deleted_at': None},
        {'id': 'prefix', 'user_id': 'alice', 'tags': ['图检索🧪-extra'], 'favorite': False, 'deleted_at': None},
        {'id': 'foreign', 'user_id': 'bob', 'tags': ['图检索🧪'], 'favorite': True, 'deleted_at': None},
        {'id': 'deleted', 'user_id': 'alice', 'tags': ['图检索🧪'], 'favorite': True, 'deleted_at': 1},
    ]
    cases = [({'tag': '图检索🧪'}, ['favorite', 'ordinary']),
             ({'tag': 'O\'Reilly "研究"'}, ['favorite']),
             ({'tag': '100%_literal'}, ['favorite']),
             ({'tags': ['图检索🧪', '100%_literal', '图检索🧪']}, ['favorite']),
             ({'tag': '图检索'}, []),
             ({'tag': '图检索🧪', 'favorite': True}, ['favorite']),
             ({'tag': '图检索🧪', 'favorite': False}, ['ordinary'])]
    statements = []
    for filters, expected in cases:
        statement = select(models.LibraryPaper.id).where(*service.paper_filters(db, 'alice', **filters)).order_by(models.LibraryPaper.id)
        compiled = statement.compile(dialect=dialect, compile_kwargs={'render_postcompile': True})
        assert 'json_array_elements_text' in str(compiled) and '(value)' in str(compiled)
        statements.append({'sql': str(compiled), 'params': compiled.params, 'expected': expected})
    program = '''
import json, os, sys
from sqlalchemy import create_engine, text
payload = json.load(sys.stdin)
engine = create_engine(os.environ['DATABASE_URL'])
with engine.connect() as connection:
    transaction = connection.begin()
    try:
        connection.exec_driver_sql("CREATE TEMP TABLE library_paper (id text, user_id text, tags json, favorite boolean, deleted_at bigint, metadata_json json DEFAULT '{}') ON COMMIT DROP")
        assert connection.exec_driver_sql("SELECT to_regclass('pg_temp.library_paper') IS NOT NULL").scalar()
        for row in payload['fixtures']:
            connection.execute(text('INSERT INTO pg_temp.library_paper (id,user_id,tags,favorite,deleted_at) VALUES (:id,:user_id,CAST(:tags AS json),:favorite,:deleted_at)'), {**row, 'tags': json.dumps(row['tags'])})
        outputs = []
        for case in payload['statements']:
            result = list(connection.exec_driver_sql(case['sql'], case['params']).scalars())
            assert result == case['expected'], (result, case['expected'])
            outputs.append(result)
        print(json.dumps({'dialect': connection.dialect.name, 'temporary_only': True, 'cases': outputs}))
    finally:
        transaction.rollback()
engine.dispose()
'''
    result = subprocess.run(['docker', 'exec', '-i', container, 'python', '-c', program],
        input=json.dumps({'fixtures': fixtures, 'statements': statements}), text=True,
        capture_output=True, timeout=30)
    assert result.returncode == 0, result.stderr
    report = json.loads(result.stdout)
    assert report['dialect'] == 'postgresql' and report['temporary_only']
    assert len(report['cases']) == len(cases)


@pytest.mark.asyncio
async def test_upload_succeeds_while_the_workspace_is_offline(monkeypatch):
    from fastapi import HTTPException
    from open_webui.routers import library as router

    async def offline(request, user, paper_id):
        raise HTTPException(503, "Wanglab Harness workspace is unavailable")
    monkeypatch.setattr(router.workspace, "publish_pdf", offline)
    assert await router._mirror(None, None, "paper") == {"workspace_pending": True}

    async def missing(request, user, paper_id):
        raise HTTPException(404, "Library folder not found")
    monkeypatch.setattr(router.workspace, "publish_pdf", missing)
    with pytest.raises(HTTPException):
        await router._mirror(None, None, "paper")
