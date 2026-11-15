"""Release metadata negotiated by browser clients before automatic updates."""

import json
from functools import lru_cache
from pathlib import Path

CLIENT_BUILD_HEADER = "X-Wanglab-Client-Build"
DSH_WIRE_VERSION = "rc1"


@lru_cache(maxsize=1)
def frontend_release_metadata(build_directory):
    """Read the immutable browser artifact identity once per server process."""
    try:
        metadata = json.loads((Path(build_directory) / "webui-build.json").read_text())
    except (OSError, ValueError):
        return None
    if not isinstance(metadata, dict) or not all(
        isinstance(metadata.get(key), str) and metadata[key].strip()
        for key in ("version", "build_hash")
    ):
        return None
    return {"version": metadata["version"], "build_hash": metadata["build_hash"],
        "deployment_id": metadata["build_hash"]}


def client_release_response(version, deployment_id, build_hash, client_build=None, *, frontend_release=None):
    """Negotiate browser assets separately from the actual backend deployment."""
    release = {
        "version": version,
        "deployment_id": deployment_id,
        "build_hash": build_hash,
    }
    negotiated = isinstance(client_build, str) and bool(client_build.strip())
    # Existing pages compare all three top-level fields when reconnecting.
    # A backend-only patch cannot be adopted by refreshing identical assets.
    browser = frontend_release if frontend_release is not None else release
    return {
        **{key: value if negotiated else None for key, value in browser.items()},
        "release": release,
        "dsh_wire_version": DSH_WIRE_VERSION,
    }
