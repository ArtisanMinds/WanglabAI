"""Private reading notes and the notes members explicitly publish with a paper."""

import re
import time
import uuid
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import Integer, String, case, func, literal, or_
from sqlalchemy.dialects.postgresql import JSONB

from open_webui.internal.db import get_db
from open_webui.models.library import LibraryAnnotation, LibraryGroupShare as Share, LibraryNote, LibraryPaper
from open_webui.utils.auth import get_verified_user
from open_webui.utils.library import groups, service

router = APIRouter()


class NotePublication(BaseModel):
    note_id: str
    revision: int = Field(ge=1)


def _owned_note(db, user_id, note_id):
    note = db.query(LibraryNote).filter_by(id=note_id, user_id=user_id).first()
    if note is None:
        raise HTTPException(404, "Record not found")
    paper = service.require_paper(db, user_id, note.paper_id)
    return note, service.require_document(db, paper)


@router.get("/notes")
def overview(group_id: str | None = None, query: str = Query("", max_length=300),
             offset: int = Query(0, ge=0), limit: int = Query(30, ge=1, le=100),
             user=Depends(get_verified_user)):
    uid, term = str(user.id), query.strip().lower()
    with get_db() as db:
        if group_id:
            groups.require_member(db, uid, group_id)
            def count(key):
                value = Share.data[key]
                if db.get_bind().dialect.name == "postgresql":
                    return func.jsonb_array_length(value.cast(JSONB))
                return func.json_array_length(value)
            notes, annotations = count("reading_notes"), count("annotations")
            activity = func.coalesce(Share.data["reading_notes_at"].as_integer(), Share.created_at)
            rows = db.query(Share.id, Share.title, notes, annotations, activity).filter(
                Share.group_id == group_id, Share.revoked_at.is_(None), or_(notes > 0, annotations > 0))
            if term:
                rows = rows.filter(func.lower(Share.title).contains(term, autoescape=True))
            rows = rows.order_by(activity.desc(), Share.id).offset(offset).limit(limit + 1).all()
            items = [{"id": sid, "paper_title": title, "notes": n or 0, "annotations": a or 0,
                      "updated_at": at} for sid, title, n, a, at in rows[:limit]]
        else:
            def private_rows(model, title, content, kind, page):
                rows = db.query(model.id.label("id"), title.label("title"), model.revision.label("revision"),
                                model.updated_at.label("updated_at"),
                                LibraryPaper.id.label("paper_id"), LibraryPaper.title.label("paper_title"),
                                func.substr(content, 1, 200).label("excerpt"), kind.label("kind"), page.label("page")
                                ).join(LibraryPaper, LibraryPaper.id == model.paper_id).filter(
                    model.user_id == uid, LibraryPaper.user_id == uid, LibraryPaper.deleted_at.is_(None))
                if term:
                    rows = rows.filter(or_(*(func.lower(field).contains(term, autoescape=True) for field in
                                         (LibraryPaper.title, title, content))))
                return rows

            notes = private_rows(LibraryNote, LibraryNote.title, LibraryNote.content,
                                 literal("note", String), literal(None, Integer))
            annotation = LibraryAnnotation
            quote = annotation.anchor["quote"].as_string()
            page = case((annotation.document_id == LibraryPaper.document_id, annotation.page_index + 1))
            annotations = private_rows(annotation, quote, annotation.content, literal("annotation", String), page)
            combined = notes.union_all(annotations).subquery()
            rows = db.query(combined).order_by(combined.c.updated_at.desc(), combined.c.id).offset(offset).limit(limit + 1).all()
            items = [dict(row._mapping) for row in rows[:limit]]
        return {"items": items, "has_more": len(rows) > limit}


@router.get("/notes/{note_id}/targets")
def publication_targets(note_id: str, user=Depends(get_verified_user)):
    uid = str(user.id)
    with get_db() as db:
        _, document = _owned_note(db, uid, note_id)
        names = {group.id: group.name for group in groups.research_groups(db, uid)}
        rows = db.query(Share.id, Share.group_id, Share.title, Share.created_at).filter(
            Share.sha256 == document.sha256, Share.group_id.in_(names), Share.revoked_at.is_(None)
        ).order_by(Share.created_at.desc(), Share.id)
        return {"items": [{"id": sid, "group_name": names[gid], "title": title, "created_at": at}
                          for sid, gid, title, at in rows]}


@router.post("/groups/shares/{share_id}/notes")
def publish(share_id: str, form: NotePublication, user=Depends(get_verified_user)):
    uid = str(user.id)
    with get_db() as db:
        share, _ = groups._lock_share(db, uid, share_id)
        note, document = _owned_note(db, uid, form.note_id)
        if document.sha256 != share.sha256:
            raise HTTPException(409, "The shared PDF has a different revision")
        if note.revision != form.revision:
            raise HTTPException(409, "This record changed in another tab. Reload before saving")
        data, frozen = dict(share.data or {}), groups.published_of(share)
        notes = list(data.get("reading_notes") or [])
        bodies = dict(frozen.get("reading_notes") or {})
        existing = next((item for item in notes if item["author_id"] == uid and
                         bodies[item["id"]]["source_id"] == note.id), None)
        if existing and existing["revision"] == form.revision:
            return {"id": existing["id"]}
        identity, now = (existing["id"] if existing else str(uuid.uuid4())), int(time.time())
        summary = {"id": identity, "author_id": uid, "title": note.title, "at": now,
                   "source_sha": document.sha256, "revision": note.revision}
        data.update(reading_notes=[summary, *(item for item in notes if item["id"] != identity)], reading_notes_at=now)
        # Quotes inserted by the reading editor link to the author's private paper.
        quoted_page = re.compile(r"(?<=\]\()/library/papers/" + re.escape(note.paper_id) + r"\?page=(\d+)(?=\))")
        shared_link = f"/library/shared/{quote(share.id, safe='')}?group={quote(share.group_id, safe='')}&page="
        bodies[identity] = {"content": quoted_page.sub(lambda match: shared_link + match[1], note.content),
                            "source_id": note.id}
        share.data, share.published = data, {**frozen, "reading_notes": bodies}
        db.commit()
        return {"id": identity}


def _published_items(db, share, role, uid):
    data = share.data or {}
    entries = data.get("reading_notes") or []
    names = groups.user_names(db, [item["author_id"] for item in entries])
    return {"notes": [{"id": item["id"], "title": item["title"], "updated_at": item["at"],
                       "author": names.get(item["author_id"], ""), "older_version": item["source_sha"] != share.sha256,
                       "can_withdraw": role == "manager" or item["author_id"] == uid} for item in entries],
            "annotations": [{"page": row["page_index"] + 1, "quote": row.get("quote", ""),
                             "content": row.get("content", "")} for row in data.get("annotations") or []]}


@router.get("/groups/shares/{share_id}/notes")
def published_items(share_id: str, user=Depends(get_verified_user)):
    uid = str(user.id)
    with get_db() as db:
        share, role = groups.require_share(db, uid, share_id)
        return _published_items(db, share, role, uid)


@router.get("/groups/shares/{share_id}/notes/{publication_id}")
def read_publication(share_id: str, publication_id: str, user=Depends(get_verified_user)):
    with get_db() as db:
        share, _ = groups.require_share(db, str(user.id), share_id)
        summary = next((item for item in (share.data or {}).get("reading_notes", [])
                        if item["id"] == publication_id), None)
        if not summary:
            raise HTTPException(404, "Record not found")
        body = db.query(Share.published["reading_notes"][publication_id]["content"].as_string()
                        ).filter(Share.id == share_id).scalar()
        if body is None:
            raise HTTPException(404, "Record not found")
        if summary["source_sha"] != share.sha256:
            page_link = re.escape(f"/library/shared/{quote(share.id, safe='')}?group={quote(share.group_id, safe='')}&page=")
            body = re.sub(r"\[([^\]\n]*)\]\(" + page_link + r"\d+\)", r"\1", body)
        return {"content": body}


@router.delete("/groups/shares/{share_id}/notes/{publication_id}")
def withdraw(share_id: str, publication_id: str, user=Depends(get_verified_user)):
    uid = str(user.id)
    with get_db() as db:
        share, role = groups._lock_share(db, uid, share_id)
        data, frozen = dict(share.data or {}), groups.published_of(share)
        notes = data.get("reading_notes") or []
        entry = next((item for item in notes if item["id"] == publication_id), None)
        if not entry:
            raise HTTPException(404, "Record not found")
        if role != "manager" and entry["author_id"] != uid:
            raise HTTPException(403, "Only the author or a group manager can withdraw this note")
        updated_at = int(time.time())
        share.data = {**data, "reading_notes": [item for item in notes if item["id"] != publication_id],
                      "reading_notes_at": updated_at}
        share.published = {**frozen, "reading_notes": {
            key: value for key, value in frozen["reading_notes"].items() if key != publication_id}}
        result = _published_items(db, share, role, uid)
        db.commit()
        return {"deleted": True, "updated_at": updated_at, **result}
