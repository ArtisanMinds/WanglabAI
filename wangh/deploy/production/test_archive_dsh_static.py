"""Compatibility archives retain earlier pages across consecutive releases."""

import base64
import hashlib
import importlib.util
import io
import json
from pathlib import Path
import sys

import pytest


spec = importlib.util.spec_from_file_location("archive_dsh_static", Path(__file__).with_name("archive-dsh-static.py"))
archive = importlib.util.module_from_spec(spec)
spec.loader.exec_module(archive)


def previous_archive(directory, url, body):
    digest = hashlib.sha256(body).hexdigest()
    (directory / "blobs").mkdir(parents=True)
    (directory / "blobs" / digest).write_bytes(body)
    (directory / "manifest.json").write_text(json.dumps({"version": 1, "resources": {
        url: {"sha256": digest, "size": len(body), "content_type": "text/javascript"},
    }}))
    return digest


def capture(monkeypatch, previous, output, url, body):
    class Worker:
        stdin = io.StringIO()
        stdout = io.StringIO(json.dumps({"kind": "resource", "url": url,
            "content_type": "text/javascript", "body": base64.b64encode(body).decode()}) + "\n")

        def wait(self):
            return 0

        def kill(self):
            pass

    monkeypatch.setattr(archive.subprocess, "Popen", lambda *_args, **_kwargs: Worker())
    monkeypatch.setattr(archive.subprocess, "check_output", lambda *_args, **_kwargs: "sha256:fixture-image")
    monkeypatch.setattr(sys, "argv", ["archive-dsh-static.py", "--worker-container", "fixture-worker",
        "--previous-archive", str(previous), "--output", str(output)])
    archive.main()


def test_next_release_retains_unrequested_old_urls_and_adds_current_graph(tmp_path, monkeypatch):
    previous, output = tmp_path / "published", tmp_path / "next"
    old = "/plugins/example/client.lazy.js?rev=alpha"
    new = "/plugins/example/client.lazy.js?rev=rc1"
    digest = previous_archive(previous, old, b"isolated alpha fixture")
    capture(monkeypatch, previous, output, new, b"isolated rc1 fixture")
    manifest = json.loads((output / "manifest.json").read_text())
    assert set(manifest["resources"]) == {old, new}
    assert (output / "blobs" / digest).read_bytes() == b"isolated alpha fixture"
    assert len(manifest["retained_from"]) == 1
    assert archive.verify(output)["resources"] == 2


def test_same_exact_url_with_different_bytes_stops_without_publishing_manifest(tmp_path, monkeypatch):
    previous, output = tmp_path / "published", tmp_path / "conflicting"
    url = "/plugins/example/client.lazy.js?rev=same"
    digest = previous_archive(previous, url, b"isolated old fixture")
    with pytest.raises(ValueError, match="Sources disagree"):
        capture(monkeypatch, previous, output, url, b"isolated different fixture")
    assert not (output / "manifest.json").exists()
    conflict = json.loads((tmp_path / "conflicting-evidence" / "conflicts.json").read_text())
    assert conflict["url"] == url
    assert conflict["previous"]["sha256"] == digest
    assert conflict["current"]["sha256"] != digest


def test_corrupt_published_archive_is_rejected_before_current_capture(tmp_path, monkeypatch):
    previous, output = tmp_path / "published", tmp_path / "next"
    url = "/assets/isolated-fixture-old.js"
    digest = previous_archive(previous, url, b"isolated published fixture")
    (previous / "blobs" / digest).write_bytes(b"corrupt fixture")
    with pytest.raises(ValueError, match="integrity failure"):
        capture(monkeypatch, previous, output, url, b"isolated current fixture")
    assert not (output / "manifest.json").exists()
