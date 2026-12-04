# Wanglab Terminals

The Wanglab Terminals service provisions isolated OpenTerminal/DSH agent
containers and exposes their lifecycle and file APIs to the Wanglab control
plane.

The local source adopts **0.5.2** fixes from `subproject/terminals` at
`d8532cf814f52c45ef9e096e725f3ae5e399093d`. The Wanglab package remains
`terminals`, and its existing policy APIs, database, container names and workspace
paths remain the integration contract. The upstream template/Machines routes
and workspace-retention deletion are not enabled by this adaptation.

Saved policies and the default executor apply the administrator's current CPU,
memory and storage caps when provisioning. Smaller policy limits are kept;
Kubernetes PVC quantities preserve their native units. This does not resize a
running container or an existing PVC. Agent persistent files retain the existing
XFS quota adapter in `wangh/runtime/terminals_backend.py`.

Startup waits for `/health` for `TERMINALS_PROVISION_TIMEOUT_SECONDS` (default
120). A timeout fails the request and removes only a container created by that
attempt; saved files and adopted containers remain. `MACHINES_*` environment
aliases are accepted, with the existing `TERMINALS_*` settings taking precedence.

Extra Docker mounts accept the upstream `isolated: true` flag. The default user
context receives a distinct user subdirectory; conversation contexts use the
existing deterministic container name. Existing mounts stay shared unless the
flag is set. Private Agent executors continue to omit all global extra mounts.

Build with the root `Dockerfile` target `wanglab` or
`docker build -f wangh/runtime/terminals.Dockerfile .`. Both install this source
and copy `wangh/runtime/terminals_backend.py` and `terminals_proxy.py` over the
Docker backend and proxy. Resource limits and deployed image references come
from `wangh/deploy/production/compose.json`; this source update does not deploy
or change existing data.

File-backed SQLite databases use WAL so lifecycle checks can read while activity
heartbeats are being written. Connections retain the SQLite driver's existing
lock wait budget, including during concurrent journal initialization.
