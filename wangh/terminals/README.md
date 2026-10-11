# Wanglab Terminals

The Wanglab Terminals service provisions isolated OpenTerminal/DSH agent
containers and exposes their lifecycle and file APIs to the Wanglab control
plane.

File-backed SQLite databases use WAL so lifecycle checks can read while activity
heartbeats are being written. Connections retain the SQLite driver's existing
lock wait budget, including during concurrent journal initialization.
