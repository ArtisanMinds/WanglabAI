"""Who pays for AI use in a research group's shared area.

Conversations about a paper shared in a group are paid by the group's main manager (the PI the
site administrator designated), to encourage reading together. Work in a member's own library is
paid by that member. Without a designated main manager, everyone pays for their own use.
"""

from open_webui.env import ENABLE_LIBRARY
from open_webui.internal.db import get_db


def chat_payer(chat_id: str | None, user_id: str) -> str | None:
    """The main manager paying for this member's conversation about a group's shared paper, else None."""
    if not ENABLE_LIBRARY or not chat_id:
        return None
    from open_webui.models.library import LibraryPaper

    with get_db() as db:
        share_id = db.query(LibraryPaper.metadata_json["group_share_id"].as_string()).filter(
            LibraryPaper.user_id == user_id, LibraryPaper.deleted_at.is_(None),
            LibraryPaper.metadata_json["library_chat_id"].as_string() == str(chat_id)).scalar()
        return share_payer(db, share_id, user_id)


def share_payer(db, share_id: str | None, user_id: str) -> str | None:
    """The main manager paying for a member's AI use on this group share, else None."""
    from open_webui.models.library import LibraryGroupShare
    from open_webui.utils.library.groups import main_manager_id

    share = db.get(LibraryGroupShare, share_id) if share_id else None
    if share is None or share.revoked_at is not None:
        return None
    payer = main_manager_id(db, share.group_id)
    return payer if payer and payer != user_id else None
