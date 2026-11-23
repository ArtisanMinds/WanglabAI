"""Research group scope and consent for writing project collaborators."""

import time
import uuid

from fastapi import HTTPException
from sqlalchemy import and_, literal, or_
from sqlalchemy.orm import aliased

from open_webui.models.access_grants import AccessGrant
from open_webui.models.groups import Group, GroupMember
from open_webui.models.library_writing import WritingMember, WritingProject, WritingViewer
from open_webui.models.users import User
from open_webui.utils.auth import VERIFIED_USER_ROLES
from open_webui.utils.library import groups

RESOURCE = "library_writing"
SCOPE_RESOURCE = "library_writing_invite_scope"
LEGACY = "write"
PENDING = "invite"
ACCEPTED = "accepted_write"
REJECTED = "invite_declined"
INVITE_TTL = 7 * 86400
OWNER_MEMBERSHIP = aliased(GroupMember)
INVITE_SCOPE = aliased(AccessGrant)


def account_grants(db):
    return db.query(AccessGrant).filter_by(resource_type=RESOURCE, principal_type="user").filter(
        AccessGrant.principal_id != "*", AccessGrant.permission.in_((LEGACY, PENDING, ACCEPTED, REJECTED)),
    )


def candidate_memberships(db, project=None, *, join_project=False):
    group_id = WritingProject.group_id if project is None else literal(project.group_id)
    owner_id = WritingProject.owner_id if project is None else project.owner_id
    active_groups = db.query(Group.id).filter(
        Group.data["library"]["enabled"].as_boolean().is_(True),
        Group.id.in_(groups.managed_group_memberships(db)),
    )
    memberships = db.query(GroupMember.id, OWNER_MEMBERSHIP.id).select_from(GroupMember)
    if join_project:
        memberships = memberships.join(WritingProject, WritingProject.group_id == GroupMember.group_id)
    return memberships.join(
        OWNER_MEMBERSHIP, and_(OWNER_MEMBERSHIP.group_id == GroupMember.group_id, OWNER_MEMBERSHIP.user_id == owner_id),
    ).filter(
        GroupMember.group_id.in_(active_groups),
        or_(GroupMember.group_id == group_id, group_id.is_(None)),
    ).correlate(User, WritingProject, AccessGrant)


def candidate_users(db, project):
    memberships = candidate_memberships(db, project).filter(GroupMember.user_id == User.id)
    return db.query(User.id, User.name, User.email).filter(
        User.id != project.owner_id, User.id != "*", User.role.in_(VERIFIED_USER_ROLES), memberships.exists(),
    )


def _scoped_memberships(db, project=None, *, legacy=False):
    memberships = candidate_memberships(db, project).filter(GroupMember.user_id == AccessGrant.principal_id)
    if legacy:
        return memberships.filter(GroupMember.created_at <= AccessGrant.created_at,
                                  OWNER_MEMBERSHIP.created_at <= AccessGrant.created_at)
    return memberships.join(INVITE_SCOPE, and_(
        INVITE_SCOPE.resource_type == SCOPE_RESOURCE, INVITE_SCOPE.resource_id == AccessGrant.id,
        INVITE_SCOPE.principal_type == "membership", INVITE_SCOPE.principal_id == GroupMember.id,
        INVITE_SCOPE.permission == OWNER_MEMBERSHIP.id,
    ))


def _project_grants(db, project=None):
    project_id = WritingProject.id if project is None else project.id
    owner_id = WritingProject.owner_id if project is None else project.owner_id
    return account_grants(db).join(User, User.id == AccessGrant.principal_id).filter(
        AccessGrant.resource_id == project_id, AccessGrant.principal_id != owner_id,
        User.role.in_(VERIFIED_USER_ROLES),
    ).correlate(WritingProject)


def accepted_grants(db, project=None):
    return _project_grants(db, project).filter(
        AccessGrant.permission == ACCEPTED, _scoped_memberships(db, project).exists(),
    )


def _pending_grants(db, project=None):
    return _project_grants(db, project).filter(AccessGrant.created_at > int(time.time()) - INVITE_TTL, or_(
        (AccessGrant.permission == PENDING) & _scoped_memberships(db, project).exists(),
        (AccessGrant.permission == LEGACY) & _scoped_memberships(db, project, legacy=True).exists(),
    ))


def _legacy_members(db, project=None):
    project_id = WritingProject.id if project is None else project.id
    owner_id = WritingProject.owner_id if project is None else project.owner_id
    memberships = candidate_memberships(db, project, join_project=project is None).filter(GroupMember.user_id != owner_id)
    return memberships.join(WritingMember, and_(
        WritingMember.project_id == project_id, WritingMember.membership_id == GroupMember.id,
    )).join(User, User.id == GroupMember.user_id).filter(User.role.in_(VERIFIED_USER_ROLES))


def pending_recipients(db, project):
    pending = _pending_grants(db, project).with_entities(AccessGrant.principal_id)
    legacy = _legacy_members(db, project).with_entities(GroupMember.user_id)
    return {uid for uid, in pending.union(legacy)}


def viewers(db, project):
    return {uid for uid, in db.query(WritingViewer.user_id).filter_by(project_id=project.id)}


def selected_users(db, project):
    read_only = viewers(db, project)
    pending = _pending_grants(db, project).with_entities(User.id, User.name, User.email)
    legacy = _legacy_members(db, project).with_entities(User.id, User.name, User.email)
    accepted = accepted_grants(db, project).with_entities(User.id, User.name, User.email)
    selected = {uid: {"user_id": uid, "name": name or "", "email": email or "", "status": status,
                      "permission": "read" if uid in read_only else "edit"}
                for status, rows in (("pending", pending.union(legacy)), ("accepted", accepted))
                for uid, name, email in rows}
    return [selected[uid] for uid in sorted(selected)]


def _add_scope(db, grant, memberships):
    db.add_all(AccessGrant(
        id=uuid.uuid4().hex, resource_type=SCOPE_RESOURCE, resource_id=grant.id, principal_type="membership",
        principal_id=member_id, permission=owner_id, created_at=grant.created_at,
    ) for member_id, owner_id in memberships)


def _delete_grants(db, grants):
    ids = [grant.id for grant in grants]
    if ids:
        db.query(AccessGrant).filter(AccessGrant.resource_type == SCOPE_RESOURCE, AccessGrant.resource_id.in_(ids)).delete(
            synchronize_session=False,
        )
        for grant in grants:
            db.delete(grant)


def clear_project_grants(db, project):
    _delete_grants(db, account_grants(db).filter_by(resource_id=project.id).all())
    db.query(WritingViewer).filter_by(project_id=project.id).delete(synchronize_session=False)


def update_sharing(db, project, user_ids, viewer_ids=None):
    requested = set(user_ids) - {project.owner_id}
    memberships = candidate_memberships(db, project).join(User, User.id == GroupMember.user_id).filter(
        User.id.in_(requested), User.id != "*", User.role.in_(VERIFIED_USER_ROLES),
    ).with_entities(GroupMember.user_id, GroupMember.id, OWNER_MEMBERSHIP.id)
    by_recipient = {}
    for uid, member_id, owner_id in memberships:
        by_recipient.setdefault(uid, []).append((member_id, owner_id))
    if by_recipient.keys() != requested:
        raise HTTPException(422, "Choose current research group members")
    pending = {grant.id: grant.principal_id for grant in _pending_grants(db, project)}
    accepted = {grant.principal_id for grant in accepted_grants(db, project)}
    active = {grant_id for grant_id, uid in pending.items() if uid in requested}
    active.update(grant.id for grant in accepted_grants(db, project).filter(AccessGrant.principal_id.in_(requested)))
    legacy = dict(_legacy_members(db, project).with_entities(GroupMember.id, GroupMember.user_id))
    db.query(WritingMember).filter_by(project_id=project.id).filter(
        WritingMember.membership_id.not_in([mid for mid, uid in legacy.items() if uid in requested]),
    ).delete(synchronize_session=False)
    grants = account_grants(db).filter_by(resource_id=project.id).all()
    existing = {grant.principal_id for grant in grants if grant.id in active}
    _delete_grants(db, [grant for grant in grants if grant.id not in active])
    newly_invited = requested - existing - set(legacy.values())
    db.flush()
    now = int(time.time())
    for uid in newly_invited:
        grant = AccessGrant(id=uuid.uuid4().hex, resource_type=RESOURCE, resource_id=project.id,
                            principal_type="user", principal_id=uid, permission=PENDING, created_at=now)
        db.add(grant)
        _add_scope(db, grant, by_recipient[uid])
    revoked = (set(pending.values()) | set(legacy.values()) | accepted) - requested
    previous_viewers = viewers(db, project)
    read_only = (previous_viewers if viewer_ids is None else set(viewer_ids)) & requested
    removed_viewers = previous_viewers - read_only
    if removed_viewers:
        db.query(WritingViewer).filter(WritingViewer.project_id == project.id,
            WritingViewer.user_id.in_(removed_viewers)).delete(synchronize_session=False)
    db.add_all(WritingViewer(project_id=project.id, user_id=uid) for uid in read_only - previous_viewers)
    changed = (previous_viewers ^ read_only) & requested
    return sorted(requested), newly_invited | revoked | changed


def _legacy_invite_id(project_id, membership_id):
    return f"legacy.{project_id}.{membership_id}"


def pending_invitations(db, user_id):
    owner = aliased(User)

    def with_projects(query):
        return query.filter(WritingProject.deleted_at.is_(None)).outerjoin(
            owner, owner.id == WritingProject.owner_id,
        ).add_columns(WritingProject.id, WritingProject.title, WritingProject.owner_id, owner.name, WritingProject.group_id)

    direct = _pending_grants(db).filter(AccessGrant.principal_id == user_id).with_entities(
        AccessGrant.id, AccessGrant.created_at + INVITE_TTL,
    ).join(
        WritingProject, WritingProject.id == AccessGrant.resource_id,
    )
    legacy = _legacy_members(db).filter(GroupMember.user_id == user_id).with_entities(GroupMember.id)
    items = {pid: {"id": _legacy_invite_id(pid, mid), "project_id": pid, "project_title": title,
                   "owner_id": owner_id, "owner_name": name, "group_id": gid, "expires_at": None}
             for mid, pid, title, owner_id, name, gid in with_projects(legacy)}
    items.update({pid: {"id": invite_id, "project_id": pid, "project_title": title,
                        "owner_id": owner_id, "owner_name": name, "group_id": gid, "expires_at": expires_at}
                  for invite_id, expires_at, pid, title, owner_id, name, gid in with_projects(direct)})
    return sorted(items.values(), key=lambda item: (item["project_title"].casefold(), item["project_id"]))


def respond_to_invitation(db, user_id, invitation_id, accept):
    legacy_membership_id = None
    grant = account_grants(db).filter_by(id=invitation_id, principal_id=user_id).one_or_none()
    if grant:
        project_id = grant.resource_id
    elif invitation_id.startswith("legacy.") and len(parts := invitation_id.split(".")) == 3:
        _, project_id, legacy_membership_id = parts
    else:
        raise HTTPException(404, "Writing invitation not found")
    project = db.query(WritingProject).filter_by(id=project_id, deleted_at=None).with_for_update().one_or_none()
    if project is None:
        raise HTTPException(404, "Writing invitation not found")
    target = ACCEPTED if accept else REJECTED
    grants = account_grants(db).filter_by(id=invitation_id, principal_id=user_id)
    grant = grants.populate_existing().one_or_none()
    if grant is not None and grant.permission == target:
        if accept and not accepted_grants(db, project).filter(AccessGrant.id == invitation_id).first():
            raise HTTPException(404, "Writing invitation not found")
        return {"project_id": project.id, "status": "accepted" if accept else "rejected"}

    memberships = []
    if grant is not None:
        if not _pending_grants(db, project).filter(AccessGrant.id == invitation_id).first():
            raise HTTPException(404, "Writing invitation not found")
        if accept and grant.permission == LEGACY:
            memberships = _scoped_memberships(db, project, legacy=True).filter(AccessGrant.id == grant.id).all()
    elif legacy_membership_id:
        memberships = _legacy_members(db, project).filter(
            GroupMember.id == legacy_membership_id, GroupMember.user_id == user_id,
        ).all()
        if not memberships:
            raise HTTPException(404, "Writing invitation not found")
    else:
        raise HTTPException(404, "Writing invitation not found")

    # Historical rows may represent the same invitation twice. One decision settles both representations.
    _delete_grants(db, account_grants(db).filter_by(resource_id=project.id, principal_id=user_id).filter(
        AccessGrant.id != invitation_id, AccessGrant.permission != ACCEPTED,
    ).all())
    db.query(WritingMember).filter_by(project_id=project.id).filter(WritingMember.membership_id.in_(
        db.query(GroupMember.id).filter_by(user_id=user_id),
    )).delete(synchronize_session=False)
    db.flush()
    if grant is None:
        grant = AccessGrant(id=invitation_id, resource_type=RESOURCE, resource_id=project.id,
                            principal_type="user", principal_id=user_id, permission=target, created_at=int(time.time()))
        db.add(grant)
    else:
        grant.permission = target
    if accept:
        _add_scope(db, grant, memberships)
    return {"project_id": project.id, "status": "accepted" if accept else "rejected"}
