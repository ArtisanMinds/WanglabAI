"""Who pays for AI use in a research group's shared area.

Conversations about a paper shared in a group, and writing conversations in a group's project, are
paid by the group's main manager (the PI the site administrator designated), to encourage reading
and writing together. Work in a member's own library is paid by that member. Without a designated
main manager, everyone pays for their own use.
"""

from open_webui.env import ENABLE_LIBRARY
from open_webui.internal.db import get_db


def conversation_payer_details(db, payer_id: str | None) -> dict:
    from open_webui.utils.library.groups import user_names

    return {"paid_by_name": user_names(db, [payer_id]).get(payer_id, "")} if payer_id else {}


def chat_payer(chat_id: str | None, user_id: str) -> str | None:
    """The main manager paying for this member's conversation about a group's paper or writing project, else None."""
    if not ENABLE_LIBRARY or not chat_id:
        return None
    from open_webui.models.library import LibraryPaper
    from open_webui.utils.library.service import library_link

    link = library_link(user_id, str(chat_id))
    if link is None:
        return None
    with get_db() as db:
        if "project_id" in link:
            return project_payer(db, link["project_id"], user_id)
        share_id = db.query(LibraryPaper.metadata_json["group_share_id"].as_string()).filter_by(id=link["paper_id"]).scalar()
        return share_payer(db, share_id, user_id)


def project_payer(db, project_id: str, user_id: str) -> str | None:
    """The main manager paying for a member's AI writing in a group project, else None."""
    from open_webui.models.groups import Group, GroupMember
    from open_webui.models.library_writing import WritingProject
    from open_webui.utils.library import groups

    project = db.get(WritingProject, project_id)
    group = db.get(Group, project.group_id) if project is not None and project.group_id else None
    if group is None or not groups.library_enabled(group) or not db.query(GroupMember.id).filter_by(
            group_id=group.id, user_id=user_id).first():
        return None
    payer = groups.funding_manager(db, group.id)
    return payer if payer and payer != user_id else None


def share_payer(db, share_id: str | None, user_id: str) -> str | None:
    """The main manager paying for a member's AI use on this group share, else None."""
    from open_webui.models.library import LibraryGroupShare
    from open_webui.utils.library.groups import main_manager_id

    share = db.get(LibraryGroupShare, share_id) if share_id else None
    if share is None or share.revoked_at is not None:
        return None
    payer = main_manager_id(db, share.group_id)
    return payer if payer and payer != user_id else None
