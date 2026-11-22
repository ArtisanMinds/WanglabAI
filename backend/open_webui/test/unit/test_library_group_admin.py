"""Admin > Users > Research groups: create with a PI, roster, managers and join requests."""

import time
from contextlib import contextmanager

import pytest

from open_webui.models.groups import Group
from open_webui.models.library import LibraryGroupSetting
from open_webui.models.subscriptions import UserSubscription
from open_webui.models.users import User
from open_webui.routers import groups as permission_groups
from open_webui.routers import library_groups, users
from open_webui.test.unit.test_library_api import setup  # noqa: F401  (fixture reuse)
from open_webui.test.unit.test_library_groups import act, client, lab  # noqa: F401  (fixture reuse)

BASE = "/library/admin/research-groups"


def roster(detail):
    return {item["user_id"]: (item["role"], item["identity"]) for item in detail["members"]}


@pytest.fixture(autouse=True)
def quiet(monkeypatch):
    monkeypatch.setattr(library_groups, "_membership_changed", lambda: None)


@pytest.mark.asyncio
async def test_permission_group_list_and_research_roster_are_independent(lab, monkeypatch):
    lab.app.include_router(permission_groups.router, prefix="/groups")
    lab.app.include_router(users.router, prefix="/users")
    monkeypatch.setattr("open_webui.internal.db.DATABASE_ENABLE_SESSION_SHARING", True)
    monkeypatch.setattr(users.Credits, "list_credits_by_user_id", lambda **_kwargs: [])

    def session():
        with lab.db() as db:
            yield db

    lab.app.dependency_overrides[permission_groups.get_session] = session
    with lab.db() as db:
        UserSubscription.__table__.create(db.connection())
        for name, data in (("Pro", None), ("Standard", {"config": {"share": True}}),
                           ("Archived Lab", {"library": {"enabled": False}}),
                           ("New Lab", {"kind": "research"})):
            db.add(Group(id=name, user_id="root", name=name, description="", data=data,
                         created_at=1, updated_at=1))
        db.commit()

    async with client(lab) as http:
        act(lab, "root", "admin")
        listed = (await http.get("/groups/")).json()
        assert {group["name"] for group in listed} == {"Pro", "Standard"}
        assert {item["id"] for item in (await http.get(BASE)).json()["items"]} == {"lab", "Archived Lab", "New Lab"}
        assert (await http.get("/groups/id/lab")).status_code == 401
        assert (await http.get("/groups/id/lab/export")).status_code == 401
        assert (await http.post("/groups/id/lab/users")).json() == []
        assert (await http.post("/groups/id/lab/update", json={"name": "Wrong", "description": ""})).status_code == 400
        assert (await http.post("/groups/id/lab/users/add", json={"user_ids": ["carol"]})).status_code == 400
        assert (await http.post("/groups/id/lab/users/remove", json={"user_ids": ["alice"]})).status_code == 400
        assert (await http.delete("/groups/id/lab/delete")).status_code == 400
        assert set(roster((await http.get(f"{BASE}/lab")).json())) == {"root", "alice", "bob"}
        listed_users = (await http.get("/users/")).json()["users"]
        alice = next(item for item in listed_users if item["id"] == "alice")
        assert alice["group_ids"] == []
        assert alice["research_group_ids"] == ["lab"]
        act(lab, "alice")
        assert (await http.get("/groups/")).json() == []
        assert (await http.get("/users/groups")).json() == []


@pytest.mark.asyncio
async def test_non_admins_are_refused_on_every_admin_route(lab):
    async with client(lab) as http:
        act(lab, "alice")
        calls = [("get", BASE), ("post", BASE), ("get", f"{BASE}/lab"), ("patch", f"{BASE}/lab"),
                 ("post", f"{BASE}/lab/members"), ("delete", f"{BASE}/lab/members/bob"),
                 ("put", f"{BASE}/lab/members/bob/role"), ("post", f"{BASE}/lab/join-requests"),
                 ("post", f"{BASE}/lab/join-requests/x")]
        for method, url in calls:
            kwargs = {} if method in ("get", "delete") else {"json": {}}
            assert (await getattr(http, method)(url, **kwargs)).status_code == 403, url


@pytest.mark.asyncio
async def test_creation_requires_a_pi_who_is_a_member_and_manager(lab):
    async with client(lab) as http:
        act(lab, "root", "admin")
        assert (await http.post(BASE, json={"name": "Sensor Lab"})).status_code == 422
        assert (await http.post(BASE, json={"name": "Sensor Lab", "pi_id": "nobody"})).status_code == 404
        response = await http.post(BASE, json={"name": " Sensor Lab ", "section": "Engineering", "pi_id": "carol",
                                               "user_ids": ["bob", "carol"]})
        assert response.status_code == 200, response.text
        detail = response.json()
        assert (detail["name"], detail["section"], detail["enabled"], detail["main_manager_id"]) == (
            "Sensor Lab", "Engineering", True, "carol")
        assert roster(detail) == {"carol": ("main", "PI"), "bob": ("member", "Unassigned")}
        assert [item["user_id"] for item in detail["members"]] == ["carol", "bob"]

        act(lab, "carol")
        [visible] = [item for item in (await http.get("/library/groups")).json()["items"] if item["id"] == detail["id"]]
        assert (visible["role"], visible["pi_name"]) == ("manager", "Carol")


@pytest.mark.asyncio
async def test_create_sixteen_members_with_production_session_settings(lab, monkeypatch):
    @contextmanager
    def get_db():
        with lab.db() as db:
            db.autoflush = False
            yield db

    monkeypatch.setattr(library_groups, "get_db", get_db)
    members = [f"student-{i}" for i in range(15)]
    now = int(time.time())
    with get_db() as db:
        db.add_all([User(id=uid, name=uid, email=f"{uid}@lab.test", role="user", profile_image_url="",
                         created_at=now, updated_at=now, last_active_at=now) for uid in members])
        db.commit()
    async with client(lab) as http:
        act(lab, "root", "admin")
        response = await http.post(BASE, json={"name": "Wanglab", "pi_id": "carol", "user_ids": members})
        assert response.status_code == 200, response.text
        detail = response.json()
        assert len(roster(detail)) == 16
        assert detail["main_manager_id"] == "carol"
        with get_db() as db:
            log = db.get(LibraryGroupSetting, detail["id"]).data["member_log"]
            assert [entry["member"] for entry in log if entry["action"] == "joined"] == ["carol", *members]


@pytest.mark.asyncio
async def test_pi_stays_until_replaced_and_previous_pi_stays_a_manager(lab):
    async with client(lab) as http:
        act(lab, "root", "admin")
        group = (await http.post(BASE, json={"name": "Optics", "pi_id": "alice", "user_ids": ["bob", "carol"]})).json()
        url = f"{BASE}/{group['id']}"
        assert (await http.delete(f"{url}/members/alice")).status_code == 409
        assert (await http.put(f"{url}/members/alice/role", json={"role": "member"})).status_code == 409
        # Co-managers are appointed and stepped back by the administrator as by any manager.
        detail = (await http.put(f"{url}/members/bob/role", json={"role": "manager"})).json()
        assert roster(detail)["bob"][0] == "manager"
        detail = (await http.put(f"{url}/members/bob/role", json={"role": "member"})).json()
        assert roster(detail)["bob"][0] == "member"

        await http.put(f"/library/admin/groups/{group['id']}/main-manager/carol")
        detail = (await http.get(url)).json()
        assert detail["main_manager_id"] == "carol"
        assert {key: value[0] for key, value in roster(detail).items()} == {"carol": "main", "alice": "manager", "bob": "member"}
        detail = (await http.delete(f"{url}/members/alice")).json()
        assert set(roster(detail)) == {"carol", "bob"}

        act(lab, "carol")
        assert (await http.delete(f"/library/groups/{group['id']}/members/carol")).status_code == 409


@pytest.mark.asyncio
async def test_enabling_needs_a_pi_and_disabled_groups_stay_listed(lab):
    now = int(time.time())
    with lab.db() as db:
        db.add(Group(id="plain", user_id="root", name="Plain", description="", data={}, permissions={},
                     created_at=now, updated_at=now))
        db.commit()
    async with client(lab) as http:
        act(lab, "root", "admin")
        assert (await http.get(f"{BASE}/plain")).status_code == 404
        assert (await http.patch(f"{BASE}/plain", json={"enabled": True, "pi_id": "carol"})).status_code == 404
        assert [row["value"] for row in (await http.get(f"{BASE}/options")).json()["items"]] == ["lab"]
        existing = (await http.post(BASE, json={"name": "Optics", "pi_id": "carol"})).json()["id"]

        # An older enabled group without a PI cannot be saved until it has one.
        assert (await http.patch(f"{BASE}/lab", json={"description": "Human factors"})).status_code == 409
        saved = (await http.patch(f"{BASE}/lab", json={"description": "Human factors", "pi_id": "alice"})).json()
        assert (saved["description"], saved["main_manager_id"]) == ("Human factors", "alice")
        assert (await http.patch(f"{BASE}/lab", json={"name": "  "})).status_code == 422

        disabled = (await http.patch(f"{BASE}/{existing}", json={"enabled": False})).json()
        assert disabled["enabled"] is False
        overview = (await http.get(BASE)).json()["items"]
        assert {item["id"]: (item["enabled"], item["active"]) for item in overview} == {
            "lab": (True, True), existing: (False, False)}
        assert (await http.post(f"{BASE}/{existing}/members", json={"user_ids": ["bob"]})).status_code == 404
        # Switching back on keeps the PI.
        assert (await http.patch(f"{BASE}/{existing}", json={"enabled": True})).json()["main_manager_id"] == "carol"


@pytest.mark.asyncio
async def test_direct_add_and_join_requests_reviewed_by_admin_or_managers(lab):
    async with client(lab) as http:
        act(lab, "root", "admin")
        group = (await http.post(BASE, json={"name": "Optics", "pi_id": "alice"})).json()
        url = f"{BASE}/{group['id']}"
        detail = (await http.post(f"{url}/members", json={"user_ids": ["bob"]})).json()
        assert roster(detail)["bob"] == ("member", "Unassigned")
        assert (await http.post(f"{url}/join-requests", json={"user_ids": ["bob"]})).status_code == 409

        detail = (await http.post(f"{url}/join-requests", json={"user_ids": ["carol", "root"]})).json()
        pending = {item["user_id"]: item for item in detail["join_requests"]}
        assert {key: item["status"] for key, item in pending.items()} == {"carol": "pending", "root": "pending"}
        assert "carol" not in roster(detail)

        detail = (await http.post(f"{url}/join-requests/{pending['carol']['id']}", json={"approve": True})).json()
        assert roster(detail)["carol"] == ("member", "Unassigned")
        decided = {item["user_id"]: item for item in detail["join_requests"]}
        assert (decided["carol"]["status"], decided["carol"]["decided_by_name"]) == ("approved", "Root")

        # The group's managers see the same application and may decide it themselves.
        act(lab, "alice")
        [mine] = [item for item in (await http.get(f"/library/groups/{group['id']}/join-requests")).json()["items"]
                  if item["status"] == "pending"]
        assert mine["user_id"] == "root"
        assert (await http.post(f"/library/groups/{group['id']}/join-requests/{mine['id']}",
                                json={"approve": False})).json()["status"] == "rejected"

        act(lab, "root", "admin")
        detail = (await http.get(url)).json()
        assert "root" not in roster(detail)
        # The first decision stands.
        again = (await http.post(f"{url}/join-requests/{mine['id']}", json={"approve": True})).json()
        assert "root" not in roster(again)
        assert (await http.post(f"{url}/join-requests/missing", json={"approve": True})).status_code == 404
