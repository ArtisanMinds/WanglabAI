#!/usr/bin/env python3
"""
Backfill user_subscription and user.aliases from the manual markdown list.

Source of truth:
    tmp/subscription-user-expiry-list.md

Target:
    SQLite database used by the 050 test environment.

Default behavior is dry-run. Use --apply to write changes.
"""

from __future__ import annotations

import argparse
import sqlite3
import sys
import time
import uuid
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Iterable, Optional


DEFAULT_DB_PATH = "/home/SATA/WanglabAI/openwebui-data/webui.db"
DEFAULT_MARKDOWN_PATH = "tmp/subscription-user-expiry-list.md"
DEFAULT_TIMEZONE = "Asia/Shanghai"
DEFAULT_SUBSCRIPTION_CREDIT = "256"
DEFAULT_TRIAL_CREDIT = "8"
DEFAULT_SUBSCRIPTION_INTERVAL_DAYS = 30
DEFAULT_TRIAL_INTERVAL_DAYS = 1
RESET_TIME_OF_DAY_SECONDS = 6 * 60 * 60


@dataclass
class MarkdownRow:
    old_status: str
    target_status: str
    name: str
    email: str
    aliases: str
    plan: str
    ends_at: str
    anchor_at: str
    display_update_at: str
    last_reset_at: str


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Backfill user_subscription from the manual markdown table."
    )
    parser.add_argument(
        "--db-path",
        default=DEFAULT_DB_PATH,
        help=f"SQLite database path (default: {DEFAULT_DB_PATH})",
    )
    parser.add_argument(
        "--markdown-path",
        default=DEFAULT_MARKDOWN_PATH,
        help=f"Markdown source path (default: {DEFAULT_MARKDOWN_PATH})",
    )
    parser.add_argument(
        "--subscription-credit",
        default=DEFAULT_SUBSCRIPTION_CREDIT,
        help="balance_reset_credit to write for subscription records (default: 256)",
    )
    parser.add_argument(
        "--trial-credit",
        default=DEFAULT_TRIAL_CREDIT,
        help="balance_reset_credit to write for trial records (default: 8)",
    )
    parser.add_argument(
        "--apply",
        action="store_true",
        help="Write changes into the database. Default is dry-run.",
    )
    parser.add_argument(
        "--allow-mismatch",
        action="store_true",
        help="Proceed even if markdown users and database users do not match 1:1.",
    )
    parser.add_argument(
        "--skip-aliases",
        action="store_true",
        help="Do not update user.aliases from the markdown list.",
    )
    return parser.parse_args()


def load_markdown_rows(path: Path) -> list[MarkdownRow]:
    rows: list[MarkdownRow] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.startswith("|"):
            continue

        cols = [part.strip() for part in line.strip().split("|")[1:-1]]
        if not cols:
            continue
        if cols[0] == "旧库状态":
            continue
        if cols[0].startswith("---"):
            continue
        if len(cols) != 10:
            continue

        rows.append(
            MarkdownRow(
                old_status=cols[0],
                target_status=cols[1],
                name=cols[2],
                email=cols[3].strip().lower(),
                aliases="" if cols[4] == "-" else cols[4],
                plan="" if cols[5] == "-" else cols[5],
                ends_at="" if cols[6] == "-" else cols[6],
                anchor_at="" if cols[7] == "-" else cols[7],
                display_update_at="" if cols[8] == "-" else cols[8],
                last_reset_at="" if cols[9] == "-" else cols[9],
            )
        )
    return rows


SHANGHAI_TZ_OFFSET = "+0800"


def to_epoch_seconds(raw: str, tz_name: str = DEFAULT_TIMEZONE) -> Optional[int]:
    if not raw:
        return None
    if tz_name != DEFAULT_TIMEZONE:
        raise ValueError(f"unsupported timezone for this script: {tz_name}")
    dt = datetime.strptime(f"{raw} {SHANGHAI_TZ_OFFSET}", "%Y-%m-%d %H:%M:%S %z")
    return int(dt.timestamp())


def is_subscription_row(row: MarkdownRow) -> bool:
    return bool(row.plan)


def normalize_plan(plan: str) -> str:
    return (plan or "").strip().lower()


def get_reset_interval_days_for_plan(plan: str) -> int:
    if normalize_plan(plan) == "trial":
        return DEFAULT_TRIAL_INTERVAL_DAYS
    return DEFAULT_SUBSCRIPTION_INTERVAL_DAYS


def get_reset_credit_for_plan(plan: str, args: argparse.Namespace) -> str:
    if normalize_plan(plan) == "trial":
        return args.trial_credit
    return args.subscription_credit


def fetch_all(
    conn: sqlite3.Connection, query: str, params: Iterable[object] = ()
) -> list[sqlite3.Row]:
    cur = conn.execute(query, tuple(params))
    return cur.fetchall()


def _get_value(row: sqlite3.Row | MarkdownRow, key: str) -> str:
    if isinstance(row, sqlite3.Row):
        return row[key]
    return getattr(row, key)


def print_mismatch(title: str, users: list[sqlite3.Row | MarkdownRow], *, email_attr: str, name_attr: str) -> None:
    print(f"{title}: {len(users)}")
    for row in users:
        print(f"  - {_get_value(row, email_attr)} | {_get_value(row, name_attr)}")


def main() -> int:
    args = parse_args()

    markdown_path = Path(args.markdown_path)
    if not markdown_path.exists():
        print(f"[ERROR] markdown file not found: {markdown_path}")
        return 1

    rows = load_markdown_rows(markdown_path)
    if not rows:
        print(f"[ERROR] no data rows parsed from: {markdown_path}")
        return 1

    now = int(time.time())

    conn = sqlite3.connect(args.db_path)
    conn.row_factory = sqlite3.Row

    db_users = fetch_all(
        conn,
        'SELECT id, TRIM(name) AS name, LOWER(TRIM(email)) AS email, COALESCE(aliases, "") AS aliases FROM "user"',
    )
    db_user_by_email = {row["email"]: row for row in db_users}
    markdown_by_email = {row.email: row for row in rows}

    only_in_db = sorted(
        [row for row in db_users if row["email"] not in markdown_by_email],
        key=lambda row: row["email"],
    )
    only_in_md = sorted(
        [row for row in rows if row.email not in db_user_by_email],
        key=lambda row: row.email,
    )

    if only_in_db or only_in_md:
        print("[WARN] database user list and markdown user list do not match 1:1.")
        if only_in_db:
            print_mismatch(
                "  Users only in database",
                only_in_db,
                email_attr="email",
                name_attr="name",
            )
        if only_in_md:
            print_mismatch(
                "  Users only in markdown",
                only_in_md,
                email_attr="email",
                name_attr="name",
            )
        if not args.allow_mismatch:
            print("[ABORT] rerun with --allow-mismatch if you intentionally want to continue.")
            return 2

    existing_subscriptions = fetch_all(
        conn,
        "SELECT id, user_id, created_at FROM user_subscription",
    )
    existing_sub_by_user_id = {row["user_id"]: row for row in existing_subscriptions}

    alias_updates = 0
    subscription_inserts = 0
    subscription_updates = 0
    subscription_deletes = 0
    active_rows = 0
    expired_rows = 0
    none_rows = 0

    if args.apply:
        conn.execute("BEGIN")

    try:
        for row in rows:
            db_user = db_user_by_email.get(row.email)
            if not db_user:
                continue

            user_id = db_user["id"]
            current_aliases = db_user["aliases"] or ""
            if not args.skip_aliases and current_aliases != row.aliases:
                alias_updates += 1
                if args.apply:
                    conn.execute(
                        'UPDATE "user" SET aliases = ?, updated_at = ? WHERE id = ?',
                        (row.aliases or None, now, user_id),
                    )

            existing_sub = existing_sub_by_user_id.get(user_id)

            if not is_subscription_row(row):
                none_rows += 1
                if existing_sub:
                    subscription_deletes += 1
                    if args.apply:
                        conn.execute(
                            "DELETE FROM user_subscription WHERE user_id = ?",
                            (user_id,),
                        )
                continue

            ends_at = to_epoch_seconds(row.ends_at)
            anchor_at = to_epoch_seconds(row.anchor_at)
            last_reset_at = to_epoch_seconds(row.last_reset_at)

            if ends_at is None or anchor_at is None:
                raise ValueError(
                    f"missing ends_at/anchor_at for subscription row: {row.email}"
                )

            if row.target_status == "已过期":
                expired_rows += 1
            else:
                active_rows += 1

            sub_id = existing_sub["id"] if existing_sub else uuid.uuid4().hex
            created_at = existing_sub["created_at"] if existing_sub else now
            reset_interval_days = get_reset_interval_days_for_plan(row.plan)
            reset_credit = get_reset_credit_for_plan(row.plan, args)

            values = (
                sub_id,
                user_id,
                row.plan,
                anchor_at,
                ends_at,
                DEFAULT_TIMEZONE,
                reset_interval_days,
                anchor_at,
                reset_credit,
                last_reset_at,
                None,
                "reset_to",
                None,
                None,
                None,
                "manual backfill from subscription-user-expiry-list.md",
                now,
                created_at,
            )

            if existing_sub:
                subscription_updates += 1
                if args.apply:
                    conn.execute(
                        """
                        UPDATE user_subscription
                        SET plan = ?,
                            starts_at = ?,
                            ends_at = ?,
                            timezone = ?,
                            balance_reset_interval_days = ?,
                            balance_reset_anchor_at = ?,
                            balance_reset_credit = ?,
                            balance_reset_last_at = ?,
                            balance_reset_time_of_day = ?,
                            balance_reset_mode = ?,
                            daily_reset_credit = ?,
                            daily_reset_last_at = ?,
                            credit_cleared_at = ?,
                            note = ?,
                            updated_at = ?
                        WHERE user_id = ?
                        """,
                        (
                            row.plan,
                            anchor_at,
                            ends_at,
                            DEFAULT_TIMEZONE,
                            reset_interval_days,
                            anchor_at,
                            reset_credit,
                            last_reset_at,
                            None,
                            "reset_to",
                            None,
                            None,
                            None,
                            "manual backfill from subscription-user-expiry-list.md",
                            now,
                            user_id,
                        ),
                    )
            else:
                subscription_inserts += 1
                if args.apply:
                    conn.execute(
                        """
                        INSERT INTO user_subscription (
                            id,
                            user_id,
                            plan,
                            starts_at,
                            ends_at,
                            timezone,
                            balance_reset_interval_days,
                            balance_reset_anchor_at,
                            balance_reset_credit,
                            balance_reset_last_at,
                            balance_reset_time_of_day,
                            balance_reset_mode,
                            daily_reset_credit,
                            daily_reset_last_at,
                            credit_cleared_at,
                            note,
                            updated_at,
                            created_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        values,
                    )

        if args.apply:
            conn.commit()
    except Exception:
        if args.apply:
            conn.rollback()
        raise
    finally:
        final_sub_count = fetch_all(
            conn, "SELECT id FROM user_subscription ORDER BY user_id"
        )
        conn.close()

    print(f"Mode: {'APPLY' if args.apply else 'DRY-RUN'}")
    print(f"Markdown rows parsed: {len(rows)}")
    print(f"Database users: {len(db_users)}")
    print(f"Alias updates: {alias_updates}")
    print(f"Subscription inserts: {subscription_inserts}")
    print(f"Subscription updates: {subscription_updates}")
    print(f"Subscription deletes: {subscription_deletes}")
    print(f"Target active subscriptions: {active_rows}")
    print(f"Target expired subscriptions: {expired_rows}")
    print(f"Target no-subscription users: {none_rows}")
    print(f"Final user_subscription rows: {len(final_sub_count)}")
    print(f"Subscription credit to write: {args.subscription_credit}")
    print(f"Trial credit to write: {args.trial_credit}")
    print(
        "Plan reset intervals: "
        f"subscription={DEFAULT_SUBSCRIPTION_INTERVAL_DAYS}d, "
        f"trial={DEFAULT_TRIAL_INTERVAL_DAYS}d"
    )
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except KeyboardInterrupt:
        raise SystemExit(130)
