import logging
from typing import Optional, Any

from open_webui.models.users import UserModel
from open_webui.models.files import Files
from open_webui.models.chats import Chats
from open_webui.models.groups import Groups
from open_webui.models.models import Models
from open_webui.models.access_grants import AccessGrants

log = logging.getLogger(__name__)


def has_access_to_file(
    file_id: Optional[str],
    access_type: str,
    user: UserModel,
    db: Optional[Any] = None,
) -> bool:
    """
    Check if a user has the specified access to a file through any of:
    - Shared workspace models that attach the file directly
    - Shared chats

    NOTE: This does NOT check direct file ownership — callers should check
    file.user_id == user.id separately before calling this.
    """
    file = Files.get_file_by_id(file_id, db=db)
    log.debug(f"Checking if user has {access_type} access to file")
    if not file:
        return False

    # Direct ownership
    if file.user_id == user.id:
        return True

    # Check if the file is associated with any chats the user has access to
    # TODO: Granular access control for chats
    chats = Chats.get_shared_chats_by_file_id(file_id, db=db)
    if chats:
        return True

    # Check if the file is directly attached to a shared workspace model
    for model in Models.get_models_by_user_id(user.id, permission=access_type, db=db):
        knowledge_items = getattr(model.meta, "knowledge", None) or []
        for item in knowledge_items:
            if (
                isinstance(item, dict)
                and item.get("type") == "file"
                and item.get("id") == file.id
            ):
                return True

    return False
