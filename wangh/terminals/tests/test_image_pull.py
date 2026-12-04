from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from aiodocker.exceptions import DockerError
from terminals.config import settings
from terminals.utils import image_pull
from terminals.backends.base import ProvisioningError


@pytest.mark.asyncio
async def test_never_rejects_missing_image_without_pulling(monkeypatch):
    monkeypatch.setattr(settings, 'image_pull_policy', 'Never')
    images = SimpleNamespace(inspect=AsyncMock(side_effect=DockerError(404, {'message': 'missing'})), pull=AsyncMock())
    with pytest.raises(ProvisioningError, match='not present'):
        await image_pull.ensure_docker_image(SimpleNamespace(images=images), 'executor:local')
    images.pull.assert_not_awaited()


@pytest.mark.asyncio
async def test_always_pulls_moving_tag_once_per_interval(monkeypatch):
    monkeypatch.setattr(settings, 'image_pull_policy', '')
    monkeypatch.setattr(settings, 'image_pull_interval_seconds', 3600)
    monkeypatch.setattr(image_pull, '_last_pulled', {})
    monkeypatch.setattr(image_pull, '_locks', {})
    images = SimpleNamespace(inspect=AsyncMock(), pull=AsyncMock())
    for _ in range(2):
        await image_pull.ensure_docker_image(SimpleNamespace(images=images), 'registry:5000/executor')
    images.pull.assert_awaited_once_with('registry:5000/executor', tag='latest')


@pytest.mark.asyncio
async def test_always_uses_local_copy_on_registry_failure(monkeypatch):
    monkeypatch.setattr(settings, 'image_pull_policy', 'Always')
    monkeypatch.setattr(image_pull, '_last_pulled', {})
    monkeypatch.setattr(image_pull, '_locks', {})
    images = SimpleNamespace(inspect=AsyncMock(), pull=AsyncMock(side_effect=DockerError(503, {'message': 'offline'})))
    await image_pull.ensure_docker_image(SimpleNamespace(images=images), 'executor:pinned')
    images.inspect.assert_awaited_once_with('executor:pinned')


@pytest.fixture(params=['source', 'runtime'])
def docker_module(request):
    if request.param == 'source':
        from terminals.backends import docker
        return docker
    import importlib.util
    from pathlib import Path
    import sys
    path = Path(__file__).resolve().parents[2] / 'runtime/terminals_backend.py'
    spec = importlib.util.spec_from_file_location('terminal_startup_backend', path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


@pytest.mark.asyncio
async def test_startup_deadline_reports_failure(docker_module, monkeypatch):
    module = docker_module
    monkeypatch.setattr(settings, 'provision_timeout_seconds', 0.02)

    class UnreadyClient:
        def __init__(self, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            pass

        async def get(self, url):
            return SimpleNamespace(status_code=503)

    monkeypatch.setattr(module.httpx, 'AsyncClient', UnreadyClient)
    service = module.DockerBackend()
    with pytest.raises(ProvisioningError, match='did not become ready'):
        await service._wait_until_ready({
            'host': 'fixture', 'port': 8000, 'instance_name': 'fixture-executor',
        })


@pytest.mark.asyncio
@pytest.mark.parametrize('adopted', [False, True])
async def test_failed_start_removes_only_new_container_and_keeps_files(
    docker_module, monkeypatch, tmp_path, adopted,
):
    module = docker_module
    monkeypatch.setattr(settings, 'docker_data_dir', str(tmp_path))
    monkeypatch.setattr(settings, 'docker_network', '')
    monkeypatch.setattr(module, 'ensure_docker_image', AsyncMock())
    directory = tmp_path / 'user-a'
    directory.mkdir()
    (directory / 'keep.txt').write_text('saved work')
    container = SimpleNamespace(
        show=AsyncMock(return_value={
            'State': {'Running': True},
            'Config': {'Env': ['OPEN_TERMINAL_API_KEY=existing-key']},
        }),
        delete=AsyncMock(), start=AsyncMock(),
    )
    run = AsyncMock(return_value=container)
    if adopted:
        run.side_effect = DockerError(409, {'message': 'already running'})
    docker = SimpleNamespace(containers=SimpleNamespace(run=run, create=run, get=AsyncMock(return_value=container)))
    service = module.DockerBackend()
    monkeypatch.setattr(service, '_get_docker', AsyncMock(return_value=docker))
    monkeypatch.setattr(service, '_extract_instance_info', AsyncMock(return_value={
        'host': 'fixture', 'port': 8000, 'instance_name': 'fixture-executor',
    }))
    monkeypatch.setattr(service, '_wait_until_ready', AsyncMock(side_effect=ProvisioningError('not ready')))
    monkeypatch.setattr(service, '_apply_due_reset', AsyncMock())
    with pytest.raises(ProvisioningError, match='not ready'):
        await service.ensure_terminal('user-a', spec={'image': 'fixture:local'})
    assert not service._instances
    assert (directory / 'keep.txt').read_text() == 'saved work'
    if adopted:
        container.delete.assert_not_awaited()
    else:
        container.delete.assert_awaited_once_with(force=True)
