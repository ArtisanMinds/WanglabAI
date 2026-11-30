"""Research-group endpoints under /api/v1/library; included by routers.library."""

import asyncio
import logging
import time
from datetime import date
from uuid import UUID

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, Request, Response, UploadFile
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from open_webui.internal.db import get_db
from open_webui.models.groups import Group, GroupForm, GroupMember, Groups, RESEARCH_GROUP_KIND, research_group_condition
from open_webui.models.library import LibraryGroupMember, LibraryGroupShare, LibraryJob, LibraryPaper
from open_webui.models.users import User, UserModel
from open_webui.utils.auth import get_admin_user, get_verified_user
from open_webui.routers.dsh_attachments import _composer_upload
from open_webui.utils.library import bibliography, groups, metadata, service, storage, supplements
from open_webui.utils.library.metadata import KeywordFilter

log = logging.getLogger(__name__)
router = APIRouter()


def _glossary(value):
    if len(value) > 300 or any(not key.strip() or len(key) > 200 or len(item) > 500 for key, item in value.items()):
        raise ValueError("Glossary exceeds the supported size")
    return {key.strip(): item.strip() for key, item in value.items()}


class MembersAdd(BaseModel):
    user_ids: list[str] = Field(min_length=1, max_length=50)


class MemberUpdate(BaseModel):
    profile: dict = Field(default_factory=dict)


Collection = Literal["shared", "output", "all"]
OutputRole = Literal["led", "participated"]
Published = Annotated[str, Field(pattern=f"^{groups.PUBLISHED.pattern}$")]


class ShareTags(BaseModel):
    tags: list[str] | None = Field(None, max_length=100)
    # Links shown with the paper in the group, such as the group's WeChat article about it.
    links: list[str] | None = Field(None, max_length=groups.MAX_SHARE_LINKS)

    @field_validator("tags")
    @classmethod
    def validate_tags(cls, tags):
        if tags is None:
            return None
        if any(not tag.strip() or len(tag) > 100 for tag in tags):
            raise ValueError("Tags must contain 1–100 characters")
        return list(dict.fromkeys(tag.strip() for tag in tags))


class ShareCreate(ShareTags):
    paper_id: str = Field(min_length=1, max_length=200)
    note: str = Field("", max_length=4000)
    include_translations: bool = True
    include_annotations: bool = False
    category: str = Field("", max_length=40)
    duplicate_policy: Literal["reject", "confirm", "add"] = "reject"
    # None publishes all of the paper's supplementary materials.
    supplement_ids: list[str] | None = Field(None, max_length=supplements.MAX_SUPPLEMENTS)
    # Attribute the share to another member of the group; the paper still comes from the submitter's library.
    sharer_id: str | None = Field(None, min_length=1, max_length=200)
    # Start the submitter's AI guide on the paper; the share fills in when it finishes.
    auto_guide: bool = False


class OutputFields(BaseModel):
    # Indices into the bibliography's authors; the role is chosen only while the paper has no author list.
    member_authors: list[Annotated[int, Field(ge=0)]] | None = Field(None, max_length=300)
    role: OutputRole | None = None
    published: Published | None = None


class OutputCreate(ShareCreate, OutputFields):
    pass


class ShareUpdate(ShareTags):
    model_config = ConfigDict(extra="forbid")
    category: str | None = Field(None, max_length=40)
    note: str | None = Field(None, max_length=4000)


class ShareDirectUpdate(ShareUpdate, OutputFields):
    created_at: int | None = Field(None, strict=True, gt=0)
    bib: dict | None = Field(None, max_length=40)

    @field_validator("bib")
    @classmethod
    def validate_bib(cls, bib):
        if bib is not None:
            if set(bib).difference(groups.EDITABLE_SHARE_BIB_FIELDS):
                raise ValueError("Choose shared bibliography fields")
            if "title" in bib and (not isinstance(bib["title"], str) or not bib["title"].strip()):
                raise ValueError("Enter a title")
            normalized = metadata.clean(bib)
            return {field: normalized.get(field, [] if field.startswith("keywords") else None) for field in bib}
        return bib


class ShareSearch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    keyword_filter: KeywordFilter | None = None
    query: str | None = Field(None, max_length=500)
    category: str | None = Field(None, max_length=40)
    article_type: bibliography.ArticleType | None = None
    days: int | None = Field(None, ge=1, le=366)
    tags: list[Annotated[str, Field(min_length=1, max_length=100)]] | None = Field(None, max_length=1000)
    author: str | None = Field(None, max_length=300)
    sharer: Annotated[str, Field(max_length=200)] | Annotated[list[Annotated[str, Field(min_length=1, max_length=200)]], Field(max_length=200)] | None = None
    collection: Collection = "all"
    role: OutputRole | None = None
    sort: Literal["newest", "oldest"] = "newest"
    offset: int = Field(0, ge=0)
    limit: int = Field(200, ge=1, le=200)


class ShareMetadataRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: Literal["metadata"]
    changes: ShareDirectUpdate


class ShareVersionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: Literal["version"]
    paper_id: str = Field(min_length=1, max_length=200)


class CommentCreate(BaseModel):
    content: str = Field(min_length=1, max_length=20_000)
    parent_id: str | None = Field(None, max_length=200)
    page_index: int | None = Field(None, ge=0)
    quote: str | None = Field(None, max_length=4000)
    mentions: list[str] = Field(default_factory=list, max_length=100)

    @field_validator("content")
    @classmethod
    def has_text(cls, value):
        if not value.strip():
            raise ValueError("Comment must contain text")
        return value


class GlossaryTable(BaseModel):
    id: str | None = Field(None, max_length=64)
    name: str = Field("", max_length=80)
    instructions: str = Field("", max_length=4000)
    terms: dict[str, str] = Field(default_factory=dict)

    @field_validator("terms")
    @classmethod
    def validate_terms(cls, value):
        return _glossary(value)


class GroupSettingsUpdate(BaseModel):
    glossaries: list[GlossaryTable] | None = Field(None, max_length=groups.MAX_GLOSSARIES)
    glossary: dict[str, str] | None = None
    translation_instructions: str | None = Field(None, max_length=4000)
    categories: list[str] | None = Field(None, max_length=30)
    guide_vocabulary: list[str] | None = None
    guide_vocabulary_base: list[str] | None = None
    affiliation_keywords: list[str] | None = Field(None, max_length=groups.MAX_AFFILIATION_KEYWORDS)

    @field_validator("affiliation_keywords")
    @classmethod
    def validate_affiliation_keywords(cls, value):
        if value is None:
            return None
        cleaned = list(dict.fromkeys(" ".join(item.split()) for item in value if item.strip()))
        if any(len(item) > 200 for item in cleaned):
            raise ValueError("Affiliation keywords are limited to 200 characters")
        return cleaned

    @field_validator("categories")
    @classmethod
    def validate_categories(cls, value):
        if value is None:
            return None
        cleaned = list(dict.fromkeys(item.strip() for item in value if item.strip()))
        if any(len(item) > 40 for item in cleaned):
            raise ValueError("Category names are limited to 40 characters")
        return cleaned

    @field_validator("glossary")
    @classmethod
    def validate_glossary(cls, value):
        return value if value is None else _glossary(value)


class ManagerUpdate(BaseModel):
    manager: bool


class MemberIdentityUpdate(BaseModel):
    identity: str = Field(max_length=40)


class RoleUpdate(BaseModel):
    role: Literal["manager", "member"]


class ResearchGroupDetails(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    description: str = Field("", max_length=4000)
    section: str = Field("", max_length=80)

    @field_validator("name")
    @classmethod
    def validate_name(cls, value):
        if not value.strip():
            raise ValueError("A group name is required")
        return value.strip()


class ResearchGroupAssignment(BaseModel):
    # "main" is the main manager, the only manager the site administrator appoints; "manager" keeps a co-manager.
    role: Literal["main", "manager", "member"]
    identity: str = Field("", max_length=40)
    details: ResearchGroupDetails | None = None
    create_id: UUID | None = None
    group_id: str | None = Field(None, min_length=1, max_length=200)


class VersionUpdate(BaseModel):
    paper_id: str = Field(min_length=1, max_length=200)


class TermProposal(BaseModel):
    table_id: str | None = Field(None, max_length=64)
    term: str = Field(min_length=1, max_length=200)
    translation: str = Field("", max_length=500)
    note: str = Field("", max_length=1000)


class ProposalDecision(BaseModel):
    """Approve, reject, or "other": reply without deciding. `approve` is the older form of the first two."""
    decision: Literal["approve", "reject", "other"] | None = None
    approve: bool | None = None
    reply: str = Field("", max_length=groups.MAX_REPLY)

    @property
    def outcome(self) -> str:
        if self.decision:
            return self.decision
        if self.approve is None:
            raise HTTPException(422, "Choose a decision")
        return "approve" if self.approve else "reject"


class JoinDecision(BaseModel):
    approve: bool


def _target_language(db, user_id):
    return service.settings_dict(db, user_id)["target_language"]


@router.get("/groups")
def list_groups(user=Depends(get_verified_user)):
    with get_db() as db:
        return {"items": groups.group_summaries(db, groups.research_groups(db, str(user.id)), str(user.id))}


@router.get("/groups/{group_id}")
def get_group(group_id: str, user=Depends(get_verified_user)):
    with get_db() as db:
        group, _ = groups.require_member(db, str(user.id), group_id)
        return {**groups.group_summary(db, group, str(user.id)), "settings": groups.group_settings(db, group_id)}


@router.get("/groups/{group_id}/members")
def list_members(group_id: str, days: int | None = None, period: Literal["last_week", "1w", "2w", "4w", "all", "custom_weeks"] | None = None,
                 start_week: str | None = Query(None, pattern=r"^\d{4}-W\d{2}$"),
                 end_week: str | None = Query(None, pattern=r"^\d{4}-W\d{2}$"), user=Depends(get_verified_user)):
    if days not in (None, 7, 14, 30):
        raise HTTPException(422, "Choose 7, 14 or 30 days")
    with get_db() as db:
        _, role = groups.require_member(db, str(user.id), group_id)
        return {"items": groups.list_members(db, group_id, viewer_role=role, days=days, period=period, start_week=start_week, end_week=end_week)}


@router.get("/groups/{group_id}/candidates")
def member_candidates(group_id: str, query: str = Query("", max_length=200), user=Depends(get_verified_user)):
    with get_db() as db:
        groups.require_manager(db, str(user.id), group_id)
        return {"items": groups.search_users(db, query, exclude_group_id=group_id)}


def _membership_changed():
    from open_webui.routers.groups import _invalidate_model_access
    _invalidate_model_access()


@router.post("/groups/{group_id}/members")
def add_members(group_id: str, form: MembersAdd, user=Depends(get_verified_user)):
    with get_db() as db:
        groups.require_manager(db, str(user.id), group_id)
        groups.add_members(db, group_id, list(dict.fromkeys(form.user_ids)), actor=str(user.id))
        db.commit()
        _, role = groups.require_member(db, str(user.id), group_id)
        items = groups.list_members(db, group_id, viewer_role=role)
    _membership_changed()
    return {"items": items}


@router.delete("/groups/{group_id}/members/{member_id}")
def remove_member(group_id: str, member_id: str, user=Depends(get_verified_user)):
    with get_db() as db:
        groups.require_manager(db, str(user.id), group_id)
        groups.remove_members(db, group_id, [member_id], acting_user_id=str(user.id))
        db.commit()
    _membership_changed()
    return {"removed": True}


@router.patch("/groups/{group_id}/members/{member_id}")
def update_member(group_id: str, member_id: str, form: MemberUpdate, user=Depends(get_verified_user)):
    with get_db() as db:
        groups.require_manager(db, str(user.id), group_id)
        if db.query(GroupMember.id).filter_by(group_id=group_id, user_id=member_id).first() is None:
            raise HTTPException(404, "This user is not a member of the group")
        groups.update_profile(db, group_id, member_id, form.profile)
        db.commit()
        return next(item for item in groups.list_members(db, group_id, viewer_role="manager") if item["user_id"] == member_id)


@router.put("/groups/{group_id}/members/{member_id}/role")
def update_member_role(group_id: str, member_id: str, form: RoleUpdate, user=Depends(get_verified_user)):
    with get_db() as db:
        groups.require_manager(db, str(user.id), group_id)
        groups.change_role(db, group_id, member_id, form.role, actor=str(user.id))
        db.commit()
        return next(item for item in groups.list_members(db, group_id, viewer_role="manager") if item["user_id"] == member_id)


@router.get("/groups/{group_id}/join-requests")
def list_join_requests(group_id: str, user=Depends(get_verified_user)):
    with get_db() as db:
        groups.require_manager(db, str(user.id), group_id)
        return {"items": groups.list_join_requests(db, group_id)}


@router.post("/groups/{group_id}/join-requests/{request_id}")
def decide_join_request(group_id: str, request_id: str, form: JoinDecision, user=Depends(get_verified_user)):
    with get_db() as db:
        result = groups.decide_join(db, str(user.id), group_id, request_id, form.approve)
        db.commit()
    if result["status"] == "approved":
        _membership_changed()
    return result


@router.get("/groups/{group_id}/log")
def group_log(group_id: str, share_id: str | None = Query(None, max_length=200),
              member: str | None = Query(None, max_length=200), action: str | None = Query(None, max_length=20),
              since: int | None = Query(None, ge=0), until: int | None = Query(None, ge=0),
              offset: int = Query(0, ge=0), limit: int = Query(100, ge=1, le=200), user=Depends(get_verified_user)):
    with get_db() as db:
        return groups.list_log(db, group_id, str(user.id), share_id=share_id, member=member, action=action,
                               since=since, until=until, offset=offset, limit=limit)


@router.get("/groups/{group_id}/settings")
def get_group_settings(group_id: str, user=Depends(get_verified_user)):
    with get_db() as db:
        groups.require_member(db, str(user.id), group_id)
        return groups.group_settings(db, group_id)


@router.get("/groups/{group_id}/proposals")
def list_proposals(group_id: str, user=Depends(get_verified_user)):
    """Managers review every pending term suggestion; members see their own."""
    with get_db() as db:
        _, role = groups.require_member(db, str(user.id), group_id)
        items = groups.proposals(db, group_id, status=None)
        if role != "manager":
            items = [item for item in items if item["user_id"] == str(user.id)]
        return {"items": items[:200]}


@router.post("/groups/{group_id}/proposals")
def create_proposal(group_id: str, form: TermProposal, user=Depends(get_verified_user)):
    with get_db() as db:
        item = groups.propose_term(db, str(user.id), group_id, term=form.term, translation=form.translation, note=form.note,
                                   table_id=form.table_id)
        db.commit()
        return item


@router.post("/groups/{group_id}/proposals/{proposal_id}")
def decide_proposal(group_id: str, proposal_id: str, form: ProposalDecision, user=Depends(get_verified_user)):
    with get_db() as db:
        item = groups.decide_proposal(db, str(user.id), group_id, proposal_id, form.outcome, form.reply)
        db.commit()
        return {**item, "settings": groups.group_settings(db, group_id)}


@router.get("/groups/{group_id}/stats")
def group_stats(group_id: str, period: Literal["1w", "last_week", "2w", "4w", "all", "custom_weeks", "7d", "14d", "30d", "last_month", "custom"] = "1w",
                start: date | None = None, end: date | None = None,
                start_week: str | None = Query(None, pattern=r"^\d{4}-W\d{2}$"),
                end_week: str | None = Query(None, pattern=r"^\d{4}-W\d{2}$"),
                article_type: bibliography.ArticleType | None = None, user=Depends(get_verified_user)):
    with get_db() as db:
        groups.require_member(db, str(user.id), group_id)
        return groups.group_stats(db, group_id, period, start, end, start_week, end_week, article_type=article_type)


@router.get("/groups/{group_id}/outputs/suggestion")
def output_suggestion(group_id: str, paper_id: str = Query(min_length=1, max_length=200), user=Depends(get_verified_user)):
    with get_db() as db:
        return groups.output_suggestion(db, str(user.id), group_id, paper_id)


@router.get("/groups/{group_id}/outputs/stats")
def output_stats(group_id: str, year: int | None = Query(None, ge=1800, le=2200),
                 role: Literal["led", "participated"] | None = None,
                 position: list[Literal["first", "co_first", "corresponding", "other", "unattributed"]] | None = Query(None),
                 article_type: bibliography.ArticleType | None = None,
                 page: int = Query(1, ge=1), user=Depends(get_verified_user)):
    with get_db() as db:
        groups.require_member(db, str(user.id), group_id)
        return groups.output_stats(db, group_id, year, role=role, position=position, page=page, article_type=article_type)


@router.get("/groups/{group_id}/outputs/relation")
def sharing_and_outputs(group_id: str, user=Depends(get_verified_user)):
    with get_db() as db:
        groups.require_member(db, str(user.id), group_id)
        return groups.sharing_and_outputs(db, group_id)


@router.post("/groups/{group_id}/outputs")
async def create_output(request: Request, group_id: str, form: OutputCreate, background_tasks: BackgroundTasks,
                        user=Depends(get_verified_user)):
    return await _create_share(request, background_tasks, user, group_id, form, collection="output",
                               output=form.model_dump(include={"member_authors", "role", "published"}))


async def _create_share(request, background_tasks, user, group_id, form, **extra):
    from open_webui.routers.library import _auto_guide
    from open_webui.utils.library.funding import active_share_guide

    def create():
        with get_db() as db:
            guide = {}
            if form.auto_guide:
                # Asked for before the publication snapshot, so the share waits for the guide.
                groups.require_member(db, str(user.id), group_id)
                groups._lock_group(db, group_id)
                paper = service.require_paper(db, str(user.id), form.paper_id, lock=True)
                document = service.require_document(db, paper)
                # The member's guide on a group paper is billed to the group's PI, when there is one.
                payer = _payer(db, group_id, user)
                if (paper.metadata_json or {}).get("auto_guide") or active_share_guide(db, paper, document):
                    guide = {"guide": "started"}
                else:
                    guide = _auto_guide(request, user, db, paper, document, share_group_id=group_id,
                                        payer=payer if str(payer.id) != str(user.id) else None)
            return _publish(db, user, group_id, form.paper_id, guide=guide, note=form.note,
                include_translations=form.include_translations, include_annotations=form.include_annotations,
                category=form.category, tags=form.tags, duplicate_policy=form.duplicate_policy,
                supplement_ids=form.supplement_ids, sharer_id=form.sharer_id, links=form.links, **extra)

    return await _published(request, background_tasks, user, *await asyncio.to_thread(create))


def _publish(db, user, group_id, paper_id, *, guide, **options):
    """Create the share, commit, then queue an AI guide asked for on a paper whose text is ready."""
    share, synced = groups.share_paper(db, str(user.id), group_id, paper_id, **options)
    db.commit()
    member = UserModel.model_validate(db.get(User, options["sharer_id"])) if synced else None
    result = {**groups.share_dict(db, share, viewer_id=str(user.id)), **guide}
    document_id = db.get(LibraryPaper, paper_id).document_id
    owner = options.get("owner_id") or str(user.id)
    jobs = service.start_auto_guides(owner, document_id) if guide.get("guide") == "started" else []
    return result, synced, member, jobs


def _payer(db, group_id: str, user) -> UserModel:
    """The group's own papers are processed on, and billed to, the main manager's account (the PI);
    without a designated main manager, the member doing the work pays."""
    payer = groups.funding_manager(db, group_id)
    return UserModel.model_validate(db.get(User, payer)) if payer else user


async def _published(request, background_tasks, user, result, synced, member, jobs, *, runner=None):
    from open_webui.routers.library import _mirror, _schedule

    for job in jobs:
        _schedule(background_tasks, request, runner or user, job)
    if synced:
        # Like the member saving it themselves: their bookshelf copy gets its workspace file and processing.
        if not synced["already"]:
            await _mirror(request, member, synced["id"])
        if synced.get("job"):
            _schedule(background_tasks, request, member, synced["job"])
    return result


@router.post("/groups/{group_id}/upload")
async def upload_to_group(request: Request, group_id: str, background_tasks: BackgroundTasks,
                          file: UploadFile = Depends(_composer_upload),
                          collection: Literal["shared", "output"] = "shared",
                          article_type: bibliography.ArticleType | None = None,
                          role: OutputRole | None = None,
                          published: Published | None = None,
                          tags: list[str] | None = Query(None, max_length=100), tags_edited: bool = False,
                          note: str = Query("", max_length=4000),
                          sharer_id: str | None = Query(None, min_length=1, max_length=200),
                          links: list[str] | None = Query(None, max_length=groups.MAX_SHARE_LINKS),
                          auto_guide: bool = True, duplicate_policy: Literal["confirm", "add"] = "confirm",
                          citation_repair_model_id: str | None = Query(None, min_length=1, max_length=300),
                          citation_repair_budget: float | None = Query(None, ge=0, allow_inf_nan=False),
                          user=Depends(get_verified_user)):
    return await publish_group_upload(request, group_id, background_tasks, file, user, collection=collection,
        role=role, published=published, tags=tags, tags_edited=tags_edited, note=note, sharer_id=sharer_id,
        article_type=article_type,
        links=links, auto_guide=auto_guide, duplicate_policy=duplicate_policy,
        citation_repair_model_id=citation_repair_model_id, citation_repair_budget=citation_repair_budget)


async def publish_group_upload(request, group_id, background_tasks, file, user, *, collection="shared",
                               role=None, published=None, tags=None, tags_edited=False, note="", sharer_id=None,
                               links=None, auto_guide=True, duplicate_policy="confirm", archive_as_group=False,
                               citation_repair_model_id=None, citation_repair_budget=None,
                               sharer_name=None, created_at=None, article_type=None):
    """Publish a direct group upload using the payer's source paper and queue its processing."""
    from open_webui.routers.library import _auto_guide, _parse_job

    historical = archive_as_group and collection == "shared"
    if historical:
        groups._check_share_time(created_at)
    elif archive_as_group and (collection != "output" or sharer_id is not None):
        raise HTTPException(422, "Group archives must be group papers without a personal sharer")
    if collection == "output" and role is None:
        raise HTTPException(422, "Choose whether the group led or participated in this paper")
    try:
        tags = ShareTags.validate_tags([] if tags is None and tags_edited else tags)
    except ValueError as error:
        raise HTTPException(422, str(error)) from error
    stored = await asyncio.to_thread(storage.store_pdf, file.file, file.filename)

    def create():
        try:
            with get_db() as db:
                groups.require_member(db, str(user.id), group_id)
                groups._lock_group(db, group_id)
                payer = _payer(db, group_id, user)
                paper, document = service.group_upload_paper(db, payer.id, stored, group_id)
                if article_type is not None:
                    current = (paper.metadata_json or {}).get("bib") or {}
                    bib = metadata.user_edit(current, {**current, "article_type": article_type})
                    bib["edited"] = sorted(set(bib.get("edited") or []) | {"article_type"})
                    paper.metadata_json = {**(paper.metadata_json or {}), "bib": bib}
                job = _parse_job(db, payer.id, paper, document, group_id=group_id)
                guide = _auto_guide(request, payer, db, paper, document, uploader=None if archive_as_group else user,
                                    group_id=group_id, citation_repair_model_id=citation_repair_model_id,
                                    citation_repair_budget=citation_repair_budget) if auto_guide else {}
                output = {"collection": "output", "output": {"role": role, "published": published}} if collection == "output" else {}
                result, synced, member, jobs = _publish(db, user, group_id, paper.id, guide=guide, note=note,
                    include_translations=True, include_annotations=False, tags=tags, duplicate_policy=duplicate_policy,
                    sharer_id=sharer_id if collection == "shared" else None, owner_id=payer.id, links=links,
                    archive_as_group=archive_as_group, sharer_name=sharer_name, created_at=created_at, **output)
                return (result, synced, member, [*([service.record_dict(job)] if job else []), *jobs]), payer
        except BaseException:
            storage.discard_staged_pdf(stored)
            raise

    published_share, payer = await asyncio.to_thread(create)
    return await _published(request, background_tasks, user, *published_share, runner=payer)


@router.post("/groups/shares/{share_id}/jobs/{job_id}/retry")
async def retry_share_guide(request: Request, share_id: str, job_id: str,
                            background_tasks: BackgroundTasks, user=Depends(get_verified_user)):
    from open_webui.models.storage import _begin_sqlite_write
    from open_webui.routers.library import _schedule

    def enqueue():
        with get_db() as db:
            _begin_sqlite_write(db)
            share, _ = groups._lock_share(db, str(user.id), share_id)
            original = db.query(LibraryJob).filter_by(id=job_id, paper_id=share.paper_id, kind="guide").first()
            if original is None or str(user.id) not in {share.user_id, original.user_id}:
                raise HTTPException(404, "Task not found")
            paper = service.require_paper(db, original.user_id, share.paper_id, lock=True)
            if (share.paper_id != paper.id or share.document_id != paper.document_id
                    or share.sha256 != (original.options or {}).get("_source_revision")):
                raise HTTPException(409, "The original guide's PDF has changed")
            if ((original.options or {}).get("_guide_group_id") != share.group_id
                    and (paper.metadata_json or {}).get("group_upload") != share.group_id):
                raise HTTPException(404, "Task not found")
            job, created = service.retry_guide_job(db, original.user_id, job_id)
            owner = UserModel.model_validate(db.get(User, job.user_id))
            db.commit()
            return service.record_dict(job), created, owner

    job, created, owner = await asyncio.to_thread(enqueue)
    if created:
        _schedule(background_tasks, request, owner, job)
    return {"id": job["id"], "status": job["status"]}


@router.get("/groups/{group_id}/share-requests")
def list_share_requests(group_id: str, user=Depends(get_verified_user)):
    with get_db() as db:
        return {"items": groups.list_share_requests(db, str(user.id), group_id)}


@router.post("/groups/shares/{share_id}/requests")
def submit_share_request(share_id: str, form: ShareMetadataRequest | ShareVersionRequest, user=Depends(get_verified_user)):
    with get_db() as db:
        item = groups.submit_share_request(db, str(user.id), share_id,
            **form.model_dump(exclude_none=True))
        db.commit()
        return item


@router.post("/groups/{group_id}/share-requests/{request_id}")
def decide_share_request(group_id: str, request_id: str, form: ProposalDecision, user=Depends(get_verified_user)):
    with get_db() as db:
        item = groups.decide_share_request(db, str(user.id), group_id, request_id, form.outcome, form.reply)
        db.commit()
        return item


@router.put("/groups/{group_id}/settings")
def put_group_settings(group_id: str, form: GroupSettingsUpdate, user=Depends(get_verified_user)):
    with get_db() as db:
        groups.require_manager(db, str(user.id), group_id)
        result = groups.save_group_settings(db, group_id, str(user.id), form.model_dump(exclude_none=True))
        db.commit()
        return result


@router.get("/groups/{group_id}/tags")
def list_group_tags(group_id: str, user=Depends(get_verified_user)):
    with get_db() as db:
        groups.require_member(db, str(user.id), group_id)
        tags = groups.group_tags(db, group_id)
        used = {tag["name"] for tag in tags}
        vocabulary = groups.group_settings(db, group_id)["guide_vocabulary"]
        return {"items": [*tags, *({"name": name, "count": 0} for name in vocabulary if name not in used)]}


@router.get("/groups/{group_id}/vocabulary/suggestions")
def get_vocabulary_suggestions(group_id: str, user=Depends(get_verified_user)):
    with get_db() as db:
        groups.require_manager(db, str(user.id), group_id)
        return {"items": groups.vocabulary_suggestions(db, group_id)}


@router.get("/groups/{group_id}/papers/{paper_id}/suggested-tags")
def get_suggested_tags(group_id: str, paper_id: str, user=Depends(get_verified_user)):
    with get_db() as db:
        user_id = str(user.id)
        groups.require_member(db, user_id, group_id)
        paper = service.require_paper(db, user_id, paper_id)
        return {"items": groups.suggested_tags(db, group_id, paper)}


@router.get("/groups/{group_id}/shares")
def list_shares(group_id: str, query: str | None = Query(None, max_length=500),
                category: str | None = Query(None, max_length=40), days: int | None = Query(None, ge=1, le=366),
                article_type: bibliography.ArticleType | None = None,
                tags: list[str] | None = Query(None, max_length=100), sort: Literal["newest", "oldest"] = "newest",
                author: str | None = Query(None, max_length=300), sharer: list[str] | None = Query(None, max_length=200),
                collection: Collection = "all", role: OutputRole | None = None,
                offset: int = Query(0, ge=0), limit: int = Query(200, ge=1, le=200), user=Depends(get_verified_user)):
    return _search_shares(group_id, str(user.id), query=query, category=category, days=days, tags=tags, sort=sort,
                          author=author, sharer=sharer, collection=collection, role=role, offset=offset, limit=limit,
                          article_type=article_type)


@router.post("/groups/{group_id}/shares/search")
def search_shares(group_id: str, form: ShareSearch, user=Depends(get_verified_user)):
    return _search_shares(group_id, str(user.id), **form.model_dump())


def _search_shares(group_id, user_id, **filters):
    with get_db() as db:
        groups.require_member(db, user_id, group_id)
        groups.settle_finished(db, group_id)
        db.commit()
        author_index = groups.group_author_index(db, group_id, filters["collection"])
        result = groups.list_shares(db, group_id, user_id, target_language=_target_language(db, user_id),
                                    author_index=author_index, **filters)
        return {**result, **groups.group_facets(db, group_id, filters["collection"], author_index=author_index)}


@router.post("/groups/{group_id}/shares")
async def create_share(request: Request, group_id: str, form: ShareCreate, background_tasks: BackgroundTasks,
                       user=Depends(get_verified_user)):
    return await _create_share(request, background_tasks, user, group_id, form)


@router.patch("/groups/shares/{share_id}")
def update_share(share_id: str, form: ShareDirectUpdate, user=Depends(get_verified_user)):
    changes = form.model_dump(exclude_none=True)
    if "published" in form.model_fields_set:
        changes["published"] = form.published
    with get_db() as db:
        share = groups.update_share(db, str(user.id), share_id, changes)
        db.commit()
        return {**groups.share_dict(db, share, viewer_id=str(user.id)), "bib": groups.share_bib_for_edit(share)}


@router.get("/groups/shares/{share_id}")
def read_share(share_id: str, user=Depends(get_verified_user)):
    with get_db() as db:
        share, role = groups.require_share(db, str(user.id), share_id)
        return {**groups.share_dict(db, share, viewer_id=str(user.id)), "bib": groups.share_bib_for_edit(share),
                "can_edit": role == "manager"}


@router.get("/groups/shares/{share_id}/citation")
def share_citation(share_id: str, format: Literal["bibtex", "ris", "csljson", "gbt7714", "apa"] | None = None,
                   user=Depends(get_verified_user)):
    with get_db() as db:
        share, _ = groups.require_share(db, str(user.id), share_id)
        title = share.title
        bib = {**groups.share_bibliography(share), "title": title}
    if format is None:
        return {"formats": bibliography.citations(title, bib)}
    text, mime, extension = bibliography.export([(title, bib)], format)
    name = f"library-{time.strftime('%Y%m%d')}.{extension}"
    return Response(text.encode("utf-8"), media_type=mime if "charset" in mime else f"{mime}; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="{name}"'})


@router.put("/groups/shares/{share_id}/version")
def update_share_version(share_id: str, form: VersionUpdate, user=Depends(get_verified_user)):
    with get_db() as db:
        share = groups.update_version(db, str(user.id), share_id, form.paper_id)
        db.commit()
        return groups.share_dict(db, share, viewer_id=str(user.id))


@router.get("/notifications")
def list_notifications(unread: bool = False, user=Depends(get_verified_user)):
    with get_db() as db:
        items = groups.list_notifications(db, str(user.id), unread_only=unread)
        return {"items": items, "unread": sum(not item["read"] for item in items)}


class NotificationsRead(BaseModel):
    ids: list[str] | None = Field(None, max_length=200)


@router.post("/notifications/read")
def read_notifications(form: NotificationsRead, user=Depends(get_verified_user)):
    with get_db() as db:
        count = groups.mark_notifications_read(db, str(user.id), form.ids)
        db.commit()
    return {"updated": count}


@router.delete("/groups/shares/{share_id}")
def revoke_share(share_id: str, user=Depends(get_verified_user)):
    with get_db() as db:
        share = groups.revoke_share(db, str(user.id), share_id)
        db.commit()
        supplements.release(db, [item["sha256"] for item in supplements.items_of(share)])
    return {"removed": True}


@router.get("/groups/shares/{share_id}/supplements")
def list_share_supplements(share_id: str, background_tasks: BackgroundTasks, user=Depends(get_verified_user), files_only: bool = False):
    with get_db() as db:
        record = db.query(LibraryGroupShare.group_id, LibraryGroupShare.data["supplements"]).filter_by(
            id=share_id, revoked_at=None).first()
        if record is None:
            raise HTTPException(404, "Shared paper not found")
        group_id, items = record
        _, role = groups.require_member(db, str(user.id), group_id)
        items = items or []
        if files_only:
            rows = [supplements.file_info(item) for item in items]
        else:
            if supplements.unmeasured(items):
                background_tasks.add_task(supplements.measure, LibraryGroupShare, share_id)
            processor = groups.funding_manager(db, group_id) if any(map(supplements.indexed, items)) else None
            rows = supplements.public_items(db, str(user.id), items, processor_id=processor)
        return {"items": rows, "can_edit": True, "can_remove": role == "manager"}


def _share_supplement(user, share_id, item, *, process=True):
    jobs, payer = [], None
    with get_db() as db:
        share, _ = groups.require_share(db, str(user.id), share_id)
        if process and supplements.indexed(item):
            payer = _payer(db, share.group_id, user)
            origin = {"share_id": share.id, "supplement_id": item["id"], "title": share.title}
            jobs = supplements.index_paper(db, str(payer.id), item, origin)
            db.commit()
        processor = groups.funding_manager(db, share.group_id) if supplements.indexed(item) else None
        return supplements.public_items(db, str(user.id), [item], processor_id=processor)[0], jobs, payer


@router.post("/groups/shares/{share_id}/supplements")
async def upload_share_supplement(request: Request, share_id: str, background_tasks: BackgroundTasks,
                                  name: str = Query(min_length=1, max_length=255),
                                  processing: Literal["translate", "archive", "index"] | None = None,
                                  category: Literal["wechat"] | None = None,
                                  user=Depends(get_verified_user)):
    return await publish_group_supplement(request, share_id, background_tasks, user, name=name,
                                          processing=processing, category=category)


async def publish_group_supplement(request, share_id, background_tasks, user, *, name, processing=None,
                                   category=None, archive_as_group=False):
    """Add a streamed attachment to a published share, and queue processing when requested."""
    from open_webui.routers.library import _schedule

    declared = supplements.declared_size(request)

    def admit():
        with get_db() as db:
            share = groups.supplement_editor(db, str(user.id), share_id)
            if declared:
                groups.check_quota(db, share.group_id, files=[{"sha256": "incoming", "size": declared}])

    def commit():
        with get_db() as db:
            item = groups.add_share_supplement(db, str(user.id), share_id, staged, processing, category,
                                               archive_as_group=archive_as_group)
            db.commit()
            return item

    await asyncio.to_thread(admit)
    staged = await supplements.stage(request, name)
    item = await asyncio.to_thread(supplements.retain, staged, commit)
    result, jobs, payer = await asyncio.to_thread(_share_supplement, user, share_id, item)
    for job in jobs:
        _schedule(background_tasks, request, payer, job)
    if supplements.unmeasured([item]):
        background_tasks.add_task(supplements.measure, LibraryGroupShare, share_id)
    return result


class ShareSupplementUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    processing: Literal["translate", "archive", "index"] | None = None
    name: str | None = Field(None, min_length=1, max_length=255)


@router.patch("/groups/shares/{share_id}/supplements/{supplement_id}")
async def update_share_supplement(request: Request, share_id: str, supplement_id: str, form: ShareSupplementUpdate,
                                  background_tasks: BackgroundTasks, user=Depends(get_verified_user)):
    """Whoever added the file, or a manager, can rename the attachment or change local indexing."""
    from open_webui.routers.library import _schedule

    def update():
        with get_db() as db:
            item = groups.update_share_supplement(db, str(user.id), share_id, supplement_id, form.processing, name=form.name)
            db.commit()
            return item

    item = await asyncio.to_thread(update)
    result, jobs, payer = await asyncio.to_thread(_share_supplement, user, share_id, item,
                                           process=form.processing == "index")
    for job in jobs:
        _schedule(background_tasks, request, payer, job)
    return result


@router.delete("/groups/shares/{share_id}/supplements/{supplement_id}")
def remove_share_supplement(share_id: str, supplement_id: str, user=Depends(get_verified_user)):
    with get_db() as db:
        sha256 = groups.remove_share_supplement(db, str(user.id), share_id, supplement_id)
        db.commit()
        supplements.release(db, [sha256])
    return {"removed": True}


@router.api_route("/groups/shares/{share_id}/supplements/{supplement_id}/content", methods=["GET", "HEAD"])
def share_supplement_content(share_id: str, supplement_id: str, download: bool = False, user=Depends(get_verified_user)):
    with get_db() as db:
        share, _ = groups.require_share(db, str(user.id), share_id)
        return supplements.response(supplements.find(supplements.items_of(share), supplement_id), download=download)


@router.post("/groups/shares/{share_id}/supplements/{supplement_id}/paper")
async def open_share_supplement(request: Request, share_id: str, supplement_id: str, background_tasks: BackgroundTasks,
                                user=Depends(get_verified_user)):
    """The reader for a PDF supplementary material, beside the share (not on a bookshelf): a copy of the
    group's processing when it has one, never processed again; otherwise the member's own paper (parsed only)."""
    from open_webui.routers.library import _schedule

    def create():
        with get_db() as db:
            copied = groups.read_share_supplement(db, str(user.id), share_id, supplement_id)
            if copied is not None:
                db.commit()
                return copied
            share, _ = groups.require_share(db, str(user.id), share_id)
            item = supplements.find(supplements.items_of(share), supplement_id)
            paper, document, job, _ = supplements.open_as_paper(
                db, str(user.id), item, {"share_id": share_id, "supplement_id": supplement_id, "title": share.title})
            db.commit()
            return {**service.paper_dict(paper, document), "job": service.record_dict(job) if job else None}

    result = await asyncio.to_thread(create)
    if result["job"]:
        _schedule(background_tasks, request, user, result["job"])
    return result


@router.post("/groups/shares/{share_id}/library")
async def add_share_to_library(request: Request, share_id: str, background_tasks: BackgroundTasks,
                               user=Depends(get_verified_user), identity_only: bool = False):
    from open_webui.routers.library import _schedule

    def add():
        with get_db() as db:
            result, created = groups.open_share(db, str(user.id), share_id)
            db.commit()
            return result, created

    result, _ = await asyncio.to_thread(add)
    # A group reading entry is not mirrored into the member's workspace; the shared PDF is stored once.
    if result.get("job"):
        _schedule(background_tasks, request, user, result["job"])
    return {"id": result["id"]} if identity_only else result


class ShareSave(BaseModel):
    folder_id: str | None = Field(None, max_length=200)


@router.post("/groups/shares/{share_id}/save")
async def save_share_to_library(request: Request, share_id: str, form: ShareSave, background_tasks: BackgroundTasks,
                                user=Depends(get_verified_user)):
    """Add a shared paper to the member's own bookshelf; `already` when they own the same PDF."""
    from open_webui.routers.library import _mirror, _schedule

    def save():
        with get_db() as db:
            result, already = groups.save_share(db, str(user.id), share_id, form.folder_id)
            db.commit()
            return result, already

    result, already = await asyncio.to_thread(save)
    if not already:
        # Like an uploaded paper, a saved paper gets its workspace file on the bookshelf.
        result.update(await _mirror(request, user, result["id"]))
    if result.get("job"):
        _schedule(background_tasks, request, user, result["job"])
    return {**result, "already": already}


@router.get("/groups/shares/{share_id}/comments")
def list_comments(share_id: str, user=Depends(get_verified_user)):
    with get_db() as db:
        groups.require_share(db, str(user.id), share_id)
        return {"items": groups.list_comments(db, share_id)}


@router.post("/groups/shares/{share_id}/comments")
def create_comment(share_id: str, form: CommentCreate, user=Depends(get_verified_user)):
    with get_db() as db:
        row = groups.add_comment(db, str(user.id), share_id, content=form.content, parent_id=form.parent_id,
                                 page_index=form.page_index, anchor={"quote": form.quote} if form.quote else None,
                                 mentions=form.mentions)
        db.commit()
        return groups.comment_dict(db, row, names={str(user.id): user.name})


@router.delete("/groups/comments/{comment_id}")
def delete_comment(comment_id: str, user=Depends(get_verified_user)):
    with get_db() as db:
        groups.delete_comment(db, str(user.id), comment_id)
        db.commit()
    return {"deleted": True}


@router.get("/papers/{paper_id}/discussion")
def paper_discussion(paper_id: str, user=Depends(get_verified_user)):
    with get_db() as db:
        paper = service.require_paper(db, str(user.id), paper_id)
        mine = groups.research_groups(db, str(user.id))
        names = {group.id: group.name for group in mine}
        return {"items": [{**groups.share_dict(db, share, viewer_id=str(user.id)), "group_name": names.get(share.group_id, ""),
                           "comments": groups.list_comments(db, share.id)}
                          for share in groups.shares_for_paper(db, str(user.id), paper)],
                "groups": groups.group_summaries(db, mine, str(user.id))}


@router.get("/admin/research-groups")
def research_group_overview(query: str = Query("", max_length=200), offset: int = Query(0, ge=0),
                            limit: int = Query(30, ge=1, le=100), user=Depends(get_admin_user)):
    with get_db() as db:
        return groups.research_group_overview(db, query=query, offset=offset, limit=limit)


@router.get("/admin/groups/{group_id}/managers")
def get_managers(group_id: str, user=Depends(get_admin_user)):
    with get_db() as db:
        group = db.query(Group).filter(Group.id == group_id, research_group_condition()).first()
        if group is None:
            raise HTTPException(404, "Group not found")
        records = db.query(LibraryGroupMember).join(GroupMember,
            (GroupMember.group_id == LibraryGroupMember.group_id) & (GroupMember.user_id == LibraryGroupMember.user_id)
        ).filter(LibraryGroupMember.group_id == group_id).all()
        member_count = db.query(GroupMember.id).filter_by(group_id=group_id).count()
        return {"enabled": groups.library_enabled(group), "manager_ids": [row.user_id for row in records if row.role == "manager"],
                "main_manager_id": groups.main_manager_id(db, group_id), "joins": groups.group_join_statuses(db, group_id),
                "identities": {row.user_id: _admin_assignment(group, row)["identity"] for row in records},
                "active": bool(groups.library_enabled(group) and groups.managed_group_ids(db, [group_id])),
                "member_count": member_count}


@router.patch("/admin/groups/{group_id}/members/{member_id}/identity")
def set_member_identity(group_id: str, member_id: str, form: MemberIdentityUpdate, user=Depends(get_admin_user)):
    with get_db() as db:
        group = db.query(Group).filter_by(id=group_id).with_for_update().first()
        if not group or not groups.library_enabled(group):
            raise HTTPException(404, "Research group not found")
        if not db.query(GroupMember.id).filter_by(group_id=group_id, user_id=member_id).first():
            raise HTTPException(404, "This user is not a member of the group")
        record = groups.update_profile(db, group_id, member_id, {"identity": form.identity})
        result = _admin_assignment(group, record)
        db.commit()
        return result


def _manager_state(db, group_id):
    rows = db.query(LibraryGroupMember.user_id).filter_by(group_id=group_id, role="manager").all()
    return {"manager_ids": [row.user_id for row in rows], "main_manager_id": groups.main_manager_id(db, group_id)}


@router.put("/admin/groups/{group_id}/managers/{member_id}")
def set_manager(group_id: str, member_id: str, form: ManagerUpdate, user=Depends(get_admin_user)):
    with get_db() as db:
        group = _research_group(db, group_id, enabled=False)
        if groups.library_enabled(group) and form.manager:
            # The site administrator appoints only the main manager; co-managers are appointed in the Library.
            groups.set_main_manager(db, group_id, member_id, str(user.id))
        elif groups.library_enabled(group):
            groups.change_role(db, group_id, member_id, "member", actor=str(user.id), by_admin=str(user.id))
        else:
            groups.set_role(db, group_id, member_id, "manager" if form.manager else "member")
        db.commit()
        return _manager_state(db, group_id)


@router.put("/admin/groups/{group_id}/main-manager/{member_id}")
def set_main_manager(group_id: str, member_id: str, user=Depends(get_admin_user)):
    """Exactly one main manager per group: only the site administrator changes or removes them."""
    with get_db() as db:
        groups.set_main_manager(db, group_id, member_id, str(user.id))
        db.commit()
        return _manager_state(db, group_id)


def _admin_group(group):
    return {"id": group.id, "name": group.name, "description": group.description or "",
            "section": ((group.data or {}).get("library") or {}).get("section") or ""}


def _admin_assignment(group, record):
    main = record is not None and record.role == "manager" and record.user_id == (
        ((group.data or {}).get("library") or {}).get("main_manager_id"))
    return {"group_id": group.id, "role": "main" if main else record.role if record else "member",
            "identity": groups.identity_label((record.profile or {}).get("identity") if record else "")}


def _require_target_user(db, member_id: str):
    if db.get(User, member_id) is None:
        raise HTTPException(404, "User not found")


@router.get("/admin/users/{member_id}/research-groups")
def list_user_research_groups(member_id: str, user=Depends(get_admin_user)):
    """`joins` maps a group to this user's pending or declined join request."""
    with get_db() as db:
        _require_target_user(db, member_id)
        available = db.query(Group).filter(
            Group.data["library"]["enabled"].as_boolean().is_(True)
        ).order_by(Group.name, Group.id).all()
        memberships = (
            db.query(Group, LibraryGroupMember)
            .join(GroupMember, GroupMember.group_id == Group.id)
            .outerjoin(LibraryGroupMember, (LibraryGroupMember.group_id == Group.id)
                       & (LibraryGroupMember.user_id == GroupMember.user_id))
            .filter(GroupMember.user_id == member_id, Group.id.in_([group.id for group in available]))
            .order_by(Group.name, Group.id)
        )
        return {"groups": [_admin_group(group) for group in available],
                "memberships": [_admin_assignment(group, record) for group, record in memberships],
                "joins": groups.join_statuses(db, member_id, [group.id for group in available])}


@router.post("/admin/users/{member_id}/research-groups/{group_id}/join-request")
def request_research_group_join(member_id: str, group_id: str, user=Depends(get_admin_user)):
    """Apply on the user's behalf; the group's managers approve or decline it."""
    with get_db() as db:
        item = groups.request_join(db, str(user.id), group_id, member_id)
        db.commit()
        return {"group_id": group_id, "status": item["status"]}


@router.post("/admin/users/{member_id}/research-groups")
def save_user_research_group(member_id: str, form: ResearchGroupAssignment, user=Depends(get_admin_user)):
    """Direct assignment, active at once and shown as the user joining; a new group's manager is its main manager."""
    creating = form.create_id is not None
    if creating == (form.group_id is not None) or (creating and (not form.details or form.role == "member")):
        raise HTTPException(422, "Select a group, or create one with a group manager")
    profile = groups.clean_profile({"identity": form.identity})
    group_id = str(form.create_id) if creating else form.group_id
    with get_db() as db:
        _require_target_user(db, member_id)
        group = db.query(Group).filter_by(id=group_id).with_for_update().first()
        if creating and group is None:
            group = Groups.stage_new_group(db, str(user.id), GroupForm(
                name=form.details.name,
                description=form.details.description.strip(),
                data={"kind": RESEARCH_GROUP_KIND, "library": {"enabled": True, "section": form.details.section.strip()}},
            ), group_id=group_id)
            db.flush()
        elif group is None or not groups.library_enabled(group):
            raise HTTPException(404, "Research group not found")
        elif creating:
            if group.user_id != str(user.id) or member_id not in groups.manager_ids(db, group_id):
                raise HTTPException(409, "Group already exists")
            record = groups.roles_for(db, group_id, [member_id]).get(member_id)
            return {"group": _admin_group(group), "membership": _admin_assignment(group, record)}

        member_added = db.query(GroupMember.id).filter_by(group_id=group_id, user_id=member_id).first() is None
        if member_added:
            groups.add_members(db, group_id, [member_id], action="joined", by_admin=str(user.id))
            db.flush()
            profile = profile if profile["identity"] else {}
        if creating or form.role == "main":
            groups.set_main_manager(db, group_id, member_id, str(user.id))
        elif form.role == "member":
            groups.change_role(db, group_id, member_id, "member", actor=str(user.id), by_admin=str(user.id))
        elif member_id not in groups.manager_ids(db, group_id):
            raise HTTPException(409, "Other managers are appointed inside the Library")
        record = groups.update_profile(db, group_id, member_id, profile)
        if form.details:
            data = group.data or {}
            group.name = form.details.name
            group.description = form.details.description.strip()
            group.data = {**data, "library": {**(data.get("library") or {}), "section": form.details.section.strip()}}
            group.updated_at = int(time.time())
        db.commit()
        result = {"group": _admin_group(group), "membership": _admin_assignment(group, record)}
    if member_added:
        _membership_changed()
    return result


@router.delete("/admin/users/{member_id}/research-groups/{group_id}")
def remove_user_research_group(member_id: str, group_id: str, user=Depends(get_admin_user)):
    with get_db() as db:
        _require_target_user(db, member_id)
        group = db.query(Group).filter_by(id=group_id).with_for_update().first()
        if group is None or not groups.library_enabled(group):
            raise HTTPException(404, "Research group not found")
        groups.remove_members(db, group_id, [member_id], by_admin=str(user.id))
        db.commit()
    _membership_changed()
    return {"removed": True}


# ---------------------------------------------------------------- Research groups (Admin > Users)
# A research group is an OpenWebUI group with data.library; once enabled it always has a PI: the main
# manager the site administrator designates, who pays for the group's AI processing.


class ResearchGroupCreate(ResearchGroupDetails):
    pi_id: str = Field(min_length=1, max_length=200)
    user_ids: list[str] = Field(default_factory=list, max_length=200)


class ResearchGroupUpdate(BaseModel):
    name: str | None = Field(None, max_length=200)
    description: str | None = Field(None, max_length=4000)
    section: str | None = Field(None, max_length=80)
    enabled: bool | None = None
    # Required to enable a group that has no PI yet; added as a member when they are not one.
    pi_id: str | None = Field(None, min_length=1, max_length=200)


def _research_group(db, group_id: str, *, enabled=True):
    group = db.query(Group).filter(Group.id == group_id, research_group_condition()).with_for_update().first()
    if group is None or (enabled and not groups.library_enabled(group)):
        raise HTTPException(404, "Research group not found")
    return group


def _research_group_detail(db, group) -> dict:
    """The group with its roster (`role`: main = PI, manager, member) and recent join requests."""
    rows = db.query(User.id, User.name, User.email, GroupMember.created_at).join(
        GroupMember, GroupMember.user_id == User.id).filter(GroupMember.group_id == group.id).all()
    records = groups.roles_for(db, group.id, [row.id for row in rows])
    main = groups.main_manager_id(db, group.id)
    members = []
    for row in rows:
        record = records.get(row.id)
        role = "main" if row.id == main else record.role if record and record.role in groups.ROLES else "member"
        members.append({"user_id": row.id, "name": row.name or "", "email": row.email or "", "role": role,
                        "identity": groups.identity_label((record.profile or {}).get("identity") if record else ""),
                        "joined_at": row.created_at})
    order = {"main": 0, "manager": 1, "member": 2}
    members.sort(key=lambda item: (order[item["role"]], item["name"].casefold()))
    return {**_admin_group(group), "enabled": groups.library_enabled(group), "main_manager_id": main,
            "members": members, "join_requests": groups.list_join_requests(db, group.id)}


@router.post("/admin/research-groups")
def create_research_group(form: ResearchGroupCreate, user=Depends(get_admin_user)):
    """A new group, enabled as a research group with its PI and first members in one step."""
    with get_db() as db:
        member_ids = list(dict.fromkeys([form.pi_id, *form.user_ids]))
        group = Groups.stage_new_group(db, str(user.id), GroupForm(
            name=form.name, description=form.description.strip(),
            data={"kind": RESEARCH_GROUP_KIND, "library": {"enabled": True, "section": form.section.strip()}}))
        db.flush()
        groups.add_members(db, group.id, member_ids, action="joined", by_admin=str(user.id))
        db.flush()
        groups.set_main_manager(db, group.id, form.pi_id, str(user.id))
        groups.update_profile(db, group.id, form.pi_id, {"identity": "PI"})
        db.commit()
        result = _research_group_detail(db, group)
    _membership_changed()
    return result


@router.get("/admin/research-groups/options")
def research_group_options(user=Depends(get_admin_user)):
    with get_db() as db:
        rows = db.query(Group.id, Group.name).filter(research_group_condition()).order_by(Group.name, Group.id)
        return {"items": [{"value": row.id, "label": row.name} for row in rows]}


@router.get("/admin/research-groups/{group_id}")
def get_research_group(group_id: str, user=Depends(get_admin_user)):
    with get_db() as db:
        return _research_group_detail(db, _research_group(db, group_id, enabled=False))


@router.patch("/admin/research-groups/{group_id}")
def update_research_group(group_id: str, form: ResearchGroupUpdate, user=Depends(get_admin_user)):
    """Edit an existing research group, including its enabled state."""
    added = False
    with get_db() as db:
        group = _research_group(db, group_id, enabled=False)
        if form.name is not None:
            if not form.name.strip():
                raise HTTPException(422, "A group name is required")
            group.name = form.name.strip()
        if form.description is not None:
            group.description = form.description.strip()
        data = group.data or {}
        library = {"enabled": False, **(data.get("library") or {})}
        if form.enabled is not None:
            library["enabled"] = form.enabled
        if form.section is not None:
            library["section"] = form.section.strip()
        group.data = {**data, "kind": RESEARCH_GROUP_KIND, "library": library}
        group.updated_at = int(time.time())
        db.flush()
        if library["enabled"] and form.pi_id:
            _require_target_user(db, form.pi_id)
            added = bool(groups.add_members(db, group_id, [form.pi_id], action="joined", by_admin=str(user.id)))
            db.flush()
            groups.set_main_manager(db, group_id, form.pi_id, str(user.id))
        elif library["enabled"] and groups.main_manager_id(db, group_id) is None:
            raise HTTPException(409, "Choose a PI first")
        db.commit()
        result = _research_group_detail(db, group)
    if added:
        _membership_changed()
    return result


@router.post("/admin/research-groups/{group_id}/members")
def add_research_group_members(group_id: str, form: MembersAdd, user=Depends(get_admin_user)):
    """Direct add: active at once as Unassigned members, settling any pending join request."""
    with get_db() as db:
        group = _research_group(db, group_id)
        groups.add_members(db, group_id, list(dict.fromkeys(form.user_ids)), action="joined", by_admin=str(user.id))
        db.commit()
        result = _research_group_detail(db, group)
    _membership_changed()
    return result


@router.delete("/admin/research-groups/{group_id}/members/{member_id}")
def remove_research_group_member(group_id: str, member_id: str, user=Depends(get_admin_user)):
    """The PI stays until another member is made PI."""
    with get_db() as db:
        group = _research_group(db, group_id)
        groups.remove_members(db, group_id, [member_id], by_admin=str(user.id))
        db.commit()
        result = _research_group_detail(db, group)
    _membership_changed()
    return result


@router.put("/admin/research-groups/{group_id}/members/{member_id}/role")
def set_research_group_role(group_id: str, member_id: str, form: RoleUpdate, user=Depends(get_admin_user)):
    """Appoint or step back a co-manager; the PI changes only through the main-manager route."""
    with get_db() as db:
        group = _research_group(db, group_id)
        groups.change_role(db, group_id, member_id, form.role, actor=str(user.id), by_admin=str(user.id))
        db.commit()
        return _research_group_detail(db, group)


@router.post("/admin/research-groups/{group_id}/join-requests")
def request_research_group_joins(group_id: str, form: MembersAdd, user=Depends(get_admin_user)):
    """Apply for several users at once; the group's managers (or an administrator) approve or decline."""
    with get_db() as db:
        group = _research_group(db, group_id)
        for member_id in dict.fromkeys(form.user_ids):
            groups.request_join(db, str(user.id), group_id, member_id)
        db.commit()
        return _research_group_detail(db, group)


@router.post("/admin/research-groups/{group_id}/join-requests/{request_id}")
def decide_research_group_join(group_id: str, request_id: str, form: JoinDecision, user=Depends(get_admin_user)):
    with get_db() as db:
        result = groups.decide_join(db, str(user.id), group_id, request_id, form.approve, by_admin=True)
        db.commit()
        detail = _research_group_detail(db, _research_group(db, group_id))
    if result["status"] == "approved":
        _membership_changed()
    return detail


# ---------------------------------------------------------------- 课题组分析 (group analysis)

from open_webui.utils.library import group_analysis  # noqa: E402

VenueType = Literal["journalArticle", "conferencePaper", "preprint", "other"]
Name = Annotated[str, Field(min_length=1, max_length=300)]


class AnalysisRange(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: Literal["all", "3m", "6m", "12m", "year", "custom"] = "all"
    year: int | None = Field(None, ge=1900, le=2200)
    start: date | None = None
    end: date | None = None


class AnalysisCommunity(BaseModel):
    id: int | str | None = None
    label: str = Field("", max_length=200)


class AnalysisConditions(BaseModel):
    """The Papers filters plus graph entities; a community only labels the entities it came from."""
    model_config = ConfigDict(extra="forbid")
    range: AnalysisRange = Field(default_factory=AnalysisRange)
    collection: Collection = "all"
    role: OutputRole | None = None
    members: list[Name] = Field(default_factory=list, max_length=100)
    tags: list[Name] = Field(default_factory=list, max_length=100)
    authors: list[Name] = Field(default_factory=list, max_length=50)
    types: list[VenueType] = Field(default_factory=list, max_length=4)
    entities: list[Name] = Field(default_factory=list, max_length=100)
    community: AnalysisCommunity | None = None


class AnalysisRequest(BaseModel):
    conditions: AnalysisConditions = Field(default_factory=AnalysisConditions)
    model_id: str | None = Field(None, max_length=300)
    confirm: bool = False


def _analysis_model(request, user, payer, db, requested: str | None):
    from open_webui.utils.library.model_gateway import (
        default_library_model, funded_model_catalog, library_reasoning_effort,
    )

    catalog = funded_model_catalog(request, user, payer)
    if requested and requested not in catalog:
        raise HTTPException(403, "Model not found")
    saved = service.settings_dict(db, str(user.id)).get("translation_model_id")
    model_id = requested or (saved if saved in catalog else default_library_model(catalog, "translate"))
    return model_id, library_reasoning_effort(catalog.get(model_id, {}), model_id, user=user) if model_id else None


def _analysis_budget(user_id: str, payer, estimate: dict) -> dict:
    balance = group_analysis.balance(str(payer.id))
    return {"balance": balance if payer.id == user_id else None,
            "over_budget": group_analysis.over_budget(estimate, balance)}


@router.get("/groups/{group_id}/analyses")
def list_analyses(group_id: str, facets: bool = False, user=Depends(get_verified_user)):
    with get_db() as db:
        groups.require_member(db, str(user.id), group_id)
        items = group_analysis.records(db, group_id)
        names = groups.user_names(db, {item.get("created_by") for item in items})
        return {"items": [{**group_analysis.summary(item), "created_by_name": names.get(item.get("created_by"), "")}
                          for item in items],
                **({"facets": groups.group_facets(db, group_id, "all")} if facets else {})}


@router.post("/groups/{group_id}/analyses/preview")
def preview_analysis(request: Request, group_id: str, form: AnalysisRequest, user=Depends(get_verified_user)):
    from open_webui.utils.library.funding import require_group_payer

    user_id = str(user.id)
    with get_db() as db:
        groups.require_member(db, user_id, group_id)
        payer = require_group_payer(db, group_id)
        selection = group_analysis.conditions(form.conditions.model_dump())
        model_id, _ = _analysis_model(request, user, payer, db, form.model_id)
        result = group_analysis.preview(db, user_id, group_id, selection, model_id)
        return {**result, **_analysis_budget(user_id, payer, result["estimate"]),
                **({"paid_by_name": payer.name} if payer.id != user_id else {}),
                "running": group_analysis.running(db, group_id)}


@router.post("/groups/{group_id}/analyses")
async def create_analysis(request: Request, group_id: str, form: AnalysisRequest, background_tasks: BackgroundTasks,
                          user=Depends(get_verified_user)):
    from open_webui.utils.library.funding import require_group_payer

    user_id = str(user.id)

    def prepare():
        with get_db() as db:
            groups.require_member(db, user_id, group_id)
            if group_analysis.running(db, group_id):
                raise HTTPException(409, "An analysis is already running for this group")
            payer = require_group_payer(db, group_id)
            selection = group_analysis.conditions(form.conditions.model_dump())
            model_id, effort = _analysis_model(request, user, payer, db, form.model_id)
            if not model_id:
                raise HTTPException(409, "Choose a model in Library settings first")
            pack = group_analysis.evidence_pack(db, user_id, group_id, selection,
                                                group_analysis.previous(db, group_id, selection))
            if not pack["counts"]["total"]:
                raise HTTPException(422, "No papers match these conditions")
            cost = group_analysis.pack_estimate(pack, model_id)
            budget = _analysis_budget(user_id, payer, cost)
            if not form.confirm and budget["over_budget"]:
                raise HTTPException(409, {"code": "over_budget", "estimate": cost, "balance": budget["balance"]})
            item = group_analysis.begin(db, group_id, user_id, selection=selection, model_id=model_id,
                                        pack=pack, payer_id=str(payer.id))
            db.commit()
            return item, pack, model_id, effort, _target_language(db, user_id), payer

    item, pack, model_id, effort, language, payer = await asyncio.to_thread(prepare)
    background_tasks.add_task(group_analysis.run, request, payer, group_id, item["id"], pack, model_id=model_id,
                              language=language, reasoning_effort=effort)
    return group_analysis.summary(item)


@router.get("/groups/{group_id}/analyses/{analysis_id}")
def get_analysis(group_id: str, analysis_id: str, user=Depends(get_verified_user)):
    with get_db() as db:
        groups.require_member(db, str(user.id), group_id)
        item = group_analysis.find(db, group_id, analysis_id)
        name = groups.user_names(db, [item.get("created_by")]).get(item.get("created_by"), "")
        return {**group_analysis.detail(item), "created_by_name": name}


@router.delete("/groups/{group_id}/analyses/{analysis_id}")
def delete_analysis(group_id: str, analysis_id: str, user=Depends(get_verified_user)):
    with get_db() as db:
        _, role = groups.require_member(db, str(user.id), group_id)
        group_analysis.remove(db, group_id, analysis_id, user_id=str(user.id), manager=role == "manager")
        db.commit()
    return {"removed": True}
