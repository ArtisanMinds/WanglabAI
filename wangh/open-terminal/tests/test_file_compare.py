import asyncio
import importlib
from pathlib import Path
from types import SimpleNamespace

import pytest


@pytest.fixture
def compare_module(monkeypatch):
    root = str(Path(__file__).parents[1])
    monkeypatch.syspath_prepend(root)
    monkeypatch.setenv("PYTHONPATH", root)
    return importlib.import_module("open_terminal.utils.file_compare")


def test_text_compare_reports_additions_and_preserves_line_positions(compare_module, tmp_path):
    old = tmp_path / "old.txt"
    new = tmp_path / "new.txt"
    old.write_text("title\r\nold value\r\nend\r\n")
    new.write_text("title\nnew value\nend\n")
    result = compare_module.compare(str(old), str(new))
    assert (result["additions"], result["deletions"]) == (1, 1)
    changed = [line for line in result["hunks"][0]["lines"] if line["type"] != "context"]
    assert changed[0]["oldNumber"] == 2
    assert changed[1]["newNumber"] == 2
    old.write_text("x = 1\n")
    new.write_text("x=1\n")
    assert compare_module.compare(str(old), str(new), True)["hunks"] == []


def test_docx_comparison_uses_document_text(compare_module, tmp_path):
    from docx import Document
    paths = [tmp_path / "before.docx", tmp_path / "after.docx"]
    for path, value in zip(paths, ["before", "after"]):
        document = Document()
        document.add_paragraph(value)
        document.save(path)
    result = compare_module.compare(*(str(path) for path in paths))
    assert result["additions"] == 1
    assert result["deletions"] == 1
    assert result["original"]["notices"]


def test_binary_and_oversized_files_fail_instead_of_comparing_partial_text(compare_module, tmp_path, monkeypatch):
    path = tmp_path / "file.bin"
    path.write_bytes(b"\x00\x01")
    with pytest.raises(ValueError, match="binary"):
        compare_module.extract(str(path))
    monkeypatch.setattr(compare_module, "MAX_FILE_BYTES", 1)
    with pytest.raises(ValueError, match="limit"):
        compare_module.extract(str(path))


@pytest.mark.asyncio
async def test_comparison_rejects_symlink_outside_authorized_workspace(compare_module, tmp_path):
    root = tmp_path / "workspace"
    root.mkdir()
    outside = tmp_path / "secret.txt"
    outside.write_text("not in this conversation")
    (root / "link.txt").symlink_to(outside)
    async def isfile(path):
        return Path(path).is_file()
    fs = SimpleNamespace(resolve_path=lambda path, cwd: str(root / path), _check_path=lambda path: None, isfile=isfile)
    form = compare_module.CompareRequest(original="link.txt", revised="link.txt", root=str(root))
    with pytest.raises(compare_module.HTTPException) as error:
        await compare_module.run_comparison(None, form, fs)
    assert error.value.status_code == 403


@pytest.mark.asyncio
async def test_comparison_worker_finishes_without_network(compare_module, tmp_path):
    old = tmp_path / "old.txt"
    new = tmp_path / "new.txt"
    old.write_text("before\n")
    new.write_text("after\n")
    async def isfile(path):
        return Path(path).is_file()
    async def receive():
        await asyncio.Event().wait()
    fs = SimpleNamespace(resolve_path=lambda path, cwd: str(tmp_path / path), _check_path=lambda path: None, isfile=isfile, username=None)
    result = await compare_module.run_comparison(
        SimpleNamespace(receive=receive),
        compare_module.CompareRequest(original=str(old), revised=str(new), root=str(tmp_path)), fs,
    )
    assert result["additions"] == 1 and result["deletions"] == 1
