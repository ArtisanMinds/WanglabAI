import base64
from types import SimpleNamespace
from unittest.mock import Mock
from pathlib import Path
import pytest
from fastapi import HTTPException
from wangh.runtime import gateway


@pytest.fixture
def files(tmp_path, monkeypatch):
    root = tmp_path / 'workspace'; root.mkdir()
    data = root / 'bytes.bin'; data.write_bytes(bytes(range(256)) * 100)
    outside = tmp_path / 'secret'; outside.write_bytes(b'secret')
    monkeypatch.setenv('AGENT_WORKSPACE', str(root))
    return root, data, outside


def read(claims, path, offset=0, length=100):
    return gateway._executor_fs_operation(claims, {'action': 'readByteRange', 'target': str(path), 'range': {'offset': offset, 'length': length}})


def test_executor_read_range_is_bounded_and_uses_workspace_authority(files):
    root, data, outside = files
    claims = {'cwd': str(root), 'sandbox_mode': 'read-only'}
    assert base64.b64decode(read(claims, data, 250, 10)['content']) == data.read_bytes()[250:260]
    assert read(claims, data, data.stat().st_size + 1, 10)['content'] == ''
    for offset, length in [(-1, 100), (True, 100), (0, True), (0, 0), (0, 8 * 1024 * 1024 + 1)]:
        with pytest.raises(HTTPException): read(claims, data, offset, length)
    with pytest.raises(HTTPException): read(claims, outside)
    with pytest.raises(HTTPException): read(claims, root)
    link = root / 'outside'; link.symlink_to(outside)
    with pytest.raises(HTTPException): read(claims, link)


@pytest.mark.asyncio
async def test_terminal_environment_authenticates_and_uses_the_executor_shell(monkeypatch):
    claims = Mock(return_value={'cwd': '/workspace'})
    monkeypatch.setattr(gateway, '_executor_claims', claims)
    monkeypatch.setenv('SHELL', '/bin/bash')
    request = SimpleNamespace(headers={'authorization': 'signed-executor-token'})
    assert await gateway.executor_terminal_environment(request) == {'platform': 'posix', 'defaultShell': '/bin/bash'}
    claims.assert_called_once_with(request.headers)
