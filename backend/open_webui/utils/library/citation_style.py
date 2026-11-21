"""Infer in-text citation conventions from the paper's native typography."""
from __future__ import annotations

from collections import Counter, defaultdict
from difflib import SequenceMatcher
from functools import lru_cache
import re
import unicodedata


_NUMBERS = r"[1-9]\d{0,2}(?:\s*[,;–—−-]\s*[1-9]\d{0,2})*"
_MARKER = re.compile(rf"\[\s*(?P<bracketed>{_NUMBERS})\s*\]|\(\s*(?P<parenthesized>{_NUMBERS})\s*\)")
_YEAR = re.compile(r"\([A-Z][\w’'-]+(?:\s+et al\.|\s+(?:and|&)\s+[A-Z][\w’'-]+)?[,]?\s+(?:19|20)\d{2}[a-z]?\)"
                   r"|\b[A-Z][\w’'-]+(?: et al\.| and [A-Z][\w’'-]+)\s*\((?:19|20)\d{2}[a-z]?\)")
_LOCAL = re.compile(r"\b(?:eqs?|equations?|figs?|figures?|tables?|steps?|points?|cases?|theorems?|algorithms?|sections?)\.?\s*$", re.I)
_BIB_ENTRY = re.compile(r"^\s*(?:\[\d+\]|\d+\.)\s+[A-Z]")
_WORDS = re.compile(r"[^\W\d_]{2,}", re.UNICODE)
_PERSON = re.compile(r"[\s,*†‡]*(?:[A-ZÀ-Þ][^\W\d_]+[ -]+){1,3}[A-ZÀ-Þ][^\W\d_]+")
_UNIT = re.compile(r"\b(?:[mcnkµμ]?m|s|Hz|Pa|V|W|A)$")
_STRUCTURAL = re.compile(r"(?:公式|方程|图|表|步骤|算法|第|情形|定理|节)\s*$")
_DIGITS = "⁰¹²³⁴⁵⁶⁷⁸⁹"
_RAISED = re.compile(rf"(?P<unicode>[{_DIGITS}]+(?:\s*[,，;；–—−-]\s*[{_DIGITS}]+)*)"
                     rf"|\^\{{(?P<tex>{_NUMBERS})\}}|<sup>(?P<html>{_NUMBERS})</sup>", re.I)
_MATH = re.compile(r"\$\$[\s\S]*?\$\$|(?<!\\)\$(?:\\.|[^$\n])+\$|\\\([\s\S]*?\\\)|\\\[[\s\S]*?\\\]")
_ID_SEPARATORS = str.maketrans("，；、–—−", ",;,---")
_PRINTED_CHARS = str.maketrans("（）［］０１２３４５６７８９", "()[]0123456789")


def _printed_markers(text, styles):
    normalized = text.translate(_PRINTED_CHARS).translate(_ID_SEPARATORS)
    math = list(_MATH.finditer(normalized))
    for match in _MARKER.finditer(normalized):
        if match.lastgroup not in styles or any(span.start() <= match.start() < span.end() for span in math):
            continue
        prefix = normalized[:match.start()].rstrip()
        suffix = normalized[match.end():].lstrip()
        if (_LOCAL.search(prefix) or _STRUCTURAL.search(prefix) or _UNIT.search(prefix)
                or not re.search(r"(?:[^\W\d_]\w+|[\u3400-\u9fff]|[)\]”’])$", prefix)
                or re.match(r"^(?:[+*/=<>]|(?:mm|cm|kg|Hz|kPa)\b)", suffix)):
            continue
        yield match, re.sub(r"\s+", "", match[match.lastgroup])


def _replace_markers(text, markers, replacements):
    for (match, number), replacement in reversed(list(zip(markers, replacements, strict=True))):
        if number == replacement:
            continue
        lo, hi = match.span(match.lastgroup)
        printed = text[lo:hi]
        digits = iter(re.findall(r"\d+", replacement))
        # Keep the translation's spaces, range punctuation and list separators when possible.
        value = re.sub(r"\d+", lambda _: next(digits), printed) if (
            re.sub(r"\d", "", number) == re.sub(r"\d", "", replacement)) else replacement
        text = text[:lo] + value + text[hi:]
    return text


def correct_printed_citations(source, translation, native, styles):
    """Apply an unambiguous OCR number replacement without changing surrounding words."""
    original = list(_printed_markers(source, styles))
    printed = list(_printed_markers(native, styles))
    if not original or len(original) != len(printed):
        return source, translation
    orig_numbers = [number for _, number in original]
    numbers = [number for _, number in printed]
    if orig_numbers == numbers:
        return source, translation
    from open_webui.utils.library.geometry import _key

    def segments(text, markers):
        ends = [0] + [match.end() for match, _ in markers]
        starts = [match.start() for match, _ in markers] + [len(text)]
        return [_key(text[lo:hi]) for lo, hi in zip(ends, starts, strict=True)]

    if any(a != b and SequenceMatcher(None, a, b, autojunk=False).ratio() < .97
           for a, b in zip(segments(source, original), segments(native, printed), strict=True)):
        return source, translation
    translated = list(_printed_markers(translation, styles))
    if [number for _, number in translated] == orig_numbers:
        translation = _replace_markers(translation, translated, numbers)
    return _replace_markers(source, original, numbers), translation


def numeric_citations(text: str, styles: tuple[str, ...]):
    """Return citation identities while leaving ordinary numbers and math out."""
    if not set(styles).intersection({"parenthesized", "bracketed", "superscript"}):
        return Counter()
    # Keep raised digits before NFKC, which would turn sub- and superscripts into baseline digits.
    text = _RAISED.sub(lambda m: "^{"+ m[0].translate(str.maketrans(_DIGITS, "0123456789")) + "}"
                       if m["unicode"] else m[0], text)
    text = unicodedata.normalize("NFKC", text).translate(_ID_SEPARATORS)
    text = re.sub(r"(?<=\d)[*_]+|[*_]+(?=\d)", "", text)
    math = list(_MATH.finditer(text))
    markers = Counter()

    def usable(match, start=None):
        prefix = text[:match.start() if start is None else start].rstrip()
        suffix = text[match.end():].lstrip()
        return (prefix and not (_LOCAL.search(prefix) or _STRUCTURAL.search(prefix) or _UNIT.search(prefix))
                and re.search(r"(?:[^\W\d_]\w+|[\u3400-\u9fff]|[)\]”’])$", prefix)
                and not re.match(r"^(?:[+*/=<>]|(?:mm|cm|kg|Hz|kPa)\b)", suffix))

    for match in _MARKER.finditer(text):
        if match.lastgroup in styles and not any(m.start() <= match.start() < m.end() for m in math) and usable(match):
            markers[re.sub(r"\s+", "", match[match.lastgroup])] += 1
    if "superscript" in styles:
        for match in _RAISED.finditer(text):
            enclosing = next((m for m in math if m.start() <= match.start() < m.end()), None)
            if enclosing:
                continue
            if usable(match, enclosing.start() if enclosing else None):
                markers[re.sub(r"\s+", "", match["tex"] or match["html"])] += 1
    return markers


def anchored_citation_source(region: dict, styles: tuple[str, ...]) -> str:
    """Use matched native lines when they confirm different printed citation numbers."""
    text = region["text"]
    native_styles = tuple(style for style in styles if style in {"parenthesized", "bracketed"})
    lines = (region.get("meta") or region).get("source_lines") or []
    if not native_styles or not lines:
        return text
    from difflib import SequenceMatcher
    from open_webui.utils.library.geometry import _key
    from open_webui.utils.library.paragraphs import join_lines

    native = join_lines([line["text"] for line in lines])
    if numeric_citations(text, native_styles) == numeric_citations(native, native_styles):
        return text
    if SequenceMatcher(None, _key(_MARKER.sub("", text)), _key(_MARKER.sub("", native)), autojunk=False).ratio() >= .97:
        return native
    return text


@lru_cache(maxsize=128)
def citation_styles(path: str, sha256: str) -> tuple[str, ...]:
    """A document-wide prior for ambiguous markers. Lack of native evidence stays unknown."""
    import pymupdf

    samples = defaultdict(set)
    try:
        with pymupdf.open(path) as document:
            for page_index in range(min(8, len(document))):
                page = document[page_index]
                blocks = page.get_text("dict", flags=pymupdf.TEXTFLAGS_DICT & ~pymupdf.TEXT_PRESERVE_IMAGES)["blocks"]
                for block in blocks:
                    lines = block.get("lines", [])
                    if not lines or block["bbox"][1] > .91 * page.rect.height:
                        continue
                    prose = " ".join("".join(s["text"] for s in line["spans"]) for line in lines)
                    if len(_WORDS.findall(prose)) < 4 or _BIB_ENTRY.match(prose):
                        continue
                    for match in _MARKER.finditer(prose):
                        before = prose[:match.start()].rstrip()
                        after = prose[match.end():].lstrip()
                        # In ordinary prose, a numeric parenthesis at the start of a list
                        # or equation has much weaker evidence than a sentence-end citation.
                        if not re.search(r"(?:[^\W\d_]{2}|[\u3400-\u9fff])$", before) or _LOCAL.search(before):
                            continue
                        if match.lastgroup == "parenthesized" and after and after[0] not in ".,;:，。；：":
                            continue
                        samples[match.lastgroup].add(match[0])
                    for match in _YEAR.finditer(prose):
                        samples["author-year"].add(match[0])
                    for line in lines:
                        spans = line["spans"]
                        for previous, marker in zip(spans, spans[1:]):
                            text = marker["text"].strip()
                            preceding = previous["text"].rstrip()
                            if (not re.fullmatch(_NUMBERS, text) or not preceding or not preceding[-1].isalpha()
                                    or len(_WORDS.findall(preceding)) < 2
                                    or (page_index == 0 and _PERSON.fullmatch(preceding))
                                    or (_UNIT.search(preceding) and text in {"2", "3"})):
                                continue
                            raised = marker["origin"][1] < previous["origin"][1] - .12 * previous["size"]
                            if marker["size"] < .88 * previous["size"] and (marker["flags"] & 1 or raised):
                                samples["superscript"].add(text)
    except (OSError, ValueError, RuntimeError):
        return ()
    strongest = max(map(len, samples.values()), default=0)
    return tuple(sorted(style for style, examples in samples.items() if len(examples) >= max(2, strongest / 4)))
