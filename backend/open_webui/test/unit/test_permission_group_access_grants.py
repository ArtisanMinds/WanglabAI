from contextlib import contextmanager
from types import SimpleNamespace

import pytest
from sqlalchemy import Column, String, create_engine
from sqlalchemy.orm import Session

from open_webui.internal.db import Base
from open_webui.models import access_grants, groups, users
from open_webui.routers import scim
from open_webui.utils import access_control, agent_terminal, harness_runtime


class PermissionGroupTestResource(Base):
    __tablename__ = "permission_group_test_resource"

    id = Column(String, primary_key=True)
    user_id = Column(String, nullable=False)


@pytest.fixture
def grant_db(tmp_path, monkeypatch):
    engine = create_engine(f"sqlite:///{tmp_path / 'grants.db'}")
    tables = (groups.Group, groups.GroupMember, users.User, access_grants.AccessGrant, PermissionGroupTestResource)
    Base.metadata.create_all(engine, tables=[entry.__table__ for entry in tables])
    with Session(engine) as db:
        @contextmanager
        def context(_db=None):
            yield db

        for module in (access_grants, access_control, groups, users):
            monkeypatch.setattr(module, "get_db_context", context)
        for key, data in [("lab", {"library": {"enabled": True}}), ("disabled-lab", {"library": {"enabled": False}}),
                          ("permission", None), ("other-permission", {})]:
            db.add(groups.Group(id=key, user_id="owner", name=key, description="", data=data,
                                permissions={"workspace": {"tools": key == "lab", "models": key == "permission"}},
                                created_at=1, updated_at=1))
        for index, (uid, group_id) in enumerate([("member", "lab"), ("member", "disabled-lab"),
                                                   ("member", "permission"), ("other", "other-permission")]):
            db.add(groups.GroupMember(id=str(index), user_id=uid, group_id=group_id, created_at=1, updated_at=1))
        for uid in ("owner", "member", "other"):
            db.add(users.User(id=uid, name=uid, email=f"{uid}@example.com", role="user",
                              profile_image_url="", created_at=1, updated_at=1, last_active_at=1))
        db.commit()
        yield db
    engine.dispose()


def grant(principal_id, principal_type="group", permission="read"):
    return {"principal_type": principal_type, "principal_id": principal_id, "permission": permission}


def test_access_grant_writes_filter_research_groups_for_each_format(grant_db):
    access = access_grants.AccessGrants
    assert access.grant_access("model", "single", "group", "lab", "read") is None
    assert access.grant_access("model", "single", "group", "permission", "read")
    rows = access.set_access_grants("model", "direct", [
        grant("lab"), grant("disabled-lab"), grant("missing"), grant("permission"), grant("member", "user"), grant("*", "user"),
    ])
    assert {row.principal_id for row in rows} == {"permission", "member", "*"}
    rows = access.set_access_control("model", "legacy", {
        "read": {"group_ids": ["lab", "permission"], "user_ids": ["member"]},
        "write": {"group_ids": ["disabled-lab"]},
    })
    assert {row.principal_id for row in rows} == {"permission", "member"}


def test_old_research_group_grants_are_ignored_in_reads_and_authorization(grant_db):
    records = {
        "lab": grant("lab"),
        "disabled": grant("disabled-lab"),
        "visible": grant("permission"),
        "direct": grant("member", "user"),
        "public": grant("*", "user"),
        "other": grant("other-permission"),
    }
    for key, entry in records.items():
        grant_db.add(PermissionGroupTestResource(id=key, user_id="owner"))
        grant_db.add(access_grants.AccessGrant(id=key, resource_type="model", resource_id=key, created_at=1, **entry))
    grant_db.add(PermissionGroupTestResource(id="owned", user_id="member"))
    grant_db.add(access_grants.AccessGrant(
        id="lab-write", resource_type="model", resource_id="visible", created_at=1, **grant("lab", permission="write"),
    ))
    grant_db.commit()

    access = access_grants.AccessGrants
    known_groups = {"lab", "disabled-lab", "permission", "other-permission"}
    for supplied in (None, known_groups):
        assert not access.has_access("member", "model", "lab", user_group_ids=supplied)
        assert not access.has_access("member", "model", "disabled", user_group_ids=supplied)
        assert not access.has_access("member", "model", "other", user_group_ids=supplied)
        assert access.get_accessible_resource_ids(
            "member", "model", list(records), user_group_ids=supplied,
        ) == {"visible", "direct", "public"}
    assert access.get_access_control("model", "lab") == {}
    assert access.get_grants_by_resource("model", "lab") == []
    assert access.get_grants_by_resources("model", ["lab", "disabled", "public"])["disabled"] == []
    assert access.get_users_with_access("model", "lab") == []
    assert [user.id for user in access.get_users_with_access("model", "visible")] == ["member"]

    query = grant_db.query(PermissionGroupTestResource)
    for selector in ({"user_id": "member"}, {"user_id": "member", "group_ids": known_groups},
                     {"group_ids": {"lab", "disabled-lab"}}):
        found = access.has_permission_filter(grant_db, query, PermissionGroupTestResource, selector, "model")
        expected = {"visible", "direct", "public", "owned"} if "user_id" in selector else {"public"}
        assert {resource.id for resource in found} == expected
    readonly = access.has_permission_filter(grant_db, query, PermissionGroupTestResource,
                                            {"user_id": "member", "group_ids": known_groups}, "model", "read_only")
    assert {resource.id for resource in readonly} == {"visible", "direct"}
    group_readonly = access.has_permission_filter(grant_db, query, PermissionGroupTestResource,
                                                  {"group_ids": known_groups}, "model", "read_only")
    assert {resource.id for resource in group_readonly} == {"visible", "other"}


def test_research_group_permissions_and_terminal_config_are_inert(grant_db, monkeypatch):
    member = SimpleNamespace(id="member", role="user")
    defaults = {"workspace": {"tools": False, "models": False}}
    assert access_control.get_permissions(member.id, defaults)["workspace"] == {"tools": False, "models": True}
    assert not access_control.has_permission(member.id, "workspace.tools", defaults)
    known_groups = {"lab", "permission", "disabled-lab", "other-permission"}
    for group_id in ("lab", "disabled-lab", "other-permission"):
        assert not access_control.has_access(member.id, access_grants=[grant(group_id)], user_group_ids=known_groups)
    for entry in (grant("permission"), grant("member", "user"), grant("*", "user")):
        assert access_control.has_access(member.id, access_grants=[entry], user_group_ids=known_groups)

    connections = [
        {"id": "lab", "config": {"agent_policy_enabled": True, "access_grants": [grant("lab")]}},
        {"id": "permission", "config": {"agent_policy_enabled": True, "access_grants": [grant("permission")]}},
    ]
    request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(
        config=SimpleNamespace(TERMINAL_SERVER_CONNECTIONS=connections),
    )))
    monkeypatch.setattr(agent_terminal, "AGENT_DEFAULT_TERMINAL_ID", "lab")
    assert agent_terminal.get_agent_terminal_connection(request, member)["id"] == "permission"
    run = SimpleNamespace(config={"terminal_id": "lab"})
    assert harness_runtime.connection_for_run(request, member, run)["id"] == "permission"


def test_group_name_sync_only_changes_permission_memberships(grant_db):
    grant_db.get(groups.Group, "permission").name = "lab"
    grant_db.get(groups.Group, "other-permission").name = "lab"
    grant_db.commit()

    table = groups.Groups
    assert table.sync_groups_by_group_names("member", ["lab"])
    assert {group.id for group in table.get_groups_by_member_id("member")} == {"permission", "other-permission"}
    assert table.sync_groups_by_group_names("member", [])
    assert table.get_groups_by_member_id("member") == []
    assert {group.id for group in table.get_groups_by_member_ids(["member"], research=True)["member"]} == {
        "lab", "disabled-lab",
    }

    table.set_group_user_ids_by_id("lab", ["other"])
    assert grant_db.query(groups.GroupMember.user_id).filter_by(group_id="lab").scalar() == "member"
    assert table.insert_new_group("owner", groups.GroupForm(name="Bad", description="", data={"kind": "research"})) is None
    assert table.update_group_by_id("permission", groups.GroupUpdateForm(
        name="Wrong", description="", data={"library": {"enabled": False}},
    )) is None


@pytest.mark.asyncio
async def test_scim_only_exposes_and_mutates_permission_groups(grant_db):
    request = SimpleNamespace(base_url="http://example.com/")
    listing = await scim.get_groups(request, startIndex=1, count=20, db=grant_db)
    assert {group.id for group in listing.Resources} == {"permission", "other-permission"}
    requester = users.Users.get_user_by_id("member", db=grant_db)
    assert [group["value"] for group in scim.user_to_scim(requester, request, db=grant_db).groups] == ["permission"]

    update = scim.SCIMGroupUpdateRequest(displayName="Wrong", members=[])
    patch = scim.SCIMPatchRequest(Operations=[])
    for group_id in ("lab", "disabled-lab"):
        operations = (
            lambda: scim.get_group(group_id, request, db=grant_db),
            lambda: scim.update_group(group_id, request, update, db=grant_db),
            lambda: scim.patch_group(group_id, request, patch, db=grant_db),
            lambda: scim.delete_group(group_id, request, db=grant_db),
        )
        for operation in operations:
            with pytest.raises(scim.HTTPException) as exc:
                await operation()
            assert exc.value.status_code == 404
        assert grant_db.query(groups.GroupMember.user_id).filter_by(group_id=group_id).scalar() == "member"
