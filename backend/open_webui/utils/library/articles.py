"""Saved related articles: content-addressed pictures, AI cleanup by paragraph and search passages.

A WeChat article is fetched once (see wechat.py) and kept with the paper as a `link_article`
artifact: its Markdown points at pictures stored once per content hash under the Library data
directory. Cleanup sends numbered paragraphs and drops the ones the model names, so the text that
remains is exactly what was published. The remaining text is split into passages that Library
search can return next to the paper's own passages.
"""
from __future__ import annotations

import json
import os
import re
import tempfile
from pathlib import Path

from open_webui.utils.library.storage import library_root

IMAGE_NAME = re.compile(r"[0-9a-f]{64}\.(?:jpg|png|gif|webp)")
IMAGE_LINE = re.compile(r"!\[[^\]]*\]\(([^)\s]+)\)")
IMAGE_TYPES = {"jpg": "image/jpeg", "png": "image/png", "gif": "image/gif", "webp": "image/webp"}
PASSAGE_CHARS = 800
MAX_PASSAGES = 200
MAX_PROMPT_PARAGRAPHS = 400


def image_path(name: str) -> Path:
    if not IMAGE_NAME.fullmatch(name or ""):
        raise ValueError("Invalid article image")
    return library_root() / "images" / name[:2] / name


def save_image(sha256: str, kind: str, data: bytes) -> str:
    """Store a picture once per content hash and return its file name."""
    name = f"{sha256}.{kind}"
    path = image_path(name)
    if path.exists():
        return name
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    handle, temporary = tempfile.mkstemp(dir=path.parent, prefix=".tmp-")
    try:
        with os.fdopen(handle, "wb") as out:
            out.write(data)
        os.replace(temporary, path)
    except BaseException:
        Path(temporary).unlink(missing_ok=True)
        raise
    return name


def paragraphs(markdown: str) -> list[str]:
    # Fenced source code is one unit even when it contains blank lines.
    blocks, current, fence = [], [], None
    for line in (markdown or "").splitlines():
        marker = re.match(r"^\s*(`{3,}|~{3,})", line)
        if marker:
            token = marker.group(1)
            if fence is None:
                fence = token
            elif token[0] == fence[0] and len(token) >= len(fence):
                fence = None
        if not line.strip() and fence is None:
            if current:
                blocks.append("\n".join(current).strip()); current = []
        else:
            current.append(line)
    if current:
        blocks.append("\n".join(current).strip())
    return blocks


def numbered(markdown: str) -> str:
    """Paragraphs as "[n] text" with picture URLs shortened to img:k, for the cleanup prompt."""
    images: list[str] = []

    def short(match):
        if match.group(1) not in images:
            images.append(match.group(1))
        return f"![图片](img:{images.index(match.group(1))})"
    return "\n\n".join(f"[{index}] {IMAGE_LINE.sub(short, text)}"
                       for index, text in enumerate(paragraphs(markdown)[:MAX_PROMPT_PARAGRAPHS]))


def remove_paragraphs(markdown: str, remove) -> tuple[str, int]:
    parts = paragraphs(markdown)
    drop = {value for value in remove if isinstance(value, int) and not isinstance(value, bool)
            and 0 <= value < min(len(parts), MAX_PROMPT_PARAGRAPHS)} if isinstance(remove, list) else set()
    # Do not accept removal of source code, tables, paper identifiers or an empty
    # article. The model chooses advertising blocks; it never rewrites research.
    protected = re.compile(r"(?im)^\s*(?:`{3,}|~{3,}|\||(?:fig(?:ure)?\.?|table|图|表)\s*\d)"
                           r"|^!\[(?:fig(?:ure)?\b|table\b|图\s*\d|表\s*\d)"
                           r"|\b10\.\d{4,9}/|https?://(?:doi\.org|arxiv\.org)/")
    drop = {index for index in drop if not protected.search(parts[index])}
    promotion = re.compile(r"扫码|关注我们|优惠|广告|报名|商务合作|赞赏|follow us|discount|sponsored|advertisement", re.I)
    drop = {index for index in drop if not IMAGE_LINE.fullmatch(parts[index])
            or any(neighbor in drop and promotion.search(parts[neighbor]) for neighbor in (index - 1, index + 1))}
    kept = [text for index, text in enumerate(parts) if index not in drop]
    if not kept:
        return markdown, 0
    return "\n\n".join(kept), len(parts) - len(kept)


def cleanup_prompt() -> str:
    text = (Path(__file__).with_name("skills") / "wechat_cleanup.md").read_text(encoding="utf-8")
    return text.split("## cleanup", 1)[1].strip()


def passages(markdown: str) -> list[str]:
    """Searchable text: paragraphs without pictures, joined into passages of about 800 characters."""
    result, current = [], ""
    for text in paragraphs(markdown):
        text = IMAGE_LINE.sub("", text).strip()
        if not text:
            continue
        if current and len(current) + len(text) > PASSAGE_CHARS:
            result.append(current)
            current = ""
        current = f"{current}\n\n{text}" if current else text
        while len(current) > PASSAGE_CHARS * 2:
            result.append(current[:PASSAGE_CHARS * 2])
            current = current[PASSAGE_CHARS * 2:]
    if current:
        result.append(current)
    return result[:MAX_PASSAGES]


def search_articles(db, user_id: str, tokens: list[str], *, paper_ids=None, limit: int = 2) -> list[dict]:
    """Article passages of the user's saved links that match most of the query terms."""
    from sqlalchemy import Text, cast, or_

    from open_webui.models.library import LibraryArtifact, LibraryPaper

    if not tokens or limit <= 0:
        return []

    def contains(column, value):
        escaped = value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        return column.ilike(f"%{escaped}%", escape="\\")
    rows = db.query(LibraryArtifact, LibraryPaper).join(LibraryPaper, LibraryPaper.id == LibraryArtifact.paper_id).filter(
        LibraryArtifact.user_id == user_id, LibraryPaper.user_id == user_id, LibraryPaper.deleted_at.is_(None),
        LibraryArtifact.kind == "link_article",
        # JSON may store non-ASCII text escaped (\uXXXX), so match both spellings.
        or_(*(contains(cast(LibraryArtifact.data, Text), form) for token in tokens
              for form in dict.fromkeys((token, json.dumps(token)[1:-1])))))
    if paper_ids:
        rows = rows.filter(LibraryPaper.id.in_(paper_ids))
    hits = []
    for artifact, paper in rows.order_by(LibraryArtifact.created_at.desc()).limit(50).all():
        data = artifact.data or {}
        for index, text in enumerate(data.get("passages") or []):
            lowered = text.lower()
            matched = sum(1 for token in tokens if token.lower() in lowered)
            if matched * 2 < len(tokens):
                continue
            identity = f"article:{data.get('link_id')}:{index}"
            hits.append({"source_id": f"library:{paper.id}:{identity}", "id": identity, "block_id": identity, "document_id": paper.document_id, "paper_id": paper.id,
                         "title": f"{paper.title} · {data.get('title') or ''}".strip(" ·"),
                         "page_index": -1, "page": 0, "bbox": None, "text": text,
                         "score": round(matched / len(tokens), 6), "routes": ["article"], "source": "article",
                         "link_id": data.get("link_id"), "url": data.get("url")})
    hits.sort(key=lambda item: -item["score"])
    return hits[:limit]
