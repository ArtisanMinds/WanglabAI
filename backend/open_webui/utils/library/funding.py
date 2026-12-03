"""Who pays for AI use in a research group's shared area.

Conversations about a paper shared in a group, and writing conversations in a group's project, are
paid by the group's main manager (the PI the site administrator designated), to encourage reading
and writing together. Work in a member's own library is paid by that member. Without a designated
main manager, everyone pays for their own use.
"""

from open_webui.env import ENABLE_LIBRARY
from open_webui.internal.db import get_db

GROUP_PAYER_UNAVAILABLE = "No PI is available to fund this group request. Contact the site administrator."


def require_group_payer(db, group_id: str):
    from fastapi import HTTPException
    from open_webui.models.users import User, UserModel
    from open_webui.utils.library.groups import funding_manager

    payer_id = funding_manager(db, group_id)
    payer = db.get(User, payer_id) if payer_id else None
    if payer is None or payer.role not in {"user", "admin"}:
        raise HTTPException(409, GROUP_PAYER_UNAVAILABLE)
    return UserModel.model_validate(payer)


def paper_task_group(db, paper) -> str | None:
    from open_webui.utils.library import groups

    metadata = paper.metadata_json or {}
    if share_id := metadata.get("group_share_id"):
        share, _ = groups.require_share(db, paper.user_id, share_id)
        return share.group_id
    if group_id := metadata.get("group_upload"):
        groups.require_member(db, paper.user_id, group_id)
        return group_id
    return None


def active_share_guide(db, paper, document):
    from open_webui.models.library import LibraryJob

    return db.query(LibraryJob).filter_by(user_id=paper.user_id, paper_id=paper.id, kind="guide").filter(
        LibraryJob.status.in_(("queued", "running", "paused")),
        LibraryJob.options["_source_revision"].as_string() == document.sha256,
    ).order_by(LibraryJob.created_at, LibraryJob.id).first()


def shared_guide_assignment(db, job_id, paper_id):
    from open_webui.models.library import LibraryGroupShare

    return db.query(LibraryGroupShare.data["guide_funding"]).filter_by(paper_id=paper_id).filter(
        LibraryGroupShare.data["guide_funding"]["job_id"].as_string() == job_id).scalar()


def adopt_shared_guide(db, paper, document, share):
    """Record the PI for an existing guide and settle charges already on the owner."""
    from open_webui.models.library import LibraryJob
    from open_webui.utils.credit.utils import MINIMUM_CHAT_BALANCE
    from open_webui.utils.library import groups

    payer_id = groups.funding_manager(db, share.group_id)
    if not payer_id or payer_id == paper.user_id:
        return
    metadata = paper.metadata_json or {}
    version = f"{document.sha256}:{document.parse_version}"
    published = groups._has_published_guide(paper, version)
    job_id = (metadata.get("guide") or {}).get("job_id") if published else None
    job = db.get(LibraryJob, job_id) if job_id else active_share_guide(db, paper, document)
    if job is None:
        automatic = metadata.get("auto_guide")
        if not published and automatic and not automatic.get("share_group_id"):
            paper.metadata_json = {**metadata, "auto_guide": {
                **automatic, "payer_id": payer_id, "share_group_id": share.group_id}}
        return
    options = job.options or {}
    if (job.user_id != paper.user_id or job.paper_id != paper.id or job.kind != "guide"
            or options.get("_source_revision") != document.sha256
            or options.get("_guide_group_id") or options.get("_payer_id")):
        return
    if shared_guide_assignment(db, job.id, paper.id):
        return
    assignment = {"payer_id": payer_id, "group_id": share.group_id, "share_id": share.id, "job_id": job.id}
    if job.status in {"queued", "running", "paused"}:
        share.data = {**share.data, "guide_funding": assignment}
        settle_shared_guide(db, job, assignment, minimum=MINIMUM_CHAT_BALANCE)
    else:
        settle_shared_guide(db, job, assignment, minimum=0)


def settle_shared_guide(db, job, assignment, *, minimum=None, through=None, apply=True):
    """Transfer the owner's settled charges for the guide included in this publication."""
    from decimal import Decimal

    from fastapi import HTTPException

    from open_webui.models.credits import (
        LIBRARY_GUIDE_TRANSFER_PREFIX, AddCreditForm, Credit, CreditLog, Credits, SetCreditFormDetail,
    )
    from open_webui.models.library import LibraryJob
    from open_webui.utils.library import service
    from open_webui.utils.new_api_billing import authoritative_new_api_cost, new_api_billed_cost

    payer = assignment["payer_id"]
    owner = job.user_id
    source = (job.options or {}).get("_source_revision")
    job_ids = {job.id}
    previous = job
    while previous.idempotency_key:
        parent_id = next((previous.idempotency_key[len(prefix):] for prefix in
                          (service.GUIDE_RETRY_KEY, service.LEGACY_GUIDE_RETRY_KEY)
                          if previous.idempotency_key.startswith(prefix)), None)
        if not parent_id or parent_id in job_ids:
            break
        previous = db.get(LibraryJob, parent_id)
        if (previous is None or previous.kind != "guide" or previous.user_id != owner
                or previous.paper_id != job.paper_id or previous.status not in {"failed", "partial", "completed"}
                or (previous.options or {}).get("_source_revision") != source):
            break
        job_ids.add(parent_id)

    receipts = db.query(CreditLog).filter(CreditLog.user_id == owner,
        CreditLog.detail["api_params"]["library_job_id"].as_string().in_(job_ids),
        CreditLog.idempotency_key.startswith("provider:"))
    if through is not None:
        receipts = receipts.filter(CreditLog.created_at <= through)
    amounts = []
    for receipt in receipts.order_by(CreditLog.id):
        usage = (receipt.detail or {}).get("usage")
        amount = new_api_billed_cost(usage) if authoritative_new_api_cost(usage) else None
        if amount:
            amounts.append((receipt, amount, f"{LIBRARY_GUIDE_TRANSFER_PREFIX}{receipt.id}"))
    if not amounts and not minimum:
        return 0, Decimal(0)

    wallets = db.query(Credit).filter(Credit.user_id.in_((owner, payer))).order_by(Credit.user_id)
    if apply:
        wallets = wallets.with_for_update()
    wallets = {wallet.user_id: wallet for wallet in wallets}
    transferred = {key for key, in db.query(CreditLog.idempotency_key).filter(
        CreditLog.user_id == owner,
        CreditLog.idempotency_key.in_([key for _, _, key in amounts]))}
    pending = [(receipt, amount, key) for receipt, amount, key in amounts if key not in transferred]
    total = sum((amount for _, amount, _ in pending), Decimal(0))
    credit = wallets[payer].credit if payer in wallets else Decimal(0)
    if minimum is not None and (credit < total or (minimum and credit - total <= minimum)):
        raise HTTPException(402, {"code": "group_funding_required", "message":
            "The group PI has insufficient balance to cover the shared guide. No credits were transferred. Contact the PI, then try again."})
    if not apply:
        return len(pending), total
    for receipt, amount, key in pending:
        params = {"reason": "library_share_guide", "group_id": assignment["group_id"],
                  "share_id": assignment["share_id"], "paper_id": job.paper_id, "source_credit_log_id": receipt.id,
                  "model": receipt.detail["api_params"].get("model", {})}
        for user_id, delta, desc in (
            (owner, amount, "Library guide refund for group sharing"),
            (payer, -amount, "Library guide charge for group sharing"),
        ):
            Credits.apply_credit_delta(db, AddCreditForm(user_id=user_id, amount=delta,
                detail=SetCreditFormDetail(desc=desc, api_params={**params, "credit_delta": str(delta)},
                                           usage={"total_price": str(-delta)})), key)
    return len(pending), total


def reconcile_published_guide(db, share_id, job_id, payer_id, *, apply=False):
    """Reconcile one verified historical share using its original guide and charge receipts."""
    from fastapi import HTTPException

    from open_webui.models.library import LibraryGroupShare, LibraryJob
    from open_webui.utils.library import groups, service

    share = db.get(LibraryGroupShare, share_id)
    if share is None:
        raise HTTPException(404, "Share not found")
    if apply:
        groups._lock_group(db, share.group_id)
        db.refresh(share)
    owner = (share.data or {}).get("published_by") or share.user_id
    paper = service.require_paper(db, owner, share.paper_id, lock=apply)
    document = service.require_document(db, paper)
    metadata = paper.metadata_json or {}
    guide = metadata.get("guide") or {}
    published = (share.data or {}).get("guide") or {}
    job = db.get(LibraryJob, job_id)
    version = f"{document.sha256}:{document.parse_version}"
    if (share.revoked_at is not None or share.document_id != document.id or share.sha256 != document.sha256
            or metadata.get("group_upload") or metadata.get("group_share_id")
            or not published.get("sections") or published.get("source_version") != version
            or guide.get("job_id") != job_id or guide.get("source_version") != version
            or job is None or job.kind != "guide" or job.status != "completed" or job.paper_id != paper.id
            or job.user_id != paper.user_id or job.updated_at > share.created_at
            or (job.result or {}).get("source_version") != version
            or (job.options or {}).get("_source_revision") != document.sha256
            or (job.options or {}).get("_payer_id") or (job.options or {}).get("_guide_group_id")):
        raise HTTPException(409, "Share and original personal guide do not match")
    if payer_id == owner or groups.funding_manager(db, share.group_id) != payer_id:
        raise HTTPException(409, "The group PI does not match")
    return settle_shared_guide(db, job, {"payer_id": payer_id, "group_id": share.group_id, "share_id": share.id},
                               minimum=0, through=share.created_at, apply=apply)


def guide_call_payer(job_id, paper_id, user):
    from open_webui.models.library import LibraryGroupShare
    from open_webui.models.users import User, UserModel
    from open_webui.utils.library import groups
    from open_webui.utils.library.service import get_db as get_library_db

    with get_library_db() as db:
        assignment = shared_guide_assignment(db, job_id, paper_id)
        if not assignment:
            return user
        group_id = assignment["group_id"]
        assigned_share = db.get(LibraryGroupShare, assignment["share_id"])
        groups.require_member(db, str(user.id), group_id)
        if (groups.funding_manager(db, group_id) != assignment["payer_id"] or not db.query(LibraryGroupShare.id).filter_by(
                group_id=group_id, paper_id=paper_id, sha256=assigned_share.sha256, revoked_at=None).first()):
            raise ValueError("group_payer_unavailable")
        payer = db.get(User, assignment["payer_id"])
        if payer is None:
            raise ValueError("group_payer_unavailable")
        return UserModel.model_validate(payer)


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
