from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from fastapi import HTTPException

from open_webui.models import folders as folder_models
from open_webui.routers import folders as folder_routes


def folder(folder_id, parent_id=None):
    return folder_models.FolderModel(
        id=folder_id,
        user_id="owner",
        name=folder_id,
        parent_id=parent_id,
        created_at=1,
        updated_at=1,
    )


@pytest.fixture
def database(monkeypatch):
    database = MagicMock()
    query = database.query.return_value
    for method in ("filter_by", "order_by", "with_for_update"):
        getattr(query, method).return_value = query
    monkeypatch.setattr(
        folder_models, "get_db_context", lambda _db: nullcontext(database)
    )
    return database


def test_create_uses_authenticated_owner_and_server_identity(database):
    form = folder_models.FolderForm(
        name="Research",
        user_id="another-user",
        id="another-folder",
        created_at=999,
        is_expanded=True,
    )
    result = folder_models.Folders.insert_new_folder("owner", form, db=database)
    assert result.user_id == "owner"
    assert result.id != "another-folder"
    assert result.created_at != 999
    assert result.is_expanded is False
    database.add.assert_called_once()


def test_create_rejects_an_unowned_parent_before_insert(database):
    database.query.return_value.first.return_value = None
    with pytest.raises(ValueError, match="Parent folder not found"):
        folder_models.Folders.insert_new_folder(
            "owner", folder_models.FolderForm(name="Research"), "unowned", db=database
        )
    database.add.assert_not_called()
    database.commit.assert_not_called()


@pytest.mark.parametrize("parent_id", ["root", "child", "unowned"])
def test_reparent_refuses_cycles_and_unowned_parents(database, parent_id):
    root = folder("root")
    database.query.return_value.all.return_value = [root, folder("child", "root")]
    with pytest.raises(ValueError):
        folder_models.Folders.update_folder_parent_id_by_id_and_user_id(
            "root", "owner", parent_id, db=database
        )
    assert root.parent_id is None
    database.commit.assert_not_called()


def test_reparent_accepts_owned_parent_under_the_tree_lock(database):
    root = folder("root")
    database.query.return_value.all.return_value = [root, folder("destination")]
    result = folder_models.Folders.update_folder_parent_id_by_id_and_user_id(
        "root", "owner", "destination", db=database
    )
    assert result.parent_id == "destination"
    database.query.return_value.with_for_update.assert_called_once()
    database.commit.assert_called_once()


def test_folder_list_preserves_owned_hierarchy_and_directory_paths_without_writes(monkeypatch):
    load = MagicMock(
        return_value=[
            folder("root"),
            folder("child", "root"),
            folder("nested", "child"),
            folder("orphan", "unowned"),
        ]
    )
    forbidden = MagicMock(
        side_effect=AssertionError("Listing must not query or rewrite each parent")
    )
    monkeypatch.setattr(folder_routes.Folders, "get_folders_by_user_id", load)
    monkeypatch.setattr(
        folder_routes.Folders, "get_folder_by_id_and_user_id", forbidden
    )
    monkeypatch.setattr(
        folder_routes.Folders, "update_folder_parent_id_by_id_and_user_id", forbidden
    )
    # One grouped count, not a query per folder.
    counts = MagicMock(return_value={"child": 3})
    monkeypatch.setattr(folder_routes.Chats, "count_chats_by_folder_id", counts)
    request = SimpleNamespace(
        app=SimpleNamespace(
            state=SimpleNamespace(config=SimpleNamespace(ENABLE_FOLDERS=True))
        )
    )
    result = folder_routes.get_folders(
        request, SimpleNamespace(id="owner", role="admin"), db=None
    )
    assert [(item.id, item.parent_id) for item in result] == [
        ("root", None),
        ("child", "root"),
        ("nested", "child"),
        ("orphan", None),
    ]
    assert result[1].meta.workspace_root == result[0].meta.workspace_root + "/child"
    assert result[2].meta.workspace_root == result[1].meta.workspace_root + "/nested"
    assert result[1].meta.workspace_label == "child"
    assert [item.chat_count for item in result] == [0, 3, 0, 0]
    load.assert_called_once_with("owner", db=None)
    counts.assert_called_once_with("owner", db=None)


def test_rename_uses_folder_name_and_preserves_workspace_files(database):
    original = folder("research")
    original.meta = {
        "workspace_root": "/home/user/workspace/.folders/research",
        "workspace_label": "Old label",
        "background_image_url": "image.png",
    }
    database.query.return_value.first.side_effect = [original, None]
    renamed = folder_models.Folders.update_folder_by_id_and_user_id(
        "research", "owner",
        folder_models.FolderUpdateForm(name="New name", meta=dict(original.meta)),
        db=database,
    )
    assert renamed.meta["workspace_root"] == original.meta["workspace_root"]
    assert renamed.meta["workspace_label"] == "New name"
    assert renamed.meta["background_image_url"] == "image.png"
    binding = folder_models.folder_workspace_bindings([renamed])[renamed.id]
    assert binding.label == renamed.name
    assert binding.root == original.meta["workspace_root"]


def test_saved_workspace_label_does_not_override_the_folder_name():
    original = folder("research")
    original.meta = {
        "workspace_root": "/home/user/workspace/.folders/research",
        "workspace_label": "Stale label",
    }
    assert folder_models.folder_workspace_bindings([original])[original.id].label == "research"


@pytest.mark.asyncio
async def test_delete_checks_own_chat_permission_before_mutation(monkeypatch):
    monkeypatch.setattr(
        folder_routes, "has_permission", lambda *_args, **_kwargs: False
    )
    monkeypatch.setattr(
        folder_routes.Folders,
        "get_folder_by_id_and_user_id",
        lambda *_args, **_kwargs: folder("root"),
    )
    monkeypatch.setattr(
        folder_routes.Chats,
        "count_chats_by_folder_id_and_user_id",
        lambda folder_id, *_args, **_kwargs: int(folder_id == "root"),
    )
    remove = MagicMock(
        side_effect=AssertionError("Permission denial must precede deletion")
    )
    monkeypatch.setattr(
        folder_routes.Folders, "delete_folder_by_id_and_user_id", remove
    )
    request = SimpleNamespace(
        app=SimpleNamespace(
            state=SimpleNamespace(config=SimpleNamespace(USER_PERMISSIONS={}))
        )
    )
    with pytest.raises(HTTPException) as error:
        await folder_routes.delete_folder_by_id(
            request, "root", True, SimpleNamespace(id="owner", role="user"), db=None
        )
    assert error.value.status_code == 403
    remove.assert_not_called()


@pytest.mark.asyncio
async def test_delete_grouping_keeps_chats_without_requiring_chat_delete(monkeypatch):
    monkeypatch.setattr(
        folder_routes.Folders,
        "get_folder_by_id_and_user_id",
        lambda *_args, **_kwargs: folder("root"),
    )
    monkeypatch.setattr(
        folder_routes.Folders,
        "delete_folder_by_id_and_user_id",
        lambda *_args, **_kwargs: ["root"],
    )
    monkeypatch.setattr(
        folder_routes.Folders,
        "get_folders_by_parent_id_and_user_id",
        lambda *_args, **_kwargs: [],
    )
    monkeypatch.setattr(
        folder_routes.Folders,
        "get_folders_by_user_id",
        lambda *_args, **_kwargs: [folder("root")],
    )
    move = MagicMock(return_value=True)
    remove = MagicMock(
        side_effect=AssertionError("Deleting a grouping must preserve chats")
    )
    monkeypatch.setattr(
        folder_routes.Chats, "move_chats_by_user_id_and_folder_id", move
    )
    monkeypatch.setattr(
        folder_routes.Chats, "delete_chats_by_user_id_and_folder_id", remove
    )
    assert await folder_routes.delete_folder_by_id(
        SimpleNamespace(),
        "root",
        False,
        SimpleNamespace(id="owner", role="user"),
        db=None,
    )
    # Chats are released before the folder row goes, then once more for a
    # chat moved in meanwhile.
    assert [call.args for call in move.call_args_list] == [
        ("owner", "root", None), ("owner", "root", None),
    ]
    # Released chats keep the deleted folder's root readable for history.
    assert move.call_args.kwargs["released_root"] == folder_models.folder_workspace_bindings(
        [folder("root")])["root"].root
    remove.assert_not_called()


@pytest.mark.asyncio
async def test_delete_subfolder_moves_its_chats_up_one_level(monkeypatch):
    parent, child = folder("app"), folder("src", "app")
    monkeypatch.setattr(folder_routes.Folders, "get_folder_by_id_and_user_id", lambda *_a, **_k: child)
    monkeypatch.setattr(folder_routes.Folders, "get_folders_by_user_id", lambda *_a, **_k: [parent, child])
    monkeypatch.setattr(folder_routes.Folders, "delete_folder_by_id_and_user_id", lambda *_a, **_k: ["src"])
    move = MagicMock(return_value=True)
    monkeypatch.setattr(folder_routes.Chats, "move_chats_by_user_id_and_folder_id", move)
    assert await folder_routes.delete_folder_by_id(
        SimpleNamespace(), "src", False, SimpleNamespace(id="owner", role="user"), db=None)
    assert [call.args for call in move.call_args_list] == [("owner", "src", "app"), ("owner", "src", "app")]


@pytest.mark.asyncio
async def test_delete_keeps_the_folder_when_its_chats_cannot_be_released(monkeypatch):
    monkeypatch.setattr(folder_routes.Folders, "get_folder_by_id_and_user_id",
        lambda *_args, **_kwargs: folder("root"))
    monkeypatch.setattr(folder_routes.Folders, "get_folders_by_user_id",
        lambda *_args, **_kwargs: [folder("root")])
    remove = MagicMock(side_effect=AssertionError("The folder must outlive unreleased chats"))
    monkeypatch.setattr(folder_routes.Folders, "delete_folder_by_id_and_user_id", remove)
    monkeypatch.setattr(folder_routes.Chats, "move_chats_by_user_id_and_folder_id",
        MagicMock(return_value=False))
    with pytest.raises(HTTPException) as error:
        await folder_routes.delete_folder_by_id(
            SimpleNamespace(), "root", False, SimpleNamespace(id="owner", role="user"), db=None)
    assert error.value.status_code == 500
    remove.assert_not_called()


def test_delete_parent_preserves_child_directory_and_group(database):
    parent = folder("app")
    parent.meta = {"wanglab_project_id": 7}
    child = folder("src", "app")
    nested = folder("lib", "src")
    database.query.return_value.all.return_value = [parent, child, nested]
    before = folder_models.folder_workspace_bindings([parent, child, nested])

    assert folder_models.Folders.delete_folder_by_id_and_user_id(
        "app", "owner", db=database
    ) == ["app"]

    database.delete.assert_called_once_with(parent)
    assert child.parent_id is None
    assert nested.parent_id == "src"
    after = folder_models.folder_workspace_bindings([child, nested])
    assert after["src"] == before["src"]
    assert after["lib"] == before["lib"]
    assert after["src"].root == "/home/user/workspace/.projects/7/src"
    assert after["src"].project_id == 7
    database.commit.assert_called_once()


def test_delete_middle_folder_moves_its_subfolders_up_one_level(database):
    top, middle, leaf = folder("app"), folder("src", "app"), folder("lib", "src")
    database.query.return_value.all.return_value = [top, middle, leaf]
    before = folder_models.folder_workspace_bindings([top, middle, leaf])
    assert folder_models.Folders.delete_folder_by_id_and_user_id("src", "owner", db=database) == ["src"]
    assert leaf.parent_id == "app"
    assert folder_models.folder_workspace_bindings([top, leaf])["lib"] == before["lib"]


def test_folder_search_does_not_include_descendant_groups(database):
    database.query.return_value.all.return_value = [folder("app"), folder("src", "app")]
    assert [
        item.id
        for item in folder_models.Folders.search_folders_by_names(
            "owner", ["app"], db=database
        )
    ] == ["app"]


@pytest.mark.parametrize(
    "path",
    ["/etc", "/home/user/workspace/../../other", "/home/user/workspace-other/app"],
)
def test_directory_metadata_rejects_paths_outside_private_workspace(path):
    item = folder("app")
    item.meta = {"workspace_root": path}
    with pytest.raises(ValueError, match="outside"):
        folder_models.folder_workspace_bindings([item])
