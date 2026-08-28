#!/usr/bin/env python3
"""Audit historical recovery candidates without performing a restore.

Recovery is permanently stopped.  This file remains only to make the old
candidate selection reproducible for audit; it never opens a database, emits
SQL, or writes a file.  ``--apply`` is intentionally refused.
"""

from __future__ import annotations

import argparse
import json


ALLOW = {
    "25eeb69d-6618-4d5e-aeca-195f5bc4695c",
    "327400db-d9cc-4f6e-9efd-88b127788a84",
    "a4ce8b25-dc1b-4396-9e15-49ac3248a646",
    "6c1b8cc4-89fe-410e-954f-f551f59a9418",
    "41c52075-e2ab-49e4-a18c-0f79882194db",
    "264eb390-68f7-43d6-9c79-ff728a60eede",
    "bd22e421-cbc2-4d4e-bcc9-aea348c3ee86",
    "a4d483a1-1c79-4273-bf15-6dde3d652702",
}


def choose(rows: list[dict]) -> dict:
    decoded = [row for row in rows if row.get("chat") is not None]
    if not decoded:
        raise ValueError("no decoded version")
    return max(
        decoded,
        key=lambda row: (
            int(row.get("updated_at") or 0),
            int((row.get("chat") or {}).get("timestamp") or 0),
            len(json.dumps(row["chat"], ensure_ascii=False)),
        ),
    )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", default="/tmp/chat-candidates-decoded.json")
    parser.add_argument(
        "--apply",
        action="store_true",
        help="deprecated; recovery is disabled and this option always fails",
    )
    args = parser.parse_args()
    if args.apply:
        raise SystemExit(
            "recovery disabled: no restore SQL or database write is permitted"
        )

    with open(args.input, encoding="utf-8") as stream:
        source = {row["id"]: row for row in json.load(stream)}
    for chat_id in sorted(ALLOW):
        row = source.get(chat_id)
        if row is None:
            raise SystemExit(f"missing candidate: {chat_id}")
        best = choose(row["all"])
        messages = best["chat"].get("history", {}).get("messages", {})
        print(f"{chat_id}\t{best['user_id']}\t{best['title']}\t{len(messages)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
