"""Graph navigation reuses saved evidence and the catalog's permission scope."""
import time
import uuid
from collections import Counter

import httpx
import pytest

from test_library_api import setup
from test_library_management import _paper, _folder
from test_library_groups import act, client, lab, parsed_paper  # noqa: F401
from open_webui.models.library import LibraryPaper, LibraryBlock, LibraryDocument, LibraryArtifact, LibraryGroupShare
from open_webui.utils.library import groups
from open_webui.utils.library.graph_analysis import graph_evidence


@pytest.mark.asyncio
async def test_graph_scope_matches_bookshelves_tags_and_favorites_without_foreign_access(setup):
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=setup.app), base_url='http://library') as client:
        parent = await _folder(client, 'Scope')
        child = await _folder(client, 'Nested', parent['id'])
        chosen = await _paper(client, setup, 'Chosen', folder_id=child['id'], tags=['a', 'b'], favorite=True)
        await _paper(client, setup, 'Wrong tag', folder_id=parent['id'], tags=['a'], favorite=True)
        await _paper(client, setup, 'Outside', tags=['a', 'b'], favorite=True)
        form = {'folder_id': parent['id'], 'tags': ['a', 'b'], 'favorite': True}
        result = await client.post('/library/graph', json=form)
        assert result.status_code == 200, result.text
        assert [p['id'] for p in result.json()['papers']] == [chosen['id']]
        setup.user.id = 'bob'
        assert (await client.post('/library/graph', json={'paper_ids': [chosen['id']]})).status_code == 404
        assert (await client.post('/library/graph', json=form)).status_code == 404
        assert (await client.post('/library/graph', json={})).json()['papers'] == []


@pytest.mark.asyncio
async def test_author_homonyms_stay_separate_orcid_links_and_doi_citations_are_grounded(setup):
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=setup.app), base_url='http://library') as client:
        papers = [await _paper(client, setup, f'Paper {i}') for i in range(2)]
        with setup.db() as db:
            for i, item in enumerate(papers):
                p = db.get(LibraryPaper, item['id'])
                p.metadata_json = {'bib': {'doi': f'10.1000/paper{i}', 'year': 2020 + i, 'authors': [
                    {'name': 'Alex Smith'}, {'name': 'Known Researcher', 'orcid': '0000-0002-1825-0097', 'affiliation': ['Example Institute']}],
                    'references': [{'doi': '10.1000/external'}, {'doi':'10.1000/external'}]
                                  + ([{'doi': '10.1000/paper1'}] if i == 0 else [])}}
            db.commit()
        result = (await client.post('/library/graph', json={})).json()
        smiths = [n for n in result['nodes'] if n['name'] == 'Alex Smith']
        assert len(smiths) == 2 and {n['name_detail'] for n in smiths} == {'Paper 0', 'Paper 1'}
        known = [n for n in result['nodes'] if n['name'] == 'Known Researcher']
        assert len(known) == 1 and len(known[0]['paper_ids']) == 2
        cites = [e for e in result['edges'] if e['kind'] == 'citation']
        assert len(cites) == 1
        assert cites[0]['source'] == 'paper:' + papers[0]['id']
        assert cites[0]['target'] == 'paper:' + papers[1]['id']
        assert not any(e['kind'] == 'knowledge' for e in result['edges'])
        works = {p['id']: p for p in result['papers']}
        assert works[papers[0]['id']]['year'] == 2020
        assert works[papers[0]['id']]['related'] == [{'paper_id': papers[1]['id'], 'shared_references': 1}]


@pytest.mark.asyncio
async def test_authorship_and_affiliations_merge_only_within_the_selected_papers(setup):
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=setup.app), base_url='http://library') as client:
        first, second, third = [await _paper(client, setup, title) for title in ('First', 'Second', 'Third')]
        location = 'School of Engineering, University of Toronto, Toronto, Canada'
        with setup.db() as db:
            for paper, name, affiliations in (
                (first, 'Sam Rivera', [location, 'University of Toronto']),
                (second, 'Rivera, Sam', [location]),
                (third, 'Sam Rivera', ['University of Melbourne, Melbourne, Australia']),
            ):
                db.get(LibraryPaper, paper['id']).metadata_json = {'bib': {'authors': [
                    {'name': name, 'affiliation': affiliations}]}}
            db.commit()
        response = await client.post('/library/graph', json={})
        assert response.status_code == 200, response.text
        graph = response.json()
        publications = {first['id'], second['id']}
        authors = [n for n in graph['nodes'] if n['kind'] == 'author']
        assert len(authors) == 2
        merged, = [n for n in authors if set(n['paper_ids']) == publications]
        assert {merged['name'], *merged['aliases']} == {'Sam Rivera', 'Rivera, Sam'}
        assert {p['id'] for p in graph['papers'] if p['authors'][0]['id'] == merged['id']} == publications
        affiliation, = [e for e in graph['edges'] if e['source'] == merged['id'] and e['kind'] == 'affiliation']
        assert affiliation['weight'] == 2 and set(affiliation['paper_ids']) == publications
        works = [e for e in graph['edges'] if e['source'] == merged['id'] and e['kind'] == 'authorship']
        assert {e['target'] for e in works} == {f'paper:{identity}' for identity in publications}
        scoped = (await client.post('/library/graph', json={'paper_ids': [first['id']]})).json()
        author, = [n for n in scoped['nodes'] if n['kind'] == 'author']
        assert author['name'] == 'Sam Rivera' and not author.get('aliases')
        assert author['paper_ids'] == [first['id']]


@pytest.mark.asyncio
async def test_co_citation_is_scoped_and_counts_each_citing_paper_once(setup):
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=setup.app), base_url='http://library') as client:
        first, second, citing = [await _paper(client, setup, title) for title in ('First', 'Second', 'Citing')]
        with setup.db() as db:
            for item, doi in ((first, '10.1000/first'), (second, '10.1000/second')):
                db.get(LibraryPaper, item['id']).metadata_json = {'bib': {'doi': doi}}
            paper = db.get(LibraryPaper, citing['id'])
            doc = db.get(LibraryDocument, paper.document_id)
            paper.metadata_json = {'bib': {'references': [{'doi': '10.1000/first'}, {'doi': '10.1000/second'}]}}
            db.add(LibraryArtifact(id=str(uuid.uuid4()), user_id='alice', paper_id=paper.id,
                document_id=doc.id, kind='references', cache_key='saved-references',
                source_version=f'{doc.sha256}:{doc.parse_version}',
                data={'items': [{'doi': '10.1000/first', 'page_index': 0}]}, created_at=1))
            db.commit()
        result = (await client.post('/library/graph', json={})).json()
        edge, = [edge for edge in result['edges'] if edge['kind'] == 'co_citation']
        assert edge['weight'] == 1 and edge['paper_ids'] == [citing['id']]
        assert {edge['source'], edge['target']} == {f"paper:{first['id']}", f"paper:{second['id']}"}
        direct = next(edge for edge in result['edges'] if edge['kind'] == 'citation' and edge['target'] == f"paper:{first['id']}")
        assert direct['sources'][0]['viewer_url'] == f"/library/papers/{citing['id']}?page=1"
        scoped = (await client.post('/library/graph', json={'paper_ids': [first['id'], second['id']]})).json()
        assert not scoped['edges']


@pytest.mark.asyncio
async def test_graph_discards_old_revisions_and_unsupported_relations(setup):
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=setup.app), base_url='http://library') as client:
        paper = await _paper(client, setup, 'Evidence')
        with setup.db() as db:
            document = db.get(LibraryDocument, paper['document_id'])
            block = db.query(LibraryBlock).filter_by(document_id=document.id).first()
            block.text = 'Alpha uses Beta.'
            raw = {'entities': [{'id': 'alpha', 'label': 'Alpha', 'block_ids': [block.id]},
                                {'id': 'beta', 'label': 'Beta', 'block_ids': [block.id]}],
                   'relations': [{'source': 'alpha', 'target': 'beta', 'predicate': 'uses',
                                  'evidence': [{'block_id': block.id, 'quote': 'Alpha uses Beta'}]},
                                 {'source': 'alpha', 'target': 'beta', 'predicate': 'causes',
                                  'evidence': [{'block_id': block.id, 'quote': 'Invented cause'}]}]}
            db.add(LibraryArtifact(id=str(uuid.uuid4()), user_id='alice', paper_id=paper['id'],
                document_id=document.id, kind='graph', cache_key='synthetic', model_id='fixture',
                source_version=f'{document.sha256}:{document.parse_version}', data=raw, created_at=int(time.time())))
            db.commit()
            graph = graph_evidence(db, 'alice', [paper['id']])
            assert len(graph['relations']) == 1 and graph['relations'][0]['predicate'] == 'uses'
            from open_webui.utils.library.graph_analysis import analyze
            result = analyze(db, 'alice', paper_ids=[paper['id']])
            assert {n['name'] for n in result['nodes'] if n['kind'] == 'knowledge'} == {'Alpha', 'Beta'}
            assert graph_evidence(db, 'bob', [paper['id']])['entities'] == []
            document.parse_version = 'new-version'
            db.commit()
            assert graph_evidence(db, 'alice', [paper['id']])['entities'] == []


@pytest.mark.asyncio
async def test_empty_current_graph_is_not_a_missing_guide_or_vector_index(setup):
    from open_webui.utils.library.tools import paper_record
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=setup.app), base_url="http://library") as client:
        indexed = await _paper(client, setup, "No supported entities")
        missing = await _paper(client, setup, "Never indexed")
        with setup.db() as db:
            doc = db.get(LibraryDocument, indexed["document_id"])
            db.add(LibraryArtifact(id="empty-graph", user_id="alice", paper_id=indexed["id"], document_id=doc.id,
                   kind="graph", cache_key="empty", source_version=f"{doc.sha256}:{doc.parse_version}",
                   data={"entities": [], "relations": []}, created_at=1))
            db.commit()
            graph = paper_record(db, "alice", indexed["id"], ["graph"])["graph"]
            assert graph["status"] == "no_results" and not graph["entities"]
            assert paper_record(db, "alice", missing["id"], ["graph"])["graph"]["status"] == "not_indexed"
        report = (await client.post("/library/graph", json={})).json()
        assert {p["id"]: p["graph_ready"] for p in report["papers"]} == {indexed["id"]: True, missing["id"]: False}
        assert report["summary"]["graph_papers"] == 1


@pytest.mark.asyncio
async def test_graph_resolves_affiliation_ids_and_current_saved_reference_items(setup):
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=setup.app), base_url='http://library') as client:
        first, second, stale_target = [await _paper(client, setup, f'Reference fixture {i}') for i in range(3)]
        with setup.db() as db:
            source = db.get(LibraryPaper, first['id'])
            source.metadata_json = {'bib': {'authors': [{'name': 'Ada', 'affiliation_ids': ['lab-a'],
                'affiliation': ['Lab A']}], 'affiliations': [{'id': 'lab-a', 'name': 'Lab A'},
                {'id': 'unrelated', 'name': 'Unrelated Institute'}], 'references': [{'doi': '10.1000/current'}]}}
            db.get(LibraryPaper, second['id']).metadata_json = {'bib': {'doi': '10.1000/current'}}
            db.get(LibraryPaper, stale_target['id']).metadata_json = {'bib': {'doi': '10.1000/stale'}}
            document = db.get(LibraryDocument, first['document_id'])
            for version, items, stamp in [(f'{document.sha256}:{document.parse_version}',
                    [{'doi': '10.1000/current'}], 1), ('old:version', [{'doi': '10.1000/stale'}], 2)]:
                db.add(LibraryArtifact(id=str(uuid.uuid4()), user_id='alice', paper_id=source.id,
                    document_id=document.id, kind='references', cache_key=str(uuid.uuid4()),
                    source_version=version, data={'items': items}, created_at=stamp))
            db.commit()
        result = (await client.post('/library/graph', json={})).json()
        assert [node['name'] for node in result['nodes'] if node['kind'] == 'institution'] == ['Lab A']
        assert len([edge for edge in result['edges'] if edge['kind'] == 'affiliation']) == 1
        citations = [edge for edge in result['edges'] if edge['kind'] == 'citation']
        assert len(citations) == 1 and citations[0]['target'] == 'paper:' + second['id']
        # The saved guide references work independently of publisher metadata.
        with setup.db() as db:
            source = db.get(LibraryPaper, first['id'])
            source.metadata_json = {'bib': {}}
            db.commit()
        result = (await client.post('/library/graph', json={})).json()
        assert [edge['target'] for edge in result['edges'] if edge['kind'] == 'citation'] == ['paper:' + second['id']]


@pytest.mark.asyncio
async def test_institution_graph_keeps_home_and_collaborators_with_printed_and_ror_names(lab):
    home = 'School of Automation, Southeast University, Nanjing 210096, China'
    harbin = 'Key Laboratory of Robotics, Harbin Institute of Technology, Harbin, China'
    dhaka = 'Department of Engineering, Southeast University, Dhaka, Bangladesh'
    generic = 'School of Engineering, Lakeside University, Lakeside City'
    bib = {
        'affiliations': [{'id': 'home', 'name': home}],
        'authors': [
            {'name': 'Ada', 'affiliation_ids': ['home'], 'affiliation': ['东南大学', harbin, 'HIT']},
            {'name': 'Bina', 'affiliation': [dhaka, '香港中文大学', generic]},
            {'name': 'Chen', 'affiliation': ['Southeast University', '香港中文大学（深圳）',
                                             '南方医科大学', '南京医科大学']},
        ],
    }
    overview = groups._output_institutions(bib, [{'index': 0, 'name': 'Ada'}], ['东南大学'])
    assert set(overview.values()) == {
        'Harbin Institute of Technology', 'Lakeside University',
        'Chinese University of Hong Kong', 'Chinese University of Hong Kong, Shenzhen',
        'Southeast University', 'Southern Medical University', 'Nanjing Medical University',
    }
    assert 'https://ror.org/04ct4d772' not in overview
    assert overview['https://ror.org/00cf0ab87'] == 'Southeast University'
    assert 'ambiguous:southeast university' in overview

    async with client(lab) as http:
        act(lab, 'alice')
        paper = await parsed_paper(lab, http, translated=False)
        with lab.db() as db:
            db.get(LibraryPaper, paper['id']).metadata_json = {'bib': bib}
            db.commit()
        share = await http.post('/library/groups/lab/shares', json={'paper_id': paper['id']})
        assert share.status_code == 200, share.text
        response = await http.post('/library/graph', json={'group_id': 'lab'})
        assert response.status_code == 200, response.text
        graph = response.json()

    nodes = {node['id']: node for node in graph['nodes']}
    names = {name: [] for name in ('Ada', 'Bina', 'Chen')}
    for edge in graph['edges']:
        if edge['kind'] == 'affiliation':
            names[nodes[edge['source']]['name']].append(nodes[edge['target']])
            assert edge['weight'] == 1
    assert {node['name'] for node in names['Ada']} == {'Southeast University', 'Harbin Institute of Technology'}
    assert {node['name'] for node in names['Bina']} == {'Southeast University',
                                                     'Chinese University of Hong Kong', 'Lakeside University'}
    assert {node['name'] for node in names['Chen']} == {'Southeast University',
        'Chinese University of Hong Kong, Shenzhen', 'Southern Medical University', 'Nanjing Medical University'}
    local = next(node for node in names['Ada'] if node['name'] == 'Southeast University')
    unidentified = next(node for node in names['Chen'] if node['name'] == 'Southeast University')
    overseas = next(node for node in names['Bina'] if node['name'] == 'Southeast University')
    assert len({local['id'], unidentified['id'], overseas['id']}) == 3
    assert local['name_detail'] == 'Nanjing' and overseas['name_detail'] == 'Dhaka'
    assert unidentified['name_detail'] == graph['papers'][0]['title']
    assert dhaka in overseas['aliases']
    assert {home, '东南大学'} <= set(local['aliases'])
    assert not unidentified.get('aliases')
    harbin_node = next(node for node in names['Ada'] if node['name'] == 'Harbin Institute of Technology')
    assert {'哈尔滨工业大学', harbin, 'HIT'} <= set(harbin_node['aliases'])
    assert any(generic in node.get('aliases', []) for node in names['Bina'])


def test_affiliations_with_missing_punctuation_do_not_merge_same_name_locations():
    china = 'Southeast University Nanjing 210096 China'
    dhaka = 'Department of Engineering Southeast University Dhaka Bangladesh'
    unknown = 'Department of Engineering Southeast University'
    authors = [{'name': 'Ada', 'affiliation': [china, dhaka, unknown]}]
    _, resolved = groups.affiliation_institutions({'authors': authors})
    assert resolved[china][0] == 'https://ror.org/04ct4d772'
    assert resolved[dhaka][0] == 'https://ror.org/00cf0ab87'
    assert resolved[unknown][0].startswith('ambiguous:')


def test_institution_names_use_the_shared_registry_without_group_settings():
    names = ['Université de Toronto', 'University of Toronto', 'Universidad Nacional Autónoma de México',
             'National Autonomous University of Mexico', 'University of Montreal', 'Université de Montréal']
    _, resolved = groups.affiliation_institutions({'authors': [{'name': 'Author', 'affiliation': names}]})
    assert [resolved[name][0] for name in names] == [f'https://ror.org/{identity}' for identity in (
        '03dbr7087', '03dbr7087', '01tmp8f25', '01tmp8f25', '0161xgx34', '0161xgx34')]


def test_all_author_affiliations_remain_visible(monkeypatch):
    from open_webui.utils.library import graph_analysis

    authors = [{'name': f'Early {i}', 'affiliation': ['Early Institute']} for i in range(4)]
    authors += [{'name': f'Connected {i}', 'affiliation': ['Linked University', f'Individual Institute {i}']}
                for i in range(2)]
    paper = {'id': 'paper', 'title': 'Paper', 'url': '/paper', 'bib': {'authors': authors}}
    monkeypatch.setattr(graph_analysis, '_personal_scope',
                        lambda *args, **kwargs: (1, [paper],
                            {'entities': [], 'relations': [], 'indexed_papers': []}, {}, None))
    graph = graph_analysis.analyze(None, 'alice')
    assert not graph['summary']['truncated']
    institutions = {node['name']: node['id'] for node in graph['nodes'] if node['kind'] == 'institution'}
    assert set(institutions) == {'Early Institute', 'Linked University', 'Individual Institute 0', 'Individual Institute 1'}
    assert sum(edge['target'] == institutions['Linked University'] for edge in graph['edges']) == 2
    assert sum(edge['target'] == institutions['Early Institute'] for edge in graph['edges']) == 4
    assert len([node for node in graph['nodes'] if node['kind'] == 'author']) == len(authors)


@pytest.mark.asyncio
async def test_relation_keeps_its_distinct_current_source_block(setup):
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=setup.app), base_url='http://library') as client:
        paper = await _paper(client, setup, 'Distinct relation evidence')
        with setup.db() as db:
            document = db.get(LibraryDocument, paper['document_id'])
            original = db.query(LibraryBlock).filter_by(document_id=document.id).one()
            original.text = 'Alpha and Beta.'
            proof = LibraryBlock(id='separate-proof', document_id=document.id, user_id='alice', page_index=0,
                block_index=1, text='Alpha uses Beta.', kind='paragraph', bbox=[.1, .3, .8, .4], meta={},
                parse_version=document.parse_version)
            db.add(proof)
            db.add(LibraryArtifact(id=str(uuid.uuid4()), user_id='alice', paper_id=paper['id'],
                document_id=document.id, kind='graph', cache_key='distinct',
                source_version=f'{document.sha256}:{document.parse_version}', created_at=1,
                data={'entities': [{'id': 'alpha', 'label': 'Alpha', 'block_ids': [original.id]},
                                   {'id': 'beta', 'label': 'Beta', 'block_ids': [original.id]}],
                      'relations': [{'source': 'alpha', 'target': 'beta', 'predicate': 'uses',
                        'evidence': [{'block_id': proof.id, 'quote': 'Alpha uses Beta.'}]}]}))
            db.commit()
            graph = graph_evidence(db, 'alice', [paper['id']])
            assert graph['relations'][0]['evidence'][0]['block_id'] == proof.id
            assert graph['relations'][0]['evidence'][0]['paper_id'] == paper['id']


@pytest.mark.asyncio
async def test_dense_knowledge_graph_preserves_all_nodes_and_relations_in_every_view(setup, monkeypatch):
    from open_webui.utils.library import graph_analysis

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=setup.app), base_url='http://library') as client:
        papers = [await _paper(client, setup, f'Dense {i}') for i in range(35)]
        with setup.db() as db:
            for i, paper in enumerate(papers):
                db.get(LibraryPaper, paper['id']).metadata_json = {'bib': {'doi': f'10.1000/dense{i}',
                    'authors': [{'name': 'Ada', 'affiliation': ['Lab A']}],
                    'references': [{'doi': f'10.1000/dense{(i + 1) % len(papers)}'}]}}
            db.commit()
        entities = [{'id': f'entity-{paper["id"]}-{i}', 'label': f'Entity {n}-{i}', 'paper_id': paper['id']}
                    for n, paper in enumerate(papers) for i in range(24)]
        relations = [{'source': entities[k % len(entities)]['id'], 'target': entities[(k + 1) % len(entities)]['id'],
                      'predicate': f'uses {k // len(entities)}', 'evidence': [{'paper_id': papers[0]['id']}]}
                     for k in range(1700)]
        monkeypatch.setattr(graph_analysis, 'graph_evidence', lambda *args, **kwargs:
                            {'entities': entities, 'relations': relations, 'indexed_papers': [p['id'] for p in papers]})
        result = (await client.post('/library/graph', json={})).json()
        kinds = Counter(node['kind'] for node in result['nodes'])
        assert kinds == {'knowledge': len(entities), 'paper': len(papers), 'author': len(papers), 'institution': 1}
        links = Counter(edge['kind'] for edge in result['edges'])
        assert links['knowledge'] == len(relations) and links['citation'] == len(papers)
        assert links['authorship'] == len(papers) and links['affiliation'] == len(papers)
        assert result['summary']['truncated'] is False
        assert result['summary']['total_nodes'] == len(result['nodes'])
        assert result['summary']['total_edges'] == len(result['edges'])
        assert {edge[end] for edge in result['edges'] for end in ('source', 'target')} <= {
            node['id'] for node in result['nodes']}


def _graph_artifact(db, paper, document, entities, relations, *, artifact_id, created_at=1):
    db.add(LibraryArtifact(id=artifact_id, user_id=document.user_id, paper_id=paper['id'], document_id=document.id,
        kind='graph', cache_key=artifact_id, model_id='fixture', created_at=created_at,
        source_version=f'{document.sha256}:{document.parse_version}',
        data={'user_id': document.user_id, 'document_id': document.id, 'parse_version': document.parse_version,
              'entities': entities, 'relations': relations}))


@pytest.mark.asyncio
async def test_same_entity_across_papers_is_one_concept_with_merged_relations(setup):
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=setup.app), base_url='http://library') as client:
        papers = [await _paper(client, setup, f'Merged {i}') for i in range(2)]
        with setup.db() as db:
            for i, paper in enumerate(papers):
                document = db.get(LibraryDocument, paper['document_id'])
                block = db.query(LibraryBlock).filter_by(document_id=document.id).first()
                block.text = 'Situation awareness predicts mental workload in the cockpit.'
                label = 'Situation  Awareness' if i else 'situation awareness'
                _graph_artifact(db, paper, document, [
                    {'id': f'sa{i}', 'label': label, 'type': 'concept', 'block_ids': [block.id]},
                    {'id': f'mw{i}', 'label': 'Mental workload', 'type': 'metric', 'block_ids': [block.id]}],
                    [{'source': f'sa{i}', 'target': f'mw{i}', 'predicate': 'predicts',
                      'evidence': [{'block_id': block.id, 'quote': 'Situation awareness predicts mental workload'}]}],
                    artifact_id=f'merged-{i}')
                db.get(LibraryPaper, paper['id']).metadata_json = {'bib': {'authors': [
                    {'name': 'Known Researcher', 'orcid': '0000-0002-1825-0097', 'affiliation': ['Example Institute']}]}}
            db.commit()
        result = (await client.post('/library/graph', json={})).json()
        knowledge = [node for node in result['nodes'] if node['kind'] == 'knowledge']
        assert len(knowledge) == 2
        concept = next(node for node in knowledge if node['entity_type'] == 'concept')
        assert sorted(concept['paper_ids']) == sorted(p['id'] for p in papers)
        assert concept['evidence'][0]['quote'].startswith('Situation awareness') and 'text' not in concept['evidence'][0]
        edge, = [edge for edge in result['edges'] if edge['kind'] == 'knowledge']
        assert edge['label'] == 'predicts' and edge['weight'] == 2 and len(edge['paper_ids']) == 2
        assert {edge['source'], edge['target']} == {node['id'] for node in knowledge}
        # One ORCID author at one institution is one affiliation, however many papers repeat it.
        assert len([edge for edge in result['edges'] if edge['kind'] == 'affiliation']) == 1


@pytest.mark.asyncio
async def test_group_graph_reads_only_active_published_shares_for_members(lab):
    async with client(lab) as http:
        act(lab, 'alice')
        paper = await parsed_paper(lab, http, translated=False)
        with lab.db() as db:
            document = db.get(LibraryDocument, paper['document_id'])
            db.get(LibraryBlock, 'b0').text = 'Attention shapes workload in control rooms.'
            db.get(LibraryPaper, paper['id']).metadata_json = {'bib': {
                'doi': '10.1000/shared', 'year': 2024, 'authors': [{'name': 'Ada'}]}}
            _graph_artifact(db, paper, document, [
                {'id': 'a', 'label': 'Attention', 'type': 'concept', 'block_ids': ['b0']},
                {'id': 'w', 'label': 'Workload', 'type': 'metric', 'block_ids': ['b0']}],
                [{'id': 'r', 'source': 'a', 'target': 'w', 'predicate': 'shapes',
                  'evidence': [{'block_id': 'b0', 'quote': 'Attention shapes workload'}]}], artifact_id='published')
            db.commit()
        created = await http.post('/library/groups/lab/shares', json={'paper_id': paper['id'], 'tags': ['hf']})
        assert created.status_code == 200, created.text
        share = created.json()
        with lab.db() as db:
            # Later private work in the sharer's own library stays private.
            document = db.get(LibraryDocument, paper['document_id'])
            _graph_artifact(db, paper, document, [
                {'id': 'p', 'label': 'Private idea', 'type': 'concept', 'block_ids': ['b1']}], [],
                artifact_id='private-later', created_at=2)
            db.get(LibraryPaper, paper['id']).metadata_json = {'bib': {'authors': [{'name': 'Private Coauthor'}]}}
            db.commit()

        act(lab, 'bob')
        response = await http.post('/library/graph', json={'group_id': 'lab'})
        assert response.status_code == 200, response.text
        result = response.json()
        work, = result['papers']
        assert work['id'] == work['share_id'] == share['id'] and work['year'] == 2024 and work['graph_ready']
        assert paper['id'] not in str(result)
        assert {n['name'] for n in result['nodes'] if n['kind'] == 'knowledge'} == {'Attention', 'Workload'}
        assert [n['name'] for n in result['nodes'] if n['kind'] == 'author'] == ['Ada']
        assert 'Private' not in str(result)
        edge, = [edge for edge in result['edges'] if edge['kind'] == 'knowledge']
        assert edge['evidence'][0]['share_id'] == share['id'] and edge['evidence'][0]['page'] == 1
        assert set(edge['evidence'][0]) == {'source_id', 'paper_id', 'share_id', 'title', 'page', 'viewer_url', 'quote'}
        theme, = result['communities']
        assert theme['size'] == 2 and theme['paper_ids'] == [share['id']]
        assert result['summary']['semantic_index']['total_blocks'] == 2
        graph = (await http.post('/library/graph', json={'group_id': 'lab', 'include_semantic_index': False})).json()
        coverage = result['summary'].pop('semantic_index')
        assert graph == result
        for scope in ({'group_id': 'lab'}, {'group_id': 'lab', 'tags': ['hf'], 'paper_ids': [share['id']]}):
            assert (await http.post('/library/graph/index-status', json=scope)).json() == coverage
        empty = (await http.post('/library/graph/index-status', json={'group_id': 'lab', 'tags': ['other']})).json()
        assert empty['total_blocks'] == 0
        assert (await http.post('/library/graph', json={'group_id': 'lab', 'tags': ['other']})).json()['papers'] == []
        for query, count in ((share['title'][:4], 1), ('absent title', 0)):
            scoped = (await http.post('/library/graph', json={'group_id': 'lab', 'tags': ['hf'], 'query': query})).json()
            assert len(scoped['papers']) == count

        act(lab, 'carol')
        assert (await http.post('/library/graph', json={'group_id': 'lab'})).status_code == 404
        assert (await http.post('/library/graph/index-status', json={'group_id': 'lab'})).status_code == 404

        act(lab, 'root', 'admin')
        assert (await http.delete(f"/library/groups/shares/{share['id']}")).status_code == 200
        act(lab, 'bob')
        assert (await http.post('/library/graph', json={'group_id': 'lab'})).json()['papers'] == []


def _saved(*papers):
    """A synthetic saved graph: papers of (paper_id, [(name, type, aliases)], [(source, target, predicate)])."""
    entities, relations, sources = [], [], {}
    for paper_id, items, links in papers:
        for name, kind, aliases in items:
            source_id = f'library:{paper_id}:{name}'
            sources[source_id] = {'source_id': source_id, 'block_id': name, 'paper_id': paper_id, 'title': paper_id,
                                  'page_index': 0, 'page': 1, 'bbox': [0, 0, 1, 1], 'text': 'x' * 5000,
                                  'viewer_url': f'/library/papers/{paper_id}?page=1'}
            entities.append({'id': f'{paper_id}:{name}', 'label': name, 'type': kind, 'paper_id': paper_id,
                             'source_ids': [source_id], **({'aliases': aliases} if aliases else {})})
        relations.extend({'source': f'{paper_id}:{a}', 'target': f'{paper_id}:{b}', 'predicate': predicate,
                          'evidence': [{**sources[f'library:{paper_id}:{a}'], 'quote': 'q' * 900}]}
                         for a, b, predicate in links)
    return {'entities': entities, 'relations': relations, 'sources': sources, 'indexed_papers': [p[0] for p in papers]}


@pytest.mark.asyncio
async def test_concepts_merge_by_name_or_same_type_alias_with_slim_evidence_and_themes(setup, monkeypatch):
    from open_webui.utils.library import graph_analysis

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=setup.app), base_url='http://library') as client:
        ids = [(await _paper(client, setup, f'Concepts {i}'))['id'] for i in range(3)]
    a, b, c = ids
    saved = _saved(
        (a, [('Long short-term memory', 'method', ['LSTM']), ('Situation awareness', 'concept', ['SA']),
             ('GRU', 'method', [])], [('Long short-term memory', 'GRU', 'outperforms')]),
        (b, [('LSTM', 'method', []), ('GRU', 'concept', []), ('Kalman filter', 'method', ['KF'])],
         [('LSTM', 'GRU', 'outperforms'), ('LSTM', 'Kalman filter', 'replaces')]),
        (c, [('Simulated annealing', 'method', ['SA']), ('Kalman filter', 'method', []), ('Tabu search', 'method', [])],
         [('Simulated annealing', 'Tabu search', 'extends')]))
    monkeypatch.setattr(graph_analysis, 'graph_evidence', lambda *args, **kwargs: saved)
    with setup.db() as db:
        result = graph_analysis.analyze(db, 'alice', paper_ids=ids)
    knowledge = {node['name']: node for node in result['nodes'] if node['kind'] == 'knowledge'}
    # LSTM joins through a same-type alias; GRU joins across types by name; "SA" names two concepts.
    assert set(knowledge) == {'Long short-term memory', 'GRU', 'Kalman filter', 'Situation awareness',
                              'Simulated annealing', 'Tabu search'}
    lstm = knowledge['Long short-term memory']
    assert lstm['aliases'] == ['LSTM'] and sorted(lstm['paper_ids']) == sorted([a, b])
    assert knowledge['GRU']['entity_type'] in {'method', 'concept'} and len(knowledge['GRU']['paper_ids']) == 2
    assert knowledge['Kalman filter']['aliases'] == ['KF']
    edges = [edge for edge in result['edges'] if edge['kind'] == 'knowledge']
    merged, = [edge for edge in edges if edge['label'] == 'outperforms']
    assert merged['weight'] == 2 and merged['source'] == lstm['id']
    for proof in [*merged['evidence'], *lstm['evidence']]:
        assert set(proof) == {'source_id', 'paper_id', 'title', 'page', 'viewer_url', 'quote'}
        assert len(proof['quote']) <= 300
    assert all('weight' in edge for edge in result['edges'])
    themes = {community['label']: community for community in result['communities']}
    assert all(set(item) == {'id', 'label', 'size', 'entities', 'paper_ids'} for item in themes.values())
    numbered = {node['name']: node.get('community') for node in knowledge.values()}
    assert numbered['Long short-term memory'] == numbered['GRU'] == numbered['Kalman filter'] is not None
    assert numbered['Simulated annealing'] == numbered['Tabu search'] != numbered['GRU']
    assert numbered['Situation awareness'] is None
    family = next(item for item in result['communities'] if item['id'] == numbered['GRU'])
    assert lstm['id'] in family['entities'] and family['paper_ids'][0] in ids
    # Stable across requests: a fixed seed over sorted input.
    with setup.db() as db:
        assert graph_analysis.analyze(db, 'alice', paper_ids=ids)['communities'] == result['communities']


@pytest.mark.asyncio
async def test_explicit_scope_checks_every_paper_in_one_query(setup):
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=setup.app), base_url='http://library') as client:
        papers = [(await _paper(client, setup, f'Scope {i}'))['id'] for i in range(3)]
        assert len((await client.post('/library/graph', json={'paper_ids': papers})).json()['papers']) == 3
        missing = await client.post('/library/graph', json={'paper_ids': [*papers, 'absent']})
        assert missing.status_code == 404


@pytest.mark.asyncio
async def test_graph_and_index_status_include_every_authorized_paper_above_one_hundred(lab):
    async with client(lab) as http:
        act(lab, 'alice')
        papers = [await _paper(http, lab, f'Bulk {index}', favorite=True) for index in range(105)]
        outside = await _paper(http, lab, 'Outside type')
        with lab.db() as db:
            for index, paper in enumerate([*papers, outside]):
                row = db.get(LibraryPaper, paper['id'])
                row.metadata_json = {'bib': {'article_type': 'review' if index < len(papers) else 'research'}}
                row.updated_at = index
                document = db.get(LibraryDocument, paper['document_id'])
                db.add(LibraryGroupShare(id=f'bulk-{index}', group_id='lab', user_id='alice', paper_id=row.id,
                    document_id=document.id, sha256=document.sha256, title=row.title, note='',
                    created_at=index, updated_at=index,
                    data={'bib': row.metadata_json['bib'], 'published_complete': True,
                          'parse_version': document.parse_version}))
            for identity, group_id, revoked in (('foreign', 'other-group', None), ('revoked', 'lab', 1)):
                db.add(LibraryGroupShare(id=identity, group_id=group_id, user_id='alice', paper_id=row.id,
                    document_id=document.id, sha256=document.sha256, title=row.title, note='',
                    created_at=1000, updated_at=1000, revoked_at=revoked,
                    data={'bib': {'article_type': 'review'}, 'published_complete': True,
                          'parse_version': document.parse_version}))
            db.commit()

        for group_scope in (False, True):
            act(lab, 'bob' if group_scope else 'alice')
            selected = [f'bulk-{index}' for index in range(len(papers))] if group_scope else [p['id'] for p in papers]
            base = {'group_id': 'lab'} if group_scope else {}
            for scope in ({**base, 'article_type': 'review'}, {**base, 'paper_ids': selected}):
                response = await http.post('/library/graph', json=scope)
                assert response.status_code == 200, response.text
                graph = response.json()
                assert {paper['id'] for paper in graph['papers']} == set(selected)
                assert graph['summary']['total_papers'] == graph['summary']['shown_papers'] == len(papers)
                assert graph['summary']['truncated'] is False
                assert graph['summary']['semantic_index']['total_blocks'] == len(papers)
                coverage = await http.post('/library/graph/index-status', json=scope)
                assert coverage.status_code == 200, coverage.text
                assert coverage.json() == graph['summary']['semantic_index']
            filtered = (await http.post('/library/graph', json={**base, 'article_type': 'research'})).json()
            assert len(filtered['papers']) == 1

        act(lab, 'carol')
        assert (await http.post('/library/graph', json={'group_id': 'lab'})).status_code == 404
        assert (await http.post('/library/graph/index-status', json={'group_id': 'lab'})).status_code == 404
        assert (await http.post('/library/graph', json={'paper_ids': [p['id'] for p in papers]})).status_code == 404


def test_every_theme_can_be_selected_above_forty_communities(monkeypatch):
    from open_webui.utils.library import graph_analysis

    papers = [{'id': f'paper-{index}', 'title': f'Theme {index}', 'url': '', 'bib': {}} for index in range(45)]
    saved = _saved(*[(paper['id'], [(f'Topic {index}', 'concept', []), (f'Method {index}', 'method', [])],
                     [(f'Topic {index}', f'Method {index}', 'uses')]) for index, paper in enumerate(papers)])
    monkeypatch.setattr(graph_analysis, '_personal_scope',
                        lambda *args, **kwargs: (len(papers), papers, saved, {}, None))
    graph = graph_analysis.analyze(None, 'alice')
    assert len(graph['communities']) == len(papers)
    knowledge = [node for node in graph['nodes'] if node['kind'] == 'knowledge']
    assert {node['community'] for node in knowledge} == {theme['id'] for theme in graph['communities']}
    for theme in graph['communities']:
        members = [node for node in knowledge if node['community'] == theme['id']]
        assert len(members) == theme['size'] == 2
        assert {node['id'] for node in members} == set(theme['entities'])
