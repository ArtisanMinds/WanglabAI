"""Per-user memory: extraction after a turn, recall before a DSH prompt.

Storage lives in ``open_webui.models.user_memory`` (Postgres or SQLite).  The
pure ranking/graph logic here works on one user's rows at a time; no module
keeps cross-user state.  Other agents' files call only ``hooks``.
"""
