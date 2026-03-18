#!/usr/bin/env python3
"""
One-time migration script: subscription-backend → main service.

Reads from the OLD tables (created by subscription-manager):
  user_aliases, user_subscriptions, subscription_history, subscription_plans

Writes into the NEW tables (created by alembic migration c3d4e5f6a7b8):
  user_subscription, subscription_event, user.aliases, user.user_tags

Usage:
    python scripts/migrate_subscription_data.py --dry-run   # preview changes
    python scripts/migrate_subscription_data.py             # apply changes
    python scripts/migrate_subscription_data.py --db-url sqlite:////data/webui.db
"""

import argparse
import json
import sys
import time
import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from zoneinfo import ZoneInfo

import sqlalchemy as sa
from sqlalchemy import create_engine, text

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

DEFAULT_DB_URL = "sqlite:////data/webui.db"
DEFAULT_TIMEZONE = "Asia/Shanghai"
DEFAULT_RESET_CREDIT = Decimal("256")
DEFAULT_TRIAL_RESET_CREDIT = Decimal("8")

# Orphan user_ids to skip (from db summary report)
ORPHAN_USER_IDS = {
    "cb355469-d994-4057-82e2-6e587585cbd7",
    "0a985754-b0ac-4c8f-8ee8-8d6ff6cc7806",
}

# Absurd end_date threshold (year >= 2200 means bogus)
ABSURD_YEAR_THRESHOLD = 2200

# Plan name normalisation: old plan name → new plan slug
PLAN_NAME_MAP = {
    "quarterly pro": "quarterly_pro",
    "annual standard": "annual_standard",
    "monthly standard": "monthly_standard",
    "3-day-trail": "trial",
    "3-day-trial": "trial",
    "trial": "trial",
}

# Reset interval (days) per plan slug
PLAN_RESET_INTERVAL = {
    "quarterly_pro": 30,
    "annual_standard": 30,
    "monthly_standard": 30,
    "trial": 1,
}

# Reset credit per plan slug
PLAN_RESET_CREDIT = {
    "quarterly_pro": DEFAULT_RESET_CREDIT,
    "annual_standard": DEFAULT_RESET_CREDIT,
    "monthly_standard": DEFAULT_RESET_CREDIT,
    "trial": DEFAULT_TRIAL_RESET_CREDIT,
}

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def epoch_to_str(ts):
    if not ts:
        return "N/A"
    try:
        return datetime.fromtimestamp(int(ts), tz=timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
    except Exception:
        return str(ts)


def is_absurd_end_date(end_date_epoch):
    try:
        dt = datetime.fromtimestamp(int(end_date_epoch), tz=timezone.utc)
        return dt.year >= ABSURD_YEAR_THRESHOLD
    except Exception:
        return False


def new_id():
    return uuid.uuid4().hex


def _align_to_6am(epoch_seconds: int, tz_name: str = DEFAULT_TIMEZONE) -> int:
    """Align an epoch timestamp to the nearest 06:00 boundary in the given timezone."""
    try:
        tz = ZoneInfo(tz_name)
    except Exception:
        tz = ZoneInfo(DEFAULT_TIMEZONE)
    dt = datetime.fromtimestamp(epoch_seconds, tz=timezone.utc).astimezone(tz)
    day_start = dt.replace(hour=0, minute=0, second=0, microsecond=0)
    boundary = day_start + timedelta(hours=6)
    target = boundary if dt <= boundary else boundary + timedelta(days=1)
    return int(target.astimezone(timezone.utc).timestamp())


# ---------------------------------------------------------------------------
# Migration logic
# ---------------------------------------------------------------------------


def migrate(db_url: str, dry_run: bool = True):
    engine = create_engine(db_url)
    conn = engine.connect()
    now = int(time.time())

    # Counters
    stats = {
        "aliases_migrated": 0,
        "aliases_skipped_no_user": 0,
        "subscriptions_migrated": 0,
        "subscriptions_skipped_orphan": 0,
        "subscriptions_skipped_absurd": 0,
        "subscriptions_skipped_no_user": 0,
        "subscriptions_skipped_inactive": 0,
        "history_migrated": 0,
        "negative_balance_fixed": 0,
    }

    # -----------------------------------------------------------------------
    # 0. Check old tables exist
    # -----------------------------------------------------------------------
    inspector = sa.inspect(engine)
    tables = inspector.get_table_names()

    required_old = ["user_aliases", "user_subscriptions", "subscription_plans"]
    for t in required_old:
        if t not in tables:
            print(f"[ERROR] Required old table '{t}' not found in database. Aborting.")
            return

    required_new = ["user_subscription", "subscription_event"]
    for t in required_new:
        if t not in tables:
            print(f"[ERROR] Required new table '{t}' not found. Run alembic upgrade first.")
            return

    # -----------------------------------------------------------------------
    # 1. Load reference data
    # -----------------------------------------------------------------------
    # Build user_id set for validation
    users = conn.execute(text('SELECT id FROM "user"')).fetchall()
    valid_user_ids = {row[0] for row in users}
    print(f"[INFO] {len(valid_user_ids)} users in database")

    # Build plan_id → plan_name map
    plan_map = {}
    try:
        plans = conn.execute(text("SELECT id, name FROM subscription_plans")).fetchall()
        plan_map = {row[0]: row[1] for row in plans}
        print(f"[INFO] {len(plan_map)} subscription plans found")
    except Exception as e:
        print(f"[WARN] Could not read subscription_plans: {e}")

    # -----------------------------------------------------------------------
    # 2. Migrate user_aliases → user.aliases + user.user_tags
    # -----------------------------------------------------------------------
    print("\n=== Migrating user_aliases ===")
    aliases = conn.execute(
        text("SELECT user_id, user_alias, notes FROM user_aliases")
    ).fetchall()
    print(f"[INFO] {len(aliases)} alias rows found")

    for row in aliases:
        user_id, user_alias, notes = row[0], row[1], row[2]
        if user_id not in valid_user_ids:
            stats["aliases_skipped_no_user"] += 1
            print(f"  [SKIP] alias for unknown user_id={user_id}")
            continue

        # user_alias → user.aliases
        # notes (business group tag) → user.user_tags
        tag = (notes or "").strip() if notes else None
        alias = (user_alias or "").strip() if user_alias else None

        if not dry_run:
            conn.execute(
                text('UPDATE "user" SET aliases = :aliases, user_tags = :tags WHERE id = :uid'),
                {"aliases": alias, "tags": tag, "uid": user_id},
            )
        stats["aliases_migrated"] += 1
        print(f"  [OK] user={user_id} alias='{alias}' tags='{tag}'")

    # -----------------------------------------------------------------------
    # 3. Migrate active user_subscriptions → user_subscription
    # -----------------------------------------------------------------------
    print("\n=== Migrating active subscriptions ===")
    subs = conn.execute(
        text(
            "SELECT id, user_id, plan_id, start_date, end_date, "
            "next_credit_reset_date, is_active, created_at, updated_at "
            "FROM user_subscriptions ORDER BY user_id, updated_at DESC"
        )
    ).fetchall()
    print(f"[INFO] {len(subs)} subscription rows found")

    # Group by user_id, take the most recent active one
    seen_users = set()
    for row in subs:
        sub_id = row[0]
        user_id = row[1]
        plan_id = row[2]
        start_date = row[3]
        end_date = row[4]
        next_credit_reset = row[5]
        is_active = row[6]
        created_at = row[7]
        updated_at = row[8]

        # Skip duplicate users (we already took the most recent)
        if user_id in seen_users:
            continue

        # Skip orphans
        if user_id in ORPHAN_USER_IDS:
            stats["subscriptions_skipped_orphan"] += 1
            seen_users.add(user_id)
            print(f"  [SKIP-ORPHAN] sub={sub_id} user={user_id}")
            continue

        # Skip if user doesn't exist
        if user_id not in valid_user_ids:
            stats["subscriptions_skipped_no_user"] += 1
            seen_users.add(user_id)
            print(f"  [SKIP-NO-USER] sub={sub_id} user={user_id}")
            continue

        # Skip absurd dates — do NOT add to seen_users, try older records
        if is_absurd_end_date(end_date):
            stats["subscriptions_skipped_absurd"] += 1
            print(f"  [SKIP-ABSURD] sub={sub_id} user={user_id} end_date={epoch_to_str(end_date)}")
            continue

        # Record inactive (pending/scheduled) subscriptions as audit events,
        # but do NOT migrate them as active subscriptions.
        # Do NOT add to seen_users so we can still pick up an active record for this user.
        if not is_active:
            stats["subscriptions_skipped_inactive"] += 1

            old_plan_name = plan_map.get(plan_id, plan_id or "custom")
            plan_slug_inactive = PLAN_NAME_MAP.get(old_plan_name.lower().strip(), "custom")
            inactive_starts_at = int(start_date) if start_date else 0
            inactive_ends_at = int(end_date) if end_date else 0
            inactive_duration = max(0, inactive_ends_at - inactive_starts_at)

            # If the pending record represents a valid future entitlement (end_date
            # in the future), consume the time into the new model instead of just
            # logging an audit event.  This prevents users from losing prepaid time.
            if inactive_ends_at > now and inactive_duration > 0 and user_id in valid_user_ids:
                if not dry_run:
                    existing_new_sub = conn.execute(
                        text("SELECT user_id, ends_at FROM user_subscription WHERE user_id = :uid"),
                        {"uid": user_id},
                    ).fetchone()

                    if existing_new_sub:
                        # Extend active subscription's ends_at by the pending duration
                        new_ends_at = int(existing_new_sub[1]) + inactive_duration
                        conn.execute(
                            text(
                                "UPDATE user_subscription SET ends_at = :ends_at, "
                                "updated_at = :now WHERE user_id = :uid"
                            ),
                            {"ends_at": new_ends_at, "now": now, "uid": user_id},
                        )
                        stats["pending_extended"] = stats.get("pending_extended", 0) + 1
                        print(
                            f"  [EXTEND] user={user_id} pending sub extended active "
                            f"ends_at by {inactive_duration}s ({inactive_duration // 86400}d)"
                        )
                    else:
                        # No active subscription: create one starting now
                        new_ends_at = now + inactive_duration
                        reset_interval_p = PLAN_RESET_INTERVAL.get(plan_slug_inactive, 30)
                        reset_credit_p = PLAN_RESET_CREDIT.get(plan_slug_inactive, DEFAULT_RESET_CREDIT)
                        anchor_p = _align_to_6am(now)
                        new_sub_id_p = new_id()
                        conn.execute(
                            text(
                                "INSERT INTO user_subscription "
                                "(id, user_id, plan, starts_at, ends_at, timezone, "
                                "balance_reset_interval_days, balance_reset_anchor_at, "
                                "balance_reset_credit, balance_reset_last_at, "
                                "balance_reset_time_of_day, balance_reset_mode, "
                                "daily_reset_credit, daily_reset_last_at, credit_cleared_at, "
                                "note, updated_at, created_at) "
                                "VALUES (:id, :user_id, :plan, :starts_at, :ends_at, :tz, "
                                ":interval, :anchor, :credit, NULL, "
                                "NULL, 'reset_to', "
                                "NULL, NULL, NULL, "
                                ":note, :now, :now)"
                            ),
                            {
                                "id": new_sub_id_p,
                                "user_id": user_id,
                                "plan": plan_slug_inactive,
                                "starts_at": now,
                                "ends_at": new_ends_at,
                                "tz": DEFAULT_TIMEZONE,
                                "interval": reset_interval_p,
                                "anchor": anchor_p,
                                "credit": str(reset_credit_p),
                                "note": f"migrated from pending sub_id={sub_id}, plan={old_plan_name}",
                                "now": now,
                            },
                        )
                        seen_users.add(user_id)
                        stats["pending_activated"] = stats.get("pending_activated", 0) + 1
                        print(
                            f"  [ACTIVATE-PENDING] user={user_id} plan={plan_slug_inactive} "
                            f"duration={inactive_duration // 86400}d"
                        )

                # Also log as audit event
                pending_event_id = new_id()
                pending_note = (
                    f"migrated pending/inactive sub_id={sub_id}, plan={old_plan_name}; "
                    f"starts={epoch_to_str(start_date)}, ends={epoch_to_str(end_date)}; "
                    f"entitlement consumed ({inactive_duration // 86400}d)"
                )
                if not dry_run:
                    existing_pending = conn.execute(
                        text("SELECT id FROM subscription_event WHERE note LIKE :pattern"),
                        {"pattern": f"%sub_id={sub_id}%"},
                    ).fetchone()
                    if not existing_pending:
                        conn.execute(
                            text(
                                "INSERT INTO subscription_event "
                                "(id, user_id, admin_id, action, old, new, note, created_at) "
                                "VALUES (:id, :user_id, NULL, :action, NULL, :new, :note, :created_at)"
                            ),
                            {
                                "id": pending_event_id,
                                "user_id": user_id,
                                "action": "pending_migrated",
                                "new": json.dumps({
                                    "plan": old_plan_name,
                                    "starts_at": inactive_starts_at or None,
                                    "ends_at": inactive_ends_at or None,
                                    "is_active": False,
                                    "entitlement_consumed": True,
                                }),
                                "note": pending_note,
                                "created_at": int(updated_at or now),
                            },
                        )
                print(f"  [PENDING-CONSUMED] sub={sub_id} user={user_id} plan={old_plan_name} duration={inactive_duration // 86400}d")
            else:
                # Expired pending record — audit event only (no entitlement to consume)
                if not dry_run and user_id in valid_user_ids:
                    pending_event_id = new_id()
                    pending_note = (
                        f"migrated pending/inactive sub_id={sub_id}, plan={old_plan_name}; "
                        f"starts={epoch_to_str(start_date)}, ends={epoch_to_str(end_date)}"
                    )
                    existing_pending = conn.execute(
                        text("SELECT id FROM subscription_event WHERE note LIKE :pattern"),
                        {"pattern": f"%sub_id={sub_id}%"},
                    ).fetchone()
                    if not existing_pending:
                        conn.execute(
                            text(
                                "INSERT INTO subscription_event "
                                "(id, user_id, admin_id, action, old, new, note, created_at) "
                                "VALUES (:id, :user_id, NULL, :action, NULL, :new, :note, :created_at)"
                            ),
                            {
                                "id": pending_event_id,
                                "user_id": user_id,
                                "action": "pending_migrated",
                                "new": json.dumps({
                                    "plan": old_plan_name,
                                    "starts_at": int(start_date) if start_date else None,
                                    "ends_at": int(end_date) if end_date else None,
                                    "is_active": False,
                                }),
                                "note": pending_note,
                                "created_at": int(updated_at or now),
                            },
                        )
                        stats["pending_events_recorded"] = stats.get("pending_events_recorded", 0) + 1
                print(f"  [SKIP-INACTIVE] sub={sub_id} user={user_id} plan={old_plan_name} (recorded as event)")
            continue

        seen_users.add(user_id)

        # Resolve plan name
        old_plan_name = plan_map.get(plan_id, plan_id or "custom")
        plan_slug = PLAN_NAME_MAP.get(old_plan_name.lower().strip(), "custom")

        # Compute fields
        starts_at = int(start_date or now)
        ends_at = int(end_date or now)
        reset_interval = PLAN_RESET_INTERVAL.get(plan_slug, 30)
        reset_credit = PLAN_RESET_CREDIT.get(plan_slug, DEFAULT_RESET_CREDIT)

        # balance_reset_anchor_at: align start_date to 06:00 boundary
        balance_reset_anchor_at = _align_to_6am(starts_at)

        # balance_reset_last_at: derive from next_credit_reset_date
        # next_credit_reset_date is when the NEXT reset should happen
        # so last reset = next_reset - interval
        balance_reset_last_at = None
        if next_credit_reset:
            last_reset_candidate = int(next_credit_reset) - (reset_interval * 86400)
            if last_reset_candidate > 0:
                balance_reset_last_at = last_reset_candidate

        new_sub_id = new_id()

        if not dry_run:
            existing = conn.execute(
                text("SELECT id FROM user_subscription WHERE user_id = :uid"),
                {"uid": user_id},
            ).fetchone()

            params = {
                "user_id": user_id,
                "plan": plan_slug,
                "starts_at": starts_at,
                "ends_at": ends_at,
                "tz": DEFAULT_TIMEZONE,
                "interval": reset_interval,
                "anchor": balance_reset_anchor_at,
                "credit": str(reset_credit),
                "last_at": balance_reset_last_at,
                "tod": None,
                "mode": "reset_to",
                "note": f"migrated from sub_id={sub_id}, plan={old_plan_name}",
                "updated_at": updated_at or now,
                "created_at": created_at or now,
            }

            if existing:
                conn.execute(
                    text(
                        "UPDATE user_subscription SET "
                        "plan = :plan, starts_at = :starts_at, ends_at = :ends_at, "
                        "timezone = :tz, balance_reset_interval_days = :interval, "
                        "balance_reset_anchor_at = :anchor, balance_reset_credit = :credit, "
                        "balance_reset_last_at = :last_at, balance_reset_time_of_day = :tod, "
                        "balance_reset_mode = :mode, note = :note, updated_at = :updated_at "
                        "WHERE user_id = :user_id"
                    ),
                    params,
                )
            else:
                params["id"] = new_sub_id
                conn.execute(
                    text(
                        "INSERT INTO user_subscription "
                        "(id, user_id, plan, starts_at, ends_at, timezone, "
                        "balance_reset_interval_days, balance_reset_anchor_at, "
                        "balance_reset_credit, balance_reset_last_at, "
                        "balance_reset_time_of_day, balance_reset_mode, "
                        "daily_reset_credit, daily_reset_last_at, credit_cleared_at, "
                        "note, updated_at, created_at) "
                        "VALUES (:id, :user_id, :plan, :starts_at, :ends_at, :tz, "
                        ":interval, :anchor, :credit, :last_at, "
                        ":tod, :mode, "
                        "NULL, NULL, NULL, "
                        ":note, :updated_at, :created_at)"
                    ),
                    params,
                )

        stats["subscriptions_migrated"] += 1
        print(
            f"  [OK] user={user_id} plan={plan_slug} "
            f"starts={epoch_to_str(starts_at)} ends={epoch_to_str(ends_at)} "
            f"reset_interval={reset_interval}d reset_credit={reset_credit}"
        )

    # -----------------------------------------------------------------------
    # 4. Migrate subscription_history → subscription_event
    # -----------------------------------------------------------------------
    print("\n=== Migrating subscription_history ===")
    has_history = "subscription_history" in tables
    if has_history:
        history = conn.execute(
            text(
                "SELECT id, subscription_id, user_id, action_type, "
                "old_plan_name, new_plan_name, old_start_date, old_end_date, "
                "new_start_date, new_end_date, old_credit_amount, new_credit_amount, "
                "details, operator, reason, created_at "
                "FROM subscription_history ORDER BY created_at"
            )
        ).fetchall()
        print(f"[INFO] {len(history)} history rows found")

        for row in history:
            h_id = row[0]
            user_id = row[2]
            action_type = row[3]
            old_plan = row[4]
            new_plan = row[5]
            old_start = row[6]
            old_end = row[7]
            new_start = row[8]
            new_end = row[9]
            old_credit = row[10]
            new_credit = row[11]
            details = row[12]
            operator = row[13]
            reason = row[14]
            h_created_at = row[15]

            if user_id not in valid_user_ids:
                continue

            old_dict = {}
            if old_plan:
                old_dict["plan"] = old_plan
            if old_start:
                old_dict["starts_at"] = int(old_start)
            if old_end:
                old_dict["ends_at"] = int(old_end)
            if old_credit is not None:
                old_dict["credit_amount"] = str(old_credit)

            new_dict = {}
            if new_plan:
                new_dict["plan"] = new_plan
            if new_start:
                new_dict["starts_at"] = int(new_start)
            if new_end:
                new_dict["ends_at"] = int(new_end)
            if new_credit is not None:
                new_dict["credit_amount"] = str(new_credit)

            note_parts = []
            if reason:
                note_parts.append(reason)
            if details:
                note_parts.append(details)
            if operator:
                note_parts.append(f"operator={operator}")
            note = "; ".join(note_parts) if note_parts else ""
            note = f"{note}; history_id={h_id}" if note else f"migrated from history_id={h_id}"

            event_id = new_id()

            if not dry_run:
                # Idempotent: skip if an event for this history record already exists
                existing_event = conn.execute(
                    text(
                        "SELECT id FROM subscription_event "
                        "WHERE note LIKE :pattern"
                    ),
                    {"pattern": f"%history_id={h_id}%"},
                ).fetchone()
                if existing_event:
                    stats["history_skipped_exists"] = stats.get("history_skipped_exists", 0) + 1
                    continue

                conn.execute(
                    text(
                        "INSERT INTO subscription_event "
                        "(id, user_id, admin_id, action, old, new, note, created_at) "
                        "VALUES (:id, :user_id, :admin_id, :action, :old, :new, :note, :created_at)"
                    ),
                    {
                        "id": event_id,
                        "user_id": user_id,
                        "admin_id": operator if operator and operator in valid_user_ids else None,
                        "action": action_type or "migrated",
                        "old": json.dumps(old_dict) if old_dict else None,
                        "new": json.dumps(new_dict) if new_dict else None,
                        "note": note,
                        "created_at": int(h_created_at or now),
                    },
                )
            stats["history_migrated"] += 1
    else:
        print("[WARN] subscription_history table not found, skipping")

    # -----------------------------------------------------------------------
    # 5. Fix negative balance user
    # -----------------------------------------------------------------------
    print("\n=== Fixing negative balance users ===")
    neg_credits = conn.execute(
        text("SELECT user_id, credit FROM credit WHERE credit < 0")
    ).fetchall()
    for row in neg_credits:
        uid, credit_val = row[0], row[1]
        print(f"  [FIX] user={uid} credit={credit_val} → 0")
        if not dry_run:
            conn.execute(
                text("UPDATE credit SET credit = 0 WHERE user_id = :uid"),
                {"uid": uid},
            )
        stats["negative_balance_fixed"] += 1

    # -----------------------------------------------------------------------
    # Commit
    # -----------------------------------------------------------------------
    if dry_run:
        print("\n[DRY-RUN] No changes committed.")
        conn.rollback()
    else:
        conn.commit()
        print("\n[DONE] All changes committed.")

    conn.close()

    # -----------------------------------------------------------------------
    # Summary
    # -----------------------------------------------------------------------
    print("\n=== Migration Summary ===")
    for key, val in stats.items():
        print(f"  {key}: {val}")


def main():
    parser = argparse.ArgumentParser(description="Migrate subscription data to main service")
    parser.add_argument("--dry-run", action="store_true", help="Preview without committing")
    parser.add_argument("--db-url", default=DEFAULT_DB_URL, help=f"Database URL (default: {DEFAULT_DB_URL})")
    args = parser.parse_args()

    print(f"Database: {args.db_url}")
    print(f"Mode: {'DRY-RUN' if args.dry_run else 'LIVE'}")
    print()

    migrate(db_url=args.db_url, dry_run=args.dry_run)


if __name__ == "__main__":
    main()
