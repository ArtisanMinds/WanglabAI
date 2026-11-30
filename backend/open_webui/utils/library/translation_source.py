"""Match saved translations to their original blocks."""

TRANSLATION_WHITESPACE = " \t\n\r\v\f\x1c\x1d\x1e\x1f\x85\xa0\u1680\u2000\u2001\u2002\u2003\u2004\u2005\u2006\u2007\u2008\u2009\u200a\u2028\u2029\u202f\u205f\u3000"


def same_language(source_language, target_language):
    source = (source_language or "").strip().lower().replace("_", "-").split("-", 1)[0]
    target = (target_language or "").strip().lower().replace("_", "-").split("-", 1)[0]
    return bool(source and source == target)


def translation_required(source_language, target_language):
    """SQL equivalent of the saved source/target language comparison; unknown needs translation."""
    from sqlalchemy import func, or_

    source = func.lower(func.replace(func.trim(source_language), "_", "-"))
    target = (target_language or "").strip().lower().replace("_", "-").split("-", 1)[0]
    return func.coalesce(~or_(source == target, source.like(target + "-%")), True)


def saved_source(data):
    return data.get("source_block_text", data.get("source"))


def matches_printed_source(data, block, document, pages):
    """Verify provenance for a standalone receipt saved before source_block_text."""
    from open_webui.utils.library.citation_style import anchored_citation_source, citation_styles, printed_citation_lines
    from open_webui.utils.library.model_gateway import TRANSLATION_VERSION
    from open_webui.utils.library.storage import get_document_path

    if (data.get("version") != TRANSLATION_VERSION or "source_block_text" in data or
            not (block.meta or {}).get("source_lines")):
        return False
    path = get_document_path(document)
    styles = citation_styles(str(path), document.sha256)
    if not styles:
        return False
    page = block.page_index
    key = document.id, page
    if key not in pages:
        try:
            pages[key] = printed_citation_lines(path, page, styles)
        except (OSError, ValueError, RuntimeError):
            # The saved PDF may be unavailable during a read-only audit.
            return False
    return data.get("source") == anchored_citation_source(
        {"text": block.text, "meta": block.meta}, styles, printed_lines=pages.get(key, ()))
