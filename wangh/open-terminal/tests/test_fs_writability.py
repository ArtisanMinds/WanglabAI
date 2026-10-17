"""Unsupported effective-ID access checks preserve filesystem visibility rules."""

import importlib
from pathlib import Path
from unittest.mock import Mock

import pytest


@pytest.fixture
def fs_module(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).parents[1]))
    return importlib.import_module("open_terminal.utils.fs")


@pytest.mark.parametrize("error", [TypeError, OSError, NotImplementedError, AttributeError])
@pytest.mark.parametrize("writable", [True, False])
def test_writability_falls_back_when_effective_ids_are_unsupported(
    fs_module, monkeypatch, tmp_path, error, writable
):
    access = Mock(side_effect=[error("unsupported"), writable])
    monkeypatch.setattr(fs_module.os, "access", access)
    assert fs_module.UserFS(home=str(tmp_path))._is_writable_sync(str(tmp_path)) is writable
    assert access.call_args_list[0].kwargs == {"effective_ids": True}
    assert access.call_args_list[1].kwargs == {}


def test_writability_never_checks_another_users_home(fs_module, monkeypatch):
    access = Mock()
    monkeypatch.setattr(fs_module.os, "access", access)
    fs = fs_module.UserFS(username="alice", home="/home/alice")
    assert fs._is_writable_sync("/home/bob/private.txt") is False
    access.assert_not_called()
