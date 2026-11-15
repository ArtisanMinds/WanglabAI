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
