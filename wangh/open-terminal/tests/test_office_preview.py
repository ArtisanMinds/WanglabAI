import asyncio
import importlib
import io
from pathlib import Path
import zipfile

import pytest
from fastapi import HTTPException


@pytest.fixture
def preview(monkeypatch, tmp_path):
    monkeypatch.syspath_prepend(str(Path(__file__).parents[1]))
    module = importlib.import_module('open_terminal.utils.office_preview')
    module._cache.clear()
    module._versions.clear()
    if module._directory is not None:
        module._directory.cleanup()
        module._directory = None
    monkeypatch.setattr(module.shutil, 'which', lambda name: '/usr/bin/soffice')
    return module


def document(path, content='first'):
    with zipfile.ZipFile(path, 'w') as archive:
        archive.writestr('word/document.xml', content)


@pytest.mark.asyncio
async def test_conversion_reuses_content_and_invalidates_changed_files(preview, monkeypatch, tmp_path):
    calls = []

    class Converter:
        def __init__(self, command, **options):
            calls.append(command)
            directory = Path(command[command.index('--outdir') + 1])
            assert 'MacroSecurityLevel' in (directory / 'profile/user/registrymodifications.xcu').read_text()
            (directory / 'source.pdf').write_bytes(b'%PDF-1.7\n' + str(len(calls)).encode())
        def __enter__(self): return self
        def __exit__(self, *args): pass
        def wait(self, timeout=None): return 0

    monkeypatch.setattr(preview.subprocess, 'Popen', Converter)
    path = tmp_path / 'report.docx'
    document(path)
    for _ in range(2):
        with path.open('rb') as source:
            output = await preview.render_office_preview(source, path.name)
            with output: assert output.read() == b'%PDF-1.7\n1'
    assert len(calls) == 1
    document(path, 'changed')
    with path.open('rb') as source:
        output = await preview.render_office_preview(source, path.name)
        with output: assert output.read() == b'%PDF-1.7\n2'
    assert len(calls) == 2
    with path.open('rb') as source:
        output = await preview.render_office_preview(source, path.name, 'a' * 64)
        output.close()
    assert len(calls) == 2
    # A cached range read never waits for an unrelated LibreOffice process.
    with preview._lock:
        with preview.cached_office_preview('a' * 64) as output:
            assert output.read() == b'%PDF-1.7\n2'
    assert preview.cached_office_preview('b' * 64) is None


@pytest.mark.asyncio
async def test_oversized_and_invalid_sources_do_not_start_a_converter(preview, monkeypatch, tmp_path):
    def forbidden(*args, **kwargs): raise AssertionError('invalid source reached LibreOffice')
    monkeypatch.setattr(preview.subprocess, 'Popen', forbidden)
    path = tmp_path / 'large.doc'
    with path.open('wb') as source: source.truncate(preview.MAX_PREVIEW_BYTES + 1)
    with path.open('rb') as source, pytest.raises(HTTPException) as error:
        await preview.render_office_preview(source, path.name)
    assert error.value.status_code == 413
    path.write_bytes(b'invalid zip')
    with path.open('rb') as source, pytest.raises(HTTPException) as error:
        await preview.render_office_preview(source, 'broken.docx')
    assert error.value.status_code == 422


@pytest.mark.asyncio
async def test_cancellation_closes_completed_output(preview, monkeypatch, tmp_path):
    import threading
    started, finish = threading.Event(), threading.Event()
    output = io.BytesIO(b'%PDF-1.7')
    def convert(*args):
        started.set()
        finish.wait(2)
        return output
    monkeypatch.setattr(preview, '_convert', convert)
    task = asyncio.create_task(preview.render_office_preview(io.BytesIO(), 'a.docx'))
    await asyncio.to_thread(started.wait, 2)
    task.cancel()
    finish.set()
    with pytest.raises(asyncio.CancelledError): await task
    assert output.closed
