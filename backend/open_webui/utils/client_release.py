"""Release metadata negotiated by browser clients before automatic updates."""

CLIENT_BUILD_HEADER = "X-Wanglab-Client-Build"
DSH_WIRE_VERSION = "rc1"


def client_release_response(version, deployment_id, build_hash, client_build=None):
    """Expose the real release without instructing an unnegotiated page to reload."""
    release = {
        "version": version,
        "deployment_id": deployment_id,
        "build_hash": build_hash,
    }
    negotiated = isinstance(client_build, str) and bool(client_build.strip())
    return {
        **{key: value if negotiated else None for key, value in release.items()},
        "release": release,
        "dsh_wire_version": DSH_WIRE_VERSION,
    }
