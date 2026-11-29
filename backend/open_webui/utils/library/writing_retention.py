"""Bounded retention for writing source history.

Each file keeps the newest revision of every time bucket: ten minutes during the last day, an hour during
the last 30 days and a China Standard Time day before that. The first and current revisions, tagged
revisions, restore points and revisions that a rename, delete or other non-edit change shows are kept too.
Edit entries of removed revisions merge into one entry that spans the kept revisions on either side.
"""

from open_webui.models.library_writing import (
    WritingBlob, WritingBlobChunk, WritingChange, WritingFile, WritingRevision, lock_writing_blob,
)

MINUTES_10, HOUR, DAY = 600, 3600, 86400
CHINA_OFFSET = 8 * HOUR


def history_bucket(created_at, now):
    # Buckets nest (ten minutes in hours in days), so a removed revision is never needed by a coarser tier.
    created_at = created_at or 0
    age = now - created_at
    if age < DAY:
        return 0, created_at // MINUTES_10
    if age < 30 * DAY:
        return 1, created_at // HOUR
    return 2, (created_at + CHINA_OFFSET) // DAY


def plan_file_history(db, project_id, path, now):
    """The file's revisions in order and the history keys the policy removes."""
    revisions = db.query(WritingRevision).filter_by(project_id=project_id, path=path).order_by(WritingRevision.revision).all()
    if not revisions:
        return revisions, set()
    newest = {history_bucket(item.created_at, now): item.revision for item in revisions}
    kept = {revisions[0].revision, abs(db.get(WritingFile, (project_id, path)).revision), *newest.values(),
            *(item.revision for item in revisions if item.tag is not None)}
    candidates = {item.history_key: item for item in revisions if item.revision not in kept}
    if not candidates:
        return revisions, set()
    shown, restored = set(), set()
    by_key = {item.history_key: item for item in revisions}
    for change in db.query(WritingChange).filter(WritingChange.project_id == project_id, WritingChange.action != "edit"):
        for file in change.files:
            shown.update((file["before_key"], file["after_key"]))
            if change.action == "restore" and file["after_key"] in by_key:
                restored.add(by_key[file["after_key"]].blob_hash)
    # A restore copies an earlier revision's blob; every revision holding it stays as the restore point.
    return revisions, {key for key, item in candidates.items() if key not in shown and item.blob_hash not in restored}


def _merge_edits(db, entries, base, kept):
    survivor, newest = entries[0], entries[-1]
    actors = {actor["id"]: actor for entry in entries for actor in entry.actors}
    survivor.actors = [actors[uid] for uid in sorted(actors)]
    survivor.files = [{**newest.files[0], "before_key": base.history_key, "after_key": kept.history_key}]
    survivor.created_at = newest.created_at
    # Line authorship is numbered against the replaced base text.
    survivor.context = None
    for entry in entries[1:]:
        db.delete(entry)


def thin_file_history(db, project_id, path, now):
    """Remove the revisions the policy drops and return the digests they referenced."""
    db.flush()
    revisions, removed = plan_file_history(db, project_id, path, now)
    if not removed:
        return set()
    since = min(item.created_at or 0 for item in revisions if item.history_key in removed)
    edits = db.query(WritingChange).filter(WritingChange.project_id == project_id, WritingChange.action == "edit",
                                           WritingChange.created_at >= since)
    touching = {}
    for change in edits:
        for key in (change.files[0]["before_key"], change.files[0]["after_key"]):
            if key in removed:
                touching.setdefault(key, {})[change.id] = change
    digests, base, run = set(), None, []
    for item in revisions:
        if item.history_key in removed:
            run.append(item)
            continue
        if run:
            entries = {}
            for pruned in run:
                entries.update(touching.get(pruned.history_key, {}))
                digests.add(pruned.blob_hash)
                db.delete(pruned)
            if entries:
                _merge_edits(db, [entries[number] for number in sorted(entries)], base, item)
            run = []
        base = item
    db.flush()
    return digests


def collect_writing_blobs(db, digests):
    """Delete blobs no revision or file references any more; returns the bytes freed."""
    for digest in sorted(digests):
        lock_writing_blob(db, digest)
    freed = dict(db.query(WritingBlob.digest, WritingBlob.size_bytes).filter(
        WritingBlob.digest.in_(digests),
        ~db.query(WritingRevision).filter(WritingRevision.blob_hash == WritingBlob.digest).exists(),
        ~db.query(WritingFile).filter(WritingFile.blob_hash == WritingBlob.digest).exists(),
    ).all())
    if freed:
        db.query(WritingBlobChunk).filter(WritingBlobChunk.blob_hash.in_(freed)).delete(synchronize_session=False)
        db.query(WritingBlob).filter(WritingBlob.digest.in_(freed)).delete(synchronize_session=False)
    return sum(freed.values())
