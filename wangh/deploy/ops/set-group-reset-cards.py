#!/usr/bin/env python3
"""Set reset_cards_per_period for every active subscription in one 分组.

分组 is the free-text ``user.user_tags`` field (exact match on one value),
not a permission group. Default target: 分组 = 王乾乾课题组, 1 card per period.

Run after 0.9.0 is deployed (migration f1a2b3c4d5e6 applied), inside the
WebUI container so it uses the deployment's DATABASE_URL and the same code
path as the admin API:

    # dry run (default): prints the matched count and users, writes nothing
    docker exec -i <webui-container> python - < wangh/deploy/ops/set-group-reset-cards.py

    # apply
    docker exec -i <webui-container> python - --apply < wangh/deploy/ops/set-group-reset-cards.py

The new count applies from each user's next period start (06:00
Asia/Shanghai on their reset day); the running period keeps its cards, and
balances and subscription cycles are not changed. Every change writes a
``reset_cards_policy_updated`` subscription event. Re-running is a no-op for
users already at the target count.
"""

from __future__ import annotations

import argparse
import sys
import time

DEFAULT_TAG = "王乾乾课题组"
DEFAULT_COUNT = 1


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--tag", default=DEFAULT_TAG, help="exact 分组 (user_tags) value")
    parser.add_argument("--count", type=int, default=DEFAULT_COUNT, help="reset cards per period")
    parser.add_argument("--apply", action="store_true", help="write changes (default: dry run)")
    args = parser.parse_args(argv)
    if not 0 <= args.count <= 100:
        parser.error("--count must be between 0 and 100")

    from open_webui.internal.db import get_db
    from open_webui.models.subscriptions import UserSubscriptions
    from open_webui.utils.subscription_balance_worker import set_reset_card_policy
    from open_webui.utils.user_tags import find_users_with_tag

    now = int(time.time())
    with get_db() as db:
        members = find_users_with_tag(db, args.tag)

    targets = []
    for row in members:
        sub = UserSubscriptions.get_subscription_by_user_id(user_id=row.id)
        if sub is not None and now < int(sub.ends_at):
            targets.append((row, sub))

    pending = [(row, sub) for row, sub in targets if int(sub.reset_cards_per_period or 0) != args.count]
    print(f"分组 {args.tag!r}: {len(members)} users, {len(targets)} active subscriptions, "
          f"{len(pending)} need reset_cards_per_period={args.count}")
    for row, sub in targets:
        mark = "*" if (row, sub) in pending else " "
        print(f" {mark} {row.id}\t{row.name or ''}\t{row.email or ''}\t"
              f"current={int(sub.reset_cards_per_period or 0)}")

    if not args.apply:
        print("dry run: nothing written (pass --apply to write)")
        return 0

    changed = 0
    for row, sub in pending:
        if set_reset_card_policy(sub, args.count, now, admin_id=None, note=f"ops: 分组 {args.tag}"):
            changed += 1
    print(f"applied: {changed} subscriptions updated")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
