"""Research groups for the Library: roles, explicit shares, discussion and group terms.

A member reads a share through a private reading entry kept in the group space, so nobody
reads another member's library, notes, progress or conversations.
"""

import hashlib
import json
import re
import time
import uuid
from collections import Counter, OrderedDict
from copy import deepcopy
from html import unescape
from threading import Lock
from types import SimpleNamespace
from datetime import date, datetime, timedelta
from unicodedata import normalize
from zoneinfo import ZoneInfo

from fastapi import HTTPException
from sqlalchemy import JSON, and_, case, column, func, or_, select, true, tuple_
from sqlalchemy.orm import defer

from open_webui.models.groups import Group, GroupMember, research_group_condition
from open_webui.models.library import (
    LibraryArtifact, LibraryBlock, LibraryDocument, LibraryEmbedding, LibraryGroupComment, LibraryGroupMember,
    LibraryGroupNotification, LibraryGroupSetting, LibraryGroupShare, LibraryJob, LibraryPaper, WRITING_DICTIONARY_KEY,
)
from open_webui.models.users import User
from open_webui.models.library_writing import WritingBlob, WritingProject, WritingRevision
from open_webui.utils.library import metadata, service, storage, supplements
from open_webui.utils.library.bibliography import ARTICLE_TYPES, author_affiliations, normalize_item_type, normalize_month, normalize_type_and_month, venue_names
from open_webui.utils.library.institution_names import (
    affiliation_evidence_locations, institution_key, institution_localities, institution_short_names, registered_institution,
)
from open_webui.utils.user_tags import replace_user_tag

ROLES = ("manager", "member")
NEW_PAPER_KINDS = ("share", "output")
SHARED_BIB_FIELDS = (
    "title", "title_translation", "authors", "affiliations", "item_type", "article_type", "venue", "venue_short",
    "publisher", "issn", "isbn", "year", "month", "day", "doi", "arxiv_id", "url", "language",
    "volume", "issue", "pages", "abstract", "summary", "keywords", "keywords_translation",
    "keywords_zh", "keywords_en", "keywords_typed", "categories", "funding", "references", "metrics",
)
EDITABLE_SHARE_BIB_FIELDS = frozenset({
    "title", "title_translation", "item_type", "article_type", "doi", "venue", "venue_short", "year", "month",
    "volume", "issue", "pages", "authors", "funding", "abstract", "url", "keywords_zh", "keywords_en",
})
# Fixed English labels shown as-is in every language; newcomers start Unassigned.
IDENTITIES = ("PI", "Faculty", "Postdoc", "PhD", "Master", "Undergrad", "RA", "Visiting", "Unassigned")
DEFAULT_IDENTITY = "Unassigned"
LEGACY_IDENTITIES = {"Prof": "PI", "Alumni": DEFAULT_IDENTITY, "faculty": "Faculty", "postdoc": "Postdoc", "phd": "PhD",
                     "master": "Master", "undergraduate": "Undergrad", "visiting": "Visiting",
                     "alumni": DEFAULT_IDENTITY, "other": ""}
# Group settings JSON kept from members: term suggestions, join requests and the membership log.
PRIVATE_SETTINGS = ("proposals", "join_requests", "member_log")
JOIN_REQUEST_KINDS = ("join_request",)
REQUEST_KINDS = ("request_decided", "request_replied")
MAX_REPLY = 1000
PROFILE_LIMITS = {"identity": 40, "cohort": 20, "topic": 300, "status": 20, "note": 2000}
# Per group, counting each distinct PDF and supplementary file once.
SHARE_QUOTA_BYTES = 20 * 1024 ** 3
QUOTA_FULL = "This group's 20 GB shared space is full. Ask a manager to remove old papers."
MAX_PROPOSALS = 100
# Group papers (本组成果) are the group's own publications, kept beside the shared papers in the same rows
# with data.collection == "output". They are never counted as shares. A group member led one (first, co-first
# or corresponding author) or participated as another co-author; the timeline dates one by its publication month.
OUTPUT_ROLES = ("led", "participated")
AUTHOR_POSITIONS = ("first", "co_first", "corresponding")
OUTPUT_POSITIONS = (*AUTHOR_POSITIONS, "other")
OUTPUT_FIELDS = ("member_authors", "role", "published")
MAX_AFFILIATION_KEYWORDS = 10
PUBLISHED = re.compile(r"[0-9]{4}(?:-(?:0[1-9]|1[0-2])(?:-[0-9]{2})?)?")


def notification_id() -> str:
    # The API uses seconds; keep notices produced in the same second in creation order.
    return f"{time.time_ns():019d}-{uuid.uuid4().hex}"


def in_collection(collection: str = "shared"):
    if collection == "all":
        return true()
    return func.coalesce(LibraryGroupShare.data["collection"].as_string(), "shared") == collection


def timeline_at():
    """Use the share time for shared papers and the publication date for group papers."""
    return case((in_collection("output"), LibraryGroupShare.data["dated_at"].as_integer()),
                else_=LibraryGroupShare.created_at)


def share_collection(share) -> str:
    return "output" if (share.data or {}).get("collection") == "output" else "shared"


def library_enabled(group) -> bool:
    return bool(((group.data or {}).get("library") or {}).get("enabled"))


def managed_group_memberships(db):
    return db.query(LibraryGroupMember.group_id).join(
        GroupMember, (GroupMember.group_id == LibraryGroupMember.group_id) & (GroupMember.user_id == LibraryGroupMember.user_id),
    ).filter(LibraryGroupMember.role == "manager")


def managed_group_ids(db, group_ids) -> set:
    """Groups with at least one appointed manager who is still a member."""
    rows = managed_group_memberships(db).filter(LibraryGroupMember.group_id.in_(list(group_ids))).distinct()
    return {row.group_id for row in rows}


def research_groups(db, user_id: str) -> list:
    # A group takes part only after the site administrator enables it AND appoints a manager.
    rows = [group for group in db.query(Group).join(GroupMember, GroupMember.group_id == Group.id).filter(
        GroupMember.user_id == user_id).order_by(Group.name).all() if library_enabled(group)]
    managed = managed_group_ids(db, [group.id for group in rows]) if rows else set()
    return [group for group in rows if group.id in managed]


def own_shared_groups(db, user_id: str, document_ids: list[str]) -> dict[str, list[str]]:
    if not document_ids:
        return {}
    allowed = {group.id for group in research_groups(db, user_id)}
    if not allowed:
        return {}
    rows = db.query(LibraryGroupShare.document_id, LibraryGroupShare.group_id).filter(
        LibraryGroupShare.document_id.in_(document_ids), LibraryGroupShare.group_id.in_(allowed),
        LibraryGroupShare.revoked_at.is_(None), in_collection("shared"),
        func.coalesce(LibraryGroupShare.data["published_by"].as_string(), LibraryGroupShare.user_id) == user_id,
    ).distinct().order_by(LibraryGroupShare.group_id)
    result = {}
    for document_id, group_id in rows:
        result.setdefault(document_id, []).append(group_id)
    return result


def roles_for(db, group_id: str, user_ids) -> dict:
    rows = db.query(LibraryGroupMember).filter(LibraryGroupMember.group_id == group_id,
                                               LibraryGroupMember.user_id.in_(list(user_ids))).all()
    return {row.user_id: row for row in rows}


def user_names(db, user_ids) -> dict[str, str]:
    ids = {user_id for user_id in user_ids if user_id}
    return {user_id: name or "" for user_id, name in db.query(User.id, User.name).filter(User.id.in_(ids))} if ids else {}


def identity_label(value) -> str:
    value = str(value or "")
    return LEGACY_IDENTITIES.get(value, value)


def require_member(db, user_id: str, group_id: str):
    """Return (group, role); a disabled group is invisible even to its members, and a user
    awaiting join approval is not a member yet."""
    group = db.query(Group).filter_by(id=group_id).first()
    member = db.query(GroupMember.id).filter_by(group_id=group_id, user_id=user_id).first()
    if group is None or member is None or not library_enabled(group) or not managed_group_ids(db, [group_id]):
        raise HTTPException(404, "Research group not found")
    record = db.query(LibraryGroupMember).filter_by(group_id=group_id, user_id=user_id).first()
    return group, record.role if record and record.role in ROLES else "member"


def require_manager(db, user_id: str, group_id: str):
    group, role = require_member(db, user_id, group_id)
    if role != "manager":
        raise HTTPException(403, "Only group managers can do this")
    return group


def group_summary(db, group, user_id: str) -> dict:
    require_member(db, user_id, group.id)
    return group_summaries(db, [group], user_id)[0]


def group_summaries(db, rows, user_id: str) -> list[dict]:
    """Summaries of the user's groups with one grouped query per metric, however many groups there are."""
    ids = [group.id for group in rows]
    if not ids:
        return []
    metrics = group_metrics(db, ids)
    roles = dict(db.query(LibraryGroupMember.group_id, LibraryGroupMember.role).filter(
        LibraryGroupMember.user_id == user_id, LibraryGroupMember.group_id.in_(ids)))
    unread = dict(db.query(LibraryGroupNotification.group_id, func.count(LibraryGroupNotification.id)).outerjoin(
        LibraryGroupShare, LibraryGroupShare.id == LibraryGroupNotification.share_id).filter(
        LibraryGroupNotification.user_id == user_id, LibraryGroupNotification.read_at.is_(None),
        LibraryGroupNotification.group_id.in_(ids), LibraryGroupNotification.kind.not_in(JOIN_REQUEST_KINDS),
        LibraryGroupNotification.share_id.is_(None) | (LibraryGroupShare.group_id == LibraryGroupNotification.group_id),
    ).group_by(LibraryGroupNotification.group_id))
    requests = pending_share_requests(db, [group_id for group_id in ids if roles.get(group_id) == "manager"])
    # The designated main manager (PI) pays for the group's own papers and its shared-area conversations.
    mains = {group.id: main for group in rows if (main := ((group.data or {}).get("library") or {}).get("main_manager_id"))}
    managing = set(db.query(LibraryGroupMember.group_id, LibraryGroupMember.user_id).filter(
        LibraryGroupMember.group_id.in_(list(mains)), LibraryGroupMember.role == "manager")) if mains else set()
    mains = {group_id: main for group_id, main in mains.items() if (group_id, main) in managing}
    pi_names = user_names(db, set(mains.values())) if mains else {}
    result = []
    for group in rows:
        role = roles.get(group.id) if roles.get(group.id) in ROLES else "member"
        values = metrics[group.id]
        result.append({"id": group.id, "name": group.name, "description": group.description or "",
                       "section": str(((group.data or {}).get("library") or {}).get("section") or "").strip()[:80],
                       "role": role, "member_count": values["member_count"], "share_count": values["share_count"],
                       "output_count": values["output_count"], "can_share": values["member_count"] >= 2,
                       "storage_used": values["storage_used"], "storage_limit": SHARE_QUOTA_BYTES,
                       "pending_joins": values["pending_joins"] if role == "manager" else 0,
                       "pending_requests": requests.get(group.id, 0),
                       "pi_name": pi_names.get(mains.get(group.id), ""),
                       "unread": unread.get(group.id, 0)})
    return result


def pending_share_requests(db, group_ids) -> dict[str, int]:
    """Share requests still awaiting a manager's decision, for many groups at once."""
    counts = dict.fromkeys(group_ids, 0)
    if not counts:
        return counts
    for share in db.query(LibraryGroupShare).filter(
            LibraryGroupShare.group_id.in_(list(counts)), LibraryGroupShare.revoked_at.is_(None),
            LibraryGroupShare.data["share_requests"].as_string().is_not(None)):
        counts[share.group_id] += sum(_share_request_status(share, item)["status"] == "pending"
                                      for item in (share.data or {}).get("share_requests", []))
    return counts


def group_metrics(db, group_ids) -> dict[str, dict]:
    """Members, shared and group papers, stored bytes and pending joins for many groups at once."""
    ids = list(group_ids)
    result = {group_id: {"member_count": 0, "share_count": 0, "output_count": 0, "storage_used": 0, "pending_joins": 0}
              for group_id in ids}
    if not ids:
        return result
    for group_id, count in db.query(GroupMember.group_id, func.count(GroupMember.id)).filter(
            GroupMember.group_id.in_(ids)).group_by(GroupMember.group_id):
        result[group_id]["member_count"] = count
    output = in_collection("output")
    for group_id, is_output, count in db.query(LibraryGroupShare.group_id, output, func.count(LibraryGroupShare.id)).filter(
            LibraryGroupShare.group_id.in_(ids), LibraryGroupShare.revoked_at.is_(None)).group_by(LibraryGroupShare.group_id, output):
        result[group_id]["output_count" if is_output else "share_count"] = count
    for group_id, files in _stored_files(db, ids).items():
        result[group_id]["storage_used"] = sum(files.values())
    for group_id, items in db.query(LibraryGroupSetting.group_id, LibraryGroupSetting.data["join_requests"]).filter(
            LibraryGroupSetting.group_id.in_(ids)):
        result[group_id]["pending_joins"] = sum(item.get("status") == "pending" for item in items if isinstance(item, dict)) \
            if isinstance(items, list) else 0
    return result


def _stored_files(db, group_ids, *, exclude_pdf_of: str | None = None) -> dict[str, dict]:
    """Count shared PDFs and supplements by digest, plus one copy of each writing project's sources."""
    group_ids = tuple(group_ids)
    rows = db.query(LibraryGroupShare.group_id, LibraryGroupShare.id, LibraryGroupShare.sha256, LibraryDocument.size,
                    LibraryGroupShare.data["supplements"]).join(
        LibraryDocument, LibraryDocument.id == LibraryGroupShare.document_id).filter(
        LibraryGroupShare.group_id.in_(group_ids), LibraryGroupShare.revoked_at.is_(None))
    result = {}
    for group_id, share_id, sha256, size, items in rows:
        files = result.setdefault(group_id, {})
        if share_id != exclude_pdf_of:
            files[("pdf", sha256)] = size or 0
        for item in items if isinstance(items, list) else []:
            files[("file", item["sha256"])] = item["size"]
    owned_blobs = db.query(WritingProject.group_id, WritingRevision.blob_hash).join(
        WritingRevision, WritingRevision.project_id == WritingProject.id,
    ).filter(WritingProject.group_id.in_(group_ids)).distinct().subquery()
    for group_id, byte_count in db.query(owned_blobs.c.group_id, func.sum(WritingBlob.size_bytes)).join(
        WritingBlob, WritingBlob.digest == owned_blobs.c.blob_hash,
    ).group_by(owned_blobs.c.group_id):
        result.setdefault(group_id, {})[("writing", "sources")] = byte_count
    return result


def _group_files(db, group_id: str, *, exclude_pdf_of: str | None = None) -> dict:
    return _stored_files(db, [group_id], exclude_pdf_of=exclude_pdf_of).get(group_id, {})


def storage_used(db, group_id: str) -> int:
    return sum(_group_files(db, group_id).values())


def writing_storage(db, group_id: str) -> dict:
    files = _group_files(db, group_id)
    return {"source_bytes": files.get(("writing", "sources"), 0), "used_bytes": sum(files.values()),
            "quota_bytes": SHARE_QUOTA_BYTES}


def check_quota(db, group_id: str, document=None, *, exclude_share_id: str | None = None, files=()):
    """`files` are supplementary entries ({sha256, size}) about to be added."""
    current = _group_files(db, group_id, exclude_pdf_of=exclude_share_id)
    after = dict(current)
    if document is not None:
        after[("pdf", document.sha256)] = document.size or 0
    after.update({("file", item["sha256"]): item["size"] for item in files})
    total = sum(after.values())
    if total > SHARE_QUOTA_BYTES and total > sum(current.values()):
        raise HTTPException(413, QUOTA_FULL)


def manager_ids(db, group_id: str) -> set:
    return {row.user_id for row in db.query(LibraryGroupMember.user_id).join(
        GroupMember, (GroupMember.group_id == LibraryGroupMember.group_id) & (GroupMember.user_id == LibraryGroupMember.user_id),
    ).filter(LibraryGroupMember.group_id == group_id, LibraryGroupMember.role == "manager")}


def main_manager_id(db, group_id: str) -> str | None:
    """The manager the site administrator designated; only they may change or remove them."""
    group = db.get(Group, group_id)
    user_id = (((group.data or {}).get("library") or {}).get("main_manager_id")) if group else None
    return user_id if user_id and user_id in manager_ids(db, group_id) else None


def funding_manager(db, group_id: str) -> str | None:
    """Whose account pays for the group's own papers and its shared-area AI use: the main manager the
    site administrator designated (the PI). Without one, whoever does the work pays."""
    return main_manager_id(db, group_id)


def set_main_manager(db, group_id: str, user_id: str, admin_id: str):
    _lock_group(db, group_id)
    group = db.get(Group, group_id)
    if group is None or not library_enabled(group):
        raise HTTPException(404, "Research group not found")
    change_role(db, group_id, user_id, "manager", actor=admin_id, by_admin=admin_id)
    if main_manager_id(db, group_id) == user_id:
        return
    data = group.data or {}
    group.data = {**data, "library": {**(data.get("library") or {}), "main_manager_id": user_id}}
    log_member(db, group_id, admin_id, "main_manager_set", user_id, by_admin=admin_id)


def _keep_managers(db, group_id: str, leaving: set, *, by_admin=None):
    """The main manager (PI) stays a member and a manager until the site administrator names another;
    without one (older groups), the last manager stays."""
    main = main_manager_id(db, group_id)
    if main in leaving:
        if not by_admin:
            raise HTTPException(403, "Only the site administrator can change the main manager")
        raise HTTPException(409, "Choose a new PI first")
    if main:
        return
    managers = manager_ids(db, group_id)
    if managers and managers <= leaving:
        raise HTTPException(409, "A research group needs at least one manager")


def change_role(db, group_id: str, user_id: str, role: str, *, actor: str | None = None, by_admin: str | None = None):
    """Any manager appoints or steps back a co-manager; the main manager changes only through the site administrator."""
    _lock_group(db, group_id)
    previous = roles_for(db, group_id, [user_id]).get(user_id)
    previous = previous.role if previous else "member"
    if role == "member" and previous == "manager":
        _keep_managers(db, group_id, {user_id}, by_admin=by_admin)
    record = set_role(db, group_id, user_id, role)
    if role != previous and actor:
        log_member(db, group_id, actor, "manager_appointed" if role == "manager" else "manager_removed", user_id,
                   by_admin=by_admin)
    return record


def set_role(db, group_id: str, user_id: str, role: str):
    if role not in ROLES:
        raise HTTPException(422, "Unsupported group role")
    if db.query(GroupMember.id).filter_by(group_id=group_id, user_id=user_id).first() is None:
        raise HTTPException(404, "This user is not a member of the group")
    now = int(time.time())
    record = db.query(LibraryGroupMember).filter_by(group_id=group_id, user_id=user_id).first()
    if record is None:
        record = LibraryGroupMember(id=str(uuid.uuid4()), group_id=group_id, user_id=user_id,
                                    profile={}, created_at=now)
        db.add(record)
    record.role, record.updated_at = role, now
    return record


def clean_profile(profile: dict) -> dict:
    cleaned = {}
    for name, limit in PROFILE_LIMITS.items():
        value = profile.get(name)
        if value is None:
            continue
        if not isinstance(value, str) or len(value) > limit:
            raise HTTPException(422, "Invalid member profile")
        cleaned[name] = value.strip()
    if "status" in cleaned and cleaned["status"] not in ("", "active", "alumni"):
        raise HTTPException(422, "Invalid member profile")
    if "identity" in cleaned:
        cleaned["identity"] = identity_label(cleaned["identity"])
    if cleaned.get("identity") and cleaned["identity"] not in IDENTITIES:
        raise HTTPException(422, "Invalid member identity")
    return cleaned


def update_profile(db, group_id: str, user_id: str, profile: dict):
    record = db.query(LibraryGroupMember).filter_by(group_id=group_id, user_id=user_id).first()
    if record is None:
        record = set_role(db, group_id, user_id, "member")
    record.profile = {**(record.profile or {}), **clean_profile(profile)}
    record.updated_at = int(time.time())
    return record


def list_members(db, group_id: str, *, viewer_role: str, days: int | None = None, period=None, start_week=None, end_week=None) -> list[dict]:
    """The roster with each member's shares and top three themes, in the selected sharing period."""
    rows = db.query(User.id, User.name, User.email, GroupMember.created_at).join(
        GroupMember, GroupMember.user_id == User.id).filter(GroupMember.group_id == group_id).all()
    roles = roles_for(db, group_id, [row.id for row in rows])
    main = main_manager_id(db, group_id)
    shared = db.query(LibraryGroupShare).filter_by(group_id=group_id, revoked_at=None).filter(in_collection("shared"))
    now = int(time.time())
    shared = shared.filter(LibraryGroupShare.created_at <= now)
    if period and period != "all":
        today = _beijing_day(now)
        start, end = parse_stats_weeks(today, start_week, end_week) if period == "custom_weeks" else (None, None)
        first, after = stats_window(today, period, start, end)
        shared = shared.filter(LibraryGroupShare.created_at >= _day_start(first), LibraryGroupShare.created_at < _day_start(after))
    elif days and not period:
        shared = shared.filter(LibraryGroupShare.created_at >= now - days * 86400)
    settings = group_settings(db, group_id)
    vocabulary = set(settings["guide_vocabulary"])
    aliases = _category_aliases(settings, vocabulary)
    shares, last_share, themes = Counter(), {}, {}
    data = LibraryGroupShare.data
    records = shared.with_entities(LibraryGroupShare.user_id, LibraryGroupShare.created_at,
                                   data["bib"], data["tags"], data["category"])
    for user_id, created_at, bib, tags, category in records:
        shares[user_id] += 1
        last_share[user_id] = max(last_share.get(user_id, 0), created_at)
        names = _share_themes(bib or {}, _share_tag_names(tags, category), vocabulary, aliases)
        themes.setdefault(user_id, Counter()).update(names)

    def top(user_id):
        ranked = sorted(themes.get(user_id, Counter()).items(), key=lambda pair: (-pair[1], pair[0]))
        return [{"name": label, "count": count} for label, count in ranked[:3]]

    result = []
    for row in rows:
        record = roles.get(row.id)
        profile = dict(record.profile or {}) if record else {}
        if profile.get("identity") in ("Alumni", "alumni") and "status" not in profile:
            profile["status"] = "alumni"
        if "identity" in profile:
            profile["identity"] = identity_label(profile["identity"])
        if viewer_role != "manager":
            # Manager notes are roster administration, not a public profile field.
            profile.pop("note", None)
        result.append({"user_id": row.id, "name": row.name, "email": row.email,
                       "role": record.role if record and record.role in ROLES else "member", "main": row.id == main,
                       "profile": profile, "joined_at": row.created_at,
                       "contributions": {"shares": shares[row.id], "last_shared_at": last_share.get(row.id),
                                         "topics": top(row.id)}})
    order = {"manager": 0, "member": 1}
    return sorted(result, key=lambda item: (not item["main"], order[item["role"]], (item["name"] or "").casefold()))


def add_members(db, group_id: str, user_ids: list[str], *, actor: str | None = None, action: str | None = "member_added",
                by_admin: str | None = None):
    """Active members at once, as Unassigned newcomers; any pending join request for them is settled."""
    # Same rows as Groups.add_users_to_group, kept in this transaction so a
    # failure is reported instead of being logged and ignored.
    known = {row.id for row in db.query(User.id).filter(User.id.in_(user_ids)).all()}
    if set(user_ids) - known:
        raise HTTPException(404, "User not found")
    present = {row.user_id for row in db.query(GroupMember.user_id).filter(
        GroupMember.group_id == group_id, GroupMember.user_id.in_(user_ids))}
    records = roles_for(db, group_id, user_ids)
    now = int(time.time())
    added = [user_id for user_id in user_ids if user_id not in present]
    for user_id in added:
        db.add(GroupMember(id=str(uuid.uuid4()), group_id=group_id, user_id=user_id, created_at=now, updated_at=now))
        if user_id not in records:
            db.add(LibraryGroupMember(id=str(uuid.uuid4()), group_id=group_id, user_id=user_id, role="member",
                                      profile={"identity": DEFAULT_IDENTITY}, created_at=now, updated_at=now))
        if action:
            log_member(db, group_id, actor or user_id, action, user_id, by_admin=by_admin)
    db.query(Group).filter_by(id=group_id).update({"updated_at": now}, synchronize_session=False)
    if added:
        db.flush()
        _settle_joins(db, group_id, added, actor or added[0])
        name = db.query(Group.name).filter_by(id=group_id).scalar() or ""
        for user in db.query(User).filter(User.id.in_(added)):
            _retag(user, name + NOT_ACCEPTED, name)
    return added


def remove_members(db, group_id: str, user_ids: list[str], *, acting_user_id: str | None = None,
                   by_admin: str | None = None):
    _lock_group(db, group_id)
    roles = roles_for(db, group_id, user_ids)
    if acting_user_id in user_ids:
        raise HTTPException(409, "Ask the site administrator to remove you from this group")
    _keep_managers(db, group_id, {user_id for user_id, record in roles.items() if record.role == "manager"},
                   by_admin=by_admin)
    present = {row.user_id for row in db.query(GroupMember.user_id).filter(
        GroupMember.group_id == group_id, GroupMember.user_id.in_(user_ids))}
    db.query(GroupMember).filter(GroupMember.group_id == group_id, GroupMember.user_id.in_(user_ids)).delete(
        synchronize_session=False)
    db.query(Group).filter_by(id=group_id).update({"updated_at": int(time.time())}, synchronize_session=False)
    for record in roles.values():
        db.delete(record)
    for user_id in present:
        log_member(db, group_id, acting_user_id or by_admin or "", "member_removed", user_id, by_admin=by_admin)


# The user overview's 分组 (user.user_tags) names the research group an administrator places someone in.
# A declined join request marks that 分组 so the administrator sees it; restoring it lets them ask again.
NOT_ACCEPTED = " - 未接收"
MEMBER_LOG_LIMIT = 500


def _retag(user, old: str, new: str):
    if user is not None and old.strip():
        value = replace_user_tag(user.user_tags, old, new)
        if value != (user.user_tags or ""):
            user.user_tags = value


def log_member(db, group_id: str, actor: str, action: str, member: str, *, by_admin: str | None = None):
    """Membership events for the managers' log; an administrator acting for someone is recorded as by_admin."""
    entry = {"at": int(time.time()), "by": actor, "action": action, "member": member,
             **({"by_admin": by_admin} if by_admin else {})}
    log = group_settings(db, group_id, include_private=True).get("member_log") or []
    save_group_settings(db, group_id, actor, {"member_log": [*log, entry][-MEMBER_LOG_LIMIT:]})


def _join_requests(db, group_id: str) -> list[dict]:
    return [dict(item) for item in group_settings(db, group_id, include_private=True).get("join_requests") or []]


def _close_join_notices(db, group_id: str, request_ids):
    if request_ids:
        db.query(LibraryGroupNotification).filter(
            LibraryGroupNotification.group_id == group_id, LibraryGroupNotification.kind.in_(JOIN_REQUEST_KINDS),
            LibraryGroupNotification.comment_id.in_(list(request_ids)), LibraryGroupNotification.read_at.is_(None),
        ).update({"read_at": int(time.time())}, synchronize_session=False)


def _settle_joins(db, group_id: str, user_ids, actor: str):
    items = _join_requests(db, group_id)
    settled = [item for item in items if item["user_id"] in user_ids and item["status"] == "pending"]
    if settled:
        now = int(time.time())
        for item in settled:
            item.update(status="joined", decided_at=now, decided_by=actor)
        save_group_settings(db, group_id, actor, {"join_requests": items})
        _close_join_notices(db, group_id, {item["id"] for item in settled})


def request_join(db, admin_id: str, group_id: str, user_id: str) -> dict:
    """The site administrator applies for a user; the user is not told and sees nothing until approved."""
    _lock_group(db, group_id)
    group = db.get(Group, group_id)
    if group is None or not library_enabled(group):
        raise HTTPException(404, "Research group not found")
    if db.get(User, user_id) is None:
        raise HTTPException(404, "User not found")
    if db.query(GroupMember.id).filter_by(group_id=group_id, user_id=user_id).first() is not None:
        raise HTTPException(409, "This user is already a member of the group")
    managers = manager_ids(db, group_id)
    if not managers:
        raise HTTPException(409, "This research group has no manager to review requests yet")
    items = _join_requests(db, group_id)
    pending = next((item for item in items if item["user_id"] == user_id and item["status"] == "pending"), None)
    if pending is not None:
        return pending
    now = int(time.time())
    item = {"id": str(uuid.uuid4()), "user_id": user_id, "status": "pending", "created_at": now}
    kept = [entry for entry in items if entry["status"] == "pending" or entry.get("decided_at", 0) > now - 365 * 86400]
    save_group_settings(db, group_id, admin_id, {"join_requests": [*kept[-300:], item]})
    log_member(db, group_id, user_id, "join_requested", user_id, by_admin=admin_id)
    for manager in managers:
        # Presented as the user's own application.
        db.add(LibraryGroupNotification(id=notification_id(), user_id=manager, group_id=group_id, kind="join_request",
                                        actor_id=user_id, share_id=None, comment_id=item["id"], created_at=now))
    return item


def group_join_statuses(db, group_id: str) -> dict[str, str]:
    """For the administrator: each user's latest join request in this group that is pending or declined."""
    latest = {item["user_id"]: item["status"] for item in _join_requests(db, group_id)}
    return {user_id: status for user_id, status in latest.items() if status in ("pending", "rejected")}


def join_statuses(db, user_id: str, group_ids) -> dict[str, str]:
    """For the administrator: each group's latest join request of this user that is pending or declined."""
    result = {}
    for record in db.query(LibraryGroupSetting).filter(LibraryGroupSetting.group_id.in_(list(group_ids))):
        mine = [item for item in (record.data or {}).get("join_requests") or [] if item["user_id"] == user_id]
        if mine and mine[-1]["status"] in ("pending", "rejected"):
            result[record.group_id] = mine[-1]["status"]
    return result


def _public_join(item, users, names) -> dict:
    user = users.get(item["user_id"])
    return {"id": item["id"], "user_id": item["user_id"], "name": (user.name if user else "") or "",
            "email": user.email if user else "", "status": item["status"], "created_at": item["created_at"],
            "decided_at": item.get("decided_at"), "decided_by_name": names.get(item.get("decided_by"), "")}


def list_join_requests(db, group_id: str) -> list[dict]:
    """Pending requests, then the last month's decisions with who made them; for managers only."""
    since = int(time.time()) - 30 * 86400
    items = _join_requests(db, group_id)
    items = ([item for item in items if item["status"] == "pending"]
             + sorted((item for item in items if item["status"] != "pending" and item.get("decided_at", 0) > since),
                      key=lambda item: -item["decided_at"])[:20])
    users = {row.id: row for row in db.query(User.id, User.name, User.email).filter(
        User.id.in_({item["user_id"] for item in items}))} if items else {}
    names = user_names(db, {item.get("decided_by") for item in items})
    return [_public_join(item, users, names) for item in items]


def decide_join(db, manager_id: str, group_id: str, request_id: str, approve: bool, *, by_admin: bool = False) -> dict:
    """Approve or decline only, and the first decision stands; the user is never notified.
    A declined user's 分组 shows 未接收. The site administrator (`by_admin`) decides as a manager would."""
    _lock_group(db, group_id)
    if by_admin:
        group = db.get(Group, group_id)
        if group is None or not library_enabled(group):
            raise HTTPException(404, "Research group not found")
    else:
        group = require_manager(db, manager_id, group_id)
    items = _join_requests(db, group_id)
    item = next((entry for entry in items if entry["id"] == request_id), None)
    if item is None:
        raise HTTPException(404, "Join request not found")
    if item["status"] == "pending":
        item.update(status="approved" if approve else "rejected", decided_at=int(time.time()), decided_by=manager_id)
        save_group_settings(db, group_id, manager_id, {"join_requests": items})
        _close_join_notices(db, group_id, {request_id})
        if approve:
            add_members(db, group_id, [item["user_id"]], action=None)
            log_member(db, group_id, manager_id, "join_approved", item["user_id"], by_admin=manager_id if by_admin else None)
        else:
            _retag(db.get(User, item["user_id"]), group.name, group.name + NOT_ACCEPTED)
            log_member(db, group_id, manager_id, "join_rejected", item["user_id"], by_admin=manager_id if by_admin else None)
    users = {row.id: row for row in db.query(User.id, User.name, User.email).filter(User.id == item["user_id"])}
    return _public_join(item, users, user_names(db, [item.get("decided_by")]))


def research_group_overview(db, *, query: str = "", offset: int = 0, limit: int = 30) -> dict:
    """The site administrator's list of research groups, searchable by name, description or section.
    A group switched off as a research group stays listed, marked not enabled, so it can be switched back on."""
    rows = db.query(Group).filter(research_group_condition())
    text = query.strip()
    if text:
        pattern = "%" + text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
        rows = rows.filter(Group.name.ilike(pattern, escape="\\") | Group.description.ilike(pattern, escape="\\")
                           | Group.data["library"]["section"].as_string().ilike(pattern, escape="\\"))
    total = rows.count()
    page = rows.order_by(Group.name, Group.id).offset(offset).limit(limit).all()
    ids = [group.id for group in page]
    metrics = group_metrics(db, ids)
    managers = {}
    for group_id, user_id in db.query(LibraryGroupMember.group_id, LibraryGroupMember.user_id).join(
            GroupMember, (GroupMember.group_id == LibraryGroupMember.group_id) & (GroupMember.user_id == LibraryGroupMember.user_id),
    ).filter(LibraryGroupMember.group_id.in_(ids), LibraryGroupMember.role == "manager"):
        managers.setdefault(group_id, set()).add(user_id)
    mains = {group.id: main for group in page
             if (main := ((group.data or {}).get("library") or {}).get("main_manager_id")) in managers.get(group.id, set())}
    names = user_names(db, mains.values())
    return {"total": total, "items": [
        {"id": group.id, "name": group.name, "description": group.description or "",
         "section": str(((group.data or {}).get("library") or {}).get("section") or ""),
         "main_manager_id": mains.get(group.id), "main_manager_name": names.get(mains.get(group.id), ""),
         "manager_count": len(managers.get(group.id, ())), "enabled": library_enabled(group),
         "active": library_enabled(group) and bool(managers.get(group.id)),
         **metrics[group.id], "storage_limit": SHARE_QUOTA_BYTES} for group in page]}


def search_users(db, query: str, *, exclude_group_id: str, limit: int = 10) -> list[dict]:
    text = query.strip()
    if len(text) < 2:
        return []
    escaped = text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    members = db.query(GroupMember.user_id).filter_by(group_id=exclude_group_id)
    rows = db.query(User.id, User.name, User.email).filter(
        User.role.in_(("user", "admin")), ~User.id.in_(members),
        User.name.ilike(f"%{escaped}%", escape="\\") | User.email.ilike(f"%{escaped}%", escape="\\"),
    ).order_by(User.name).limit(limit).all()
    return [{"user_id": row.id, "name": row.name, "email": row.email} for row in rows]


def active_work(db, *, user_id=None, group_id=None, paper_ids=None):
    """A compact public progress record per visible paper or share."""
    key = LibraryGroupShare.id if group_id else LibraryPaper.id
    result = LibraryJob.result
    rows = db.query(key, LibraryJob.kind, LibraryJob.status, result["done"], result["completed"],
                    result["total"], result["stage"], result["requested_total"],
                    result["retry_done"], result["reused_pages"], result["automatic_retry_attempt"],
                    result["automatic_retry_limit"], result["automatic_retry_at"],
                    result["graph_batches_done"], result["graph_batches_total"]).select_from(LibraryJob).join(
        LibraryPaper, LibraryPaper.id == LibraryJob.paper_id).filter(
        LibraryPaper.deleted_at.is_(None), LibraryJob.user_id == LibraryPaper.user_id)
    if group_id:
        rows = rows.join(LibraryGroupShare, LibraryGroupShare.paper_id == LibraryPaper.id).filter(
            LibraryGroupShare.group_id == group_id, LibraryGroupShare.revoked_at.is_(None),
            LibraryGroupShare.document_id == LibraryPaper.document_id,
            or_(LibraryPaper.metadata_json["group_upload"].as_string() == group_id,
                LibraryJob.options["_guide_group_id"].as_string() == group_id,
                and_(LibraryJob.kind == "parse", LibraryGroupShare.data["awaiting_guide"].as_boolean().is_(True))))
    else:
        rows = rows.filter(LibraryPaper.user_id == user_id)
        if paper_ids is None:
            rows = rows.filter(*service.personal_papers())
    if paper_ids is not None:
        rows = rows.filter(LibraryPaper.id.in_(paper_ids))
    items = {}
    active = rows.filter(LibraryJob.status.in_(("running", "queued")))
    if group_id:
        active = active.order_by(case((LibraryJob.kind.in_(("parse", "guide")), 0), else_=1))
    for identity, kind, status, done, completed, total, stage, requested, retry_done, reused, attempt, limit, retry_at, graph_done, graph_total in active.order_by(
            LibraryJob.status.desc(), LibraryJob.created_at, LibraryJob.id):
        items.setdefault(identity, {"kind": kind, "status": status, "stage": stage,
            "completed": len(done) if isinstance(done, list) else completed, "total": total,
            **({"requested_total": requested, "retry_done": retry_done, "reused_pages": reused}
               if retry_done is not None else {}),
            **({"automatic_retry_attempt": attempt, "automatic_retry_limit": limit}
               if attempt is not None else {}),
            **({"automatic_retry_at": retry_at} if retry_at is not None else {}),
            **({"graph_batches_done": graph_done, "graph_batches_total": graph_total}
               if graph_done is not None and graph_total is not None else {})})
    if not group_id:
        return items

    # Keep failures visible across refreshes and suppress them when a newer attempt settles.
    terminal = rows.with_entities(
        key.label("share_id"), LibraryGroupShare.user_id.label("uploader"), LibraryGroupShare.document_id,
        LibraryJob.id.label("job_id"), LibraryJob.user_id.label("owner"), LibraryJob.kind,
        LibraryJob.status,
        func.row_number().over(partition_by=(key, LibraryJob.kind),
            order_by=(LibraryJob.created_at.desc(), LibraryJob.updated_at.desc(),
                      case((result["automatic_retry_id"].as_string().is_not(None), 1), else_=0),
                      LibraryJob.id.desc())).label("position"),
    ).filter(LibraryJob.kind.in_(("guide", "parse")),
             LibraryJob.status.in_(("completed", "failed", "cancelled")),
             LibraryJob.options["_source_revision"].as_string() == LibraryGroupShare.sha256).subquery()
    latest = db.query(terminal, LibraryJob).join(
        LibraryJob, LibraryJob.id == terminal.c.job_id).filter(
        terminal.c.position == 1, terminal.c.status == "failed").order_by(terminal.c.kind)
    failed_shares = set()
    for row in latest:
        if row.share_id in failed_shares:
            continue
        if items.get(row.share_id, {}).get("kind") in {"guide", "parse"}:
            continue
        job = row.LibraryJob
        state = job.result or {}
        done = state.get("done")
        page_errors = (state.get("errors") or {}).values()
        error = next((code for code in ("guide_page_disconnected", "guide_page_unavailable", "guide_page_timeout")
                      if code in page_errors), job.error)
        work = {"kind": row.kind, "status": row.status, "stage": state.get("stage"),
                "completed": len(done) if isinstance(done, list) else state.get("pages"),
                "total": state.get("total", state.get("total_pages")), "error": error,
                "failed_pages": state.get("failed_pages", state.get("failed", []))}
        if row.kind == "guide" and user_id in {row.owner, row.uploader}:
            work["retry_job"] = {"id": row.job_id, "status": row.status, "error": job.error,
                                 "result": {field: state[field] for field in (
                                     "stage", "done", "total", "paper_output_policy", "failed", "failed_pages",
                                     "errors", "timeout_retry_stages", "automatic_retry_attempt",
                                     "automatic_retry_limit", "automatic_retry_id", "automatic_retry_at") if field in state}}
            if state.get("stage") == "graph" and (document := db.get(LibraryDocument, row.document_id)) is not None:
                if service.guide_graph_retry_available(job, document):
                    work["retry_job"]["retry_graph"] = True
        items[row.share_id] = work
        failed_shares.add(row.share_id)
    return items


def translation_progress(db, user_id: str, pairs, *, target_language: str, group_id=None) -> dict:
    """Return per-paper {completed,total} for current revisions; pairs are (paper, document)."""
    from open_webui.utils.library.translation_source import translation_required

    if not pairs:
        return {}
    owners = {paper.id: paper.user_id for paper, _ in pairs}
    # Block and paper JSON are megabytes per page of papers: read each block's language once while
    # counting, then compare languages on the few (paper, language) groups instead of on every block.
    block_language = func.nullif(LibraryBlock.meta["language"].as_string(), "")

    def required_blocks(counted):
        required = translation_required(func.coalesce(
            counted.c.language, LibraryPaper.metadata_json["bib"]["language"].as_string()), target_language)
        return db.query(counted.c.paper_id, func.sum(case((required, counted.c.blocks), else_=0)),
                        func.sum(counted.c.blocks)).join(
            LibraryPaper, LibraryPaper.id == counted.c.paper_id).group_by(counted.c.paper_id).all()

    totals = {paper_id: (int(total or 0), int(source_total or 0)) for paper_id, total, source_total in required_blocks(db.query(
        LibraryPaper.id.label("paper_id"), block_language.label("language"),
        func.count(LibraryBlock.id).label("blocks")).select_from(LibraryBlock).join(
        LibraryPaper, and_(LibraryPaper.document_id == LibraryBlock.document_id,
                           LibraryPaper.user_id == LibraryBlock.user_id)).join(
        LibraryDocument, LibraryDocument.id == LibraryBlock.document_id).filter(
        LibraryPaper.id.in_(owners), LibraryBlock.parse_version == LibraryDocument.parse_version,
        LibraryBlock.kind.notin_(("reference", "formula")),
    ).group_by(LibraryPaper.id, block_language).subquery())}
    current = [(paper.user_id, paper.id, f"{document.sha256}:{document.parse_version}") for paper, document in pairs]
    legacy = service.legacy_translation_ids(db, pairs, target_language)
    completed = {paper_id: int(count or 0) for paper_id, count, _ in required_blocks(db.query(
        LibraryArtifact.paper_id.label("paper_id"), block_language.label("language"),
        func.count(func.distinct(LibraryBlock.id)).label("blocks")).select_from(LibraryArtifact).join(
        LibraryBlock, service.translation_block_match(legacy)).join(
        LibraryDocument, LibraryDocument.id == LibraryBlock.document_id).filter(
        tuple_(LibraryArtifact.user_id, LibraryArtifact.paper_id, LibraryArtifact.source_version).in_(current),
        LibraryArtifact.kind == "translation", LibraryBlock.parse_version == LibraryDocument.parse_version,
        LibraryBlock.kind.notin_(("reference", "formula")),
        LibraryArtifact.data["target_language"].as_string() == target_language,
    ).group_by(LibraryArtifact.paper_id, block_language).subquery())}
    active = {} if group_id else active_work(db, user_id=user_id, paper_ids=list(owners))
    return {paper.id: {"completed": min(completed.get(paper.id, 0), totals.get(paper.id, (0, 0))[0]),
                       "total": totals.get(paper.id, (0, 0))[0], "target_language": target_language,
                       "not_required": totals.get(paper.id, (0, 0))[1] > 0 and totals[paper.id][0] == 0,
                       "source_language": ((paper.metadata_json or {}).get("bib") or {}).get("language"),
                       "active_job": active.get(paper.id)} for paper, document in pairs}


def processing_state(guide, progress, source_version=None) -> str:
    """Status dot: AI guide ready for the current source, a job running, or not processed."""
    if (progress or {}).get("active_job"):
        return "running"
    guide = guide if isinstance(guide, dict) else {}
    current = source_version is None or guide.get("source_version") == source_version
    return "done" if guide.get("sections") and current else "none"


def reading_entry(db, user_id: str, share):
    """The member's private reading entry for the current version of a share, if opened before."""
    return db.query(LibraryPaper).join(LibraryDocument, LibraryDocument.id == LibraryPaper.document_id).filter(
        LibraryPaper.user_id == user_id, LibraryPaper.deleted_at.is_(None), LibraryDocument.sha256 == share.sha256,
        LibraryPaper.metadata_json["group_share_id"].as_string() == share.id).first()


def personal_copy(db, user_id: str, sha256: str):
    """The member's own paper on a bookshelf with these PDF bytes, if any."""
    return db.query(LibraryPaper).join(LibraryDocument, LibraryDocument.id == LibraryPaper.document_id).filter(
        LibraryPaper.user_id == user_id, LibraryPaper.deleted_at.is_(None), LibraryDocument.sha256 == sha256,
        *service.personal_papers(supplements=True)).first()


SNAPSHOT_KEYS = ("published_artifacts", "published_parse")


def published_of(share) -> dict:
    """The share's frozen publication, kept apart from `data` (see LibraryGroupShare.published)."""
    return getattr(share, "published", None) or {}


def published_artifact_values(db, published=LibraryGroupShare.published):
    """Each share's published artifacts as rows of `value`, for queries that read a few of them."""
    value = column("value", JSON)
    if db.get_bind().dialect.name == "sqlite":
        return func.json_each(published, "$.published_artifacts").table_valued(value)
    return func.jsonb_array_elements(published["published_artifacts"]).table_valued(value).render_derived()


def _split_snapshot(values: dict) -> tuple[dict, dict]:
    """A publication snapshot as (`data` fields, `published` fields)."""
    return ({key: value for key, value in values.items() if key not in SNAPSHOT_KEYS},
            {key: values[key] for key in SNAPSHOT_KEYS if key in values})


def versions(share) -> list[dict]:
    return list((share.data or {}).get("versions") or [])


def share_tags(share) -> list[str]:
    data = share.data or {}
    return _share_tag_names(data.get("tags"), data.get("category"))


def _share_tag_names(tags, category) -> list[str]:
    return list(dict.fromkeys(value.strip() for value in [*(tags if isinstance(tags, list) else []), category]
                              if isinstance(value, str) and value.strip()))


def _guide_group_id(db, paper) -> str | None:
    metadata = paper.metadata_json or {}
    group_id = metadata.get("group_upload")
    if not group_id and (share_id := metadata.get("group_share_id")):
        share = db.get(LibraryGroupShare, share_id)
        if share is not None and share.revoked_at is None:
            group_id = share.group_id
    if group_id and db.query(GroupMember.id).filter_by(group_id=group_id, user_id=paper.user_id).first():
        group = db.get(Group, group_id)
        if group is not None and library_enabled(group):
            return group_id
    return None


def guide_vocabulary(db, paper, *, group_id: str | None = None) -> list[str]:
    """Return the authorized group's topic labels for this paper."""
    group_id = group_id or _guide_group_id(db, paper)
    return guide_vocabulary_terms(db, group_id) if group_id else []


def _category_aliases(settings, vocabulary):
    aliases = {}
    for table in settings["glossaries"]:
        for term, label in table.get("terms", {}).items():
            if label in vocabulary:
                aliases.setdefault(_normalized(term), set()).add(label)
    return aliases


def normalize_guide_categories(db, paper, candidates, *, group_id: str | None = None, verified_labels=None) -> list[str]:
    """Resolve unambiguous aliases to the group's configured labels."""
    from open_webui.utils.library.guide import category_candidates

    group_id = group_id or _guide_group_id(db, paper)
    clean = category_candidates(candidates)
    if not group_id or not clean:
        return clean
    if verified_labels is not None:
        _lock_group(db, group_id)
    settings = group_settings(db, group_id)
    vocabulary = set(settings["guide_vocabulary"])
    if not vocabulary and verified_labels is None:
        return clean
    aliases = _category_aliases(settings, vocabulary)
    labels = []
    for term in clean:
        if term in vocabulary:
            labels.append(term)
        elif term in aliases:
            if len(aliases[term]) == 1:
                labels.append(next(iter(aliases[term])))
    for term in clean:
        if len(set(labels)) >= 2:
            break
        if term not in vocabulary and term not in aliases and verified_labels is not None and term in verified_labels:
            labels.append(term)
    order = {term: index for index, term in enumerate(clean)}
    for term in clean:
        if term in aliases and len(aliases[term]) == 1:
            order.setdefault(next(iter(aliases[term])), order[term])
    labels.sort(key=order.__getitem__)
    if additions := set(labels) - vocabulary:
        save_group_settings(db, group_id, paper.user_id, {"guide_vocabulary": sorted(vocabulary | additions)})
    return list(dict.fromkeys(labels))


def vocabulary_suggestions(db, group_id: str, *, limit: int = 40) -> list[dict]:
    """Labels the group's papers already carry but its reading guide vocabulary lacks: their short
    Chinese tags, and short Chinese keywords that at least two papers share."""
    from open_webui.utils.library.guide import category_vocabulary

    known = set(guide_vocabulary_terms(db, group_id))
    tagged: set[str] = set()
    papers: dict[str, set[str]] = {}
    data = LibraryGroupShare.data
    for digest, tags, category, terms in db.query(LibraryGroupShare.sha256, data["tags"], data["category"], data["bib"]["keywords_zh"]).filter(
            LibraryGroupShare.group_id == group_id, LibraryGroupShare.revoked_at.is_(None)):
        labels = set(category_vocabulary(_share_tag_names(tags, category))) - known
        tagged.update(labels)
        for name in (labels | set(category_vocabulary(terms))) - known:
            papers.setdefault(name, set()).add(digest)
    counts = {name: len(matches) for name, matches in papers.items()}
    return [{"name": name, "count": count} for name, count in sorted(counts.items(), key=lambda item: (-item[1], item[0]))
            if name in tagged or count >= 2][:limit]


def guide_vocabulary_terms(db, group_id: str) -> list[str]:
    from open_webui.utils.library.guide import category_vocabulary

    return category_vocabulary(group_settings(db, group_id).get("guide_vocabulary"))


def suggested_tags(db, group_id, paper, *, categories=None) -> list[str]:
    if categories is None:
        bib = (paper.metadata_json or {}).get("bib") or {}
        categories = normalize_guide_categories(db, paper, bib.get("categories"), group_id=group_id)
    return list(dict.fromkeys([*(paper.tags or []), *categories]))[:100]


def share_bib(paper) -> dict:
    bib = ((paper.metadata_json or {}).get("bib") or {}) if paper else {}
    return shared_bib_fields(bib)


def shared_bib_fields(bib: dict) -> dict:
    fields = normalize_type_and_month({
        key: deepcopy(bib[key]) for key in SHARED_BIB_FIELDS if key in bib and bib[key] is not None
    })
    if "metrics" in fields:
        metrics = fields.pop("metrics")
        if isinstance(metrics, dict):
            fields["metrics"] = {key: metrics[key] for key in (
                "journal", "impact_factor", "jcr_quartile", "cas_quartile", "cas_year", "year",
            ) if metrics.get(key) is not None}
    return metadata.reconcile_keyword_types(fields)


def share_bibliography(share) -> dict:
    # The publication is independent of subsequent edits in the sharer's private library.
    # Legacy shares already contain a bibliography snapshot; never recover it from a live paper.
    bib = shared_bib_fields((share.data or {}).get("bib") or {})
    return metadata.with_metrics(bib)


def share_bib_for_edit(share) -> dict:
    bib = {**share_bibliography(share), "title": share.title}
    if bib.get("authors"):
        bib["authors"] = [{**author, "id": author.get("id") or uuid.uuid5(uuid.NAMESPACE_URL, f"{share.id}/{index}").hex}
                          for index, author in enumerate(metadata.clean(bib).get("authors", []))]
    return bib


PRIVATE_PROCESSING = frozenset({"job_id", "embedding_job_id", "cost", "tokens", "receipt", "shared_from",
                                "instructions", "prompt", "system_prompt", "messages", "glossary", "paper_key"})


def _public_processing(value):
    """Published processing results carry content, without private billing or job identifiers."""
    if isinstance(value, dict):
        return {key: _public_processing(item) for key, item in value.items() if key not in PRIVATE_PROCESSING}
    if isinstance(value, list):
        return [_public_processing(item) for item in value]
    # JSON leaves are immutable; the containers above are the copy.
    return value


def _public_guide(guide):
    if not isinstance(guide, dict):
        return {}
    result = {key: _public_processing(guide[key]) for key in (
        "version", "target_language", "source_revision", "parse_version", "source_version",
        "status", "complete", "created_at", "pages", "missing_pages", "failed_pages",
    ) if key in guide}
    if "sections" in guide:
        result["sections"] = [{key: item[key] for key in ("title", "content") if key in item}
                              for item in guide["sections"] if isinstance(item, dict)]
    if isinstance(guide.get("pipeline"), dict):
        result["pipeline"] = {name: {key: value for key, value in stage.items() if key in {
            "status", "source_version", "indexed_blocks", "total_blocks", "entities", "relations",
            "not_required", "source_language",
            "done_pages", "total_pages", "translated_blocks", "items", "unlocated", "citation_issues", "sections",
            "expected_numbered", "missing_numbers", "duplicate_numbers", "coverage_source", "abstracts", "missing_abstracts",
            "missing_fields", "missing_sections", "invalid_section_pages", "missing_pages", "unverified_locations", "missing_materials",
        }} for name, stage in guide["pipeline"].items() if isinstance(stage, dict)}
    return result


def linked_guide_state(db, paper, document):
    """Resolve the reader's actual evidence for the accessible publication revision."""
    from open_webui.utils.library import guide, semantic

    metadata = paper.metadata_json or {}
    share_id = metadata.get("group_share_id")
    current = metadata.get("guide") or {}
    if not share_id or current.get("job_id"):
        return None
    try:
        share, _ = require_share(db, paper.user_id, share_id)
    except HTTPException as exc:
        if exc.status_code != 404:
            raise
        return None
    published = published_of(share)
    values = share.data or {}
    version = f"{document.sha256}:{document.parse_version}"
    snapshot = _public_guide(values.get("guide"))
    frozen_parse = (published.get("published_parse") or {}).get("parse_version") or values.get("parse_version")
    if (share.sha256 != document.sha256 or not snapshot.get("sections")
            or (frozen_parse and frozen_parse != document.parse_version)
            or snapshot.get("source_version", version if frozen_parse else None) != version):
        return None

    artifacts = {item["kind"] for item in published.get("published_artifacts") or []
                 if item.get("source_version") == version}
    page_count = document.page_count or 0
    copied_pages = snapshot.get("pages")
    if not isinstance(copied_pages, list):
        copied_pages = [page.get("page_index") for page in (document.meta or {}).get("pages") or []
                        if page.get("guide") or ("guide_paper" in artifacts and page.get("extraction") == "vision")]
    done_pages = sorted({page for page in copied_pages if type(page) is int and 0 <= page < page_count})
    covered = bool(page_count and len(done_pages) == page_count)

    language = snapshot.get("target_language") or "zh-CN"
    graph = service.current_artifact(db, paper.id, paper.user_id, document, "graph")
    graph_data = (graph.data or {}) if graph is not None and "graph" in artifacts else {}
    graph_available = isinstance(graph_data.get("entities"), list) and isinstance(graph_data.get("relations"), list)
    materials = service.current_artifact(db, paper.id, paper.user_id, document, "materials")
    bibliography = values.get("bib") or {}
    embedding = semantic.readiness(db, paper.user_id, paper_ids=[paper.id])
    material_items = (materials.data or {}).get("items", []) if materials else []
    pipeline = {
        "recognition": {"status": "ready" if covered else "partial", "done_pages": done_pages, "total_pages": page_count},
        "metadata": guide.metadata_stage(bibliography, snapshot["sections"], language, pages=done_pages),
        "materials": guide.material_stage(material_items, range(page_count), pages=(document.meta or {}).get("pages") or [],
                                         covered=covered and "materials" in artifacts and materials is not None),
        "translations": service.guide_translation_stage(db, paper, document, language, covered=covered),
        "graph": {"status": graph_data.get("status", "ready") if graph_available else "not_indexed",
                  "entities": len(graph_data.get("entities") or []), "relations": len(graph_data.get("relations") or [])},
        "embedding": {key: embedding[key] for key in ("status", "indexed_blocks", "total_blocks")},
    }
    if "guide_paper" not in artifacts:
        pipeline["metadata"]["status"] = "partial"
    # Opening a shared copy must not promote an incomplete result to ready merely
    # because the corresponding rows were copied. Use the evidence frozen with it.
    published_stages = snapshot.get("pipeline") or {}
    for name in ("references", "materials", "translations", "metadata"):
        stage = published_stages.get(name) or {}
        if stage.get("source_version") != version:
            continue
        if name == "references":
            pipeline[name] = {**stage, "status": stage["status"] if "references" in artifacts else "partial"}
        else:
            effective = pipeline[name]
            if stage.get("status") != "ready":
                effective["status"] = "partial"
            if name == "translations" and stage.get("citation_issues"):
                effective.update(status="partial", citation_issues=stage["citation_issues"])
    pipeline = {name: {**stage, "source_version": version} for name, stage in pipeline.items()}
    status = guide.pipeline_status(pipeline)
    return {**snapshot, "source_version": version, "pages": done_pages, "pipeline": pipeline,
            "status": status, "complete": status == "ready"}


def _publication_record(paper):
    return {"bib": share_bib(paper), "guide": _public_guide((paper.metadata_json or {}).get("guide"))}


def publication_snapshot(db, paper, document, *, include_translations, group_id=None):
    record = _publication_record(paper)
    edited = ((paper.metadata_json or {}).get("bib") or {}).get("edited") or []
    if protected := sorted(set(edited) & {"authors", "article_type", "title"}):
        record["bib_edited"] = protected
    if group_id:
        record["bib"] = _publication_bib(db, group_id, paper, record["bib"])
    artifacts = _publication_artifacts(db, paper, document, include_translations=include_translations, group_id=group_id)
    if "authors" not in edited:
        guide = next((item["data"] for item in artifacts if item["kind"] == "guide_paper"), {})
        record["bib"] = metadata.with_author_evidence(record["bib"], guide.get("bib") or {})
    return {**record, "awaiting_guide": bool((paper.metadata_json or {}).get("auto_guide")),
            "published_complete": _publication_complete(db, paper, document),
            "published_parse": _publication_parse(document),
            "published_artifacts": artifacts}


def _publication_bib(db, group_id, paper, bib):
    bib = normalize_type_and_month(bib)
    if "categories" not in bib:
        return bib
    fields = {**bib, "categories": normalize_guide_categories(db, paper, bib["categories"], group_id=group_id)}
    if not fields["categories"]:
        fields.pop("categories")
    return fields


def _publication_parse(document):
    return {"parse_version": document.parse_version, "status": document.status,
            "page_count": document.page_count, "meta": _public_processing(document.meta or {})}


def _publication_complete(db, paper, document):
    # An AI guide asked for at upload is still to come.
    if (paper.metadata_json or {}).get("auto_guide"):
        return False
    return document.status in {"ready", "partial", "no_text", "needs_ocr"} and not db.query(LibraryJob.id).filter(
        LibraryJob.paper_id == paper.id, LibraryJob.user_id == paper.user_id,
        LibraryJob.status.in_(("queued", "running", "paused")), LibraryJob.kind != "embed").first()


def _has_published_guide(paper, version):
    guide = (paper.metadata_json or {}).get("guide") or {}
    return (
        guide.get("source_version") == version
        and bool(guide.get("sections"))
        and (bool(guide.get("paper_key")) or guide.get("status") == "ready")
    )


def _notify_published_paper(db, share, version):
    data = share.data or {}
    guide = data.get("guide") or {}
    if not data.get("awaiting_paper_notice") or not guide.get("sections") or guide.get("source_version") != version:
        return

    # The caller holds the group lock and commits the snapshot with the notices.
    share.data = {key: value for key, value in data.items() if key != "awaiting_paper_notice"}
    members = db.query(GroupMember.user_id).join(Group, Group.id == GroupMember.group_id).filter(
        GroupMember.group_id == share.group_id,
        Group.data["library"]["enabled"].as_boolean().is_(True),
    )
    if share.user_id is not None:
        members = members.filter(GroupMember.user_id != (data.get("submitted_by") or share.user_id))
    now = int(time.time())
    kind = "output" if share_collection(share) == "output" else "share"
    for (member,) in members.distinct():
        db.add(LibraryGroupNotification(id=notification_id(), user_id=member, group_id=share.group_id,
            kind=kind, actor_id=share.user_id, share_id=share.id, created_at=now))


def _published_source(db, share, *, frozen=False):
    source = db.get(LibraryDocument, share.document_id)
    if source is None:
        return None
    data = share.data or {}
    version = data.get("parse_version")
    if frozen or (version and data.get("published_complete")):
        published = published_of(share).get("published_parse")
        if published is None:
            if not (version and data.get("published_complete")):
                return None
            published = {"parse_version": version, "status": "ready"}
        source = SimpleNamespace(**{**service.record_dict(source), **published})
    return source


def _publication_artifacts(db, paper, document, *, include_translations, group_id=None, published=frozenset()):
    """The paper's current processing results, newest per kind (and per block and language for
    translations). Keys in `published`, as `_published_artifacts` builds them, are left out."""
    kinds = ["materials", "references", "printed_references", "graph", "guide_paper", *(["translation"] if include_translations else [])]
    version = f"{document.sha256}:{document.parse_version}"
    kinds = [kind for kind in kinds if (version, kind) not in published]
    rows = db.query(LibraryArtifact).filter_by(user_id=paper.user_id, paper_id=paper.id,
        document_id=document.id, source_version=version).filter(LibraryArtifact.kind.in_(kinds)).order_by(
            LibraryArtifact.created_at.desc(), LibraryArtifact.id.desc())
    if include_translations:
        legacy = service.legacy_translation_ids(db, [(paper, document)])
        matched = db.query(LibraryBlock.id).filter(service.translation_block_match(legacy),
            LibraryBlock.parse_version == document.parse_version).exists()
        rows = rows.filter(or_(LibraryArtifact.kind != "translation", matched))
    seen, items = set(), []
    for row in rows:
        data = row.data or {}
        key = (row.kind, data.get("block_id"), data.get("target_language")) if row.kind == "translation" else (row.kind,)
        if key in seen or data.get("translation_stale"):
            continue
        seen.add(key)
        if (row.source_version, *key) in published:
            continue
        if group_id and row.kind == "guide_paper" and isinstance(data.get("bib"), dict):
            data = {**data, "bib": _publication_bib(db, group_id, paper, data["bib"])}
        if row.kind == "translation" and row.id in legacy:
            data = {**data, "source_block_text": legacy[row.id]}
        items.append({"id": row.id, "kind": row.kind, "model_id": row.model_id,
                      "source_version": row.source_version, "data": _public_processing(data)})
    return items


def _published_artifacts(db, share, source, *, paper=None):
    """Reuse the published cache; pending automatic processing may fill missing results once."""
    data = dict(share.data or {})
    items = list(published_of(share).get("published_artifacts") or [])
    version = f"{source.sha256}:{source.parse_version}"
    if data.get("published_complete"):
        return [item for item in items if item["source_version"] == version]
    known = {(item["source_version"], item["kind"], item["data"].get("block_id"),
              item["data"].get("target_language")) if item["kind"] == "translation"
             else (item["source_version"], item["kind"]) for item in items}
    if paper is None:
        paper = db.get(LibraryPaper, share.paper_id)
    if paper is not None:
        for item in _publication_artifacts(db, paper, source, published=known,
                include_translations=bool(data.get("include_translations")), group_id=share.group_id):
            key = (item["source_version"], item["kind"], item["data"].get("block_id"),
                   item["data"].get("target_language")) if item["kind"] == "translation" else (item["source_version"], item["kind"])
            if key not in known and not item["data"].get("manually_edited"):
                items.append(item)
                known.add(key)
    # This path runs under the same share/group lock as requests, decisions and revocation.
    complete = _publication_complete(db, paper, source) if paper is not None else True
    record = next((item["data"] for item in items if item["kind"] == "guide_paper"
                   and item["source_version"] == version), None)
    if data.get("awaiting_guide"):
        if record is None:
            complete = False
        else:
            data["awaiting_guide"] = False
    if record is not None:
        # A pending, already authorized guide may finish. Read its generated artifact,
        # never the mutable personal bibliography/guide, and fill only absent content.
        generated = shared_bib_fields(record.get("bib") or {})
        protected = set(data.get("bib_edited") or [])
        current_bib = data.get("bib") or {}
        if (generated.get("title") and "title" not in protected
                and metadata.automatic_title(share.title, source, current_bib)
                and current_bib.get("title", share.title) == share.title):
            share.title = generated["title"][:1000]
            current_bib = {**current_bib, "title": generated["title"]}
        data["bib"] = metadata.reconcile_keyword_types({
            **{field: value for field, value in generated.items() if field not in protected},
            **current_bib,
        })
        if "authors" not in protected:
            data["bib"] = metadata.with_author_evidence(data["bib"], generated)
        if "guide_tag_base" in data:
            data["tags"] = list(dict.fromkeys([*data["guide_tag_base"], *data["bib"].get("categories", [])]))[:100]
        if share_collection(share) == "output":
            if not data.get("member_authors"):
                data["member_authors"] = output_author_index(db, share.group_id, candidate={**data, "id": share.id})[share.id]
            period = _publication_period(data["bib"], data.get("published"))
            data["dated_at"] = _published_at(period) if period else None
        if not (data.get("guide") or {}).get("sections") and isinstance(record.get("guide"), list):
            data["guide"] = _public_guide({"sections": record["guide"], "source_version": version,
                                           "status": "ready", "complete": True})
    updated = {**data, "published_complete": complete, "parse_version": source.parse_version}
    if updated != share.data:
        share.data = updated
    frozen = {**published_of(share), "published_artifacts": items, "published_parse": _publication_parse(source)}
    if frozen != published_of(share):
        share.published = frozen
    if complete and paper is not None and _has_published_guide(paper, version):
        _notify_published_paper(db, share, version)
    return [item for item in items if item["source_version"] == f"{source.sha256}:{source.parse_version}"]


def settle_publications(db, group_id: str, share_ids) -> None:
    """Fill shares still waiting on their sharer's processing before a group-wide read.

    Opening a share does this too, but the sharer reads their own copy and never triggers it.
    """
    pending = [identity for identity, in db.query(LibraryGroupShare.id).filter(
        LibraryGroupShare.id.in_(list(share_ids)), LibraryGroupShare.revoked_at.is_(None),
        LibraryGroupShare.data["published_complete"].as_boolean().isnot(True))] if share_ids else []
    if not pending:
        return
    _lock_group(db, group_id)
    shares = db.query(LibraryGroupShare, LibraryDocument, LibraryPaper).join(
        LibraryDocument, LibraryDocument.id == LibraryGroupShare.document_id).outerjoin(
        LibraryPaper, LibraryPaper.id == LibraryGroupShare.paper_id).filter(
        LibraryGroupShare.group_id == group_id, LibraryGroupShare.revoked_at.is_(None),
        LibraryGroupShare.id.in_(pending), LibraryGroupShare.data["published_complete"].as_boolean().isnot(True))
    for share, source, paper in shares.yield_per(8):
        _published_artifacts(db, share, source, paper=paper)
    db.flush()


def publish_finished_guide(db, group_id, paper, job):
    """Fill the group's original publication as part of the successful guide transaction."""
    source = service.require_document(db, paper)
    version = f"{source.sha256}:{source.parse_version}"
    if (job.status != "completed" or not (job.result or {}).get("paper_key")
            or (job.result or {}).get("source_version") != version
            or (job.options or {}).get("_source_revision") != source.sha256):
        return
    shares = db.query(LibraryGroupShare).filter_by(group_id=group_id, paper_id=paper.id,
        document_id=source.id, sha256=source.sha256, revoked_at=None)
    for share in shares:
        data = share.data or {}
        if data.get("published_complete"):
            # Older workers froze the snapshot between a failed synthesis and its recovery.
            artifacts = published_of(share).get("published_artifacts") or []
            kinds = {item["kind"] for item in artifacts if item["source_version"] == version}
            older_guide = data.get("parse_version") != source.parse_version and any(
                item["kind"] == "guide_paper" for item in artifacts)
            if (older_guide and (job.options or {}).get("rerecognize_source")
                    and (job.options or {}).get("_guide_group_id") == group_id):
                # A group-funded correction of this same PDF replaces its generated
                # reading result, while the shared bibliography and attribution stay put.
                snapshot = publication_snapshot(db, paper, source,
                    include_translations=bool(data.get("include_translations")), group_id=group_id)
                corrections = [item for item in artifacts if item["kind"] == "translation"
                    and (item["data"].get("manually_edited") or item["data"].get("corrected_at"))]
                if corrections:
                    id_map = _matching_block_ids(db, _published_source(db, share, frozen=True), source)
                    corrections = [{**item, "source_version": version,
                        "data": {**item["data"], "block_id": id_map[item["data"]["block_id"]]}}
                        if item["data"].get("block_id") in id_map else item for item in corrections]
                    protected = {(item["data"].get("block_id"), item["data"].get("target_language"))
                        for item in corrections if item["source_version"] == version}
                    snapshot["published_artifacts"] = [item for item in snapshot["published_artifacts"]
                        if item["kind"] != "translation" or (item["data"].get("block_id"),
                            item["data"].get("target_language")) not in protected] + corrections
                share.published = {**published_of(share),
                    "published_parse": snapshot["published_parse"],
                    "published_artifacts": snapshot["published_artifacts"]}
                share.data = {**data, "parse_version": source.parse_version,
                    "guide": snapshot["guide"], "published_complete": snapshot["published_complete"],
                    "awaiting_guide": False, "settled_guide_job": job.id}
                continue
            if not older_guide and "guide_tag_base" in data and len(share_tags(share)) < 2:
                generated = db.query(LibraryArtifact).filter_by(paper_id=paper.id, user_id=paper.user_id,
                    document_id=source.id, source_version=version, kind="guide_paper",
                    cache_key=job.result["paper_key"]).first()
                categories = normalize_guide_categories(db, paper, ((generated.data if generated else {}).get("bib") or {}).get("categories"),
                    group_id=group_id, verified_labels=(generated.data if generated else {}).get("category_evidence"))
                if categories:
                    data = {**data, "bib": {**(data.get("bib") or {}), "categories": categories},
                            "tags": list(dict.fromkeys([*data["guide_tag_base"], *categories]))[:100]}
                    share.data = data
                    share.published = {**published_of(share), "published_artifacts": [
                        {**item, "data": {**item["data"], "bib": {**(item["data"].get("bib") or {}), "categories": categories}}}
                        if item["kind"] == "guide_paper" and item["source_version"] == version else item
                        for item in artifacts]}
            if older_guide or {"graph", "guide_paper"} <= kinds:
                share.data = {**data, "settled_guide_job": job.id}
                if not older_guide:
                    _notify_published_paper(db, share, version)
                continue
            share.data = {**data, "published_complete": False}
        _published_artifacts(db, share, source)
        share.data = {**share.data, "settled_guide_job": job.id}
        _notify_published_paper(db, share, version)


def _settle_legacy_guides(db, group_id, share_ids=None):
    current = LibraryPaper.metadata_json["guide"]["job_id"].as_string()
    candidates = db.query(LibraryJob.id).select_from(LibraryGroupShare).join(
        LibraryPaper, LibraryPaper.id == LibraryGroupShare.paper_id).join(
        LibraryJob, LibraryJob.id == current).join(LibraryDocument, LibraryDocument.id == LibraryPaper.document_id).filter(
        LibraryGroupShare.group_id == group_id, LibraryGroupShare.revoked_at.is_(None),
        LibraryGroupShare.document_id == LibraryDocument.id, LibraryGroupShare.sha256 == LibraryDocument.sha256,
        LibraryPaper.deleted_at.is_(None), LibraryJob.paper_id == LibraryPaper.id, LibraryJob.user_id == LibraryPaper.user_id,
        LibraryJob.kind == "guide", LibraryJob.status == "completed",
        LibraryJob.options["_source_revision"].as_string() == LibraryDocument.sha256,
        LibraryJob.result["source_version"].as_string() == LibraryDocument.sha256 + ":" + LibraryDocument.parse_version,
        LibraryJob.result["paper_key"].as_string().isnot(None),
        func.coalesce(LibraryJob.options["_guide_group_id"].as_string(),
                      LibraryPaper.metadata_json["group_upload"].as_string()) == group_id,
        func.coalesce(LibraryGroupShare.data["settled_guide_job"].as_string(), "") != current)
    if share_ids is not None:
        candidates = candidates.filter(LibraryGroupShare.id.in_(share_ids))
    if not candidates.first():
        return
    _lock_group(db, group_id)
    for job_id, in candidates.distinct().all():
        job = db.get(LibraryJob, job_id)
        publish_finished_guide(db, group_id, db.get(LibraryPaper, job.paper_id), job)
    db.flush()


def settle_finished(db, group_id: str) -> None:
    """Publish shares whose sharer's processing has just finished, so the group list shows the title,
    publication date and guide the processing read (once per share)."""
    _settle_legacy_guides(db, group_id)
    # Usually none wait; reading them first keeps the joins below off every share and paper.
    waiting = [identity for identity, in db.query(LibraryGroupShare.id).filter(
        LibraryGroupShare.group_id == group_id, LibraryGroupShare.revoked_at.is_(None),
        LibraryGroupShare.data["published_complete"].as_boolean().isnot(True))]
    if not waiting:
        return
    active = select(LibraryJob.paper_id).where(LibraryJob.status.in_(("queued", "running", "paused")), LibraryJob.kind != "embed")
    finished = [identity for identity, in db.query(LibraryGroupShare.id).join(
        LibraryPaper, LibraryPaper.id == LibraryGroupShare.paper_id).join(
        LibraryDocument, LibraryDocument.id == LibraryGroupShare.document_id).filter(
        LibraryGroupShare.id.in_(waiting),
        LibraryDocument.status.in_(("ready", "partial", "no_text", "needs_ocr")),
        LibraryPaper.metadata_json["auto_guide"]["model_id"].as_string().is_(None),
        LibraryGroupShare.paper_id.not_in(active))]
    settle_publications(db, group_id, finished)


def group_tags(db, group_id: str, collection: str = "shared") -> list[dict]:
    counts = {}
    data = LibraryGroupShare.data
    rows = db.query(data["tags"], data["category"]).filter(
        LibraryGroupShare.group_id == group_id, LibraryGroupShare.revoked_at.is_(None), in_collection(collection))
    for tags, category in rows:
        for tag in _share_tag_names(tags, category):
            counts[tag] = counts.get(tag, 0) + 1
    return [{"name": name, "count": count} for name, count in sorted(counts.items(), key=lambda item: (-item[1], item[0].casefold()))]


def group_author_roster(db, group_id: str) -> list[tuple[str, tuple[str, ...]]]:
    """Group-visible display names. An administrator's alias field can contain private notes."""
    rows = db.query(User.id, User.name).join(GroupMember, GroupMember.user_id == User.id).filter(
        GroupMember.group_id == group_id).distinct()
    return [(user_id, (name,)) for user_id, name in rows if name and name.strip()]


def _share_author_identities(papers, roster, affiliations):
    from open_webui.utils.library.author_identity import resolve_authors

    return resolve_authors(papers, {
        paper_id: [{entries[raw][0] for raw in row if entries[raw][0].startswith("https://ror.org/")}
                   for row in rows]
        for paper_id, (rows, entries) in affiliations.items()
    }, roster=roster)


_AUTHOR_INDEX_CACHE = OrderedDict()
_AUTHOR_INDEX_LOCK = Lock()


def group_author_index(db, group_id: str, collection: str) -> tuple[dict, list[dict]]:
    """Build the author filter from the same frozen bylines as its facet counts."""
    data = LibraryGroupShare.data
    rows = db.query(LibraryGroupShare.id, data["bib"]["authors"], data["bib"]["affiliations"],
                    data["member_authors"]).filter_by(group_id=group_id, revoked_at=None).filter(
        in_collection(collection)).order_by(LibraryGroupShare.id)
    papers = [{"id": identity, "bib": {"authors": authors, "affiliations": affiliations}, "member_authors": members}
              for identity, authors, affiliations, members in rows if authors]
    roster = sorted(group_author_roster(db, group_id)) if any(paper["member_authors"] for paper in papers) else ()
    # Reuse only results for the exact current publication and membership evidence.
    digest = hashlib.sha256(json.dumps((papers, roster), separators=(",", ":")).encode()).digest()
    key = group_id, collection, digest
    with _AUTHOR_INDEX_LOCK:
        if key in _AUTHOR_INDEX_CACHE:
            _AUTHOR_INDEX_CACHE.move_to_end(key)
            return _AUTHOR_INDEX_CACHE[key]
    byline = _share_author_identities(papers, roster,
                                      {paper["id"]: affiliation_institutions(paper["bib"]) for paper in papers})
    papers_by_name, labels = {}, {}
    for (paper_id, _), author in byline.items():
        labels.setdefault(_normalized(author.name), author.name)
        for name in (author.name, *author.aliases):
            papers_by_name.setdefault(_normalized(name), set()).add(paper_id)
    facets = [{"name": name, "count": len(papers_by_name[key])} for key, name in labels.items()]
    result = papers_by_name, sorted(facets, key=lambda item: (-item["count"], item["name"].casefold()))[:200]
    with _AUTHOR_INDEX_LOCK:
        _AUTHOR_INDEX_CACHE[key] = result
        _AUTHOR_INDEX_CACHE.move_to_end(key)
        if len(_AUTHOR_INDEX_CACHE) > 8:
            _AUTHOR_INDEX_CACHE.popitem(last=False)
    return result


def group_facets(db, group_id: str, collection: str = "shared", *, author_index=None) -> dict:
    if author_index is None:
        author_index = group_author_index(db, group_id, collection)
    rows = db.query(LibraryGroupShare.user_id, LibraryGroupShare.data["sharer_name"].as_string(),
                    LibraryGroupShare.data["bib"]["article_type"].as_string()).filter_by(
        group_id=group_id, revoked_at=None).filter(in_collection(collection)).all()
    sharers = Counter(user_id or name for user_id, name, _ in rows if user_id or name)
    names = {user_id or name: name for user_id, name, _ in rows if name}
    names.update(user_names(db, (user_id for user_id, _, _ in rows)))
    article_types = {article_type for _, _, article_type in rows}
    return {"tags": group_tags(db, group_id, collection),
            "authors": author_index[1],
            "article_types": [value for value in ARTICLE_TYPES if value in article_types],
            "sharers": [{"user_id": user_id, "name": names.get(user_id, ""), "count": count} for user_id, count in
                        sorted(sharers.items(), key=lambda item: (-item[1], names.get(item[0], "").casefold()))]}


def filter_shares(db, rows, group_id: str, *, author: str | None = None, sharer: str | list[str] | None = None,
                  days: int | None = None, collection: str = "shared", role: str | None = None, tags=None, author_index=None,
                  article_type=None):
    rows = rows.filter(in_collection(collection))
    if article_type:
        rows = rows.filter(LibraryGroupShare.data["bib"]["article_type"].as_string() == article_type)
    if role:
        rows = rows.filter(in_collection("output"), LibraryGroupShare.data["role"].as_string() == role)
    if days:
        rows = rows.filter(timeline_at() >= int(time.time()) - days * 86400)
    if sharer:
        selected_sharers = [sharer] if isinstance(sharer, str) else sharer
        rows = rows.filter(or_(LibraryGroupShare.user_id.in_(selected_sharers),
            and_(LibraryGroupShare.user_id.is_(None), LibraryGroupShare.data["sharer_name"].as_string().in_(selected_sharers))))
    if author:
        if author_index is None:
            author_index = group_author_index(db, group_id, collection)
        rows = rows.filter(LibraryGroupShare.id.in_(author_index[0].get(_normalized(author), ())))
    selected = list(dict.fromkeys(tags or []))
    if selected:
        column = LibraryGroupShare.data["tags"]
        values = (func.json_each(column).table_valued("value") if db.get_bind().dialect.name == "sqlite"
                  else func.json_array_elements_text(case((func.json_typeof(column) == "array", column)))
                  .table_valued("value").render_derived())
        legacy_category = func.coalesce(func.trim(LibraryGroupShare.data["category"].as_string()), "")
        name = func.trim(values.c.value)
        matched = select(func.count(func.distinct(name))).select_from(values).where(
            name.in_(selected), name != legacy_category,
        ).correlate(LibraryGroupShare).scalar_subquery()
        rows = rows.filter(matched + case((legacy_category.in_(selected), 1), else_=0) == len(selected))
    return rows


def _matches(affiliation: str, keywords) -> bool:
    text = _normalized(affiliation)
    return any(keyword in text for keyword in keywords)


def _keyword_terms(keywords) -> list[str]:
    return [term for term in (_normalized(value) for value in keywords or []) if term]


def suggest_role(bib: dict, keywords) -> str | None:
    """Led when a first, co-first or corresponding author has the group's affiliation; else participated."""
    terms, bib, found = _keyword_terms(keywords), bib or {}, None
    for index, author in enumerate(bib.get("authors") or [] if terms else []):
        if isinstance(author, dict) and any(_matches(name, terms) for name in author_affiliations(author, bib)):
            if index == 0 or author.get("co_first") or author.get("corresponding"):
                return "led"
            found = "participated"
    return found


def author_marks(bib: dict, *, edited=()) -> list[dict]:
    """Bibliography authors with the markers that decide a group paper's role."""
    authors = [(index, author) for index, author in enumerate((bib or {}).get("authors") or [])
               if isinstance(author, dict)]
    if "authors" not in edited and "authors" not in ((bib or {}).get("edited") or []):
        from open_webui.utils.library.guide import evidence_roles

        authors = [(index, {**author, **{role: True for role, supported in evidence_roles(author, {}, "").items()
                                       if supported}} if author.get("evidence") else author)
                   for index, author in authors]
    corresponding_count = sum(bool(author.get("corresponding")) for _, author in authors)
    co_first_rank = 0
    marks = []
    for index, author in authors:
        co_first = bool(author.get("co_first"))
        co_first_rank += co_first
        mark = {"index": index, "name": str(author.get("name") or "").strip(), "first": index == 0,
                "co_first": co_first, "corresponding": bool(author.get("corresponding")),
                "corresponding_count": corresponding_count}
        if co_first:
            mark["co_first_rank"] = co_first_rank
        marks.append(mark)
    return marks


def output_member_authors(data: dict) -> list[dict]:
    members = data.get("member_authors") or []
    if not members:
        return []
    byline = {(mark["index"], _normalized(mark["name"])): mark
              for mark in author_marks(data.get("bib") or {}, edited=data.get("bib_edited") or [])}
    return [byline.get((member["index"], _normalized(member["name"])), member) for member in members]


def derived_role(member_authors: list[dict]) -> str:
    return "led" if any(item["first"] or item["co_first"] or item["corresponding"] for item in member_authors) else "participated"


def _member_positions(member):
    marks = {key for key in AUTHOR_POSITIONS if member.get(key)}
    if "co_first" in marks:
        marks.discard("first")
    return marks


def publication_positions(members):
    marks = set().union(*(_member_positions(member) for member in members))
    return {next((key for key in AUTHOR_POSITIONS if key in marks), "other")} if members else set()


def output_author_positions(data, roster=()):
    """Use saved member selections and their paper's author list."""
    bib = data.get("bib") or {}
    byline = {(mark["index"], name): mark for mark in author_marks(bib, edited=data.get("bib_edited") or [])
              if (name := _normalized(mark["name"]))}
    authors = bib.get("authors") or []
    members = data.get("member_authors") or []
    if not members and roster:
        from open_webui.utils.library.author_identity import _member_spellings, _tokens

        names = {}
        for member_id, spellings in roster:
            for spelling in spellings:
                for form in _member_spellings(spelling):
                    names.setdefault(form, set()).add(member_id)
        matches = {}
        for mark in byline.values():
            candidates = names.get(_tokens(mark["name"]), ())
            if len(candidates) == 1:
                matches.setdefault(next(iter(candidates)), []).append(mark)
        members = [marks[0] for marks in matches.values() if len(marks) == 1]
    confirmed = []
    for member in members:
        if not isinstance(member, dict):
            continue
        index, name = member.get("index"), _normalized(member.get("name"))
        if type(index) is not int or index < 0 or not name:
            continue
        mark = byline.get((index, name))
        if mark:
            original = authors[index]
            # Legacy selections may carry flags omitted from the saved bibliography.
            confirmed.append({**member, **mark, **{key: member[key] for key in ("co_first", "corresponding")
                                                   if key not in original and key in member}})
        elif not byline and all(type(member.get(key)) is bool for key in AUTHOR_POSITIONS):
            confirmed.append(member)
    return confirmed


def output_author_index(db, group_id, *, papers=None, candidate=None):
    from open_webui.utils.library.author_identity import _member_spellings, _tokens

    roster = group_author_roster(db, group_id)
    key = None
    if papers is None:
        data = LibraryGroupShare.data
        papers = [{"id": identity, "bib": {"authors": authors, "affiliations": affiliations},
                   "member_authors": members, "bib_edited": edited}
                  for identity, authors, affiliations, members, edited in db.query(
                      LibraryGroupShare.id, data["bib"]["authors"], data["bib"]["affiliations"],
                      data["member_authors"], data["bib_edited"]).filter_by(group_id=group_id, revoked_at=None)
                      .filter(in_collection("output")).order_by(LibraryGroupShare.id)]
        # Every list page of a group asks for the same index: reuse it for the exact current bylines and members.
        if candidate is None:
            key = group_id, "output-authors", hashlib.sha256(
                json.dumps((papers, sorted(roster)), separators=(",", ":"), sort_keys=True).encode()).digest()
            with _AUTHOR_INDEX_LOCK:
                if key in _AUTHOR_INDEX_CACHE:
                    _AUTHOR_INDEX_CACHE.move_to_end(key)
                    return _AUTHOR_INDEX_CACHE[key]
    if candidate is not None:
        papers = [paper for paper in papers if paper["id"] != candidate["id"]] + [candidate]
    papers = [{**paper, "bib": paper.get("bib") or {}} for paper in papers]
    recovered = {paper["id"]: output_author_positions(paper, roster) for paper in papers}
    identities = _share_author_identities(papers, roster, {
        paper["id"]: affiliation_institutions(paper.get("bib") or {}) for paper in papers})
    spellings = [set().union(*(_member_spellings(name) for name in names)) for _, names in roster]
    known = {}
    for paper in papers:
        if not paper.get("member_authors"):
            continue
        for mark in recovered[paper["id"]]:
            identity = identities.get((paper["id"], mark["index"]))
            if identity is None:
                continue
            for forms in spellings:
                if _tokens(mark["name"]) in forms:
                    for form in forms:
                        known.setdefault(form, set()).add(identity.id)
    for paper in papers:
        if not paper.get("member_authors"):
            recovered[paper["id"]] = [mark for mark in recovered[paper["id"]]
                if not (matches := known.get(_tokens(mark["name"])))
                or (identity := identities.get((paper["id"], mark["index"]))) is not None and identity.id in matches]
    if key is not None:
        with _AUTHOR_INDEX_LOCK:
            _AUTHOR_INDEX_CACHE[key] = recovered
            _AUTHOR_INDEX_CACHE.move_to_end(key)
            if len(_AUTHOR_INDEX_CACHE) > 8:
                _AUTHOR_INDEX_CACHE.popitem(last=False)
    return recovered


def bib_published(bib: dict) -> str:
    year, month = _share_year(bib), normalize_month(bib.get("month"))
    if not year:
        return ""
    if not month:
        return str(year)
    if (day := str(bib.get("day") or "")) and re.fullmatch(r"[0-9]{1,2}", day):
        try:
            return date(year, month, int(day)).isoformat()
        except ValueError:
            pass
    return f"{year}-{month:02d}"


def _publication_period(bib: dict, published: str | None) -> str:
    period = bib_published(bib)
    if isinstance(published, str) and PUBLISHED.fullmatch(published) and not period.startswith(published):
        return published
    return period


def output_suggestion(db, user_id: str, group_id: str, paper_id: str) -> dict:
    """Suggest member authors, a group role, and the bibliography's publication date."""
    require_member(db, user_id, group_id)
    keywords = group_settings(db, group_id)["affiliation_keywords"]
    terms = _keyword_terms(keywords)
    bib = share_bib(service.require_paper(db, user_id, paper_id))
    authors = [{**item, "suggested": bool(terms) and any(_matches(name, terms) for name in author_affiliations(
        bib["authors"][item["index"]], bib))} for item in author_marks(bib)]
    period = bib_published(bib)
    return {"authors": authors, "role": suggest_role(bib, keywords), "published": period[:7],
            "publication_date": period or None, "configured": bool(keywords)}


def _published_at(published: str) -> int:
    return int(datetime(int(published[:4]), int(published[5:7] or 1), int(published[8:10] or 1),
                        tzinfo=BEIJING).timestamp())


def output_publication(bib: dict, published: str | None) -> tuple[str | None, int | None]:
    published = published or None
    if published is not None and (not isinstance(published, str) or not PUBLISHED.fullmatch(published)):
        raise HTTPException(422, "Enter a valid publication date")
    period = _publication_period(bib, published)
    try:
        dated_at = _published_at(period) if period else None
    except ValueError as exc:
        raise HTTPException(422, "Enter a valid publication date") from exc
    return published, dated_at


def output_fields(bib: dict, *, member_authors=None, role=None, published=None) -> dict:
    """Use the members' positions for the role and the known publication date for the timeline."""
    published, dated_at = output_publication(bib, published)
    marks = author_marks(bib)
    if marks and member_authors:
        positions = {item["index"]: item for item in marks}
        chosen = sorted(set(member_authors))
        if any(index not in positions for index in chosen):
            raise HTTPException(422, "Choose which authors are group members")
        entries = [positions[index] for index in chosen]
        # The member's own choice of 主导/参与 stands; otherwise it follows the members' positions.
        return {"member_authors": entries, "role": role if role in OUTPUT_ROLES else derived_role(entries),
                "published": published, "dated_at": dated_at}
    if role not in OUTPUT_ROLES:
        raise HTTPException(422, "Choose whether the group led or participated in this paper")
    return {"member_authors": [], "role": role, "published": published, "dated_at": dated_at}


def share_summary(share) -> str:
    return " ".join((share.note or share_bibliography(share).get("summary") or "").split())


def share_dict(db, share, *, viewer_id: str, progress=None, work=None, context=None) -> dict:
    if context is None:
        name = user_names(db, [share.user_id]).get(share.user_id, "")
        comments = db.query(func.count(LibraryGroupComment.id)).filter_by(share_id=share.id, deleted_at=None).scalar() or 0
        entry = reading_entry(db, viewer_id, share)
        own = share.paper_id if db.query(LibraryPaper.id).filter_by(
            id=share.paper_id, user_id=viewer_id, deleted_at=None).filter(
                *service.personal_papers(supplements=True)).first() else None
        document = db.query(LibraryDocument.page_count, LibraryDocument.filename).filter_by(id=share.document_id).first()
        in_library = bool(own) or personal_copy(db, viewer_id, share.sha256) is not None
        unread = db.query(LibraryGroupNotification.id).filter_by(
            user_id=viewer_id, share_id=share.id, read_at=None).filter(
            LibraryGroupNotification.kind.in_(NEW_PAPER_KINDS)).first() is not None
    else:
        name = context["names"].get(share.user_id, "")
        comments = context["comments"].get(share.id, 0)
        entry = context["entries"].get((share.id, share.sha256))
        own = share.paper_id if share.paper_id in context["owned"] else None
        document = context["documents"].get(share.document_id)
        in_library = bool(own) or share.sha256 in context["personal"]
        unread = share.id in context["unread"]
    bib = share_bibliography(share)
    files = supplements.items_of(share)
    summary = supplements.composition(files)
    collection = share_collection(share)
    name = name or (share.data or {}).get("sharer_name", "")
    member_authors = output_member_authors(share.data or {})
    if collection == "output" and not member_authors:
        members = context["output_authors"] if context is not None else output_author_index(db, share.group_id)
        member_authors = members.get(share.id, [])
    timeline_date = (share.data or {}).get("dated_at") if collection == "output" else share.created_at
    return {"id": share.id, "group_id": share.group_id, "user_id": share.user_id,
            "sharer_name": name, "title": share.title, "note": share.note,
            "tags": share_tags(share), "category": (share.data or {}).get("category", ""), "bib": bib,
            "links": (share.data or {}).get("links") or [],
            "collection": collection, "role": (share.data or {}).get("role"),
            "published": (share.data or {}).get("published"),
            "publication_date": (_output_period(share) or None) if collection == "output" else None,
            "include_translations": bool((share.data or {}).get("include_translations")),
            "annotations": (share.data or {}).get("annotations", []),
            "page_count": document.page_count if document else None,
            "filename": document.filename if document else "",
            "comment_count": comments, "library_paper_id": own or (entry.id if entry else None),
            "in_library": in_library, "is_new": unread,
            "version": len(versions(share)) + 1,
            "translation": progress if (share.data or {}).get("include_translations") else None,
            "processing_job": work,
            "processing": ("failed" if work["status"] == "failed" else "running") if work else
                processing_state((share.data or {}).get("guide"), progress),
            "supplement_count": len(files), "supplement_kinds": sorted(summary["kinds"]) if summary else [],
            "supplement_summary": summary,
            "created_at": share.created_at, "updated_at": share.updated_at,
            "member_authors": member_authors,
            "shared_day": service.shanghai_day_key(timeline_date) if timeline_date is not None else None}


def list_shares(db, group_id: str, viewer_id: str, *, target_language: str, query: str | None = None,
                category: str | None = None, days: int | None = None, tags=None, sort="newest",
                author: str | None = None, sharer: str | None = None, collection: str = "all",
                role: str | None = None, offset: int = 0, limit: int = 200, keyword_filter=None, author_index=None,
                article_type=None) -> dict:
    rows = filter_shares(db, db.query(LibraryGroupShare).filter_by(group_id=group_id, revoked_at=None),
                         group_id, author=author, sharer=sharer, days=days, collection=collection, role=role, tags=tags,
                         author_index=author_index, article_type=article_type)
    if category is not None:
        rows = rows.filter(func.coalesce(LibraryGroupShare.data["category"].as_string(), "") == category)
    if keyword_filter:
        rows = rows.filter(metadata.keyword_condition(db, LibraryGroupShare.data["bib"], keyword_filter))
    query = (query or "").strip()
    hits = supplement_hits(db, group_id, query) if query else {}
    if query:
        match = metadata.catalog_match(
            db, query, LibraryGroupShare.data["bib"], LibraryGroupShare.title, LibraryGroupShare.note,
        )
        rows = rows.filter(or_(match, LibraryGroupShare.id.in_(list(hits))))
    dated = timeline_at()
    ordering = (dated.asc() if sort == "oldest" else dated.desc()).nulls_last()
    bucket = service.shanghai_day_bucket(dated)
    # The catalogue filter re-reads each share's JSON per field; evaluate it once for the counts and the page.
    matched = rows.with_entities(LibraryGroupShare.id, bucket).all()
    day_counts = {
        service.shanghai_day_key(day): count
        for day, count in Counter(day for _, day in matched).items() if day is not None
    }
    shares = db.query(LibraryGroupShare).filter(LibraryGroupShare.id.in_([identity for identity, _ in matched])).order_by(
        ordering, LibraryGroupShare.id).offset(offset).limit(limit).all()
    pairs = db.query(LibraryPaper, LibraryDocument).join(LibraryDocument, LibraryDocument.id == LibraryPaper.document_id).filter(
        LibraryPaper.id.in_([share.paper_id for share in shares])).options(defer(LibraryDocument.meta)).all()
    progress = translation_progress(db, viewer_id, pairs, target_language=target_language, group_id=group_id)
    group_jobs = active_work(db, group_id=group_id, user_id=viewer_id,
                             paper_ids=[paper.id for paper, _ in pairs]) if pairs else {}
    identities = [share.id for share in shares]
    context = {
        "output_authors": output_author_index(db, group_id) if any(
            share_collection(share) == "output" and not (share.data or {}).get("member_authors") for share in shares) else {},
        "names": user_names(db, {share.user_id for share in shares}),
        "comments": dict(db.query(LibraryGroupComment.share_id, func.count(LibraryGroupComment.id)).filter(
            LibraryGroupComment.share_id.in_(identities), LibraryGroupComment.deleted_at.is_(None))
            .group_by(LibraryGroupComment.share_id)),
        "owned": {paper.id for paper, _ in pairs if paper.user_id == viewer_id and paper.deleted_at is None
                  and not (paper.metadata_json or {}).get("group_share_id")
                  and not (paper.metadata_json or {}).get("group_upload")},
        "documents": {document.id: document for document in db.query(
            LibraryDocument.id, LibraryDocument.page_count, LibraryDocument.filename
        ).filter(LibraryDocument.id.in_({share.document_id for share in shares}))},
        "entries": {(paper.metadata_json["group_share_id"], document.sha256): paper
                    for paper, document in db.query(LibraryPaper, LibraryDocument).join(
                        LibraryDocument, LibraryDocument.id == LibraryPaper.document_id).filter(
                        LibraryPaper.user_id == viewer_id, LibraryPaper.deleted_at.is_(None),
                        LibraryPaper.metadata_json["group_share_id"].as_string().in_(identities)).options(
                        defer(LibraryDocument.meta))},
        "personal": {sha for (sha,) in db.query(LibraryDocument.sha256).join(
            LibraryPaper, LibraryPaper.document_id == LibraryDocument.id).filter(
            LibraryPaper.user_id == viewer_id, LibraryPaper.deleted_at.is_(None),
            LibraryDocument.sha256.in_({share.sha256 for share in shares}),
            *service.personal_papers(supplements=True))},
        "unread": {share_id for (share_id,) in db.query(LibraryGroupNotification.share_id).filter(
            LibraryGroupNotification.user_id == viewer_id, LibraryGroupNotification.kind.in_(NEW_PAPER_KINDS),
            LibraryGroupNotification.read_at.is_(None), LibraryGroupNotification.share_id.in_(identities))},
    }
    return {
        "items": [{**share_dict(db, share, viewer_id=viewer_id, progress=progress.get(share.paper_id),
                                work=group_jobs.get(share.id), context=context),
                   **({"supplement_hit": hits[share.id]} if share.id in hits else {})} for share in shares],
        "total": len(matched), "day_counts": day_counts,
    }


def group_processor(db, group_id: str) -> str | None:
    """The funding manager whose processing of the group's supplementary materials members read."""
    try:
        return funding_manager(db, group_id)
    except HTTPException:
        return None


def _snippet(text: str, needle: str, width: int = 160) -> str:
    text = " ".join((text or "").split())
    at = max(text.casefold().find(needle), 0)
    start = max(at - width // 3, 0)
    return ("…" if start else "") + text[start:start + width] + ("…" if start + width < len(text) else "")


def supplement_hits(db, group_id: str, query: str, *, limit: int = 300) -> dict[str, dict]:
    """By share: the first supplementary material matching the query, by file name or else by the text
    of its processed PDF (`page`, `text`)."""
    needle = " ".join(query.split()).casefold()
    listed, hits = {}, {}
    for share_id, items in db.query(LibraryGroupShare.id, LibraryGroupShare.data["supplements"]).filter(
            LibraryGroupShare.group_id == group_id, LibraryGroupShare.revoked_at.is_(None)):
        for item in items if isinstance(items, list) else []:
            listed[(share_id, item.get("id"))] = item
            if share_id not in hits and any(needle in str(item.get(k) or "").casefold() for k in ("name", "original_name")):
                hits[share_id] = {"supplement_id": item["id"], "name": item["name"]}
    indexed = [key for key, item in listed.items() if key[0] not in hits and supplements.indexed(item)]
    if not indexed:
        return hits
    escaped = needle.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    origin = LibraryPaper.metadata_json["supplement_of"]
    rows = db.query(origin["share_id"].as_string(), origin["supplement_id"].as_string(), LibraryBlock.page_index,
                    LibraryBlock.text).select_from(LibraryPaper).join(LibraryDocument, LibraryDocument.id == LibraryPaper.document_id).join(
        LibraryBlock, (LibraryBlock.document_id == LibraryDocument.id) & (LibraryBlock.user_id == LibraryPaper.user_id)
        & (LibraryBlock.parse_version == LibraryDocument.parse_version)).filter(
        LibraryPaper.deleted_at.is_(None),
        tuple_(origin["share_id"].as_string(), origin["supplement_id"].as_string()).in_(indexed),
        LibraryBlock.text.ilike(f"%{escaped}%", escape="\\"),
    ).order_by(LibraryBlock.page_index, LibraryBlock.block_index).limit(limit)
    for share_id, supplement_id, page_index, text in rows:
        item = listed.get((share_id, supplement_id))
        if item is not None and share_id not in hits:
            hits[share_id] = {"supplement_id": supplement_id, "name": item["name"], "page": page_index + 1,
                              "text": _snippet(text, needle)}
    return hits


def share_paper(db, user_id: str, group_id: str, paper_id: str, *, note: str, include_translations: bool,
                include_annotations: bool, category: str = "", tags: list[str] | None = None,
                duplicate_policy: str = "reject", supplement_ids: list[str] | None = None,
                collection: str = "shared", output: dict | None = None, sharer_id: str | None = None,
                owner_id: str | None = None, links: list[str] | None = None, archive_as_group: bool = False,
                sharer_name: str | None = None, created_at: int | None = None):
    """Return (share, synced): `user_id` submits a paper from their own library for `sharer_id`.

    The share row's user_id is the attributed member; the paper, document and publication stay the
    submitter's, recorded as data.published_by and, when different, data.submitted_by. A share made
    on another member's behalf is also added to that member's bookshelf (`synced`, as save_share).
    `owner_id` is the paper's owner when it is not the submitter: a PDF uploaded straight to the group
    belongs to the manager whose account pays for its processing.
    Maintenance archives retain historical sharer names independently of current group access.
    """
    require_member(db, user_id, group_id)
    historical = archive_as_group and collection == "shared"
    if historical:
        created_at = _check_share_time(created_at)
        require_manager(db, user_id, group_id)
        sharer_name = (sharer_name or "").strip()
        if sharer_id and db.get(User, sharer_id) is None:
            raise HTTPException(422, "User not found")
    elif archive_as_group and (collection != "output" or sharer_id is not None):
        raise HTTPException(422, "Group archives must be group papers without a personal sharer")
    if not historical:
        sharer_id = sharer_id or user_id
    if not historical and sharer_id != user_id and db.query(GroupMember.id).filter_by(group_id=group_id, user_id=sharer_id).first() is None:
        raise HTTPException(422, "Choose a member of this group as the sharer")
    _lock_group(db, group_id)
    if (db.query(func.count(GroupMember.id)).filter_by(group_id=group_id).scalar() or 0) < 2:
        raise HTTPException(409, "Add members to this group before sharing")
    category = check_category(db, group_id, category)
    owner_id = owner_id or user_id
    paper = service.require_paper(db, owner_id, paper_id, lock=True)
    document = service.require_document(db, paper)
    if paper.metadata_json and paper.metadata_json.get("group_share_id"):
        origin = db.get(LibraryGroupShare, paper.metadata_json["group_share_id"])
        if origin is not None and origin.group_id == group_id and origin.revoked_at is None:
            raise HTTPException(409, "This paper came from this group")
    fields = output_fields(share_bib(paper), **(output or {})) if collection == "output" else {}
    if collection == "output" and not fields.get("member_authors"):
        fields["member_authors"] = output_author_index(db, group_id, candidate={
            "id": paper.id, "bib": share_bib(paper)})[paper.id]
    # A paper may be both shared and one of the group's papers; duplicates are per collection.
    existing = db.query(LibraryGroupShare.user_id, LibraryGroupShare.data["sharer_name"].as_string().label("sharer_name")).filter_by(group_id=group_id, sha256=document.sha256, revoked_at=None).filter(
        in_collection(collection)).first()
    if existing is not None and duplicate_policy == "confirm":
        raise HTTPException(409, {"code": "library_group_duplicate"})
    if existing is not None and duplicate_policy == "reject":
        raise HTTPException(409, duplicate_message(db, existing, collection))
    # The publication lists the same stored files; later private changes do not alter it.
    actor_id = None if archive_as_group else user_id
    files = [{**item, "added_by": actor_id} for item in supplements.items_of(paper)
             if supplement_ids is None or item["id"] in supplement_ids]
    check_quota(db, group_id, document, files=files)
    annotations = []
    if include_annotations:
        from open_webui.models.library import LibraryAnnotation
        # Annotations still on an earlier version of the PDF would not line up with this one.
        for row in db.query(LibraryAnnotation).filter_by(user_id=owner_id, paper_id=paper_id,
                                                         document_id=document.id).order_by(
                LibraryAnnotation.page_index, LibraryAnnotation.created_at).limit(500):
            # Snapshot: later private edits do not change what was published.
            annotations.append({"page_index": row.page_index, "quote": (row.anchor or {}).get("quote", "")[:4000],
                                "rects": (row.anchor or {}).get("rects", []), "color": row.color,
                                "content": row.content[:8000]})
    now = int(time.time())
    attribution = {}
    if not archive_as_group:
        attribution["published_by"] = owner_id
        if sharer_id != user_id or owner_id != user_id:
            attribution["submitted_by"] = user_id
    prior_guide = (paper.metadata_json or {}).get("guide") or {}
    if prior_guide.get("category_evidence") and prior_guide.get("source_version") == f"{document.sha256}:{document.parse_version}":
        normalize_guide_categories(db, paper, share_bib(paper).get("categories"), group_id=group_id,
                                   verified_labels=prior_guide["category_evidence"])
    published, frozen = _split_snapshot(
        publication_snapshot(db, paper, document, include_translations=include_translations, group_id=group_id))
    share = LibraryGroupShare(id=str(uuid.uuid4()), group_id=group_id, user_id=None if archive_as_group and not historical else sharer_id, paper_id=paper_id,
        document_id=document.id, sha256=document.sha256, title=paper.title, note=note.strip(),
        data={"tags": suggested_tags(db, group_id, paper, categories=published["bib"].get("categories", [])) if tags is None else tags,
              **({"guide_tag_base": list(paper.tags or [])} if tags is None else {}), "links": share_links(links),
              "include_translations": include_translations, "category": category,
              "annotations": annotations, "parse_version": document.parse_version,
              **({"collection": "output", **fields} if collection == "output" else {}),
              "awaiting_paper_notice": not historical, **attribution,
              **({"sharer_name": sharer_name} if historical else {}),
              "log": [{"at": now, "by": actor_id, "action": "shared", **_collection_detail(collection),
                       **({"on_behalf_of": sharer_id} if sharer_id != user_id else {})}], "supplements": files,
              **published},
        published=frozen, created_at=created_at if historical else now, updated_at=now)
    db.add(share)
    if not (paper.metadata_json or {}).get("group_upload"):
        from open_webui.utils.library.funding import adopt_shared_guide

        adopt_shared_guide(db, paper, document, share)
    synced = None
    if not historical and sharer_id != user_id:
        db.flush()
        synced, already = save_share(db, sharer_id, share.id)
        if not already:
            # On the member's own timeline the paper arrives on the share date.
            db.get(LibraryPaper, synced["id"]).created_at = synced["created_at"] = share.created_at
        synced = {**synced, "already": already}
    version = f"{document.sha256}:{document.parse_version}"
    if _has_published_guide(paper, version):
        _notify_published_paper(db, share, version)
    return share, synced


def _collection_detail(collection: str) -> dict:
    return {"collection": "output"} if collection == "output" else {}


def duplicate_message(db, share, collection: str = "shared") -> str:
    if collection == "output" and share.user_id is None:
        return "Added to group papers"
    name = (user_names(db, [share.user_id]).get(share.user_id, "") or getattr(share, "sharer_name", "")
            or (getattr(share, "data", None) or {}).get("sharer_name", ""))
    return f"Already added to the group papers by {name}" if collection == "output" else f"Already shared in this group by {name}"


def check_category(db, group_id: str, category: str) -> str:
    category = (category or "").strip()
    if category and category not in group_settings(db, group_id)["categories"]:
        raise HTTPException(422, "Choose one of the group's categories")
    return category


def _lock_group(db, group_id):
    query = db.query(Group).filter_by(id=group_id)
    if db.get_bind().dialect.name == "sqlite":
        # SQLite ignores FOR UPDATE. Acquire its writer lock before reading the request JSON.
        query.update({Group.updated_at: Group.updated_at}, synchronize_session=False)
    else:
        query.with_entities(Group.id).with_for_update().first()


LOG_LIMIT = 500


def _log(share, user_id: str | None, action: str, **details):
    data = dict(share.data or {})
    data["log"] = [*(data.get("log") or []), {"at": int(time.time()), "by": user_id, "action": action, **details}][-LOG_LIMIT:]
    share.data = data


def share_log(share) -> list[dict]:
    """Recorded events, with entries reconstructed for shares made before the log existed."""
    data = share.data or {}
    events = list(data.get("log") or [])
    actions = {event["action"] for event in events}
    if "shared" not in actions:
        events.insert(0, {"at": share.created_at, "by": share.user_id, "action": "shared",
                          **_collection_detail(share_collection(share))})
    history = versions(share)
    titles = [item.get("title", "") for item in history] + [share.title]
    publishers = [item.get("updated_by") or share.user_id for item in history] + [data.get("published_by", share.user_id)]
    times = [item.get("updated_at") or 0 for item in history] + [share.updated_at]
    unlogged = len(history) + 1 - sum(event["action"] == "version" for event in events)
    for number in range(2, unlogged + 1):
        events.append({"at": times[number - 1], "by": publishers[number - 1], "action": "version",
                       "version": {"from": {"version": number - 1, "title": titles[number - 2]},
                                   "to": {"version": number, "title": titles[number - 1]}}})
    if share.revoked_at and "removed" not in actions:
        events.append({"at": share.revoked_at, "by": data.get("revoked_by") or "", "action": "removed"})
    return events


def list_log(db, group_id: str, viewer_id: str, *, share_id=None, member=None, action=None,
             since=None, until=None, offset=0, limit=100) -> dict:
    """Share events for members, plus membership events for managers only."""
    _, role = require_member(db, viewer_id, group_id)
    rows = db.query(LibraryGroupShare).filter_by(group_id=group_id)
    if share_id:
        rows = rows.filter(LibraryGroupShare.id == share_id)
    requests = {"requested", "approved", "rejected", "stale"}
    people = ("requester", "on_behalf_of", "member")
    sources = [(share, share_log(share)) for share in rows]
    if role == "manager" and not share_id:
        sources.append((None, group_settings(db, group_id, include_private=True).get("member_log") or []))
    events = []
    for share, log in sources:
        for index, event in enumerate(log):
            if role != "manager" and event["action"] in requests and viewer_id not in {event["by"], event.get("requester")}:
                continue
            if (member and member not in {event["by"], *(event.get(key) for key in people)}) or (action and event["action"] != action):
                continue
            if (since and event["at"] < since) or (until and event["at"] >= until):
                continue
            events.append((share, index, event))
    events.sort(key=lambda item: (-item[2]["at"], item[0].id if item[0] else "", -item[1]))
    page = events[offset:offset + limit]
    names = user_names(db, {user for _, _, event in page for user in (event["by"], event.get("by_admin"), *(event.get(key) for key in people))})
    items = []
    for share, index, event in page:
        item = {key: value for key, value in event.items() if key not in {"by", "requester", "member", "by_admin"}}
        item.update(id=f"{share.id}:{index}" if share else f"members:{index}", share_id=share.id if share else "",
                    share_title=share.title if share else "", share_active=share is None or share.revoked_at is None,
                    user_id=event["by"], user_name=names.get(event["by"], ""))
        for key in (*people, "by_admin"):
            if event.get(key):
                item[f"{key}_name"] = names.get(event[key], "")
        if event.get("member"):
            item["member_id"] = event["member"]
        items.append(item)
    return {"items": items, "total": len(events)}


def _check_share_time(value):
    if type(value) is not int or not 0 < value <= int(time.time()):
        raise HTTPException(422, "Share time must be a valid date at or before now")
    return value


MAX_SHARE_LINKS = 5


def share_links(urls) -> list[dict]:
    """A share's links, such as the group's WeChat article about a paper: http(s) only, kind by host."""
    from urllib.parse import urlsplit

    links = []
    for url in dict.fromkeys(str(value).strip() for value in urls or [] if str(value).strip()):
        parts = urlsplit(url)
        if parts.scheme not in {"http", "https"} or not parts.netloc or len(url) > 2000:
            raise HTTPException(422, "Enter an http(s) link")
        links.append({"url": url, "kind": "wechat" if parts.netloc.endswith("mp.weixin.qq.com") else "web"})
    if len(links) > MAX_SHARE_LINKS:
        raise HTTPException(422, "A paper keeps up to 5 links")
    return links


def _share_fields(share) -> dict:
    data = share.data or {}
    return {"note": share.note, "tags": share_tags(share), "category": data.get("category", ""),
            "bib": share_bib_for_edit(share),
            "links": [item["url"] for item in data.get("links") or []],
            "created_at": share.created_at, "role": data.get("role"), "published": data.get("published"),
            "member_authors": [item["name"] for item in data.get("member_authors") or []]}


def _lock_share(db, user_id, share_id, *, manager=False):
    group_id = db.query(LibraryGroupShare.group_id).filter_by(id=share_id).scalar()
    if group_id is None:
        raise HTTPException(404, "Shared paper not found")
    _lock_group(db, group_id)
    return require_share(db, user_id, share_id, manager=manager)


def _apply_share_changes(db, share, changes, user_id, **details):
    before = _share_fields(share)
    data = dict(share.data or {})
    if "created_at" in changes:
        share.created_at = _check_share_time(changes["created_at"])
    if "category" in changes:
        data["category"] = check_category(db, share.group_id, changes["category"])
    if "tags" in changes:
        data["tags"] = changes["tags"]
        data.pop("category", None)
        data.pop("guide_tag_base", None)
    if "note" in changes:
        share.note = changes["note"].strip()
    if "links" in changes:
        data["links"] = share_links(changes["links"])
    if "bib" in changes:
        current = before["bib"]
        edited = metadata.user_edit(current, {**current, **changes["bib"]})
        if changed := set(edited.get("edited") or []):
            updated_fields = changed | {"keywords_typed"} if changed & {"keywords_zh", "keywords_en"} else changed
            bib = shared_bib_fields({**(data.get("bib") or {}), **{field: edited.get(field) for field in updated_fields}})
            data["bib"] = bib
            data["bib_edited"] = sorted(set(data.get("bib_edited") or []) | changed)
            if "title" in changed:
                share.title = bib["title"][:1000]
            if share_collection(share) == "output" and changed & {"authors", "year", "month"}:
                previous = data.get("member_authors") or []
                old_authors = current.get("authors") or []
                memberships = {old_authors[member["index"]]["id"] for member in previous
                               if member["index"] < len(old_authors)}
                names = {member["name"].casefold() for member in previous}
                indices = [index for index, author in enumerate(edited.get("authors") or [])
                           if author.get("id") in memberships or (not author.get("id") and author["name"].casefold() in names)]
                data.update(output_fields(bib, member_authors=indices, role=data.get("role"), published=data.get("published")))
    output = {key: changes[key] for key in OUTPUT_FIELDS if key in changes}
    if output:
        if share_collection(share) != "output":
            raise HTTPException(422, "Only group papers have member authors and a publication date")
        bib = data.get("bib") or {}
        if output.keys() == {"published"}:
            published, dated_at = output_publication(bib, output["published"])
            data.update(published=published, dated_at=dated_at)
        else:
            # New member authors re-derive the role unless a role is chosen in the same change.
            current = {"member_authors": [item["index"] for item in data.get("member_authors") or []],
                       "role": None if "member_authors" in output else data.get("role"), "published": data.get("published")}
            data.update(output_fields(bib, **{**current, **output}))
    data["edit_revision"] = uuid.uuid4().hex
    share.data, share.updated_at = data, int(time.time())
    after = _share_fields(share)
    # A group paper's role follows its member authors.
    diff = {key: [before[key], after[key]] for key in {*changes, "role"} if before[key] != after[key]}
    if "bib" in diff:
        old, new = diff["bib"]
        fields = sorted(key for key in old.keys() | new.keys() if old.get(key) != new.get(key))
        diff["bib"] = [{key: value.get(key) for key in fields} for value in (old, new)]
    if diff:
        _log(share, user_id, "edited", changes=diff, **details, **_collection_detail(share_collection(share)))
    return share


def update_share(db, user_id: str, share_id: str, changes: dict):
    share, _ = _lock_share(db, user_id, share_id, manager=True)
    if changes:
        _apply_share_changes(db, share, changes, user_id)
    return share


def _version_source(db, user_id, share, paper_id):
    paper = service.require_paper(db, user_id, paper_id, lock=True)
    document = service.require_document(db, paper)
    if (paper.metadata_json or {}).get("group_share_id"):
        raise HTTPException(409, "Choose a paper from your own library")
    if document.sha256 == share.sha256:
        raise HTTPException(409, "This is already the current version")
    duplicate = db.query(LibraryGroupShare).filter(LibraryGroupShare.group_id == share.group_id, LibraryGroupShare.id != share.id,
                                                  LibraryGroupShare.sha256 == document.sha256,
                                                  LibraryGroupShare.revoked_at.is_(None),
                                                  in_collection(share_collection(share))).first()
    if duplicate is not None:
        raise HTTPException(409, duplicate_message(db, duplicate, share_collection(share)))
    check_quota(db, share.group_id, document, exclude_share_id=share.id)
    return paper, document


def _apply_share_version(share, user_id, paper, document, snapshot, **details):
    now = int(time.time())
    data = dict(share.data or {})
    data["versions"] = [*versions(share), {"document_id": share.document_id, "sha256": share.sha256,
                                           "title": share.title, "updated_at": share.updated_at,
                                           "updated_by": data.get("published_by", share.user_id)}]
    record, frozen = _split_snapshot(snapshot)
    data.pop("bib_edited", None)
    data.update(published_by=user_id, parse_version=document.parse_version, edit_revision=uuid.uuid4().hex,
                annotations=[], **record)
    if "guide_tag_base" in data:
        data["tags"] = list(dict.fromkeys([*data["guide_tag_base"], *snapshot["bib"].get("categories", [])]))[:100]
    previous = {"version": len(data["versions"]), "title": share.title}
    share.paper_id, share.document_id, share.sha256, share.title = paper.id, document.id, document.sha256, paper.title
    # Members published these note revisions independently of the PDF replacement.
    reading_notes = published_of(share).get("reading_notes")
    if reading_notes:
        frozen["reading_notes"] = reading_notes
    share.data, share.published, share.updated_at = data, frozen, now
    _log(share, user_id, "version", version={"from": previous, "to": {"version": previous["version"] + 1, "title": paper.title}},
         **details)
    return share


def update_version(db, user_id: str, share_id: str, paper_id: str):
    """Publish a newer version from a manager's own library, retaining version history."""
    share, _ = _lock_share(db, user_id, share_id, manager=True)
    paper, document = _version_source(db, user_id, share, paper_id)
    snapshot = publication_snapshot(db, paper, document, include_translations=bool((share.data or {}).get("include_translations")),
                                    group_id=share.group_id)
    return _apply_share_version(share, user_id, paper, document, snapshot)


def _reviewed_version_content(db, share, paper, document):
    from open_webui.utils.library.model_gateway import cache_key

    snapshot = publication_snapshot(db, paper, document, include_translations=bool((share.data or {}).get("include_translations")),
                                    group_id=share.group_id)
    # Storage IDs can change without changing the content that will be published.
    artifacts = sorted(cache_key({key: value for key, value in item.items() if key != "id"})
                       for item in snapshot["published_artifacts"])
    signature = cache_key(paper.title, document.sha256, document.parse_version,
                          {**snapshot, "published_artifacts": artifacts})
    return snapshot, signature


def require_share(db, user_id: str, share_id: str, *, manager=False):
    """The actual shared paper a member may discuss, with the member's role."""
    share = db.get(LibraryGroupShare, share_id)
    if share is None or share.revoked_at is not None:
        raise HTTPException(404, "Shared paper not found")
    _, role = require_member(db, user_id, share.group_id)
    if manager and role != "manager":
        raise HTTPException(403, "Only group managers can change shared papers")
    return share, role


def supplement_editor(db, user_id: str, share_id: str, *, lock=False, remove=False):
    """Every member adds supplementary materials (logged); only group managers remove them."""
    share, role = (_lock_share if lock else require_share)(db, user_id, share_id)
    if remove and role != "manager":
        raise HTTPException(403, "Only group managers can remove supplementary materials")
    return share


READABLE = ("ready", "partial", "no_text", "needs_ocr")


def read_share_supplement(db, user_id: str, share_id: str, supplement_id: str) -> dict | None:
    """Reuse the original text and local index of a PDF shared with this member."""
    share, _ = _lock_share(db, user_id, share_id)
    item = supplements.find(supplements.items_of(share), supplement_id)
    if item["kind"] != "pdf":
        raise HTTPException(415, "Only PDF supplementary materials open as papers")
    if not supplements.indexed(item):
        return None
    processor = group_processor(db, share.group_id)
    source_id = supplements.opened_papers(db, processor, [item["sha256"]]).get(item["sha256"]) \
        if processor and processor != user_id else None
    if source_id is None:
        return None
    own_id = supplements.opened_papers(db, user_id, [item["sha256"]]).get(item["sha256"])
    own = db.get(LibraryPaper, own_id) if own_id else None
    if own is not None:
        metadata = own.metadata_json or {}
        # A copy on my bookshelf, or a supplement I processed myself, is mine to read.
        if not metadata.get("supplement_of") or (
                "supplement_copy" not in metadata and processing_state(metadata.get("guide"), None) == "done"):
            return {**service.paper_dict(own, service.require_document(db, own)), "job": None}
    origin = {"share_id": share.id, "supplement_id": item["id"], "title": share.title}
    paper, document, _, _ = supplements.open_as_paper(db, user_id, item, origin, parse=False)
    source_paper = db.get(LibraryPaper, source_id)
    _copy_supplement_processing(db, f"{share.id}:{item['id']}", source_paper,
                                db.get(LibraryDocument, source_paper.document_id), paper, document)
    db.flush()
    return {**service.paper_dict(paper, document), "job": None}


def processed_supplements_for_search(db, user_id: str, papers) -> dict:
    """Map locally indexed PDFs to their authorized parent reader and attachment."""
    additions = {}
    for paper in papers:
        metadata = paper.metadata_json or {}
        if metadata.get("supplement_of"):
            continue
        origin = metadata.get("group_share_id")
        if not origin and metadata.get("group_upload"):
            origin = db.query(LibraryGroupShare.id).filter_by(paper_id=paper.id, revoked_at=None).filter(
                in_collection("shared")).scalar()
        record, processor = paper, user_id
        if origin:
            try:
                record, _ = require_share(db, user_id, origin)
            except HTTPException as error:
                if error.status_code == 404:
                    continue
                raise
            processor = group_processor(db, record.group_id)
        items = [item for item in supplements.items_of(record) if supplements.indexed(item)]
        owned = supplements.opened_papers(db, user_id, [item["sha256"] for item in items]) if processor == user_id else {}
        for item in items:
            identity = owned.get(item["sha256"])
            if processor and processor != user_id:
                opened = read_share_supplement(db, user_id, record.id, item["id"])
                identity = opened["id"] if opened else None
            if identity:
                additions.setdefault(identity, (paper.id, item["id"], origin))
    return additions


def _copy_supplement_processing(db, key: str, source_paper, source, paper, target):
    """Bring the processed paper's current results into the reader's copy; nothing when unchanged."""
    from open_webui.utils.library import semantic

    count, latest = db.query(func.count(LibraryArtifact.id), func.max(LibraryArtifact.created_at)).filter(
        LibraryArtifact.paper_id == source_paper.id, LibraryArtifact.user_id == source_paper.user_id).one()
    vectors = db.query(LibraryEmbedding.id).filter_by(user_id=source.user_id, document_id=source.id,
        source_version=f"{source.sha256}:{source.parse_version}", model_id=semantic.EMBED_MODEL,
        model_revision=semantic.EMBED_REVISION, dimension=semantic.DIMENSION).count()
    signature = f"original:{source.parse_version}:{source.status}:{count}:{latest}:{vectors}"
    marker = (paper.metadata_json or {}).get("supplement_copy") or {}
    if marker.get("paper_id") == source_paper.id and marker.get("signature") == signature:
        return
    if source.parse_version and source.status in READABLE:
        current = {(row.page_index, row.block_index): row for row in db.query(LibraryBlock).filter_by(
            user_id=paper.user_id, document_id=target.id, parse_version=source.parse_version)}
        if target.parse_version == source.parse_version and current:
            id_map = {row.id: current[(row.page_index, row.block_index)].id for row in db.query(LibraryBlock).filter_by(
                user_id=source.user_id, document_id=source.id, parse_version=source.parse_version)
                if (row.page_index, row.block_index) in current and current[(row.page_index, row.block_index)].text == row.text}
        else:
            id_map = _copy_parse(db, source, target)
            db.flush()
        artifacts = _publication_artifacts(db, source_paper, source, include_translations=False)
        published = SimpleNamespace(id=key, data={"published_complete": True},
                                    published={"published_artifacts": [row for row in artifacts if row["kind"] == "graph"]})
        _copy_shared_evidence(db, published, source, paper, target, id_map)
    paper.metadata_json = {**(paper.metadata_json or {}),
                           "supplement_copy": {"paper_id": source_paper.id, "signature": signature}}
    service.refresh_search(paper)


def add_share_supplement(db, user_id: str, share_id: str, staged, processing: str | None = None,
                         category: str | None = None, *, archive_as_group: bool = False):
    share = supplement_editor(db, user_id, share_id, lock=True)
    if archive_as_group and not (
        share_collection(share) == "output" and share.user_id is None or "sharer_name" in (share.data or {})
    ):
        raise HTTPException(422, "Choose a group archive for this supplementary material")
    items = supplements.items_of(share)
    if len(items) >= supplements.MAX_SUPPLEMENTS:
        raise HTTPException(409, "This paper already has 100 supplementary materials")
    actor_id = None if archive_as_group else user_id
    item, data = supplements.add_entry(share.data, staged, actor_id, processing, category)
    check_quota(db, share.group_id, files=[item])
    share.data = data
    _log(share, actor_id, "supplement_added", supplement=supplements.summary(item))
    return item


def update_share_supplement(db, user_id: str, share_id: str, supplement_id: str, processing: str | None = None,
                            *, name: str | None = None) -> dict:
    """Whoever added the file, or a manager, chooses its processing mode."""
    share, role = _lock_share(db, user_id, share_id)
    items = supplements.items_of(share)
    item = supplements.find(items, supplement_id)
    if role != "manager" and item.get("added_by") != user_id:
        raise HTTPException(403, "Only the member who added it or a group manager can change this")
    changes = {key: value for key, value in {"processing": processing, "name": name}.items() if value is not None}
    updated = supplements.updated_entry(item, changes, items)
    if updated["name"] != item["name"]:
        supplements.rename_readings(db, share.id, item["id"], updated["name"], shared=True)
    share.data = {**(share.data or {}), "supplements": [updated if entry is item else entry for entry in items]}
    return updated


def remove_share_supplement(db, user_id: str, share_id: str, supplement_id: str) -> str:
    share = supplement_editor(db, user_id, share_id, lock=True, remove=True)
    items = supplements.items_of(share)
    item = supplements.find(items, supplement_id)
    share.data = {**(share.data or {}), "supplements": [entry for entry in items if entry is not item]}
    _log(share, user_id, "supplement_removed", supplement=supplements.summary(item))
    return item["sha256"]


def revoke_share(db, user_id: str, share_id: str):
    share, _ = _lock_share(db, user_id, share_id, manager=True)
    share.revoked_at = share.updated_at = int(time.time())
    share.data = {**(share.data or {}), "revoked_by": user_id}
    _log(share, user_id, "removed", **_collection_detail(share_collection(share)))
    _release_group_upload(db, share)
    return share


def _release_group_upload(db, share):
    """A PDF uploaded straight to the group lives only as its uploader's hidden paper. Once no group
    uses it, that paper and the uploader's processed supplements go too, so nothing is left behind in
    their space. Stored bytes are freed by the usual cleanup when no one else references them."""
    paper = db.get(LibraryPaper, share.paper_id)
    if paper is None or paper.deleted_at is not None or (paper.metadata_json or {}).get("group_upload") != share.group_id:
        return
    if db.query(LibraryGroupShare.id).filter(LibraryGroupShare.paper_id == paper.id, LibraryGroupShare.id != share.id,
                                             LibraryGroupShare.revoked_at.is_(None)).first():
        return
    origin = LibraryPaper.metadata_json["supplement_of"]
    supplements = db.query(LibraryPaper.id).filter(
        LibraryPaper.user_id == paper.user_id, LibraryPaper.deleted_at.is_(None),
        (origin["share_id"].as_string() == share.id) | (origin["paper_id"].as_string() == paper.id))
    for paper_id in [paper.id, *(identity for identity, in supplements)]:
        service.delete_paper(db, paper.user_id, paper_id)


def _share_request_status(share, item):
    if item["status"] != "pending":
        return item
    if share.revoked_at is not None:
        return {**item, "status": "stale", "reason": "share_removed"}
    if item.get("base_revision") != (share.data or {}).get("edit_revision"):
        return {**item, "status": "stale", "reason": "share_changed"}
    return item


def _request_names(db, items) -> dict:
    return user_names(db, {person for item in items for person in (item["user_id"], item.get("decided_by"))}
                      | {reply["by"] for item in items for reply in item.get("replies") or []})


def _public_replies(item, names) -> list[dict]:
    return [{"at": reply["at"], "outcome": reply["outcome"], "text": reply["text"], "by_name": names.get(reply["by"], "")}
            for reply in item.get("replies") or []]


def _public_share_request(share, item, names):
    fields = ("id", "share_id", "share_title", "kind", "status", "user_id", "created_at",
              "changes", "before", "version_title", "version_before", "decided_at", "decided_by", "reason")
    current = _share_request_status(share, item)
    public = {key: current[key] for key in fields if key in current}
    if "member_authors" in public.get("changes", {}):
        # Indices are shown as the author names they select.
        authors = {mark["index"]: mark["name"] for mark in author_marks((share.data or {}).get("bib") or {})}
        public["changes"] = {**public["changes"], "member_authors": [authors.get(index, "") for index in public["changes"]["member_authors"]]}
    return {**public, "user_name": names.get(item["user_id"]) or "", "decided_by_name": names.get(item.get("decided_by"), ""),
            "replies": _public_replies(item, names)}


def answer_request(db, group_id: str, user_id: str, item: dict, outcome: str, reply: str, *, share_id=None):
    """Keep the manager's reply on the request and send it to the requester; "other" only replies."""
    text = (reply or "").strip()[:MAX_REPLY]
    if outcome == "other" and not text:
        raise HTTPException(422, "Write a reply")
    entry = None
    if text:
        entry = {"id": str(uuid.uuid4()), "at": int(time.time()), "by": user_id,
                 "outcome": "other" if outcome == "other" else item["status"], "text": text}
        item["replies"] = [*(item.get("replies") or []), entry][-50:]
    if item["user_id"] != user_id:
        db.add(LibraryGroupNotification(id=notification_id(), user_id=item["user_id"], group_id=group_id,
            kind="request_replied" if outcome == "other" else "request_decided", actor_id=user_id, share_id=share_id,
            comment_id=entry["id"] if entry else item["id"], created_at=int(time.time())))
    return item


def list_share_requests(db, user_id, group_id):
    _, role = require_member(db, user_id, group_id)
    items = [(share, item) for share in db.query(LibraryGroupShare).filter(
        LibraryGroupShare.group_id == group_id, LibraryGroupShare.data["share_requests"].as_string().is_not(None))
             for item in (share.data or {}).get("share_requests", [])
             if role == "manager" or item["user_id"] == user_id]
    names = _request_names(db, [item for _, item in items])
    public = [_public_share_request(share, item, names) for share, item in items]
    return sorted(public, key=lambda item: (item["status"] != "pending", -item["created_at"], item["id"]))


def submit_share_request(db, user_id, share_id, *, kind, changes=None, paper_id=None):
    share, _ = _lock_share(db, user_id, share_id)
    payload = {}
    if kind == "metadata":
        if not changes:
            raise HTTPException(422, "Choose shared information to change")
        changes = dict(changes)
        if set(OUTPUT_FIELDS) & changes.keys():
            if share_collection(share) != "output":
                raise HTTPException(422, "Only group papers have member authors and a publication date")
            data = share.data or {}
            current = {"member_authors": [item["index"] for item in data.get("member_authors") or []],
                       "role": data.get("role"), "published": data.get("published")}
            output_fields(data.get("bib") or {}, **{**current, **{key: changes[key] for key in OUTPUT_FIELDS if key in changes}})
        if "created_at" in changes:
            _check_share_time(changes["created_at"])
        if "category" in changes:
            changes["category"] = check_category(db, share.group_id, changes["category"])
        if "note" in changes:
            changes["note"] = changes["note"].strip()
        payload["changes"] = changes
    else:
        paper, document = _version_source(db, user_id, share, paper_id)
        _, signature = _reviewed_version_content(db, share, paper, document)
        payload = {"paper_id": paper.id, "document_id": document.id, "sha256": document.sha256,
                   "version_title": paper.title, "content_signature": signature}
    data = dict(share.data or {})
    items = list(data.get("share_requests", []))
    for item in items:
        if (item["kind"] == kind and item["user_id"] == user_id
                and _share_request_status(share, item)["status"] == "pending"):
            if all(item.get(key) == value for key, value in payload.items()):
                return _public_share_request(share, item, _request_names(db, [item]))
            raise HTTPException(409, "A request for this change is already awaiting review")
    if kind == "metadata":
        before = _share_fields(share)
        payload["before"] = {key: before[key] for key in changes}
        if "bib" in changes:
            payload["before"]["bib"] = {key: before["bib"].get(key) for key in changes["bib"]}
    else:
        payload["version_before"] = {"title": share.title, "version": len(versions(share)) + 1}
    item = {"id": str(uuid.uuid4()), "share_id": share.id, "share_title": share.title, "kind": kind,
            "status": "pending", "user_id": user_id, "created_at": int(time.time()),
            "base_revision": data.get("edit_revision"), **payload}
    share.data = {**data, "share_requests": [*items, item]}
    _log(share, user_id, "requested", request_id=item["id"], request_kind=kind)
    return _public_share_request(share, item, _request_names(db, [item]))


def decide_share_request(db, user_id, group_id, request_id, outcome, reply=""):
    """Approve, reject, or ("other") reply while the request stays pending; each may carry a reply."""
    _lock_group(db, group_id)
    require_manager(db, user_id, group_id)
    shares = db.query(LibraryGroupShare).filter(LibraryGroupShare.group_id == group_id,
        LibraryGroupShare.data["share_requests"].as_string().is_not(None))
    for share in shares:
        items = list((share.data or {}).get("share_requests", []))
        index = next((i for i, item in enumerate(items) if item["id"] == request_id), None)
        if index is not None:
            break
    else:
        raise HTTPException(404, "Share request not found")
    original = items[index]
    if original["status"] != "pending":
        return _public_share_request(share, original, _request_names(db, [original]))
    if outcome == "other":
        item = answer_request(db, group_id, user_id, dict(original), outcome, reply, share_id=share.id)
        items[index] = item
        share.data = {**(share.data or {}), "share_requests": items}
        return _public_share_request(share, item, _request_names(db, [item]))
    approve = outcome == "approve"
    item = dict(_share_request_status(share, original))
    if item["status"] == "pending":
        item["status"] = "approved" if approve else "rejected"
        if approve:
            reason = "requester_unavailable"
            try:
                require_member(db, item["user_id"], group_id)
                if item["kind"] == "metadata":
                    reason = "metadata_unavailable"
                    _apply_share_changes(db, share, item["changes"], item["user_id"], request_id=item["id"])
                else:
                    reason = "version_unavailable"
                    paper, document = _version_source(db, item["user_id"], share, item["paper_id"])
                    if (document.id, document.sha256) != (item["document_id"], item["sha256"]):
                        raise HTTPException(409, "Proposed revision changed")
                    reason = "version_content_changed"
                    snapshot, signature = _reviewed_version_content(db, share, paper, document)
                    if signature != item.get("content_signature"):
                        raise HTTPException(409, "Proposed publication content changed")
                    _apply_share_version(share, item["user_id"], paper, document, snapshot, request_id=item["id"])
            except HTTPException:
                item.update(status="stale", reason=reason)
    item.update(decided_at=int(time.time()), decided_by=user_id)
    answer_request(db, group_id, user_id, item, outcome, reply, share_id=share.id)
    items[index] = item
    share.data = {**(share.data or {}), "share_requests": items}
    _log(share, user_id, item["status"], request_id=item["id"], request_kind=item["kind"], requester=item["user_id"],
         **({"reason": item["reason"]} if item.get("reason") else {}))
    return _public_share_request(share, item, _request_names(db, [item]))


def _copy_parse(db, source, target, *, blocks=None):
    """Copy the sharer's current local extraction; IDs are rebuilt for the new document."""
    from open_webui.utils.library.parse import block_id

    if blocks is None:
        blocks = db.query(LibraryBlock).filter_by(document_id=source.id, user_id=source.user_id,
                                                 parse_version=source.parse_version)
    id_map = {}
    for block in blocks:
        new_id = block_id(target.id, block.page_index, block.block_index, source.parse_version)
        id_map[block.id] = new_id
        db.add(LibraryBlock(id=new_id, document_id=target.id, user_id=target.user_id, page_index=block.page_index,
                            block_index=block.block_index, text=block.text, kind=block.kind, bbox=block.bbox,
                            meta=block.meta, parse_version=source.parse_version))
    target.parse_version, target.page_count, target.status = source.parse_version, source.page_count, source.status
    target.meta = {key: value for key, value in (source.meta or {}).items() if key != "embedding_coverage"}
    return id_map


def _matching_block_ids(db, source, target):
    current = {(row.page_index, row.block_index, row.text): row.id for row in db.query(LibraryBlock).filter_by(
        user_id=target.user_id, document_id=target.id, parse_version=target.parse_version)}
    return {row.id: current[key] for row in db.query(LibraryBlock).filter_by(user_id=source.user_id,
        document_id=source.id, parse_version=source.parse_version)
        if (key := (row.page_index, row.block_index, row.text)) in current}


def _clear_translation_issue(meta, block):
    pages = (meta or {}).get("pages") or []
    region = (block.meta or {}).get("region_id")
    for index, page in enumerate(pages):
        if page.get("page_index") != block.page_index:
            continue
        recognition = page.get("guide") or {}
        quality = recognition.get("quality") or {}
        issues = quality.get("citation_issues") or []
        remaining = [issue for issue in issues if issue.get("region_id") != region]
        if remaining != issues:
            updated = {**page, "guide": {**recognition, "quality": {**quality, "citation_issues": remaining}}}
            return {**meta, "pages": [*pages[:index], updated, *pages[index + 1:]]}
    return meta


def _translation_citation_issues(meta):
    return sum(len(((page.get("guide") or {}).get("quality") or {}).get("citation_issues") or [])
               for page in (meta or {}).get("pages") or [])


def _guide_translation_status(state, version, language, stage):
    from open_webui.utils.library.guide import pipeline_status

    if (state.get("source_version") != version or (state.get("target_language") or "zh-CN") != language
            or not isinstance(state.get("pipeline"), dict)):
        return state
    pipeline = {**state["pipeline"], "translations": stage}
    status = pipeline_status(pipeline)
    return {**state, "pipeline": pipeline, "status": status, "complete": status == "ready"}


def refresh_shared_guide_evidence(db, paper, document, job, artifact):
    """Apply a verified translation checkpoint to the current guide and its authorized publication."""
    from open_webui.utils.library.translation_source import saved_source

    data, options = artifact.data or {}, job.options or {}
    version = f"{document.sha256}:{document.parse_version}"
    language = data.get("target_language")
    if (job.kind != "translate" or (job.user_id, job.paper_id) != (paper.user_id, paper.id)
            or paper.deleted_at is not None or paper.document_id != document.id or document.user_id != paper.user_id
            or (options.get("_source_revision"), options.get("_parse_version")) != (document.sha256, document.parse_version)
            or not options.get("rerecognize_source") or artifact.kind != "translation"
            or (artifact.user_id, artifact.paper_id, artifact.document_id, artifact.source_version)
                != (paper.user_id, paper.id, document.id, version)
            or not data.get("native_repair") or data.get("manually_edited") or data.get("translation_stale")
            or not language or language != (options.get("target_language") or "zh-CN")
            or not (data.get("translation") or "").strip()):
        return
    block = db.query(LibraryBlock).filter_by(id=data.get("block_id"), user_id=paper.user_id,
        document_id=document.id, parse_version=document.parse_version).first()
    if block is None or saved_source(data) != block.text or not (block.meta or {}).get("region_id"):
        return
    page = next((page for page in (document.meta or {}).get("pages") or [] if page.get("page_index") == block.page_index), {})
    if (page.get("guide") or {}).get("target_language") not in {None, language}:
        return
    document.meta = _clear_translation_issue(document.meta, block)
    state = (paper.metadata_json or {}).get("guide") or {}
    covered = (state.get("pipeline") or {}).get("recognition", {}).get("status") == "ready"
    stage = {**service.guide_translation_stage(db, paper, document, language, covered=covered,
             citation_issues=_translation_citation_issues(document.meta)), "source_version": version}
    updated = _guide_translation_status(state, version, language, stage)
    if updated != state:
        paper.metadata_json = {**paper.metadata_json, "guide": updated}
    settled = db.query(LibraryJob).filter_by(id=state.get("job_id"), paper_id=paper.id,
        user_id=paper.user_id, kind="guide", status="completed").first()
    if settled is not None:
        settled.result = _guide_translation_status(settled.result or {}, version, language, stage)

    group_id = options.get("_guide_group_id")
    if not group_id or not db.query(GroupMember.id).filter_by(group_id=group_id, user_id=paper.user_id).first():
        return
    group = db.get(Group, group_id)
    if group is None or not library_enabled(group):
        return
    owner_scope = LibraryGroupShare.user_id == paper.user_id
    if (paper.metadata_json or {}).get("group_upload") == group_id:
        owner_scope = true()
    for share in db.query(LibraryGroupShare).filter_by(group_id=group_id, paper_id=paper.id,
            document_id=document.id, sha256=document.sha256, revoked_at=None).filter(owner_scope):
        _publish_verified_translation(db, share, paper, document, block, artifact, stage)


def _publish_verified_translation(db, share, paper, document, block, artifact, owner_stage):
    from open_webui.utils.library.translation_source import saved_source, translation_required

    values = share.data or {}
    snapshot = published_of(share)
    parse = snapshot.get("published_parse") or {}
    if (not values.get("published_complete") or not values.get("include_translations")
            or parse.get("parse_version") != document.parse_version):
        return
    version, language = artifact.source_version, artifact.data["target_language"]
    items = list(snapshot.get("published_artifacts") or [])
    existing = [item for item in items if item["kind"] == "translation" and item["source_version"] == version
                and item["data"].get("block_id") == block.id and item["data"].get("target_language") == language]
    if any(item["data"].get("manually_edited") or item["data"].get("corrected_at") for item in existing):
        return
    public = {"id": existing[0]["id"] if existing else artifact.id, "kind": "translation", "model_id": artifact.model_id,
              "source_version": version, "data": _public_processing(artifact.data)}
    items = [item for item in items if item not in existing] + [public]
    meta = _clear_translation_issue(parse.get("meta"), block)
    share.published = {**snapshot, "published_parse": {**parse, "meta": meta}, "published_artifacts": items}

    state = values.get("guide") or {}
    source_language = (values.get("bib") or {}).get("language")
    required = dict(db.query(LibraryBlock.id, LibraryBlock.text).filter_by(user_id=paper.user_id,
        document_id=document.id, parse_version=document.parse_version).filter(
            LibraryBlock.kind.notin_(("reference", "formula")),
            translation_required(func.coalesce(func.nullif(LibraryBlock.meta["language"].as_string(), ""),
                                                source_language), language)))
    readable = {item["data"]["block_id"] for item in items if item["kind"] == "translation"
                and item["source_version"] == version and item["data"].get("block_id") in required
                and item["data"].get("target_language") == language and not item["data"].get("translation_stale")
                and (item["data"].get("translation") or "").strip()
                and saved_source(item["data"]) == required[item["data"]["block_id"]]}
    issues = _translation_citation_issues(meta)
    stage = {"status": "ready" if owner_stage["status"] == "ready" and required.keys() <= readable and not issues else "partial",
             "source_version": version, "total_blocks": len(required), "translated_blocks": len(readable), "citation_issues": issues,
             "not_required": bool(owner_stage.get("not_required")), "source_language": source_language}
    if not state.get("pipeline") and state.get("source_version") == version:
        owner_state = _public_guide((paper.metadata_json or {}).get("guide") or {})
        if owner_state.get("source_version") == version and state.get("sections") == owner_state.get("sections"):
            state = {**state, "pipeline": owner_state.get("pipeline") or {}}
    updated = _guide_translation_status(state, version, language, stage)
    if updated != (values.get("guide") or {}):
        share.data = {**values, "guide": updated}


def _published_translations(share, source):
    if (source is None or source.sha256 != share.sha256 or not source.parse_version or source.status not in READABLE
            or not (share.data or {}).get("include_translations")):
        return []
    version = f"{source.sha256}:{source.parse_version}"
    return [item for item in published_of(share).get("published_artifacts") or []
            if item["kind"] == "translation" and item["source_version"] == version
            and item["data"].get("target_language") and not item["data"].get("translation_stale")
            and (item["data"].get("translation") or "").strip()]


def _sync_published_translations(db, share, paper, target, id_map, incoming):
    from open_webui.utils.library.model_gateway import cache_key
    from open_webui.utils.library.translation_source import matches_printed_source, saved_source

    targets = {id_map[item["data"]["block_id"]] for item in incoming if item["data"].get("block_id") in id_map}
    if not targets:
        return False
    blocks = {block.id: block for block in db.query(LibraryBlock).filter_by(user_id=paper.user_id,
        document_id=target.id, parse_version=target.parse_version).filter(LibraryBlock.id.in_(targets))}
    version = f"{target.sha256}:{target.parse_version}"
    existing = {}
    for row in db.query(LibraryArtifact).filter_by(user_id=paper.user_id, paper_id=paper.id, document_id=target.id,
            source_version=version, kind="translation").order_by(LibraryArtifact.created_at.desc(), LibraryArtifact.id.desc()):
        data = row.data or {}
        existing.setdefault((data.get("block_id"), data.get("target_language")), []).append(row)
    changed = False
    linked = (paper.metadata_json or {}).get("group_share_id") == share.id
    pages = {}
    for item in incoming:
        data = item["data"]
        block = blocks.get(id_map.get(data.get("block_id")))
        if block is None or saved_source(data) != block.text:
            continue
        identity = block.id, data["target_language"]
        rows = existing.get(identity, [])
        if any(row.data.get("manually_edited") for row in rows):
            continue
        key = cache_key("group-share", share.id, item["id"], version)
        legacy_key = cache_key("group-share", share.id, item["id"])
        group_copy = next((row for row in rows if row.cache_key in (key, legacy_key)
                           or row.cache_key.startswith(f"group-correction:{share.id}:")), None)
        readable_rows = [row for row in rows if not row.data.get("translation_stale")
                         and (row.data.get("translation") or "").strip()
                         and (saved_source(row.data) == block.text or matches_printed_source(row.data, block, target, pages))]
        readable = next((row for row in readable_rows if row != group_copy), next(iter(readable_rows), None))
        if readable is not None and not (readable == group_copy and linked
                and (data.get("native_repair") or (data.get("corrected_at")
                     and data["corrected_at"] >= (readable.data.get("corrected_at") or 0)))
                and (readable.data.get("translation") != data["translation"]
                     or bool(readable.data.get("native_repair")) != bool(data.get("native_repair")))):
            if readable.data.get("native_repair"):
                updated = _clear_translation_issue(target.meta, block)
                changed |= updated is not target.meta
                target.meta = updated
            continue
        copied = {**{name: value for name, value in data.items() if name not in {"corrected_by", "shared_from", "receipt"}},
                  "block_id": block.id, "manually_edited": False}
        if group_copy is None:
            row = LibraryArtifact(id=str(uuid.uuid4()), paper_id=paper.id, document_id=target.id, user_id=paper.user_id,
                kind="translation", cache_key=key, model_id=item["model_id"], source_version=version,
                data={**copied, "revision": 1}, created_at=int(time.time()))
            db.add(row)
            existing.setdefault(identity, []).append(row)
        else:
            # A manual edit commits with a revision check, including edits made after leaving the group.
            revision = int(group_copy.data.get("revision") or 1)
            updated = db.query(LibraryArtifact).filter(LibraryArtifact.id == group_copy.id,
                func.coalesce(LibraryArtifact.data["revision"].as_integer(), 1) == revision,
                LibraryArtifact.data["manually_edited"].as_boolean().is_not(True)).update(
                    {LibraryArtifact.data: {**copied, "revision": revision + 1}}, synchronize_session=False)
            if not updated:
                continue
        changed = True
        if data.get("native_repair"):
            target.meta = _clear_translation_issue(target.meta, block)
    return changed


def _block_twin(db, block_id, document, user_id, counterpart):
    """The block of `counterpart` at the same position with the same text as `block_id` of `document`."""
    block = db.query(LibraryBlock).filter_by(id=block_id, document_id=document.id, user_id=user_id,
                                             parse_version=document.parse_version).first()
    if block is None:
        return None
    return db.query(LibraryBlock.id).filter_by(document_id=counterpart.id, user_id=counterpart.user_id,
        parse_version=counterpart.parse_version, page_index=block.page_index, block_index=block.block_index,
        text=block.text).scalar()


def publish_translation_correction(db, user_id: str, paper, document, artifact: dict):
    """A member's correction while reading a group share becomes the group's translation, without review.

    It replaces the block's translation in the share's published snapshot; other members' reading
    entries take it on their next open (_sync_corrections). Returns the share, or None when the paper
    is not a reading entry of an active share with translations or the reader is no longer a member.
    """
    share_id = (paper.metadata_json or {}).get("group_share_id")
    share = db.get(LibraryGroupShare, share_id) if share_id else None
    if share is None or share.revoked_at is not None or not (share.data or {}).get("include_translations"):
        return None
    try:
        share, _ = _lock_share(db, user_id, share.id)
    except HTTPException:
        return None
    source = _published_source(db, share)
    if source is None or source.sha256 != document.sha256:
        return None
    block_id = _block_twin(db, artifact["block_id"], document, user_id, source)
    if block_id is None:
        return None
    now, version = int(time.time()), f"{source.sha256}:{source.parse_version}"
    data = dict(share.data or {})
    items = [dict(item) for item in published_of(share).get("published_artifacts") or []]
    match = next((item for item in items if item["kind"] == "translation" and item["source_version"] == version
                  and item["data"].get("block_id") == block_id
                  and item["data"].get("target_language") == artifact.get("target_language")), None)
    if match is None:
        match = {"id": str(uuid.uuid4()), "kind": "translation", "model_id": None, "source_version": version,
                 "data": {**_public_processing(artifact), "block_id": block_id}}
        items.append(match)
    match["data"] = {**match["data"], "translation": artifact["translation"], "translation_stale": False,
                     "revision": int(match["data"].get("revision") or 1) + 1, "corrected_at": now, "corrected_by": user_id}
    share.published = {**published_of(share), "published_artifacts": items}
    share.data = {**data, "translation_revision": int(data.get("translation_revision") or 0) + 1}
    _log(share, user_id, "translation_edited", page=int(artifact.get("page_index") or 0) + 1, block_id=block_id)
    return share


def _publication_upgrades_parse(source, target):
    return target.parse_version is None or (target.parse_version.startswith("pymupdf-")
                                            and source.parse_version.startswith("vision-"))


def _can_adopt_published_parse(db, source, target, *, share_id=None):
    # All of the member's entries for this PDF share the same parse pointer.
    siblings = db.query(LibraryPaper.id).filter_by(user_id=target.user_id, document_id=target.id, deleted_at=None)
    if db.query(LibraryJob.id).filter(LibraryJob.user_id == target.user_id,
            LibraryJob.paper_id.in_(siblings.statement), LibraryJob.status.in_(("queued", "running", "paused")),
            LibraryJob.kind != "embed").first():
        return False
    if share_id and not siblings.filter(func.coalesce(
            LibraryPaper.metadata_json["group_share_id"].as_string(), "") != share_id).first():
        return not db.query(LibraryBlock.id).filter_by(document_id=target.id, user_id=target.user_id,
            parse_version=source.parse_version).first()
    version = f"{target.sha256}:{target.parse_version}"
    if siblings.filter(LibraryPaper.metadata_json["guide"]["source_version"].as_string() == version).first():
        return False
    translations = LibraryArtifact.data
    if db.query(LibraryArtifact.id).filter_by(document_id=target.id, user_id=target.user_id,
            source_version=version, kind="translation").filter(LibraryArtifact.paper_id.in_(siblings.statement), or_(
                translations["manually_edited"].as_boolean().is_(True),
                and_(translations["translation_stale"].as_boolean().is_not(True),
                     func.length(func.trim(translations["translation"].as_string(), service.TRANSLATION_WHITESPACE)) > 0),
            )).first():
        return False
    return db.query(LibraryBlock.id).filter_by(document_id=target.id, user_id=target.user_id,
        parse_version=source.parse_version).first() is None


def _sync_reader_share(db, share, paper, target, *, copy_vectors=True):
    """Apply an authorized frozen publication to the reader's entry. The caller holds the group lock."""
    from open_webui.utils.library.translation_source import saved_source

    source = _published_source(db, share, frozen=True)
    incoming = _published_translations(share, source)
    if not incoming or source.id == target.id or source.sha256 != target.sha256:
        return False, {}
    target = db.query(LibraryDocument).filter_by(id=target.id, user_id=paper.user_id).populate_existing().with_for_update().one()
    adopted = False
    linked = (paper.metadata_json or {}).get("group_share_id") == share.id
    if source.parse_version == target.parse_version:
        id_map = _matching_block_ids(db, source, target)
    elif (linked or _publication_upgrades_parse(source, target)) and _can_adopt_published_parse(
            db, source, target, share_id=share.id if linked else None):
        blocks = db.query(LibraryBlock).filter_by(document_id=source.id, user_id=source.user_id,
                                                 parse_version=source.parse_version).all()
        originals = {block.id: block.text for block in blocks}
        if not any(item["data"].get("block_id") in originals
                   and originals[item["data"]["block_id"]] == saved_source(item["data"]) for item in incoming):
            return False, {}
        from open_webui.utils.library.jobs import _keep_manual_translations
        from open_webui.utils.library.parse import block_id

        merged = [{**service.record_dict(block),
            "id": block_id(target.id, block.page_index, block.block_index, source.parse_version)} for block in blocks]
        _keep_manual_translations(db, {"paper_id": paper.id}, target, source.parse_version, merged, {})
        id_map = _copy_parse(db, source, target, blocks=blocks)
        db.flush()
        if copy_vectors:
            _copy_published_vectors(db, source, target, id_map)
        adopted = True
    else:
        return False, {}
    changed = _sync_published_translations(db, share, paper, target, id_map, incoming)
    return adopted or changed, id_map


def sync_reader_published_translations(db, paper, document) -> bool:
    """Reuse saved group translations on direct opens of personal and linked reading entries."""
    entry = paper.metadata_json or {}
    if entry.get("group_upload") or entry.get("supplement_of"):
        return False
    share_id = entry.get("group_share_id")
    if not share_id:
        allowed = [group.id for group in research_groups(db, paper.user_id)]
        if not allowed:
            return False
        candidates = db.query(LibraryGroupShare).filter_by(sha256=document.sha256, revoked_at=None).filter(
            LibraryGroupShare.group_id.in_(allowed), LibraryGroupShare.paper_id != paper.id,
            LibraryGroupShare.data["include_translations"].as_boolean().is_(True)).order_by(
                case((LibraryGroupShare.data["parse_version"].as_string() == document.parse_version, 0), else_=1),
                LibraryGroupShare.created_at.desc(), LibraryGroupShare.id)
        for candidate in candidates:
            source = _published_source(db, candidate, frozen=True)
            if (_published_translations(candidate, source) and (source.parse_version == document.parse_version
                    or _publication_upgrades_parse(source, document))):
                share_id = candidate.id
                db.expire(candidate)
                break
        if not share_id:
            return False
    try:
        share, _ = _lock_share(db, paper.user_id, share_id)
    except HTTPException as exc:
        if exc.status_code != 404:
            raise
        return False
    changed, _ = _sync_reader_share(db, share, paper, document)
    return changed


def _copy_shared_evidence(db, share, source, paper, target, id_map) -> bool:
    """Reuse published source evidence, without personal notes or another paid run."""
    from open_webui.utils.library import graph_index
    from open_webui.utils.library.model_gateway import cache_key

    if source.sha256 != target.sha256:
        return False
    version = f"{target.sha256}:{target.parse_version}"
    now = int(time.time())
    existing = {row.kind for row in db.query(LibraryArtifact.kind).filter_by(
        user_id=paper.user_id, paper_id=paper.id, source_version=version)}
    published = {row["kind"]: row for row in _published_artifacts(db, share, source) if row["kind"] != "translation"}
    for kind in ("materials", "references", "printed_references", "graph"):
        row = published.get(kind)
        if kind in existing:
            if kind in {"references", "printed_references"} and row:
                from open_webui.utils.library.references import keep_known
                own = db.query(LibraryArtifact).filter_by(user_id=paper.user_id, paper_id=paper.id,
                    source_version=version, kind=kind).order_by(LibraryArtifact.created_at.desc()).first()
                positive = [r for r in row["data"].get("items", []) if r.get("abstract")]
                items = keep_known(own.data.get("items", []), positive)
                if items != own.data.get("items", []):
                    own.data = {**own.data, "items": items}
            continue
        if row is None:
            continue
        if kind == "graph":
            if (row["data"].get("user_id") != source.user_id or row["data"].get("document_id") != source.id
                    or row["data"].get("parse_version") != source.parse_version):
                continue
            data = graph_index.rebind_graph(row["data"], id_map, user_id=paper.user_id,
                document_id=target.id, parse_version=target.parse_version)
        else:
            items = [dict(item) for item in row["data"].get("items", [])]
            if kind == "materials" and not (share.data or {}).get("include_translations"):
                items = [{**item, "translation": "", "caption_translation": ""} for item in items]
            data = {"items": items}
        db.add(LibraryArtifact(id=str(uuid.uuid4()), user_id=paper.user_id, paper_id=paper.id,
            document_id=target.id, kind=kind, source_version=version, model_id=row["model_id"],
            cache_key=cache_key("group-evidence", share.id, row["id"], version), data=data, created_at=now))

    return _copy_published_vectors(db, source, target, id_map)


def _copy_published_vectors(db, source, target, id_map):
    from open_webui.utils.library import semantic
    from open_webui.utils.library.embedding_profiles import is_valid_vector

    source_version = f"{source.sha256}:{source.parse_version}"
    version = f"{target.sha256}:{target.parse_version}"
    now = int(time.time())
    target_vectors = {row.block_id: row for row in db.query(LibraryEmbedding).filter_by(
        user_id=target.user_id, document_id=target.id, source_version=version,
        model_id=semantic.EMBED_MODEL, model_revision=semantic.EMBED_REVISION)}
    indexed = {block_id for block_id, row in target_vectors.items()
               if row.dimension == semantic.DIMENSION and is_valid_vector(row.vector, semantic.DIMENSION)}
    for vector in db.query(LibraryEmbedding).filter_by(user_id=source.user_id, document_id=source.id,
        source_version=source_version, model_id=semantic.EMBED_MODEL, model_revision=semantic.EMBED_REVISION,
        dimension=semantic.DIMENSION).filter(LibraryEmbedding.block_id.in_(
            [identity for identity, rebound in id_map.items() if rebound not in indexed])).yield_per(128):
        block_id = id_map.get(vector.block_id)
        if block_id is None or block_id in indexed or not is_valid_vector(vector.vector, semantic.DIMENSION):
            continue
        row = target_vectors.get(block_id)
        if row is None:
            row = LibraryEmbedding(id=str(uuid.uuid4()), user_id=target.user_id, document_id=target.id,
                block_id=block_id, source_version=version, model_id=vector.model_id, model_revision=vector.model_revision)
            db.add(row)
        row.dimension, row.vector = vector.dimension, vector.vector
        row.created_at = max(now, (row.created_at or 0) + 1)
        indexed.add(block_id)
    needed = {row.id for row in db.query(LibraryBlock.id).filter(
        LibraryBlock.document_id == target.id, LibraryBlock.user_id == target.user_id,
        LibraryBlock.parse_version == target.parse_version, semantic.has_source_text())}
    return needed <= indexed


def open_share(db, user_id: str, share_id: str) -> tuple[dict, bool]:
    """Return (paper dict with "job"), created; a member who owns the same PDF reads their own paper."""
    share, _ = _lock_share(db, user_id, share_id)
    db.query(LibraryGroupNotification).filter_by(user_id=user_id, share_id=share.id, read_at=None).filter(
        LibraryGroupNotification.kind.in_(NEW_PAPER_KINDS)).update(
        {"read_at": int(time.time())}, synchronize_session=False)
    own = db.query(LibraryPaper).filter_by(id=share.paper_id, user_id=user_id, deleted_at=None).first()
    if own is not None and not (own.metadata_json or {}).get("group_share_id"):
        return {**service.paper_dict(own, service.require_document(db, own)), "job": None}, False
    linked = reading_entry(db, user_id, share)
    if linked is not None:
        target = service.require_document(db, linked)
        source = _published_source(db, share)
        if source:
            _published_artifacts(db, share, source)
        _, id_map = _sync_reader_share(db, share, linked, target, copy_vectors=False)
        _copy_published_record(db, share, linked)
        if source and source.sha256 == target.sha256:
            if not id_map:
                id_map = _matching_block_ids(db, source, target)
            _copy_shared_evidence(db, share, source, linked, target, id_map)
        return {**service.paper_dict(linked, target), "job": None}, False
    personal = personal_copy(db, user_id, share.sha256)
    if personal is not None:
        target = service.require_document(db, personal)
        _sync_reader_share(db, share, personal, target)
        return {**service.paper_dict(personal, target), "job": None}, False
    source = _published_source(db, share)
    if source is None or source.sha256 != share.sha256:
        raise HTTPException(404, "Shared document not found")
    if not storage.get_document_path(source).is_file():
        raise HTTPException(404, "Shared document not found")
    _published_artifacts(db, share, source)
    # The reading entry points at the same stored object: shared PDFs are stored once.
    stored = storage.StoredPDF(source.storage_key, source.filename, source.sha256, source.size, shared=True)
    try:
        paper, document, reused = service.create_paper(
            db, user_id, stored, source={"kind": "group", "group_id": share.group_id, "share_id": share.id})
        paper.metadata_json = {**(paper.metadata_json or {}), "group_share_id": share.id}
        paper.title = share.title
        _copy_published_record(db, share, paper)
        service.refresh_search(paper)
        job = None
        if source.parse_version and source.status in READABLE:
            if reused:
                _, id_map = _sync_reader_share(db, share, paper, document, copy_vectors=False)
            else:
                id_map = {}
            if not id_map:
                if document.parse_version:
                    id_map = _matching_block_ids(db, source, document)
                else:
                    id_map = _copy_parse(db, source, document)
                    db.flush()
                _sync_published_translations(db, share, paper, document, id_map, _published_translations(share, source))
            db.flush()
            indexed = _copy_shared_evidence(db, share, source, paper, document, id_map)
            if id_map and not indexed:
                job = service.enqueue_job(db, user_id, paper.id, "embed", idempotency_key=f"group-embed:{share.id}:{paper.id}")
        elif document.status == "uploaded":
            job = service.enqueue_job(db, user_id, paper.id, "parse")
        db.flush()
        return {**service.paper_dict(paper, document), "job": service.record_dict(job) if job else None}, True
    except BaseException:
        storage.discard_staged_pdf(stored)
        raise


def save_share(db, user_id: str, share_id: str, folder_id: str | None = None) -> tuple[dict, bool]:
    """Add a shared paper to the member's bookshelf: (paper dict with "job", already there).

    The reading entry becomes a personal paper that still points at the group's single stored PDF;
    stored objects are released only without any reference, so the group copy stays readable.
    """
    from open_webui.utils.library.workspace import ensure_library_folder, require_library_folder

    share, _ = _lock_share(db, user_id, share_id)
    existing = personal_copy(db, user_id, share.sha256)
    if existing is not None:
        target = service.require_document(db, existing)
        _sync_reader_share(db, share, existing, target)
        return {**service.paper_dict(existing, target), "job": None}, True
    folder = require_library_folder(db, user_id, folder_id) if folder_id else ensure_library_folder(db, user_id)
    result, _ = open_share(db, user_id, share_id)
    paper = db.get(LibraryPaper, result["id"])
    metadata = dict(paper.metadata_json or {})
    if not (metadata.pop("group_share_id", None) or metadata.pop("group_upload", None)):
        return result, True
    paper.metadata_json, paper.folder_id, paper.updated_at = metadata, folder.id, int(time.time())
    db.flush()
    return {**service.paper_dict(paper, service.require_document(db, paper)), "job": result["job"]}, False


def _copy_published_record(db, share, paper):
    """Read the publication snapshot without refreshing it from anyone's private library."""
    values = share.data or {}
    bib = share_bibliography(share)
    existing = paper.metadata_json or {}
    current_bib = existing.get("bib") or {}
    # Group tag edits are independent of the bibliography frozen by the guide.
    bib.pop("categories", None)
    if "categories" not in (current_bib.get("edited") or []):
        paper.tags = share_tags(share)[:100]
    if edited := current_bib.get("edited"):
        for field in edited:
            if field in current_bib:
                bib[field] = current_bib[field]
            else:
                bib.pop(field, None)
        bib.update({key: current_bib[key] for key in ("edited", "source", "updated_at") if key in current_bib})
    incoming = {"bib": normalize_type_and_month(bib)} if bib or "bib" in existing else {}
    if values.get("guide"):
        incoming["guide"] = _public_guide(values["guide"])
    if incoming:
        paper.metadata_json = {**existing, **incoming}
    service.refresh_search(paper)


def shares_for_paper(db, user_id: str, paper) -> list:
    """Active shares in the reader's groups for this paper: published from it, read through it, or the same PDF."""
    allowed = {group.id for group in research_groups(db, user_id)}
    share_id = (paper.metadata_json or {}).get("group_share_id")
    sha = db.query(LibraryDocument.sha256).filter_by(id=paper.document_id).scalar()
    rows = db.query(LibraryGroupShare).filter(LibraryGroupShare.revoked_at.is_(None),
        (LibraryGroupShare.paper_id == paper.id) | (LibraryGroupShare.id == share_id)
        | (LibraryGroupShare.sha256 == sha)).all()
    return [row for row in rows if row.group_id in allowed]


def comment_dict(db, row, *, names: dict) -> dict:
    return {"id": row.id, "share_id": row.share_id, "user_id": row.user_id, "user_name": names.get(row.user_id, ""),
            "parent_id": row.parent_id, "page_index": None if row.deleted_at else row.page_index,
            "anchor": None if row.deleted_at else row.anchor,
            "content": "" if row.deleted_at else row.content, "deleted": row.deleted_at is not None,
            "created_at": row.created_at, "updated_at": row.updated_at}


def list_comments(db, share_id: str) -> list[dict]:
    rows = db.query(LibraryGroupComment).filter_by(share_id=share_id).order_by(LibraryGroupComment.created_at).limit(1000).all()
    names = user_names(db, {row.user_id for row in rows}) if rows else {}
    return [comment_dict(db, row, names=names) for row in rows]


def add_comment(db, user_id: str, share_id: str, *, content: str, parent_id=None, page_index=None, anchor=None,
                mentions=()):
    share, role = require_share(db, user_id, share_id)
    parent = None
    if parent_id:
        parent = db.get(LibraryGroupComment, parent_id)
        if parent is None or parent.share_id != share.id:
            raise HTTPException(404, "Comment not found")
        parent_id = parent.parent_id or parent.id
    members = {row.user_id for row in db.query(GroupMember.user_id).filter_by(group_id=share.group_id)}
    mentions = set(mentions or ())
    if "all" in mentions and role != "manager":
        raise HTTPException(403, "Only group managers can mention everyone")
    if mentions - members - {"all"}:
        raise HTTPException(422, "Mention members of this group only")
    document = db.query(LibraryDocument.page_count).filter_by(id=share.document_id).first()
    if page_index is not None and document and document.page_count and page_index >= document.page_count:
        raise HTTPException(422, "Invalid page")
    now = int(time.time())
    row = LibraryGroupComment(id=str(uuid.uuid4()), share_id=share.id, group_id=share.group_id, user_id=user_id,
        parent_id=parent_id, page_index=page_index, anchor=anchor, content=content.strip(),
        created_at=now, updated_at=now)
    db.add(row)
    share.updated_at = now
    recipients = {target: "mention" for target in (members if "all" in mentions else mentions)}
    if parent is not None and parent.user_id in members and parent.user_id not in recipients:
        recipients[parent.user_id] = "reply"
    recipients.pop(user_id, None)
    for target, kind in recipients.items():
        db.add(LibraryGroupNotification(id=notification_id(), user_id=target, group_id=share.group_id, kind=kind,
            actor_id=user_id, share_id=share.id, comment_id=row.id, created_at=now))
    return row


def _request_refs(db, rows, shares) -> dict:
    """Request and reply ids referenced by request and join notifications: id -> (request, reply, title)."""
    refs, sources = {}, [(share.title, (share.data or {}).get("share_requests") or []) for share in shares.values()]
    for group_id in {row.group_id for row in rows if row.kind in (*REQUEST_KINDS, *JOIN_REQUEST_KINDS) and not row.share_id}:
        settings = group_settings(db, group_id, include_private=True)
        sources += [(None, settings.get("proposals") or []), ("", settings.get("join_requests") or [])]
    for title, items in sources:
        for item in items:
            label = item.get("term", "") if title is None else title
            refs[item["id"]] = (item, None, label)
            for reply in item.get("replies") or []:
                refs[reply["id"]] = (item, reply, label)
    return refs


def list_notifications(db, user_id: str, *, unread_only=False) -> list[dict]:
    allowed = {group.id: group.name for group in research_groups(db, user_id)}
    if not allowed:
        return []
    rows = db.query(LibraryGroupNotification).filter(LibraryGroupNotification.user_id == user_id,
        LibraryGroupNotification.group_id.in_(list(allowed)),
        LibraryGroupNotification.created_at >= int(time.time()) - 7 * 86400)
    rows = rows.order_by(LibraryGroupNotification.created_at.desc(), LibraryGroupNotification.id.desc()).limit(10).all()
    if unread_only:
        rows = [row for row in rows if row.read_at is None]
    actors = user_names(db, {row.actor_id for row in rows})
    share_ids = {row.share_id for row in rows if row.share_id}
    comment_ids = {row.comment_id for row in rows if row.comment_id and row.kind in ("mention", "reply")}
    shares = {row.id: row for row in db.query(LibraryGroupShare).filter(LibraryGroupShare.id.in_(share_ids))} if share_ids else {}
    comments = {row.id: row for row in db.query(LibraryGroupComment).filter(LibraryGroupComment.id.in_(comment_ids))} if comment_ids else {}
    request_rows = [row for row in rows if row.kind in (*REQUEST_KINDS, *JOIN_REQUEST_KINDS)]
    refs = _request_refs(db, request_rows, shares) if request_rows else {}
    result = []
    for row in rows:
        share, comment = shares.get(row.share_id), comments.get(row.comment_id)
        if row.share_id and share is None:
            continue
        item = {"id": row.id, "kind": row.kind, "group_id": row.group_id, "group_name": allowed[row.group_id],
                "actor_name": None if row.actor_id is None else actors.get(row.actor_id, ""), "share_id": row.share_id,
                "created_at": row.created_at, "read": row.read_at is not None, "page_index": None}
        if row.kind in (*REQUEST_KINDS, *JOIN_REQUEST_KINDS):
            request, reply, title = refs.get(row.comment_id, ({}, None, ""))
            pending = request.get("status") == "pending"
            item.update(title=title, excerpt=(reply or {}).get("text", "")[:200],
                        available=pending if row.kind in JOIN_REQUEST_KINDS else bool(request),
                        **({"outcome": "other" if row.kind == "request_replied" else request.get("status")}
                           if row.kind in REQUEST_KINDS else {}))
            result.append(item)
            continue
        available = row.kind == "proposal" or bool(share and share.revoked_at is None)
        item.update(title=share.title if share else "", available=available,
                    excerpt=share_summary(share)[:200] if available and row.kind in NEW_PAPER_KINDS
                    else "" if not available or comment is None or comment.deleted_at else comment.content[:200],
                    page_index=comment.page_index if available and comment and not comment.deleted_at else None)
        result.append(item)
    return result


def mark_notifications_read(db, user_id: str, ids=None):
    rows = db.query(LibraryGroupNotification).filter(LibraryGroupNotification.user_id == user_id,
                                                     LibraryGroupNotification.read_at.is_(None))
    if ids is not None:
        rows = rows.filter(LibraryGroupNotification.id.in_(ids))
    return rows.update({"read_at": int(time.time())}, synchronize_session=False)


def delete_comment(db, user_id: str, comment_id: str):
    row = db.get(LibraryGroupComment, comment_id)
    if row is None or row.deleted_at is not None:
        raise HTTPException(404, "Comment not found")
    _, role = require_share(db, user_id, row.share_id)
    if row.user_id != user_id and role != "manager":
        raise HTTPException(403, "Only the author or a group manager can delete this comment")
    row.deleted_at = row.updated_at = int(time.time())
    return row


MAX_GLOSSARIES = 20
MAX_GLOSSARY_TERMS = 300


def glossary_tables(data: dict) -> list[dict]:
    """The group's term tables; a group from before tables has its one glossary as the first table."""
    tables = data.get("glossaries")
    if tables is None:
        legacy, instructions = data.get("glossary") or {}, data.get("translation_instructions") or ""
        tables = [{"id": "default", "name": "", "instructions": instructions, "terms": legacy}] if legacy or instructions.strip() else []
    return [{"id": str(table["id"]), "name": str(table.get("name") or ""), "instructions": str(table.get("instructions") or ""),
             "terms": dict(table.get("terms") or {})} for table in tables]


def _merged_glossary(tables) -> tuple[dict, str]:
    """All tables apply: a term keeps the translation of the first table that lists it."""
    glossary = {}
    for table in tables:
        for term, translation in table["terms"].items():
            glossary.setdefault(term, translation)
    named = len(tables) > 1
    guidance = [f"{table['name']}: {table['instructions'].strip()}" if named and table["name"] else table["instructions"].strip()
                for table in tables if table["instructions"].strip()]
    return glossary, "\n\n".join(guidance)


def group_settings(db, group_id: str, *, include_private: bool = False) -> dict:
    record = db.get(LibraryGroupSetting, group_id)
    data = {"categories": [], "affiliation_keywords": [], "guide_vocabulary": [], **((record.data or {}) if record else {})}
    data["glossaries"] = glossary_tables(data)
    data["glossary"], data["translation_instructions"] = _merged_glossary(data["glossaries"])
    data.pop("analyses", None)
    data.pop(WRITING_DICTIONARY_KEY, None)
    if not include_private:
        for key in PRIVATE_SETTINGS:
            data.pop(key, None)
    return data


def save_group_settings(db, group_id: str, user_id: str, changes: dict) -> dict:
    _lock_group(db, group_id)
    record = db.get(LibraryGroupSetting, group_id)
    if record is None:
        record = LibraryGroupSetting(group_id=group_id, data={})
        db.add(record)
    changes = dict(changes)
    base_vocabulary = changes.pop("guide_vocabulary_base", None)
    if "guide_vocabulary" in changes:
        from open_webui.utils.library.guide import category_vocabulary

        vocabulary = changes["guide_vocabulary"]
        cleaned = category_vocabulary(vocabulary)
        if not isinstance(vocabulary, list) or any(
                not isinstance(value, str) or value.strip() not in cleaned for value in vocabulary):
            raise HTTPException(422, "Use short Chinese labels of 2–8 characters")
        if base_vocabulary is not None:
            # A guide may have added a direction while the PI was editing the vocabulary.
            original = set(category_vocabulary(base_vocabulary))
            current = set((record.data or {}).get("guide_vocabulary", []))
            cleaned = sorted((current - (original - set(cleaned))) | (set(cleaned) - original))
        changes["guide_vocabulary"] = cleaned
    if "glossaries" not in changes and ("glossary" in changes or "translation_instructions" in changes):
        # The single-glossary form edits the first table.
        tables = glossary_tables(record.data or {}) or [{"id": "default", "name": "", "instructions": "", "terms": {}}]
        if "glossary" in changes:
            tables[0]["terms"] = changes["glossary"]
        if "translation_instructions" in changes:
            tables[0]["instructions"] = changes["translation_instructions"]
        changes["glossaries"] = tables
    if "glossaries" in changes:
        if len(changes["glossaries"]) > MAX_GLOSSARIES:
            raise HTTPException(422, "A research group keeps up to 20 term tables")
        changes["glossaries"] = [{**table, "id": table.get("id") or str(uuid.uuid4())} for table in changes["glossaries"]]
    changes.pop("glossary", None)
    changes.pop("translation_instructions", None)
    stored = {key: value for key, value in (record.data or {}).items() if key not in ("glossary", "translation_instructions")}
    record.data = {**stored, **changes}
    record.updated_at, record.updated_by = int(time.time()), user_id
    # A batch can append another member's log before the transaction commits.
    # Make the new settings row visible to db.get() with production autoflush disabled.
    if record in db.new:
        db.flush([record])
    return group_settings(db, group_id)


def effective_translation(db, user_id: str, paper_id: str | None = None, *, tables_off=None,
                          personal_glossary: bool | None = None, group_id: str | None = None) -> dict:
    """A shared paper uses its own group's terms; personal terms always take priority.

    For personal papers, conflicting translations from different groups are not
    resolved by whichever group happens to sort last. Only agreed terms apply.
    One run may choose its own tables (`tables_off`) and whether to use the personal glossary; otherwise
    the saved choices apply. `group_id` limits the group terms to one group (a direct upload to it).
    """
    settings = service.settings_dict(db, user_id)
    glossary, guidance, sources, conflicts = {}, [], [], set()
    selected = research_groups(db, user_id)
    if paper_id:
        paper = service.require_paper(db, user_id, paper_id)
        share_id = (paper.metadata_json or {}).get("group_share_id")
        if share_id:
            share, _ = require_share(db, user_id, share_id)
            selected = [group for group in selected if group.id == share.group_id]
    if group_id:
        selected = [group for group in selected if group.id == group_id]
    off = set((settings.get("glossary_tables_off") or []) if tables_off is None else tables_off)
    use_personal = settings.get("personal_glossary", True) if personal_glossary is None else personal_glossary
    personal = (settings.get("glossary") or {}) if use_personal else {}
    for group in selected:
        tables = group_settings(db, group.id)["glossaries"]
        chosen = [table for table in tables if f"{group.id}:{table['id']}" not in off]
        group_glossary, group_guidance = _merged_glossary(chosen)
        values = {"glossary": group_glossary, "translation_instructions": group_guidance}
        if tables:
            sources.append({"group_id": group.id, "name": group.name, "glossary": group_glossary,
                            "translation_instructions": group_guidance,
                            "tables": [{**table, "enabled": table in chosen} for table in tables]})
        for term, translation in values["glossary"].items():
            if term in glossary and glossary[term] != translation:
                conflicts.add(term)
            else:
                glossary[term] = translation
        if values["translation_instructions"].strip():
            guidance.append(values["translation_instructions"].strip())
    for term in conflicts:
        glossary.pop(term, None)
    # Personal terms come first so the 600-term cap only drops group terms.
    glossary = {**personal, **{term: value for term, value in glossary.items() if term not in personal}}
    if str(settings.get("translation_instructions") or "").strip():
        guidance.append(settings["translation_instructions"].strip())
    return {"glossary": dict(list(glossary.items())[:600]), "instructions": "\n\n".join(guidance)[:8000],
            "groups": sources, "conflicts": sorted(conflicts - set(personal))}


def proposals(db, group_id: str, *, status: str | None = "pending") -> list[dict]:
    items = list(group_settings(db, group_id, include_private=True).get("proposals") or [])
    if status:
        items = [item for item in items if item.get("status") == status]
    return _public_proposals(db, items)


def _public_proposals(db, items) -> list[dict]:
    names = _request_names(db, items)
    return [{**item, "user_name": names.get(item["user_id"], ""), "decided_by_name": names.get(item.get("decided_by"), ""),
             "replies": _public_replies(item, names)}
            for item in sorted(items, key=lambda item: -item["created_at"])]


def _proposal_table(tables, table_id):
    if table_id is None:
        return tables[0] if tables else None
    table = next((table for table in tables if table["id"] == table_id), None)
    if table is None:
        raise HTTPException(409, "This term table was deleted")
    return table


def propose_term(db, user_id: str, group_id: str, *, term: str, translation: str, note: str = "",
                 table_id: str | None = None) -> dict:
    """A member suggests adding, changing (translation) or removing (empty translation) a term in one table."""
    _lock_group(db, group_id)
    require_member(db, user_id, group_id)
    term, translation = term.strip(), translation.strip()
    if not term or len(term) > 200 or len(translation) > 500 or len(note) > 1000:
        raise HTTPException(422, "Invalid term")
    current = group_settings(db, group_id, include_private=True)
    table = _proposal_table(current["glossaries"], table_id)
    terms = table["terms"] if table else {}
    if not translation and term not in terms:
        raise HTTPException(422, "This term is not in the group glossary")
    if terms.get(term) == translation:
        raise HTTPException(409, "The group glossary already uses this translation")
    pending = [item for item in current.get("proposals") or [] if item.get("status") == "pending"]
    if any(item.get("term") == term and item.get("translation") == translation
           and item.get("table_id") == (table and table["id"]) for item in pending):
        raise HTTPException(409, "This term change is already waiting for review")
    if len(pending) >= MAX_PROPOSALS:
        raise HTTPException(409, "Too many term suggestions are waiting for review")
    now = int(time.time())
    item = {"id": str(uuid.uuid4()), "user_id": user_id, "term": term, "translation": translation,
            "previous": terms.get(term), "note": note.strip(), "status": "pending", "created_at": now,
            "table_id": table["id"] if table else None, "table_name": table["name"] if table else ""}
    kept = [entry for entry in current.get("proposals") or [] if entry.get("status") == "pending"
            or entry.get("decided_at", 0) > now - 90 * 86400][-300:]
    save_group_settings(db, group_id, user_id, {"proposals": [*kept, item]})
    for manager in manager_ids(db, group_id) - {user_id}:
        db.add(LibraryGroupNotification(id=notification_id(), user_id=manager, group_id=group_id, kind="proposal",
                                        actor_id=user_id, share_id=None, comment_id=None, created_at=now))
    return item


def decide_proposal(db, user_id: str, group_id: str, proposal_id: str, outcome: str, reply: str = "") -> dict:
    _lock_group(db, group_id)
    require_manager(db, user_id, group_id)
    current = group_settings(db, group_id, include_private=True)
    items = [dict(entry) for entry in current.get("proposals") or []]
    item = next((entry for entry in items if entry["id"] == proposal_id), None)
    if item is None or item.get("status") != "pending":
        raise HTTPException(404, "Term suggestion not found")
    tables = current["glossaries"]
    if outcome == "approve":
        try:
            require_member(db, item["user_id"], group_id)
        except HTTPException as error:
            raise HTTPException(409, "The member who suggested this term is no longer in the group") from error
        table = _proposal_table(tables, item.get("table_id"))
        if table is None:
            table = {"id": "default", "name": "", "instructions": "", "terms": {}}
            tables.append(table)
        glossary = table["terms"]
        if glossary.get(item["term"]) != item.get("previous"):
            raise HTTPException(409, "This term changed after the suggestion. Review the current translation first.")
        if item["translation"]:
            if item["term"] not in glossary and len(glossary) >= MAX_GLOSSARY_TERMS:
                raise HTTPException(409, "The group glossary is full")
            glossary[item["term"]] = item["translation"]
        else:
            glossary.pop(item["term"], None)
    if outcome != "other":
        item.update(status="approved" if outcome == "approve" else "rejected", decided_by=user_id, decided_at=int(time.time()))
    answer_request(db, group_id, user_id, item, outcome, reply)
    save_group_settings(db, group_id, user_id, {"glossaries": tables, "proposals": items})
    return _public_proposals(db, [item])[0]


MAX_CUSTOM_DAYS = 366
BEIJING = ZoneInfo("Asia/Shanghai")


def _beijing_day(stamp):
    return datetime.fromtimestamp(stamp, BEIJING).date()


def _day_start(day) -> int:
    return int(datetime(day.year, day.month, day.day, tzinfo=BEIJING).timestamp())


def parse_stats_weeks(today, start_week, end_week):
    try:
        start, end = (date.fromisoformat(value + "-1") for value in (start_week, end_week))
    except (TypeError, ValueError):
        raise HTTPException(422, "Choose a valid week range") from None
    if end > today:
        raise HTTPException(422, "Choose a valid week range")
    return start, end


def stats_window(today, period: str, start=None, end=None, first_share=None):
    """The selected [start, end) window of Beijing days; a custom window includes both dates."""
    monday = today - timedelta(days=today.weekday())
    if period == "custom_weeks":
        if not start or not end or end < start:
            raise HTTPException(422, "Choose a valid week range")
        return start, end + timedelta(weeks=1)
    if period == "all":
        first = first_share or today
        return first - timedelta(days=first.weekday()), monday + timedelta(weeks=1)
    if period == "last_week":
        return monday - timedelta(weeks=1), monday
    if period in ("1w", "2w", "4w"):
        return monday - timedelta(weeks=int(period[0]) - 1), monday + timedelta(weeks=1)
    if period == "custom":
        if start is None or end is None or end < start or (end - start).days >= MAX_CUSTOM_DAYS:
            raise HTTPException(422, "Choose a date range of up to 366 days")
        return start, end + timedelta(days=1)
    if period == "last_month":
        end = today.replace(day=1)
        return (end - timedelta(days=1)).replace(day=1), end
    days = int(period.removesuffix("d"))
    return today - timedelta(days=days - 1), today + timedelta(days=1)


def _normalized(value) -> str:
    return " ".join(value.split()).casefold() if isinstance(value, str) else ""


def _share_topics(share) -> dict:
    """Normalized topic -> (label, translation): bibliography keywords (English first, with the Chinese
    counterpart when the two lists pair up) plus the share's tags; each topic counts once per share."""
    bib = (share.data or {}).get("bib") or {}
    fields = metadata.keyword_fields(bib)
    english, chinese = fields.get("keywords_en") or [], fields.get("keywords_zh") or []
    # Only the explicit bilingual lists are written as translations of each other.
    paired = "keywords_en" in bib and "keywords_zh" in bib and len(english) == len(chinese)
    topics = {}
    for index, term in enumerate(english or chinese):
        topics.setdefault(_normalized(term), (term, chinese[index] if paired else ""))
    translations = {_normalized(translation) for _, translation in topics.values() if translation}
    for tag in share_tags(share):
        if _normalized(tag) not in translations:
            topics.setdefault(_normalized(tag), (tag, ""))
    topics.pop("", None)
    return topics


def _share_themes(bib, tags, vocabulary, aliases) -> set[str]:
    """Prefer the guide's categories. For older papers, recover Chinese topics from saved fields."""
    from open_webui.utils.library.guide import category_vocabulary

    def resolve(terms):
        if not vocabulary:
            return set(category_vocabulary(terms))
        found = set()
        for term in terms:
            key = _normalized(term)
            if key in vocabulary:
                found.add(key)
            elif len(matches := aliases.get(key, ())) == 1:
                found.update(matches)
        return found

    categories = bib.get("categories")
    if isinstance(categories, list) and (directions := resolve(categories)):
        return directions
    keywords = metadata.keyword_fields(bib)
    matched = resolve([*tags, *keywords.get("keywords_zh", []), *keywords.get("keywords_en", [])])
    return matched or set((keywords.get("keywords_zh") or [])[:3])


def _topic_index(rows):
    """Resolve paper keywords against bilingual pairs and singular forms attested in this collection."""
    raw = {row.id: _share_topics(row) for row in rows}
    spelling = {}
    for topics in raw.values():
        for key, (label, _) in topics.items():
            spelling.setdefault(key, label)
    aliases = {}
    for key in spelling:
        if not key.isascii() or not key.endswith("s") or key.endswith(("ss", "us", "is")):
            continue
        candidates = [key[:-1]]
        if key.endswith(("ches", "shes", "sses", "xes", "zes")):
            candidates.append(key[:-2])
        if key.endswith("ies"):
            candidates.append(key[:-3] + "y")
        found = [name for name in candidates if name in spelling]
        if len(found) == 1:
            aliases[key] = found[0]
    translations, sources = {}, {}
    for topics in raw.values():
        for key, (_, zh) in topics.items():
            if zh:
                name = aliases.get(key, key)
                translations.setdefault(name, Counter())[zh] += 1
                sources.setdefault(_normalized(zh), set()).add(name)
    for key, names in sources.items():
        # An author-supplied bilingual pair also connects alternative English names
        # when every occurrence of each name supports this translation.
        if len(names) == 1 or all(len(translations[name]) == 1 for name in names):
            primary = min(names, key=lambda name: (-sum(translations[name].values()), name))
            aliases[key] = primary
            aliases.update((name, primary) for name in names if name != primary)
    for key, target in list(aliases.items()):
        aliases[key] = aliases.get(target, target)
    keys = {row_id: {aliases.get(key, key) for key in topics} for row_id, topics in raw.items()}
    labels = {key: (label, translations[key].most_common(1)[0][0] if key in translations else "")
              for key, label in spelling.items()}
    return keys, labels


def _share_year(bib: dict):
    year = str(bib.get("year") or "")[:4]
    return int(year) if year.isdigit() and 1800 < int(year) < 2200 else None


SHARE_TYPES = ("journalArticle", "conferencePaper", "preprint", "other")
YEAR_SPAN = 10


def _share_type(bib: dict) -> str:
    kind = normalize_item_type(bib.get("item_type"))
    return kind if kind in SHARE_TYPES else "other"


def _ratio(count, total) -> float:
    return round(count / total, 4) if total else 0.0


def _year_bucket(year, this_year):
    return "earlier" if year <= this_year - YEAR_SPAN else str(year)


def _year_rows(pairs, this_year: int, keys=("count",)) -> list[dict]:
    """Publication-year histogram: every year of the last decade from the first one with papers, gaps
    shown as zero, and anything older folded into one leading "earlier" bucket."""
    rows = {}
    for year, key in pairs:
        rows.setdefault(_year_bucket(year, this_year), Counter())[key] += 1
    recent = [int(label) for label in rows if label != "earlier"]
    labels = [*(["earlier"] if "earlier" in rows else []),
              *(str(year) for year in range(min(recent, default=0), max(recent, default=-1) + 1))]
    return [{"label": label, **{key: rows.get(label, Counter())[key] for key in keys}} for label in labels]


def _ranked(counter: Counter, labels: dict, total: int, limit: int, short_names=None) -> list[dict]:
    return [{"name": labels[key], "count": count, "share": _ratio(count, total),
             **({"short_name": short} if (short := (short_names or {}).get(key)) else {})} for key, count in sorted(
        counter.items(), key=lambda pair: (-pair[1], labels[pair[0]].casefold()))[:limit]]


def _type_split(counter: Counter, total: int) -> list[dict]:
    return [{"type": kind, "count": counter[kind], "share": _ratio(counter[kind], total)} for kind in SHARE_TYPES]


def _date_range(window) -> dict:
    start, end = window
    return {"start_date": start.isoformat(), "end_date": (end - timedelta(days=1)).isoformat(), "days": (end - start).days}


def group_stats(db, group_id: str, period: str = "1w", start=None, end=None, start_week=None, end_week=None,
                *, article_type=None) -> dict:
    """What was shared in one window of Beijing calendar days, read from the shares only.

    A "share" value is a fraction of the papers shared in the window.
    """
    now = int(time.time())
    today = _beijing_day(now)
    rows = db.query(LibraryGroupShare).filter(
        LibraryGroupShare.group_id == group_id, LibraryGroupShare.revoked_at.is_(None), in_collection("shared"),
        LibraryGroupShare.created_at <= now).order_by(LibraryGroupShare.created_at.desc()).all()
    if period == "custom_weeks":
        start, end = parse_stats_weeks(today, start_week, end_week)
    window = stats_window(today, period, start, end, _beijing_day(rows[-1].created_at) if rows else today)
    if article_type:
        rows = [share for share in rows if ((share.data or {}).get("bib") or {}).get("article_type") == article_type]
    weekly = period in ("2w", "4w", "all", "custom_weeks")
    step = 7 if weekly else 1
    visible_end = min(window[1], today + timedelta(days=1))
    span = (visible_end - window[0]).days
    last_day = visible_end - timedelta(days=1)
    months = (last_day.year - window[0].year) * 12 + last_day.month - window[0].month + 1
    granularity = "day" if span <= 14 else "week" if span <= 90 else "month" if months <= 36 else "year"
    trend_counts = Counter()
    counts = {window[0] + timedelta(days=offset): 0
              for offset in range(0, span, step)}
    sharers = Counter()
    topics, venue_labels, venue_short_names = Counter(), {}, {}
    topics_by_share, topic_labels = _topic_index(rows)
    paper_topics = []
    types, journals, conferences, years, shares = Counter(), Counter(), Counter(), [], 0
    for share in rows:
        shared_topics = topics_by_share[share.id]
        day = _beijing_day(share.created_at)
        if not window[0] <= day < window[1]:
            continue
        shares += 1
        sharers[share.user_id or (share.data or {}).get("sharer_name")] += 1
        bucket = day - timedelta(days=day.weekday()) if weekly else day
        counts[bucket] += 1
        trend_bucket = (day if granularity == "day" else day - timedelta(days=day.weekday()) if granularity == "week"
                        else day.replace(day=1) if granularity == "month" else day.replace(month=1, day=1))
        trend_counts[trend_bucket] += 1
        topics.update(shared_topics)
        paper_topics.append(shared_topics)
        bib = (share.data or {}).get("bib") or {}
        venue, short = venue_names(bib)
        year, kind = _share_year(bib), _share_type(bib)
        types[kind] += 1
        if venue and kind in ("journalArticle", "conferencePaper"):
            key = _normalized(venue)
            venue_labels.setdefault(key, venue)
            if short:
                venue_short_names.setdefault(key, short)
            (journals if kind == "journalArticle" else conferences)[key] += 1
        if year:
            years.append((year, "count"))

    from itertools import combinations

    shown = sorted(topics, key=lambda key: (-topics[key], key))[:15]
    visible = set(shown)
    pairs = Counter(pair for keys in paper_topics for pair in combinations(sorted(visible.intersection(keys)), 2))
    names = {share.user_id or share.data["sharer_name"]: share.data["sharer_name"]
             for share in rows if (share.data or {}).get("sharer_name")}
    names.update(user_names(db, {share.user_id for share in rows}))
    sharing_members = _ranked(sharers, {uid: names.get(uid, "") for uid in sharers}, shares, len(sharers))
    for index, member in enumerate(sharing_members):
        previous = sharing_members[index - 1] if index else None
        member["rank"] = previous["rank"] if previous and previous["count"] == member["count"] else index + 1
    first = window[0]
    cursor = (first if granularity == "day" else first - timedelta(days=first.weekday()) if granularity == "week"
              else first.replace(day=1) if granularity == "month" else first.replace(month=1, day=1))
    trend = []
    while cursor < visible_end:
        if granularity in {"day", "week"}:
            following = cursor + timedelta(days=1 if granularity == "day" else 7)
        elif granularity == "month":
            following = date(cursor.year + (cursor.month == 12), cursor.month % 12 + 1, 1)
        else:
            following = date(cursor.year + 1, 1, 1)
        trend.append({"start": max(cursor, first).isoformat(),
                      "end": (min(following, visible_end) - timedelta(days=1)).isoformat(),
                      "shares": trend_counts[cursor]})
        cursor = following
    return {
        "period": period, "range": _date_range(window), "shares": shares, "sharers": len(sharers),
        "sharing_members": sharing_members,
        "daily": [] if weekly else [{"date": day.isoformat(), "shares": count} for day, count in counts.items()],
        "weekly": [{"start": day.isoformat(), "end": (day + timedelta(days=6)).isoformat(), "shares": count}
                   for day, count in counts.items()] if weekly else [],
        "trend": {"granularity": granularity, "items": trend},
        "types": _type_split(types, shares),
        "journals": _ranked(journals, venue_labels, shares, 10, venue_short_names),
        "conferences": _ranked(conferences, venue_labels, shares, 10, venue_short_names),
        "years": [{**row, "share": _ratio(row["count"], shares)} for row in _year_rows(years, today.year)],
        "keywords": [{"name": topic_labels[key][0], "translation": topic_labels[key][1], "count": topics[key]} for key in shown],
        "keyword_edges": [{"source": topic_labels[a][0], "target": topic_labels[b][0], "count": count}
                          for (a, b), count in pairs.most_common()],
    }


def _output_period(share):
    data = share.data or {}
    return _publication_period(data.get("bib") or {}, data.get("published"))


_INSTITUTION = re.compile(r"\b(?:universit(?:y|ies)|hospital|college|academy|institute)\b|大学|大學|医院|醫院|研究院|研究所|学院|學院", re.I)
_INSTITUTION_UNIT = re.compile(r"\b(?:department|dept|laborator(?:y|ies)|faculty of|school of|college of|"
                               r"joint graduate school|cent(?:er|re) for|research cent(?:er|re))\b|"
                               r"实验室|實驗室|研究中心", re.I)
_HOSPITAL_PARENT = re.compile(r"\bhospital of (.+? university(?: of .+)?)$", re.I)


def affiliation_institutions(bib: dict):
    """Return author affiliations and their paper-local parent names and aliases."""
    authors = bib.get("authors") or []
    numbered, marked, directory = {}, {}, {}
    for item in bib.get("affiliations") or []:
        if not isinstance(item, dict) or not isinstance(item.get("name"), str) or not (name := " ".join(item["name"].split())):
            continue
        quotations = directory.setdefault(name, [])
        quotations.extend(unescape(evidence["text"]) for evidence in item.get("evidence") or []
                          if isinstance(evidence, dict) and evidence.get("role") in (None, "affiliation")
                          and isinstance(evidence.get("text"), str))
        if identity := item.get("id"):
            numbered[identity] = name
        for marker in item.get("markers") or []:
            marked.setdefault(marker, set()).add(name)

    by_author = []
    for author in authors:
        if not isinstance(author, dict):
            by_author.append([])
            continue
        linked = [numbered[identity] for identity in author.get("affiliation_ids") or [] if identity in numbered]
        if not linked:
            linked = [next(iter(names)) for marker in author.get("markers") or [] if len(names := marked.get(marker, ())) == 1]
        by_author.append(list(dict.fromkeys([*linked, *author_affiliations(author, bib)])))
    parsed = {}
    registered = {}
    byline_names = dict.fromkeys(name for affiliations in by_author for name in affiliations)
    for raw in dict.fromkeys((*byline_names, *directory)):
        name = unescape(raw)
        parts = [part.strip() for part in re.split(r"[,;，；]", name)]
        # The parent institution follows its units in the publisher's address.
        label = next((part for part in reversed(parts) if _INSTITUTION.search(part)
                      and not _INSTITUTION_UNIT.search(part)), "")
        if label:
            label = re.sub(r"\s*\([^()]+\)$", "", label)
            if parent := _HOSPITAL_PARENT.search(label):
                label = parent[1]
            elif len(_INSTITUTION.findall(label)) > 1:
                label = ""
        parsed[raw] = (name, label)
        locality = affiliation_evidence_locations(name, directory.get(raw, ()))
        if match := registered_institution(name, tuple(parts), label, locality):
            registered[raw] = match

    labels = {institution_key(label): label for _, label in parsed.values() if label}
    registered_by_label = {}
    for raw, match in registered.items():
        if label := parsed[raw][1]:
            registered_by_label.setdefault(institution_key(label), set()).add(match)
    aliases = {}
    for key in labels:
        initials = "".join(word[0] for word in key.split() if word not in {"of", "and", "the", "for"})
        if len(initials) >= 2:
            aliases.setdefault(initials, set()).add(key)

    def institution(raw):
        name, label = parsed[raw]
        key = institution_key(label or name)
        abbreviation_keys = set()
        for abbreviation in re.findall(r"\b[A-Z]{2,}\b", normalize("NFKC", name)):
            if len(keys := aliases.get(abbreviation.casefold(), ())) == 1:
                abbreviation_keys.update(keys)
        if len(abbreviation_keys) == 1 and (not label or _INSTITUTION.search(label).group().casefold() == "institute"):
            key, = abbreviation_keys
            return key, labels[key]
        if key in labels:
            return key, labels[key]
        # Some publisher text omits the address punctuation but also supplies a short affiliation.
        matches = abbreviation_keys | {candidate for candidate in labels if f" {candidate} " in f" {key} "}
        if len(matches) == 1:
            key, = matches
            return key, labels[key]
        return key, name

    resolved = {}
    for raw in parsed:
        if raw in registered and not (len(raw) <= 6 and raw.isascii() and raw.isalpha()
                                      and registered[raw][0].startswith("ambiguous:")):
            key, label, variants = registered[raw]
        else:
            key, label = institution(raw)
            variants = ()
            if len(matches := registered_by_label.get(key, ())) == 1:
                resolved_key, resolved_label, names = next(iter(matches))
                if not resolved_key.startswith("ambiguous:"):
                    key, label, variants = resolved_key, resolved_label, names
        resolved[raw] = (key, label, (*variants, parsed[raw][0]))

    def identities_by_name(names):
        identities = {}
        for raw in names:
            key, label, variants = resolved[raw]
            if key.startswith("https://ror.org/"):
                aliases = {institution_key(name) for name in (label, *variants)}
                address_parts = re.split(r"[,;，；]", parsed[raw][0])
                for end in range(1, len(address_parts)):
                    prefix = institution_key(" ".join(address_parts[:end]))
                    if any(prefix.endswith(" " + alias) for alias in aliases if " " in alias):
                        identities.setdefault(prefix, {})[key] = raw
                for name in aliases:
                    identities.setdefault(name, {})[key] = raw
        return identities

    directory_matches = identities_by_name(directory)
    published_matches = identities_by_name(resolved)
    directory_prefixes = [(institution_key(raw), raw, resolved[raw][0]) for raw in directory
                          if resolved[raw][0].startswith("https://ror.org/")]
    # An unpunctuated address can match an exact published affiliation followed by its locality.
    address_matches = {}
    for raw in byline_names:
        if resolved[raw][0].startswith("ambiguous:"):
            name = institution_key(raw)
            address_matches[raw] = [(target, key, name[len(prefix):]) for prefix, target, key in directory_prefixes
                                    if name.startswith(prefix + " ")]
    localities = {key: institution_key(name) for key, name in institution_localities(
        key for matches in address_matches.values() for _, key, _ in matches).items()}
    for author_index, affiliations in enumerate(by_author):
        own_matches = identities_by_name(affiliations)
        for index, raw in enumerate(affiliations):
            if not resolved[raw][0].startswith("ambiguous:"):
                continue
            name = institution_key(raw)
            matches = own_matches.get(name, {})
            parent = institution_key(parsed[raw][1])
            if parent and parent != name and len(own_matches.get(parent, ())) > 1:
                continue
            # An unlinked directory entry can supply a location only when the publication has one matching identity.
            if (not matches and len(published_matches.get(name, ())) == 1
                    and len(published_matches.get(parent, ())) <= 1):
                matches = directory_matches.get(name, {})
            if not matches:
                matches = {key: target for target, key, remainder in address_matches[raw]
                           if (locality := localities.get(key)) and f" {locality} " in f"{remainder} "}
            if len(matches) == 1:
                target = next(iter(matches.values()))
                key, label, variants = resolved[target]
                resolved[target] = (key, label, tuple(dict.fromkeys((*variants, parsed[raw][0]))))
                affiliations[index] = target
        by_author[author_index] = list(dict.fromkeys(affiliations))
    active = {raw for affiliations in by_author for raw in affiliations}
    return by_author, {raw: item for raw, item in resolved.items() if raw in active}


def _output_institutions(bib: dict, members: list[dict], _terms: list[str], *, roster_names=(), affiliations=None) -> dict[str, str]:
    """Count collaborators once per paper, excluding each group lead author's primary institution."""
    by_author, resolved = affiliations if affiliations is not None else affiliation_institutions(bib)
    marks = author_marks(bib)
    if members:
        member_keys = {(index, _normalized(member.get("name"))) for member in members
                       if type(index := member.get("index")) is int}
    else:
        # Older output records may have no saved author selection. Both sides of a name match must be unique.
        roster_counts = Counter(_normalized(name) for name in roster_names)
        byline_counts = Counter(_normalized(mark["name"]) for mark in marks)
        member_keys = {(mark["index"], name) for mark in marks if (name := _normalized(mark["name"]))
                       and roster_counts[name] == byline_counts[name] == 1}
    home = set()
    for mark in marks:
        index, name = mark["index"], _normalized(mark["name"])
        if ((index, name) in member_keys and by_author[index]
                and (mark["first"] or mark["co_first"] or mark["corresponding"])):
            key = resolved[by_author[index][0]][0]
            if not key.startswith("ambiguous:"):
                home.add(key)
    return {key: label for key, label, _ in resolved.values() if key and key not in home}


def _output_coverage(db, shares):
    from open_webui.utils.library.translation_source import TRANSLATION_WHITESPACE, same_language

    snapshot = LibraryGroupShare.published["published_parse"]
    parser = func.coalesce(snapshot["parse_version"].as_string(), LibraryGroupShare.data["parse_version"].as_string())
    status = snapshot["status"].as_string()
    share_ids = [share.id for share in shares]
    revisions = {share_id: (parse, state) for share_id, parse, state in db.query(LibraryGroupShare.id, parser, status)
                 .filter(LibraryGroupShare.id.in_(share_ids))} if share_ids else {}
    candidates, guided = {}, set()
    for share in shares:
        data = share.data or {}
        parse, parse_status = revisions[share.id]
        if not parse:
            continue
        version = f"{share.sha256}:{parse}"
        guide = _public_guide(data.get("guide"))
        if processing_state({"source_version": version, **guide}, None, version) == "done":
            guided.add(share.id)
        recognition = (guide.get("pipeline") or {}).get("recognition") or {}
        if (parse_status in {None, "ready"}
                and not (recognition.get("source_version") == version and recognition.get("status") != "ready")):
            candidates[share.id] = (share.document_id, parse)

    translated, not_required = set(), set()
    if candidates:
        totals = {}
        block_language = LibraryBlock.meta["language"].as_string()
        for doc, parse, language, total in db.query(
            LibraryBlock.document_id, LibraryBlock.parse_version, block_language, func.count(LibraryBlock.id)).filter(
                tuple_(LibraryBlock.document_id, LibraryBlock.parse_version).in_(set(candidates.values())),
                LibraryBlock.kind.notin_(("reference", "formula"))).group_by(
                    LibraryBlock.document_id, LibraryBlock.parse_version, block_language):
            totals.setdefault((doc, parse), {})[language] = total
        sources = {share.id: ((share.data or {}).get("bib") or {}).get("language") for share in shares}
        for share in shares:
            if share.id not in candidates:
                continue
            languages = totals.get(candidates[share.id], {})
            target = ((share.data or {}).get("guide") or {}).get("target_language") or "zh-CN"
            if languages and all(same_language(language or sources[share.id], target) for language in languages):
                not_required.add(share.id)
        publications = db.query(LibraryGroupShare.id, LibraryGroupShare.document_id, LibraryGroupShare.published,
            parser.label("parse_version"), (LibraryGroupShare.sha256 + ":" + parser).label("source_version")).filter(
                LibraryGroupShare.id.in_(candidates)).cte().prefix_with("MATERIALIZED", dialect="postgresql")
        items = published_artifact_values(db, publications.c.published)
        item = items.c.value
        trans = item["data"]
        source_text = func.coalesce(trans["source_block_text"].as_string(), trans["source"].as_string())
        # Resolve each frozen revision once before expanding its translations.
        saved = db.query(publications.c.id.label("share_id"), publications.c.document_id, publications.c.parse_version,
            trans["block_id"].as_string().label("block_id"), trans["target_language"].as_string().label("language"),
            source_text.label("source_text")).join(items, true()).filter(item["kind"].as_string() == "translation",
                item["source_version"].as_string() == publications.c.source_version,
                trans["target_language"].as_string() != "", trans["translation_stale"].as_boolean().is_not(True),
                func.length(func.trim(trans["translation"].as_string(), TRANSLATION_WHITESPACE)) > 0
            ).cte().prefix_with("MATERIALIZED", dialect="postgresql")
        counts = db.query(saved.c.share_id, saved.c.language, block_language,
                         func.count(func.distinct(LibraryBlock.id))).join(
            LibraryBlock, LibraryBlock.id == saved.c.block_id).filter(LibraryBlock.document_id == saved.c.document_id,
                LibraryBlock.parse_version == saved.c.parse_version, LibraryBlock.kind.notin_(("reference", "formula")),
                LibraryBlock.text == saved.c.source_text).group_by(saved.c.share_id, saved.c.language, block_language)
        completed = Counter()
        enabled = {share.id for share in shares if (share.data or {}).get("include_translations")}
        for share_id, language, source, count in counts:
            if not same_language(source or sources[share_id], language):
                completed[share_id, language] += count
        for (share_id, language), count in completed.items():
            total = sum(n for source, n in totals.get(candidates[share_id], {}).items()
                        if not same_language(source or sources[share_id], language))
            if share_id in enabled and total and count == total and share_id not in not_required:
                translated.add(share_id)
    if translated:
        # Verified repairs update the frozen recognition metadata and its translations together.
        if db.get_bind().dialect.name == "sqlite":
            pages = func.json_each(LibraryGroupShare.published, "$.published_parse.meta.pages").table_valued(column("value", JSON))
            unresolved = db.query(LibraryGroupShare.id).join(pages, true()).filter(
                func.json_array_length(pages.c.value, "$.guide.quality.citation_issues") > 0)
        else:
            unresolved = db.query(LibraryGroupShare.id).filter(func.jsonb_path_exists(
                snapshot, "$.meta.pages[*].guide.quality.citation_issues[*]"))
        translated.difference_update(share_id for share_id, in unresolved.filter(LibraryGroupShare.id.in_(translated)))
    readable = translated | not_required
    return {"translated": len(translated), "not_required": len(not_required), "guided": len(guided),
            "both": len(readable & guided), "translated_only": len(readable - guided),
            "guided_only": len(guided - readable), "neither": len(shares) - len(readable | guided)}


def output_stats(db, group_id: str, year: int | None = None, *, role: str | None = None,
                 position: str | list[str] | None = None, page: int = 1, article_type=None) -> dict:
    """The group's own papers (本组成果), all time or one publication year.

    Collaborating institutions are counted once per paper using its member affiliations;
    coverage counts the papers published with a translation or an AI guide.
    """
    rows = db.query(LibraryGroupShare).filter(LibraryGroupShare.group_id == group_id,
        LibraryGroupShare.revoked_at.is_(None), in_collection("output")).all()
    publication = {share.id: _output_period(share) for share in rows}
    rows.sort(key=lambda share: (publication[share.id], share.created_at, share.id), reverse=True)
    this_year = _beijing_day(int(time.time())).year
    terms = _keyword_terms(group_settings(db, group_id)["affiliation_keywords"])
    roster = group_author_roster(db, group_id)
    roster_names = [name for _, names in roster for name in names]
    topics_by_share, keyword_labels = _topic_index(rows)
    member_marks = output_author_index(db, group_id, papers=[{**(share.data or {}), "id": share.id} for share in rows])
    paper_positions = {identity: publication_positions(members) for identity, members in member_marks.items()}
    years = sorted({int(value[:4]) for value in publication.values() if value}, reverse=True)
    selected_positions = {position} if isinstance(position, str) else set(position or [])
    rows = [share for share in rows if (not article_type or ((share.data or {}).get("bib") or {}).get("article_type") == article_type)
            and (role is None or (share.data or {}).get("role") == role)
            and (not selected_positions or selected_positions.intersection(paper_positions[share.id])
                 or "unattributed" in selected_positions and not paper_positions[share.id])]
    all_years, year_counts = [], {}
    for share in rows:
        if published := publication[share.id]:
            published_year = int(published[:4])
            all_years.append((published_year, (share.data or {}).get("role")))
            counts = year_counts.setdefault(_year_bucket(published_year, this_year), Counter())
            counts.update(paper_positions[share.id])
            counts["total"] += 1
            counts["unattributed"] += not paper_positions[share.id]
    selected = [share for share in rows if year is None or publication[share.id][:4] == str(year)]
    papers = [{"id": share.id, "bib": (share.data or {}).get("bib") or {},
               "member_authors": member_marks[share.id]} for share in selected]
    affiliations = {paper["id"]: affiliation_institutions(paper["bib"]) for paper in papers}
    identities = _share_author_identities(papers, roster, affiliations)
    roles, positions, types, venues, institutions = Counter(), Counter(), Counter(), Counter(), Counter()
    labels, month_counts = {}, {}
    venues_by_share, venue_short_names = {}, {}
    keywords = Counter()
    compare = {role: {"types": Counter(), "positions": Counter(), "institutions": Counter(), "topics": Counter(),
                      "venues": Counter()} for role in OUTPUT_ROLES}
    authors, author_labels = {}, {}
    for share in selected:
        data = share.data or {}
        bib = data.get("bib") or {}
        role = data.get("role")
        roles[role] += 1
        marks = paper_positions[share.id]
        positions.update(marks)
        positions["unattributed"] += not marks
        side = compare.get(role)
        if side is not None:
            side["types"][_share_type(bib)] += 1
            side["positions"].update(marks)
            side["topics"].update(topics_by_share[share.id])
        keywords.update(topics_by_share[share.id])
        by_author = {}
        for item in member_marks[share.id]:
            index, name = item["index"], " ".join(item["name"].split())
            identity = identities.get((share.id, index))
            key = identity.id if identity else (share.id, index, _normalized(name))
            author_labels.setdefault(key, identity.name if identity else name)
            by_author.setdefault(key, set()).update(_member_positions(item))
        for key, author_marks_on_paper in by_author.items():
            if "co_first" in author_marks_on_paper:
                author_marks_on_paper.discard("first")
            row = authors.setdefault(key, Counter())
            row["led" if author_marks_on_paper else "participated"] += 1
            row.update(next(([position] for position in AUTHOR_POSITIONS if position in author_marks_on_paper), []))
        types[_share_type(bib)] += 1
        published = publication[share.id]
        if len(published) >= 7:
            counts = month_counts.setdefault(int(published[5:7]), Counter())
            counts.update(marks)
            counts[role] += 1
            counts["total"] += 1
            counts["unattributed"] += not marks
        venue, short = venue_names(bib)
        venues_by_share[share.id] = venue, short
        if venue:
            key = _normalized(venue)
            labels.setdefault(key, venue)
            if short:
                venue_short_names.setdefault(key, short)
            venues[key] += 1
            if side is not None:
                side["venues"][key] += 1
        for key, name in _output_institutions(bib, data.get("member_authors") or [], terms, roster_names=roster_names,
                                              affiliations=affiliations[share.id]).items():
            labels.setdefault(key, name)
            institutions[key] += 1
            if side is not None:
                side["institutions"][key] += 1
    total = len(selected)
    institution_short_names_by_id = institution_short_names(institutions)

    def positions_for(counts):
        return {key: counts[key] for key in OUTPUT_POSITIONS}

    def period_fields(counts):
        return {"total": counts["total"], "positions": positions_for(counts), "unattributed": counts["unattributed"]}

    def ranked_keywords(counts, size, limit):
        keys = sorted(counts, key=lambda key: (-counts[key], key))[:limit]
        return [{"name": keyword_labels[key][0], "translation": keyword_labels[key][1],
                 "count": counts[key], "share": _ratio(counts[key], size)} for key in keys]

    return {
        "year": year, "years": years, "configured": bool(terms),
        "page": page, "page_size": 20,
        "total": total, "led": roles["led"], "participated": roles["participated"],
        "positions": {**positions_for(positions), "co_author": roles["participated"]},
        "unattributed": positions["unattributed"],
        "by_year": [{**row, **period_fields(year_counts.get(row["label"], Counter()))}
                    for row in _year_rows(all_years, this_year, OUTPUT_ROLES)],
        "by_month": [{"month": month, **{role: counts[role] for role in OUTPUT_ROLES}, **period_fields(counts)}
                     for month in range(1, 13) for counts in [month_counts.get(month, Counter())]] if year else [],
        "types": _type_split(types, total),
        "venues": _ranked(venues, labels, total, 10, venue_short_names),
        "institutions": _ranked(institutions, labels, total, 10, institution_short_names_by_id),
        "keywords": ranked_keywords(keywords, total, 10),
        "coverage": _output_coverage(db, selected),
        "authors": sorted(({"name": author_labels[key], **{field: row[field] for field in
                            (*OUTPUT_ROLES, *AUTHOR_POSITIONS)}} for key, row in authors.items()),
                          key=lambda item: (-item["led"] - item["participated"], -item["led"], item["name"].casefold())),
        # Led beside participated: shares are fractions of that role's papers.
        "by_role": {role: {"total": roles[role], "types": _type_split(side["types"], roles[role]),
                           "positions": positions_for(side["positions"]),
                           "venues": _ranked(side["venues"], labels, roles[role], 5, venue_short_names),
                           "institutions": _ranked(side["institutions"], labels, roles[role], 5, institution_short_names_by_id),
                           "keywords": ranked_keywords(side["topics"], roles[role], 5)}
                    for role, side in compare.items()},
        "latest": [{"share_id": share.id, "title": share.title, "role": (share.data or {}).get("role"),
                    "published": publication[share.id] or None,
                    "member_authors": member_marks[share.id],
                    "venue": venue, **({"short_name": short} if short else {})}
                   for share in selected[(page - 1) * 20:page * 20] for venue, short in [venues_by_share[share.id]]],
    }


def sharing_and_outputs(db, group_id: str) -> dict:
    """Count joint and rarely shared keywords across the group's two collections."""
    rows = db.query(LibraryGroupShare).filter(LibraryGroupShare.group_id == group_id,
        LibraryGroupShare.revoked_at.is_(None), in_collection("all")).all()
    shared = [share for share in rows if share_collection(share) == "shared"]
    outputs = [share for share in rows if share_collection(share) == "output"]
    topics_by_share, labels = _topic_index(rows)
    read, ours = Counter(), Counter()
    for group, counter in ((shared, read), (outputs, ours)):
        for share in group:
            counter.update(topics_by_share[share.id])

    def keyword(key):
        return {"name": labels[key][0], "translation": labels[key][1], "shared": read[key], "ours": ours[key]}

    return {
        "overlap": [keyword(key) for key in sorted((key for key in read if ours[key]),
                                                   key=lambda key: (-read[key], -ours[key], labels[key][0].casefold()))[:10]],
        "unread": [keyword(key) for key in sorted((key for key in ours if read[key] <= 1),
                                                  key=lambda key: (-ours[key], labels[key][0].casefold()))[:10]],
    }
