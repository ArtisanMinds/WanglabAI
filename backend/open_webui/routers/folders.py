import logging
from typing import Optional
from pydantic import BaseModel


from open_webui.models.folders import (
    FolderForm,
    FolderUpdateForm,
    FolderModel,
    FolderNameIdResponse,
    Folders,
    folder_workspace_bindings,
)
from open_webui.models.chats import Chats
from open_webui.constants import ERROR_MESSAGES
from open_webui.internal.db import get_session
from sqlalchemy.orm import Session


from fastapi import APIRouter, Depends, HTTPException, status, Request


from open_webui.utils.auth import get_verified_user
from open_webui.utils.access_control import has_permission

log = logging.getLogger(__name__)


router = APIRouter()


def _without_legacy_files(folder: FolderModel) -> FolderModel:
    data = dict(folder.data or {})
    data.pop("files", None)
    meta = dict(folder.meta or {})
    meta.pop("background_image_url", None)
    return FolderModel(**{**folder.model_dump(), "data": data or None, "meta": meta or None})


def _strip_legacy_files(form_data: FolderForm | FolderUpdateForm):
    if form_data.meta is not None:
        form_data.meta = dict(form_data.meta)
        form_data.meta.pop("background_image_url", None)
    if form_data.data is not None:
        form_data.data = dict(form_data.data)
        form_data.data.pop("files", None)
    return form_data


############################
# Get Folders
############################


@router.get("/", response_model=list[FolderNameIdResponse])
def get_folders(
    request: Request,
    user=Depends(get_verified_user),
    db: Session = Depends(get_session),
):
    if request.app.state.config.ENABLE_FOLDERS is False:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=ERROR_MESSAGES.ACCESS_PROHIBITED,
        )

    if user.role != "admin" and not has_permission(
        user.id,
        "features.folders",
        request.app.state.config.USER_PERMISSIONS,
        db=db,
    ):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=ERROR_MESSAGES.ACCESS_PROHIBITED,
        )

    folders = Folders.get_folders_by_user_id(user.id, db=db)

    if getattr(request.app.state, "enable_library", False):
        from open_webui.utils.library.service import folder_visible
        from open_webui.utils.library.workspace import is_library_folder

        if not folder_visible(user.id, db):
            hidden_ids = {folder.id for folder in folders if is_library_folder(folder)}
            while True:
                descendants = {folder.id for folder in folders if folder.parent_id in hidden_ids}
                if descendants <= hidden_ids:
                    break
                hidden_ids.update(descendants)
            folders = [folder for folder in folders if folder.id not in hidden_ids]

    bindings = folder_workspace_bindings(folders)
    owned_ids = {folder.id for folder in folders}
    chat_counts = Chats.count_chats_by_folder_id(user.id, db=db)
    return [
        FolderNameIdResponse(
            **{
                **folder.model_dump(),
                "parent_id": folder.parent_id if folder.parent_id in owned_ids else None,
                "meta": {**(folder.meta or {}), **bindings[folder.id].metadata()},
                "chat_count": chat_counts.get(folder.id, 0),
            }
        )
        for folder in folders
    ]


############################
# Create Folder
############################


@router.post("/")
def create_folder(
    form_data: FolderForm,
    user=Depends(get_verified_user),
    db: Session = Depends(get_session),
):
    form_data = _strip_legacy_files(form_data)
    folder = Folders.get_folder_by_parent_id_and_user_id_and_name(
        form_data.parent_id, user.id, form_data.name, db=db
    )

    if folder:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=ERROR_MESSAGES.DEFAULT("Folder already exists"),
        )

    try:
        folder = Folders.insert_new_folder(
            user.id, form_data, form_data.parent_id, db=db
        )
        return folder
    except Exception as e:
        log.exception(e)
        log.error("Error creating folder")
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=ERROR_MESSAGES.DEFAULT("Error creating folder"),
        )


############################
# Get Folders By Id
############################


@router.get("/{id}", response_model=Optional[FolderModel])
async def get_folder_by_id(
    id: str, user=Depends(get_verified_user), db: Session = Depends(get_session)
):
    folder = Folders.get_folder_by_id_and_user_id(id, user.id, db=db)
    if folder:
        return _without_legacy_files(folder)
    else:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=ERROR_MESSAGES.NOT_FOUND,
        )


############################
# Update Folder Name By Id
############################


@router.post("/{id}/update")
async def update_folder_name_by_id(
    id: str,
    form_data: FolderUpdateForm,
    user=Depends(get_verified_user),
    db: Session = Depends(get_session),
):
    form_data = _strip_legacy_files(form_data)
    folder = Folders.get_folder_by_id_and_user_id(id, user.id, db=db)
    if folder:

        if form_data.name is not None:
            # Check if folder with same name exists
            existing_folder = Folders.get_folder_by_parent_id_and_user_id_and_name(
                folder.parent_id, user.id, form_data.name, db=db
            )
            if existing_folder and existing_folder.id != id:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=ERROR_MESSAGES.DEFAULT("Folder already exists"),
                )

        try:
            folder = Folders.update_folder_by_id_and_user_id(
                id, user.id, form_data, db=db
            )
            return folder
        except Exception as e:
            log.exception(e)
            log.error(f"Error updating folder: {id}")
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=ERROR_MESSAGES.DEFAULT("Error updating folder"),
            )
    else:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=ERROR_MESSAGES.NOT_FOUND,
        )


############################
# Update Folder Parent Id By Id
############################


class FolderParentIdForm(BaseModel):
    parent_id: Optional[str] = None


@router.post("/{id}/update/parent")
async def update_folder_parent_id_by_id(
    id: str,
    form_data: FolderParentIdForm,
    user=Depends(get_verified_user),
    db: Session = Depends(get_session),
):
    folder = Folders.get_folder_by_id_and_user_id(id, user.id, db=db)
    if folder:
        existing_folder = Folders.get_folder_by_parent_id_and_user_id_and_name(
            form_data.parent_id, user.id, folder.name, db=db
        )

        if existing_folder:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=ERROR_MESSAGES.DEFAULT("Folder already exists"),
            )

        try:
            folder = Folders.update_folder_parent_id_by_id_and_user_id(
                id, user.id, form_data.parent_id, db=db
            )
            return folder
        except Exception as e:
            log.exception(e)
            log.error(f"Error updating folder: {id}")
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=ERROR_MESSAGES.DEFAULT("Error updating folder"),
            )
    else:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=ERROR_MESSAGES.NOT_FOUND,
        )


############################
# Update Folder Is Expanded By Id
############################


class FolderIsExpandedForm(BaseModel):
    is_expanded: bool


@router.post("/{id}/update/expanded")
async def update_folder_is_expanded_by_id(
    id: str,
    form_data: FolderIsExpandedForm,
    user=Depends(get_verified_user),
    db: Session = Depends(get_session),
):
    folder = Folders.get_folder_by_id_and_user_id(id, user.id, db=db)
    if folder:
        try:
            folder = Folders.update_folder_is_expanded_by_id_and_user_id(
                id, user.id, form_data.is_expanded, db=db
            )
            return folder
        except Exception as e:
            log.exception(e)
            log.error(f"Error updating folder: {id}")
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=ERROR_MESSAGES.DEFAULT("Error updating folder"),
            )
    else:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=ERROR_MESSAGES.NOT_FOUND,
        )


############################
# Delete Folder By Id
############################


@router.delete("/{id}")
async def delete_folder_by_id(
    request: Request,
    id: str,
    delete_contents: Optional[bool] = False,
    user=Depends(get_verified_user),
    db: Session = Depends(get_session),
):
    folder = Folders.get_folder_by_id_and_user_id(id, user.id, db=db)
    if folder is None:
        raise HTTPException(status_code=404, detail=ERROR_MESSAGES.NOT_FOUND)
    if (
        delete_contents
        and user.role != "admin"
        and not has_permission(
            user.id, "chat.delete", request.app.state.config.USER_PERMISSIONS, db=db
        )
        and Chats.count_chats_by_folder_id_and_user_id(id, user.id, db=db)
    ):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=ERROR_MESSAGES.ACCESS_PROHIBITED,
        )
    owned = Folders.get_folders_by_user_id(user.id, db=db) or []
    binding = folder_workspace_bindings(owned).get(id)
    # Kept conversations move up one level, like the folder's subfolders.
    parent_id = folder.parent_id if any(item.id == folder.parent_id for item in owned) else None
    try:
        from open_webui.routers.agent_files import trash_folder_workspace

        await trash_folder_workspace(request, user, id)
    except Exception:
        # Files that cannot be recycled now stay on disk; deleting the folder
        # itself must not depend on the executor being reachable.
        log.warning("Could not move files of folder %s to the recycle bin", id, exc_info=True)
    # Settle the chats before the folder row: a failure then leaves them
    # visible in a folder that still exists, never filed under a missing id.
    if delete_contents:
        settled = Chats.delete_chats_by_user_id_and_folder_id(user.id, id, db=db)
    else:
        settled = Chats.move_chats_by_user_id_and_folder_id(
            user.id, id, parent_id, db=db,
            released_root=binding.root if binding is not None else None,
        )
    if not settled:
        raise HTTPException(
            status_code=500, detail=ERROR_MESSAGES.DEFAULT("Error releasing folder chats")
        )
    removed = Folders.delete_folder_by_id_and_user_id(id, user.id, db=db)
    if id not in removed:
        raise HTTPException(
            status_code=400, detail=ERROR_MESSAGES.DEFAULT("Error deleting folder")
        )
    # A chat moved in meanwhile is released, never deleted with the contents.
    Chats.move_chats_by_user_id_and_folder_id(
        user.id, id, parent_id, db=db,
        released_root=binding.root if binding is not None else None,
    )
    return True
