#!/usr/bin/env python3
"""Thin the saved source history of existing Library writing projects.

Applies the retention policy that each save already applies to its own file: per file, the newest
revision of every ten-minute bucket during the last day, every hour during the last 30 days and every
China Standard Time day before that, plus the first, current, tagged and restore revisions and those a
rename or delete shows. Blobs no other revision or file references are deleted, which frees quota.

Run inside the WebUI container of a release that contains this policy, so it uses the deployment's
DATABASE_URL and the same code path as saves:

    # dry run (default): per project, revisions kept and removed and the bytes that would be freed
    docker exec -i <webui-container> python - < wangh/deploy/ops/thin-writing-history.py

    # apply, one transaction per project; re-running removes nothing new
    docker exec -i <webui-container> python - --apply < wangh/deploy/ops/thin-writing-history.py

Each project is locked like a save, so editors can stay online.
"""

from __future__ import annotations

import argparse
import sys
import time


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--project", action="append", default=[], help="project id (repeatable; default: all)")
    parser.add_argument("--apply", action="store_true", help="write changes (default: dry run)")
    args = parser.parse_args(argv)

    from open_webui.internal.db import get_db
    from open_webui.models.library_writing import WritingProject
    from open_webui.routers.library_writing import plan_project_history, thin_project_history

    with get_db() as db:
        query = db.query(WritingProject.id, WritingProject.title).order_by(WritingProject.id)
        projects = query.filter(WritingProject.id.in_(args.project)).all() if args.project else query.all()
    missing = set(args.project) - {project_id for project_id, _ in projects}
    if missing:
        parser.error("unknown project: " + ", ".join(sorted(missing)))

    now = int(time.time())
    totals = [0, 0, 0]
    for project_id, title in projects:
        plan = plan_project_history(project_id, now)
        totals = [totals[0] + plan["revisions"], totals[1] + plan["removed"], totals[2] + plan["freed_bytes"]]
        line = (f"{project_id}\t{title}\trevisions={plan['revisions']}\tremove={plan['removed']}"
                f"\tfree_bytes={plan['freed_bytes']}")
        if args.apply and plan["removed"]:
            line += f"\tfreed_bytes={thin_project_history(project_id, now)}"
        print(line)
    print(f"{len(projects)} projects: revisions={totals[0]} remove={totals[1]} free_bytes={totals[2]}")
    if not args.apply:
        print("dry run: nothing written (pass --apply to write)")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
