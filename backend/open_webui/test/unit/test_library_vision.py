import asyncio
import hashlib
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from open_webui.utils.library import guide, layout, model_gateway, parse, vision
from open_webui.utils.library import source_text


def mixed_pdf(path):
    import pymupdf
    with pymupdf.open() as doc:
        page = doc.new_page(width=400, height=600)
        page.insert_text((30,40), 'Heading spanning the two columns', fontsize=15)
        for x,y,text in [(30,100,'Left one'),(230,100,'Right one'),(30,200,'Left two'),(230,200,'Right two')]:
            page.insert_text((x,y),text,fontsize=11)
        art = pymupdf.open(); p = art.new_page(width=400,height=600)
        p.insert_text((30,80),'SCAN-6842: 18 of 20',fontsize=16)
        p.draw_rect(pymupdf.Rect(220,200,350,320),fill=(0,0.4,1))
        image = p.get_pixmap(matrix=pymupdf.Matrix(2,2))
        scan=doc.new_page(width=440,height=640)
        scan.insert_image(pymupdf.Rect(20,20,420,620),pixmap=image)
        scan.set_cropbox(pymupdf.Rect(20,20,420,620));scan.set_rotation(90)
        doc.new_page(width=400,height=600)
        doc.save(path)
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_sparse_native_page_number_over_scan_is_sent_to_existing_recognition_flow(tmp_path, monkeypatch):
    import pymupdf

    path = tmp_path / "page-number-over-scan.pdf"
    with pymupdf.open() as doc:
        page = doc.new_page(width=400, height=600)
        page.draw_rect(pymupdf.Rect(0, 0, 400, 600), color=(0, 0, 0), fill=(0.98, 0.98, 0.98))
        pixmap = page.get_pixmap()
        page.insert_text((30, 40), "1", fontsize=10)
        page.insert_image(pymupdf.Rect(0, 0, 400, 600), pixmap=pixmap)
        doc.save(path)

    with pymupdf.open(path) as doc:
        assert source_text.has_sparse_native_text_over_image(doc[0])

    monkeypatch.setattr(source_text, "ocr_textpage", lambda page, language=None: None)
    parsed = parse.parse_pdf(path, document_id="sparse-scan", user_id="test")
    assert parsed["pages"][0]["extraction"] == "needs_ocr"
    assert parsed["metadata"]["needs_recognition_pages"] == [0]
    assert parsed["metadata"]["complete"] is False

    # Local OCR may return a page containing only the existing page number.
    # That must not certify the scan image as fully recognized.
    monkeypatch.setattr(source_text, "ocr_textpage", lambda page, language=None: page.get_textpage())
    parsed_with_partial_ocr = parse.parse_pdf(path, document_id="sparse-scan", user_id="test")
    assert parsed_with_partial_ocr["pages"][0]["extraction"] == "needs_ocr"
    assert parsed_with_partial_ocr["metadata"]["needs_recognition_pages"] == [0]
    assert parsed_with_partial_ocr["metadata"]["complete"] is False


def test_text_page_with_large_figure_is_not_sparse_native_scan(tmp_path):
    import pymupdf

    path = tmp_path / "text-and-figure.pdf"
    paragraph = ("A full text paragraph explains the method, its dataset, and the measured result. "
                 "The figure below compares the experimental conditions and outcomes in detail.")
    with pymupdf.open() as doc:
        page = doc.new_page(width=400, height=600)
        page.insert_textbox(pymupdf.Rect(30, 40, 370, 130), paragraph, fontsize=11)
        page.draw_rect(pymupdf.Rect(30, 180, 370, 560), fill=(0.1, 0.4, 0.8))
        doc.save(path)

    with pymupdf.open(path) as doc:
        assert not source_text.has_sparse_native_text_over_image(doc[0])


def test_sparse_scan_ocr_preserves_native_text_and_only_ocr_image_regions(tmp_path, monkeypatch):
    import pymupdf

    path = tmp_path / "page-number-over-scan.pdf"
    tessdata = tmp_path / "tessdata"
    tessdata.mkdir()
    (tessdata / "eng.traineddata").write_bytes(b"fixture")
    with pymupdf.open() as doc:
        page = doc.new_page(width=400, height=600)
        page.draw_rect(pymupdf.Rect(0, 0, 400, 600), fill=(0.98, 0.98, 0.98))
        pixmap = page.get_pixmap()
        page.insert_text((30, 40), "1", fontsize=10)
        page.insert_image(pymupdf.Rect(0, 0, 400, 600), pixmap=pixmap)
        doc.save(path)

    calls = []
    def record_ocr(page, *, full, **kwargs):
        calls.append((full, kwargs.get("language"), kwargs.get("dpi")))
        return object()

    monkeypatch.setattr(pymupdf.Page, "get_textpage_ocr", record_ocr)
    monkeypatch.setenv("LIBRARY_OCR_TESSDATA", str(tessdata))
    monkeypatch.setenv("LIBRARY_OCR_LANGUAGE", "eng")
    with pymupdf.open(path) as doc:
        source_text.ocr_textpage(doc[0])
    assert calls == [(False, "eng", 300)]


def test_ocr_library_failure_keeps_page_on_recognition_path(tmp_path, monkeypatch):
    import pymupdf

    path = tmp_path / "ocr-failure.pdf"
    with pymupdf.open() as doc:
        page = doc.new_page(width=400, height=600)
        page.insert_text((30, 40), "1", fontsize=10)
        page.insert_image(pymupdf.Rect(0, 0, 400, 600), pixmap=page.get_pixmap())
        doc.save(path)

    with pymupdf.open(path) as doc:
        monkeypatch.setenv("LIBRARY_OCR_TESSDATA", str(tmp_path))
        monkeypatch.setattr(pymupdf.Page, "get_textpage_ocr",
                            lambda *args, **kwargs: (_ for _ in ()).throw(
                                pymupdf.mupdf.FzErrorLibrary("tessdata failed")))
        assert source_text.ocr_textpage(doc[0]) is None
    parsed = parse.parse_pdf(path, document_id="ocr-failure", user_id="test")
    assert parsed["pages"][0]["extraction"] == "needs_ocr"
    assert parsed["metadata"]["needs_recognition_pages"] == [0]


def test_mixed_pdf_explicit_scan_page_and_column_reading_order(tmp_path):
    path=tmp_path/'mixed.pdf';mixed_pdf(path)
    result=parse.parse_pdf(path,document_id='d',user_id='u')
    assert [page['extraction'] for page in result['pages']] == ['text_layer','needs_ocr','blank']
    assert result['metadata']['needs_recognition_pages'] == [1]
    assert result['metadata']['complete'] is False
    text='\n'.join(block['text'] for block in result['blocks'])
    assert text.index('Left two') < text.index('Right one')
    assert result['pages'][1]['rotation']==90
    crop=layout.crop_page(path,1)
    assert crop['width'] < crop['height'] # unrotated original coordinates


def test_guide_checks_white_page_and_tiles_without_spending_model_calls(tmp_path):
    import pymupdf

    path = tmp_path / "mixed.pdf"
    mixed_pdf(path)
    tiled_path = tmp_path / "wide-figure.pdf"
    with pymupdf.open() as pdf:
        page = pdf.new_page(width=1400, height=500)
        page.draw_rect(pymupdf.Rect(70, 100, 500, 350), fill=(0, .4, 1))
        pdf.save(tiled_path)
    pages = parse.parse_pdf(path, document_id="d", user_id="u")["pages"]
    figure_page = parse.parse_pdf(tiled_path, document_id="d", user_id="u")["pages"][0]
    assert figure_page["extraction"] == "needs_ocr"
    assert len(layout.page_crops(figure_page)) == 2
    options = {"model_id": "test", "system": "test"}
    complete = AsyncMock(return_value={"text": '{"regions": []}'})
    blank = asyncio.run(guide.read_page(path, pages[2], complete=complete, **options))
    assert blank == {"regions": [], "cost": 0, "tokens": 0, "status": "ready"}
    complete.assert_not_awaited()
    recognized = guide.recognized({"id": "d", "user_id": "u"}, {2: blank}, "test")
    assert recognized["recognized_page_indices"] == [2]
    assert recognized["pages"][0]["extraction"] == "blank" and recognized["blocks"] == []
    # A provider's empty result on a visibly nonblank scan remains a failure.
    with pytest.raises(ValueError, match="recognition_no_text"):
        asyncio.run(guide.read_page(path, pages[1], complete=complete, **options))
    assert complete.await_count == 2

    steps = {}

    async def load_step(key):
        return steps.get(key)

    async def save_step(key, value):
        steps[key] = value

    complete = AsyncMock(return_value={"text": json.dumps({"regions": [
        {"kind": "figure", "label": "Fig. 1", "bbox": [100, 200, 700, 700]}
    ]})})
    result = asyncio.run(guide.read_page(tiled_path, figure_page, complete=complete, load_step=load_step,
                                         save_step=save_step, **options))
    complete.assert_awaited_once()
    assert [value["regions"] == [] for value in steps.values()] == [False, True]
    assert [region["label"] for region in result["regions"]] == ["Fig. 1"]
    replay = asyncio.run(guide.read_page(tiled_path, figure_page, complete=complete, load_step=load_step,
                                         save_step=save_step, **options))
    assert replay == result
    complete.assert_awaited_once()


def test_native_grid_table_preserves_cells_and_no_duplicate_text(tmp_path):
    import pymupdf
    path=tmp_path/'table.pdf'
    with pymupdf.open() as doc:
        page=doc.new_page(width=500,height=500)
        xs=[30,180,330,470];ys=[60,100,140,180]
        for x in xs:page.draw_line((x,60),(x,180))
        for y in ys:page.draw_line((30,y),(470,y))
        for r,row in enumerate([['Method','Count','Recall'],['Hybrid','18','0.90'],['Keyword','12','0.60']]):
            for c,text in enumerate(row):page.insert_text((xs[c]+5,ys[r]+25),text,fontsize=11)
        doc.save(path)
    parsed=parse.parse_pdf(path,document_id='d',user_id='u')
    tables=[b for b in parsed['blocks'] if b['kind']=='table']
    assert len(tables)==1
    assert tables[0]['meta']['rows']==3 and len(tables[0]['meta']['cells'])==9
    assert sum(b['text'].count('Hybrid') for b in parsed['blocks'])==1


def test_recognition_only_scan_then_reuses_saved_page_and_coordinates(tmp_path):
    path=tmp_path/'mixed.pdf';digest=mixed_pdf(path)
    parsed=parse.parse_pdf(path,document_id='d',user_id='u')
    payload={'regions':[{'kind':'paragraph','bbox':[70,100,800,150],'text':'SCAN-6842: 18 of 20'},
                        {'kind':'figure','bbox':[550,333,875,534],'text':''}], 'unreadable':False}
    calls=[];checkpoints={}
    async def complete(model,system,prompt,*,images):
        calls.append((model,json.loads(prompt),images))
        return {'text':json.dumps(payload),'usage':{'total_tokens':12},'provider_response_id':'receipt'}
    async def save(index,value):checkpoints[str(index)]=value
    result=asyncio.run(vision.recognize_pdf(path,document_id='d',user_id='u',expected_sha256=digest,
        model_id='vision-model',complete=complete,existing=parsed,on_page=save))
    assert len(calls)==1 and calls[0][1]['page']==2 and calls[0][2][0].startswith('data:image/png;base64,')
    assert result['recognized_page_indices']==[1] and result['page_errors']==[]
    assert result['blocks'][0]['bbox']==[0.07,0.1,0.8,0.15]
    assert result['pages'][0]['extraction']=='text_layer'
    assert result['metadata']['complete'] is True
    legacy_version = f"pymupdf-2.2-doclayout-v4+page-vision-v1-{model_gateway.cache_key('vision-model')[:12]}"
    assert result['parse_version'] == checkpoints['1']['parse_version'] == legacy_version
    cached={**parsed,'recognized_pages':checkpoints}
    result2=asyncio.run(vision.recognize_pdf(path,document_id='d',user_id='u',expected_sha256=digest,
        model_id='vision-model',complete=complete,existing=cached))
    assert len(calls)==1 and result2['blocks']==result['blocks']


def test_unreadable_page_is_not_reported_success_and_revision_checked(tmp_path):
    path=tmp_path/'mixed.pdf';digest=mixed_pdf(path)
    parsed=parse.parse_pdf(path,document_id='d',user_id='u')
    complete=AsyncMock(return_value={'text':'{"regions":[],"unreadable":true}'})
    result=asyncio.run(vision.recognize_pdf(path,document_id='d',user_id='u',expected_sha256=digest,
        model_id='vision-model',complete=complete,existing=parsed))
    assert result['recognized_page_indices']==[]
    assert result['page_errors']==[{'page_index':1,'error_code':'recognition_page_unreadable'}]
    assert result['pages'][1]['extraction']=='failed'
    with pytest.raises(ValueError,match='document_revision_changed'):
        asyncio.run(vision.recognize_pdf(path,document_id='d',user_id='u',expected_sha256='wrong',model_id='vision-model',complete=complete))
    assert complete.await_count==1


def test_crop_duplicate_merge_and_page_coordinate_mapping():
    sample={'regions':[{'kind':'paragraph','bbox':[100,100,800,800],'text':'Evidence'}]}
    region=vision.validate_regions(sample,[0.5,0,1,0.5])[0]
    assert region['bbox']==[0.55,0.05,0.9,0.4]
    merged=layout.merge_crop_regions([region,{**region,'bbox':[0.54,0.05,0.9,0.4]}])
    assert len(merged)==1 and merged[0]['bbox'][0]==0.54
    partial=layout.merge_crop_regions([
        {'kind':'paragraph','text':'First clause. Overlapping evidence sentence.', 'bbox':[0,0,0.4,0.55]},
        {'kind':'paragraph','text':'Overlapping evidence sentence. Last clause.', 'bbox':[0,0.5,0.4,1]}])
    assert len(partial)==1 and partial[0]['text']=='First clause. Overlapping evidence sentence. Last clause.'
    with pytest.raises(ValueError,match='coordinates'):
        vision.validate_regions({'regions':[{'kind':'paragraph','bbox':[0,0,1200,1000],'text':'x'}]},[0,0,1,1])


def test_table_translation_retains_numeric_cells_and_formula_costs_no_call():
    table={'id':'t','text':'| Method | Count |\n| Hybrid | 18 |','kind':'table','meta':{},'page_index':0,'bbox':[0,0,1,1]}
    good=AsyncMock(return_value={'text':'{"cells":{"0:0":"方法","0:1":"数量","1:0":"混合"}}'})
    result=asyncio.run(model_gateway.translate_block(table,model_id='m',target_language='zh',glossary={},complete=good))
    assert '18' in result['translation']
    bad=AsyncMock(return_value={'text':'{"cells":{"0:0":"方法","0:1":"数量","1:0":"混合19"}}'})
    with pytest.raises(ValueError,match='table_values_changed'):
        asyncio.run(model_gateway.translate_block(table,model_id='m',target_language='zh',glossary={},complete=bad))
    formula={**table,'kind':'formula','text':'E=mc^2','meta':{'formulas':[{'text':'E=mc^2','bbox':[0,0,1,1]}]}}
    complete=AsyncMock()
    result=asyncio.run(model_gateway.translate_block(formula,model_id='m',target_language='zh',glossary={},complete=complete))
    assert result['translation']=='E=mc^2' and result['receipt']['source_preserved']
    complete.assert_not_called()


def test_gateway_multimodal_keeps_payer_and_rejects_text_only_model(monkeypatch):
    import sys
    from starlette.requests import Request
    calls=[]
    async def generate(request,payload,user,**kwargs):
        calls.append((request,payload,user,kwargs))
        return {'id':'vision-receipt','choices':[{'message':{'content':'{"regions":[]}'},'finish_reason':'stop'}]}
    monkeypatch.setitem(sys.modules,'open_webui.routers.openai',SimpleNamespace(generate_chat_completion=generate))
    monkeypatch.setitem(sys.modules,'open_webui.utils.agent_runtime',SimpleNamespace(is_image_model=lambda model:False))
    monkeypatch.setattr(model_gateway, 'text_reasoning_levels', lambda *_args: ())
    app=SimpleNamespace(state=SimpleNamespace(MODELS={
        'vision':{'info':{'meta':{'capabilities':{'vision':True}}}},
        'text':{'info':{'meta':{'capabilities':{'vision':False}}}}}))
    user=SimpleNamespace(id='payer')
    request=Request({'type':'http','app':app,'state':{'chat_id':'not-this-task'}})
    complete=model_gateway.openwebui_complete(request,user,job_id='recognition',purpose='recognize')
    asyncio.run(complete('vision','rules','page',images=['data:image/png;base64,aW1hZ2U=']))
    assert calls[0][2] is user and not hasattr(calls[0][0].state,'chat_id')
    assert calls[0][1]['messages'][1]['content'][1]['type']=='image_url'
    assert calls[0][1]['max_tokens']==16384
    with pytest.raises(ValueError,match='vision_model_required'):
        asyncio.run(complete('text','rules','page',images=['data:image/png;base64,aW1hZ2U=']))
    assert len(calls)==1


def test_recognized_rotated_scan_exports_text_without_painting_figure(tmp_path):
    import pymupdf
    from open_webui.utils.library.render import render_saved_translations
    source=tmp_path/'scan.pdf';mixed_pdf(source)
    block={'id':'scan-b1','page_index':1,'block_index':0,'text':'SCAN-6842: 18 of 20',
           'kind':'paragraph','bbox':[0.07,0.1,0.8,0.15],'meta':{'extraction':'vision'}}
    mono,dual=tmp_path/'mono.pdf',tmp_path/'dual.pdf'
    result=render_saved_translations(source,[block],[{'block_id':'scan-b1','source':block['text'],
        'translation':'Recognized source: 18 of 20.'}],mono,dual,
        {'pages':[{'page_index':1,'regions':[{'kind':'figure','bbox':[0.55,0.333,0.875,0.534]}]}]})
    assert result['status']=='ready' and result['rendered_block_ids']==['scan-b1']
    with pymupdf.open(source) as original,pymupdf.open(mono) as output:
        assert output[1].rotation==90
        assert 'Recognized source: 18 of 20.' in output[1].get_text()
        original[1].set_rotation(0);output[1].set_rotation(0)
        placed=output[1].search_for('Recognized source:')[0]
        expected=pymupdf.Rect(28,60,320,90)
        assert (placed & expected).get_area()/placed.get_area()>0.9
        region=pymupdf.Rect(225,205,345,315)
        assert original[1].get_pixmap(clip=region).samples==output[1].get_pixmap(clip=region).samples


def test_estimated_scan_anchor_does_not_whitewash_partial_source_text(tmp_path):
    import pymupdf
    from open_webui.utils.library.render import render_saved_translations

    source = tmp_path / 'scan.pdf'
    mixed_pdf(source)
    item = {'id': 'partial-box', 'page_index': 1, 'block_index': 0, 'text': 'SCAN-6842: 18 of 20',
            'kind': 'paragraph', 'bbox': [0.075, 0.115, 0.20, 0.135], 'meta': {'extraction': 'vision'}}
    mono, dual = tmp_path / 'mono.pdf', tmp_path / 'dual.pdf'
    result = render_saved_translations(source, [item], [{'block_id': item['id'], 'source': item['text'],
        'translation': 'Recognized source: 18 of 20.', 'target_language': 'en'}], mono, dual)
    assert result['continued_block_ids'] == [item['id']]
    assert result['continuations'][0]['reason'] == 'recognition_anchor_uncertain'
    with pymupdf.open(source) as original, pymupdf.open(mono) as output:
        assert output[1].rotation == original[1].rotation == 90
        assert output[1].get_pixmap().samples == original[1].get_pixmap().samples
        assert 'Source page 2' in output[2].get_text()
        assert 'Recognized source: 18 of 20.' in output[2].get_text()


def test_isolated_parser_reports_its_own_failure_code(tmp_path):
    path = tmp_path / "paper.pdf"
    mixed_pdf(path)
    with pytest.raises(parse.PDFParseError, match="^document_revision_changed$"):
        asyncio.run(parse.parse_pdf_isolated(path, document_id="d", user_id="u", expected_sha256="0" * 64))
