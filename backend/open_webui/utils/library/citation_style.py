"""Infer in-text citation conventions from the paper's native typography."""
from __future__ import annotations

from collections import Counter, defaultdict
from difflib import SequenceMatcher
from functools import lru_cache
import re
import unicodedata


_NUMBERS = r"[1-9](?:\s*\d){0,2}(?:\s*[,;–—−-]\s*[1-9](?:\s*\d){0,2})*"
_MARKER = re.compile(rf"\[\s*(?P<bracketed>{_NUMBERS})\s*\]|\(\s*(?P<parenthesized>{_NUMBERS})\s*\)")
_LATIN_UPPERCASE = "".join(chr(code) for code in range(0x100, 0x250) if chr(code).isupper())
_SURNAME = rf"[A-ZÀ-ÖØ-Þ{_LATIN_UPPERCASE}](?:[^\W\d_]|[¨´`ˆ˜ˇ\u0300-\u036f])*(?:['’-][^\W\d_]+)*"
_COAUTHORS = rf"(?:\s+et\s+al\.|\s*等|\s+(?:and|&)\s+{_SURNAME})"
_PUBLICATION_YEAR = r"(?:19|20)\d{2}[a-z]?"
_YEAR_ENTRY = rf"{_SURNAME}{_COAUTHORS}?(?:\s*,\s*|\s+){_PUBLICATION_YEAR}"
_YEAR = re.compile(rf"\(\s*{_YEAR_ENTRY}(?:\s*;\s*{_YEAR_ENTRY})*\s*\)"
                   rf"|\(\s*{_SURNAME}{_COAUTHORS}(?:\s*,\s*|\s+){_PUBLICATION_YEAR}(?=\s+[a-z])"
                   rf"|(?<![^\W\d_]){_SURNAME}{_COAUTHORS}\s*,?\s*\(\s*{_PUBLICATION_YEAR}\s*\)")
_MONTH_YEAR = re.compile(r"\(\s*([^\W\d_]+)\s+(?:19|20)\d{2}\s*\)")
_DATE_LABEL = re.compile(r"\b(?:published(?:\s+online)?|available\s+online|received|revised|accepted)"
                         r"(?:\s+on)?\s*:?$", re.I)
_LOCAL_ABBREVIATIONS = r"(?:eqs?|figs?)\.?"
_LOCAL_LABELS = r"equations?|figures?|steps?|cases?|theorems?|sections?"
_LOCAL = re.compile(rf"\b(?:{_LOCAL_ABBREVIATIONS}|(?:{_LOCAL_LABELS}|tables?|points?|algorithms?)\.?)\s*$", re.I)
_BRACKETED_LOCAL = re.compile(rf"\b(?:{_LOCAL_ABBREVIATIONS}|{_LOCAL_LABELS})\s*$", re.I)
_BRACKETED_LABEL = re.compile(r"(?:^\s*|\b(?:see|in|from|supplementary|supplemental|extended data)\s+)(?:algorithms?|points?|tables?)\.?\s*$|(?:^\s*|见|如|根据)算法\s*$", re.I)
_MEMBERSHIP = r"(?:∈|\\in)\s*"
_MEMBERSHIP_END = re.compile(rf"{_MEMBERSHIP}$")
_MEMBERSHIP_INTERVAL = re.compile(rf"{_MEMBERSHIP}\[\s*-?\d+(?:\.\d+)?\s*,\s*-?\d+(?:\.\d+)?\s*\]")
_ET_AL_END = re.compile(r"\bet\s+al\.$", re.I)
_BIB_ENTRY = re.compile(r"^\s*(?:\[\d+\]|\d+\.)\s+[A-Z]")
_WORDS = re.compile(r"[^\W\d_]{2,}", re.UNICODE)
_PERSON = re.compile(r"[\s,*†‡]*(?:[A-ZÀ-Þ][^\W\d_]+[ -]+){1,3}[A-ZÀ-Þ][^\W\d_]+")
_UNIT = re.compile(r"(?:\b(?:[mcnkµμ]?m|s|Hz|Pa|V|W|A|T)|°[CF]|[℃℉])$")
_STRUCTURAL_LABELS = "公式|方程|步骤|第|情形|定理"
_STRUCTURAL = re.compile(rf"(?:{_STRUCTURAL_LABELS}|图|表|节|算法)\s*$")
_BRACKETED_STRUCTURAL = re.compile(
    rf"(?:{_STRUCTURAL_LABELS}|[小章]节|(?:^|[\W_]|[如见由]|参阅|参考|对照)[图表节])\s*$"
)
_EQUATION_REFERENCE = re.compile(
    r"(?:\b(?:eqs?|eqns?|equations?)\.?|公式|方程式?|(?:^|[\W_]|[如见由]|参阅|参考|对照|求解|通过|根据|利用|采用)式)"
    r"\s*(?:\([\d,–—−\s-]+\)\s*(?:[,、，]\s*)?(?:and\b|和|及)?\s*)*$", re.I,
)
_DIGITS = "⁰¹²³⁴⁵⁶⁷⁸⁹"
_RAISE = str.maketrans("0123456789", _DIGITS)
_LOWER = str.maketrans(_DIGITS, "0123456789")
_RAISED = re.compile(rf"(?P<unicode>[{_DIGITS}]+(?:\s*[,，;；–—−-]\s*[{_DIGITS}]+)*)"
                     rf"|\^\{{(?P<tex>{_NUMBERS})\}}|<sup>(?P<html>{_NUMBERS})</sup>"
                     rf"|\^(?P<single>[1-9])(?![\d{{])", re.I)
_MATH = re.compile(r"\$\$[\s\S]*?\$\$|(?<!\\)\$(?:\\.|[^$\n])+\$|\\\([\s\S]*?\\\)|\\\[[\s\S]*?\\\]")
_BARE_SUPERSCRIPT = re.compile(rf"\s*(?:\{{\}})?\^(?:\{{{_NUMBERS}\}}|[1-9])\s*")
_ID_SEPARATORS = str.maketrans("，；、–—−", ",;,---")
_PRINTED_CHARS = str.maketrans("（）［］０１２３４５６７８９", "()[]0123456789")
_OPEN_BRACKET = re.compile(rf"\[\s*{_NUMBERS}$")
_CLOSE_BRACKET = re.compile(rf"^{_NUMBERS}\s*\]")
_RAISED_CONTENTS = rf"(?:\[\s*{_NUMBERS}\s*\]|{_NUMBERS})"
_SUPERSCRIPT_WRAPPER = re.compile(
    rf"(?<!\$)\$(?:\{{\}})?\^\{{\s*(?P<math>{_RAISED_CONTENTS})\s*\}}\$(?!\$)"
    rf"|(?<!\$)\$\^(?P<single_math>[1-9])\$(?!\$)"
    rf"|(?<![\d^])\^\{{\s*(?P<tex>{_RAISED_CONTENTS})\s*\}}"
    rf"|<sup>\s*(?P<html>{_RAISED_CONTENTS})\s*</sup>"
    rf"|(?<![\d^])\^(?P<caret>{_NUMBERS})(?!\w)"
    rf"|(?P<unicode>[{_DIGITS}]+(?:\s*[,;–—−-]\s*[{_DIGITS}]+)*)", re.I)


def _printed_span_text(spans):
    """Preserve raised numeric glyphs that the PDF text layer stores as plain digits."""
    body = max(spans, key=lambda span: span.get("size", 0), default={})
    return "".join(span["text"].translate(_RAISE) if (span.get("flags", 0) & 1 or (
                   span.get("size", 0) < .88 * body.get("size", 0)
                   and span.get("origin", (0, 0))[1] <= body.get("origin", (0, 0))[1]))
                   and re.fullmatch(r"[\d\s,;–—−-]+", span["text"]) else span["text"] for span in spans)


def printed_citation_lines(path, page_index, styles):
    """Read complete citation glyphs from the original lines already matched by geometry."""
    if not ({"superscript", "bracketed"} & set(styles)):
        return ()
    import pymupdf

    result = []
    with pymupdf.open(path) as pdf:
        page = pdf[page_index]
        page.set_rotation(0)
        width, height = page.cropbox.width, page.cropbox.height
        for block in page.get_text("dict", flags=pymupdf.TEXTFLAGS_DICT & ~pymupdf.TEXT_PRESERVE_IMAGES)["blocks"]:
            for line in block.get("lines", []):
                text = "".join(span["text"] for span in line["spans"])
                printed = _printed_span_text(line["spans"]) if "superscript" in styles else text
                if text != printed or ("bracketed" in styles and _MARKER.search(text.translate(_PRINTED_CHARS))):
                    box = [value / (width if axis % 2 == 0 else height) for axis, value in enumerate(line["bbox"])]
                    result.append((box, " ".join(text.split()), " ".join(printed.split())))
    return result


def printed_citation_line(line, printed_lines, *, require_match=False):
    """Reapply glyph typography to an already matched PDF line or line fragment."""
    text = " ".join(line["text"].split())
    if not text or not line.get("bbox"):
        return None if require_match else line["text"]
    x0, y0, x1, y1 = line["bbox"]
    matches = set()
    for (left, top, right, bottom), plain, marked in printed_lines:
        if min(x1, right) <= max(x0, left) or min(y1, bottom) - max(y0, top) < .7 * min(y1 - y0, bottom - top):
            continue
        start = plain.find(text)
        if start >= 0 and plain.find(text, start + 1) < 0:
            end = start + len(text)
            glyphs = marked[start:end]
            normalized = text.translate(_PRINTED_CHARS)
            if _OPEN_BRACKET.search(normalized) and (closing := re.match(r"\s*[\]］]", marked[end:])):
                glyphs += closing[0]
            if _CLOSE_BRACKET.match(normalized) and (opening := re.search(r"[\[［]\s*$", marked[:start])):
                glyphs = opening[0] + glyphs
            matches.add(glyphs)
    if len(matches) == 1:
        return matches.pop()
    return None if require_match else line["text"]


def _usable_marker(prefix, suffix, style, numbers=""):
    separated = bool(prefix and prefix[-1].isspace())
    prefix, suffix = prefix.replace("\u00ad", "").rstrip("*_ \t\n"), suffix.lstrip()
    if re.search(r"\bTables?\s*$", prefix):
        return False
    if style == "bracketed":
        # Generic prose ending in "algorithm" or "point" can carry a reference.
        return not (_BRACKETED_LOCAL.search(prefix) or _BRACKETED_STRUCTURAL.search(prefix)
                    or _BRACKETED_LABEL.search(prefix) or _MEMBERSHIP_END.search(prefix))
    if style == "parenthesized" and _EQUATION_REFERENCE.search(prefix):
        return False
    local = (_BRACKETED_LOCAL.search(prefix) or _BRACKETED_STRUCTURAL.search(prefix) or _BRACKETED_LABEL.search(prefix)
             if style in {"superscript", "parenthesized"} else _LOCAL.search(prefix) or _STRUCTURAL.search(prefix))
    if style == "parenthesized":
        local = local or re.search(r"\b(?:Point|Algorithm)s?\.?\s*$", prefix)
    unit_power = style == "superscript" and _UNIT.search(prefix) and not re.search(r"[,;–—−-]", numbers)
    return (prefix and not (local or unit_power)
            and (re.search(r"(?:[^\W\d_]\w+|[\u3400-\u9fff]|[)\]”’$⟫])$", prefix)
                 or _ET_AL_END.search(prefix)
                 or (style in {"superscript", "parenthesized"}
                     and re.search(r"[.,;:!?。！，；：？]$", prefix) and _WORDS.search(prefix))
                 or (style == "superscript" and prefix[-1:].isdigit())
                 or (style == "parenthesized" and separated
                     and (_UNIT.search(prefix) or re.search(r"(?:\d|\b[^\W\d_]|[^\W\d_]\w*[-‐–])$", prefix))))
            and not re.match(r"^(?:[+*/=<>]|(?:mm|cm|kg|Hz|kPa)\b)", suffix))


def _bare_superscript(span):
    contents = span[2:-2] if span.startswith("\\") else span.strip("$")
    return _BARE_SUPERSCRIPT.fullmatch(contents.translate(_PRINTED_CHARS).translate(_ID_SEPARATORS))


def _author_year_markers(text, *, dates=False):
    from open_webui.utils.library.bibliography import journal_metrics, normalize_month

    normalized = text.translate(_PRINTED_CHARS).translate(_ID_SEPARATORS)
    for match in _YEAR.finditer(normalized):
        month = _MONTH_YEAR.fullmatch(match[0])
        publication_date = False
        if month and normalize_month(month[1]):
            preceding = normalized[max(0, match.start() - 160):match.start()].rstrip()
            # Publisher front matter often prints a venue followed by its issue month.
            publication_date = bool(_DATE_LABEL.search(preceding)) or any(journal_metrics(None, preceding[start.start():])
                for start in re.finditer(r"(?<!\S)\w", preceding))
        if publication_date == dates:
            yield match


def _citation_markers(text, styles):
    normalized = text.translate(_PRINTED_CHARS).translate(_ID_SEPARATORS)
    math = list(_MATH.finditer(normalized))
    matches = [(match, match.lastgroup) for match in _MARKER.finditer(normalized) if match.lastgroup in styles]
    if "superscript" in styles:
        matches.extend((match, "superscript") for match in _RAISED.finditer(normalized))
    if "author-year" in styles:
        matches.extend((match, "author-year") for match in _author_year_markers(normalized))
    previous_end = None
    for match, style in sorted(matches, key=lambda item: item[0].start()):
        start, end = match.span()
        enclosing = next((span for span in math if span.start() <= start < span.end()), None)
        if enclosing:
            if style != "superscript" or not _bare_superscript(enclosing[0]):
                continue
            start, end = enclosing.span()
        if style == "author-year":
            identity = match[0] + (")" if match[0].startswith("(") and not match[0].endswith(")") else "")
            identity = "".join(character for character in unicodedata.normalize("NFKD", identity)
                               if not unicodedata.combining(character))
            identity = re.sub(r"\s*等", " et al.", identity)
            yield match, style, re.sub(r"\s+", "", identity.replace("’", "'").casefold())
        elif ((previous_end is not None and not normalized[previous_end:start].strip())
              or _usable_marker(normalized[:start], normalized[end:], style, match[match.lastgroup])):
            yield match, style, re.sub(r"\s+", "", match[match.lastgroup].translate(_LOWER))
        else:
            continue
        previous_end = end


def citation_sequence(text: str, styles: tuple[str, ...]) -> tuple[tuple[str, str], ...]:
    """Return supported citations in order, including the printed notation and grouping."""
    if not styles:
        return ()
    # Keep raised digits before NFKC, which would otherwise turn them into baseline digits.
    text = _RAISED.sub(lambda match: "^{" + match[0].translate(_LOWER) + "}"
                       if match["unicode"] else match[0], text)
    text = unicodedata.normalize("NFKC", text.translate(str.maketrans("", "", "¨´`ˆ˜ˇ")))
    text = re.sub(r"(?<=\d)[*_]+|[*_]+(?=\d)", "", text)
    return tuple((style, identity) for _, style, identity in _citation_markers(text, styles))


def numeric_citations(text: str, styles: tuple[str, ...]):
    """Return citation identity counts for consumers that only need numeric markers."""
    return Counter(identity for style, identity in citation_sequence(text, styles) if style != "author-year")


def native_citation_text(source: str, native: str) -> str:
    """Exclude native numeric glyphs aligned to explicit source math from citations."""
    math = [span for span in _MATH.finditer(source) if not _bare_superscript(span[0])]
    if not math:
        return native
    from open_webui.utils.library.geometry import _key

    source_key, native_key = _key(source), _key(native)
    aligned = SequenceMatcher(None, source_key, native_key, autojunk=False).get_matching_blocks()
    native_math = []
    bounds = []
    for span in math:
        if bounds and _key(source[bounds[-1][1]:span.start()]) in {"", "and", "or"}:
            bounds[-1][1] = span.end()
        else:
            bounds.append(list(span.span()))
    for lo, hi in bounds:
        start, end = len(_key(source[:lo])), len(_key(source[:hi]))
        # Require some nearby prose to agree so an identical short number elsewhere
        # in the region cannot make a native citation look like an exponent.
        left, right = max(0, start - 8), min(len(source_key), end + 8)
        for a, b, size in aligned:
            if a <= left < right <= a + size:
                native_math.append((start + b - a, end + b - a))
                break
        else:
            # PDF math fonts reorder superscripts and expose membership/sum glyphs
            # as digits. Align the prose on both sides instead of requiring the
            # formula's plain glyph stream to equal its LaTeX spelling.
            starts = {0} if start == 0 else {b + start - a for a, b, size in aligned if a <= left < start <= a + size}
            ends = {len(native_key)} if end == len(source_key) else {
                b + end - a for a, b, size in aligned if a <= end < right <= a + size}
            if len(starts) == len(ends) == 1 and next(iter(starts)) <= next(iter(ends)):
                native_math.append((starts.pop(), ends.pop()))
    glyphs = list(native)
    for match in re.finditer(rf"[{_DIGITS}]", native):
        index = len(_key(native[:match.start()]))
        if any(start <= index < end for start, end in native_math):
            glyphs[match.start()] = match[0].translate(_LOWER)
    marked = "".join(glyphs)
    native_markers = list(_MARKER.finditer(native.translate(_PRINTED_CHARS).translate(_ID_SEPARATORS)))
    offsets = [index for index, character in enumerate(native) for _ in _key(character)]
    protected = set()
    for start, end in native_math:
        if start >= end:
            continue
        left, right = offsets[start], offsets[end - 1] + 1
        closing = re.match(r"[)\]}]+", marked[right:])
        if closing:
            right += len(closing[0])
        # Explicit numbered parentheses/intervals still need their original
        # numbers; the matching-marker path below handles those independently.
        if not _MARKER.search(marked[left:right].translate(_PRINTED_CHARS)):
            protected.add((left, right))
    for span in math:
        math_start, math_end = len(_key(source[:span.start()])), len(_key(source[:span.end()]))
        for marker in _MARKER.finditer(source.translate(_PRINTED_CHARS).translate(_ID_SEPARATORS), *span.span()):
            start, end = len(_key(source[:marker.start()])), len(_key(source[:marker.end()]))
            for a, b, size in aligned:
                if not (a <= start < end <= a + size and (
                        math_start >= 8 and a <= math_start - 8
                        or math_end + 8 <= len(source_key) and math_end + 8 <= a + size)):
                    continue
                candidates = [item for item in native_markers
                              if len(_key(native[:item.start()])) == start + b - a
                              and len(_key(native[:item.end()])) == end + b - a
                              and item.lastgroup == marker.lastgroup
                              and re.sub(r"\s+", "", item[0]) == re.sub(r"\s+", "", marker[0])]
                if len(candidates) == 1:
                    protected.add(candidates[0].span())
                break
    outer = []
    for start, end in sorted(protected, key=lambda bounds: (bounds[0], -bounds[1])):
        if not outer or start >= outer[-1][1]:
            outer.append((start, end))
    for start, end in reversed(outer):
        marked = marked[:start] + "$" + marked[start:end] + "$" + marked[end:]
    return marked


def _replace_markers(text, markers, replacements):
    for (match, _, number), replacement in reversed(list(zip(markers, replacements, strict=True))):
        if number == replacement:
            continue
        lo, hi = match.span(match.lastgroup)
        printed = text[lo:hi]
        raised = match.lastgroup == "unicode"
        if raised:
            replacement = replacement.translate(_RAISE)
        digit_pattern = rf"[{_DIGITS}]+" if raised else r"\d+"
        digits = iter(re.findall(digit_pattern, replacement))
        # Keep the translation's spaces, range punctuation and list separators when possible.
        value = re.sub(digit_pattern, lambda _: next(digits), printed) if (
            re.sub(r"\d", "", number) == re.sub(digit_pattern, "", replacement)) else replacement
        if match.lastgroup == "single":
            value = "{" + value + "}"
        text = text[:lo] + value + text[hi:]
    return text


def _aligned_citation_context(source, original, native, printed):
    from open_webui.utils.library.geometry import _key

    strip_math = bool(_MATH.search(native))
    def segments(text, markers):
        math = [span for span in _MATH.finditer(text) if _bare_superscript(span[0])]
        bounds = [next((span.span() for span in math if span.start() <= match.start() < span.end()), match.span())
                  for match, _, _ in markers]
        ends = [0] + [end for _, end in bounds]
        starts = [start for start, _ in bounds] + [len(text)]
        return [_key(_MATH.sub("", text[lo:hi]) if strip_math else text[lo:hi])
                for lo, hi in zip(ends, starts, strict=True)]

    return all(a == b or SequenceMatcher(None, a, b, autojunk=False).ratio() >= .97
               for a, b in zip(segments(source, original), segments(native, printed), strict=True))


def _bracketed_wrappers(text):
    math = list(_MATH.finditer(text))
    parts, converted = [], set()
    cursor, offset = 0, 0
    for match in _SUPERSCRIPT_WRAPPER.finditer(text.translate(_ID_SEPARATORS)):
        enclosing = next((span for span in math if span.start() <= match.start() < span.end()), None)
        if enclosing and match.span() != enclosing.span():
            continue
        literal = text[match.start(match.lastgroup):match.end(match.lastgroup)]
        replacement = f"[{literal.strip('[]').strip().translate(_LOWER)}]"
        prefix = text[cursor:match.start()]
        converted.add(offset + len(prefix))
        parts.extend((prefix, replacement))
        cursor, offset = match.end(), offset + len(prefix) + len(replacement)
    result = "".join([*parts, text[cursor:]])
    markers = list(_citation_markers(result, ("bracketed",)))
    if converted - {match.start() for match, _, _ in markers}:
        return text, list(_citation_markers(text, ("bracketed",)))
    return result, markers


def align_bracketed_citations(source, translation, native, styles):
    """Use printed brackets when the source OCR read the same citation as a raised number."""
    if "bracketed" not in styles or "superscript" in styles or not _SUPERSCRIPT_WRAPPER.search(source):
        return source, translation

    normalized, original = _bracketed_wrappers(source)
    printed = list(_citation_markers(native, ("bracketed",)))
    numbers = [number for _, _, number in printed]
    if not numbers or [number for _, _, number in original] != numbers:
        return source, translation
    if not _aligned_citation_context(normalized, original, native, printed):
        return source, translation
    translated, translation_markers = _bracketed_wrappers(translation)
    if [number for _, _, number in translation_markers] == numbers:
        translation = translated
    return normalized, translation


def correct_printed_citations(source, translation, native, styles):
    """Apply an unambiguous OCR number replacement without changing surrounding words."""
    numeric_styles = tuple(style for style in styles if style != "author-year")
    original = list(_citation_markers(source, numeric_styles))
    printed = list(_citation_markers(native, numeric_styles))
    if not original or [style for _, style, _ in original] != [style for _, style, _ in printed]:
        return source, translation
    orig_numbers = [number for _, _, number in original]
    numbers = [number for _, _, number in printed]
    if orig_numbers == numbers:
        return source, translation
    if not _aligned_citation_context(source, original, native, printed):
        return source, translation
    translated = list(_citation_markers(translation, numeric_styles))
    if [(style, number) for _, style, number in translated] == [(style, number) for _, style, number in original]:
        translation = _replace_markers(translation, translated, numbers)
    return _replace_markers(source, original, numbers), translation


def anchored_citation_source(region: dict, styles: tuple[str, ...], *, printed_lines=()) -> str:
    """Use matched native lines when they confirm different printed citation numbers."""
    text = region["text"]
    lines = (region.get("meta") or region).get("source_lines") or []
    if not lines or not styles:
        return text
    from difflib import SequenceMatcher
    from open_webui.utils.library.geometry import _key
    from open_webui.utils.library.paragraphs import join_lines

    native = join_lines([printed_citation_line(line, printed_lines) for line in lines])
    text, _ = align_bracketed_citations(text, "", native, styles)
    text, _ = correct_printed_citations(text, "", native_citation_text(text, native), styles)
    native_styles = tuple(style for style in styles if style in {"parenthesized", "bracketed"})
    if numeric_citations(text, native_styles) == numeric_citations(native, native_styles):
        return text
    if SequenceMatcher(None, _key(_MARKER.sub("", text)), _key(_MARKER.sub("", native)), autojunk=False).ratio() >= .97:
        return native
    return text


_RECOVERY_CHARS = str.maketrans("，；、–—−⁻", ",;,----")


def _recovery_markers(text, styles, *, printed=False):
    normalized = text.translate(_PRINTED_CHARS).translate(_RECOVERY_CHARS)
    math = list(_MATH.finditer(normalized))
    candidates = [(match, match.lastgroup) for match in _MARKER.finditer(normalized)
                  if match.lastgroup in styles and _usable_marker(
                      normalized[:match.start()], normalized[match.end():], match.lastgroup)]
    if "superscript" in styles or ("bracketed" in styles and not printed):
        candidates.extend((match, "superscript") for match in _SUPERSCRIPT_WRAPPER.finditer(normalized)
                          if "superscript" in styles or match["unicode"] or match[match.lastgroup].strip().startswith("["))
    end = 0
    for match, style in sorted(candidates, key=lambda item: (item[0].start(), -item[0].end())):
        start = match.start()
        if start < end or any(span.start() <= start < span.end() and span.span() != match.span() for span in math):
            continue
        end = match.end()
        identity = re.sub(r"\s+", "", match[match.lastgroup].translate(_LOWER)).strip("[]")
        yield start, end, style, identity


def _marker_offsets(text, markers):
    from open_webui.utils.library.geometry import _key

    parts, positions = [], []
    cursor = offset = 0
    for start, end, style, number in markers:
        key = _key(text[cursor:start])
        parts.append(key)
        offset += len(key)
        positions.append((offset, start, end, style, number))
        cursor = end
    parts.append(_key(text[cursor:]))
    return "".join(parts), positions


def _missing_marker_position(source, native, relative, start, end):
    from open_webui.utils.library.geometry import _key

    # Add a printed bracket only inside matching prose. Adjacent punctuation
    # distinguishes, for example, "rotation [36]," from "rotation, [36]".
    if not 8 <= relative <= len(_key(source)) - 8:
        return None
    before, after = native[:start].rstrip(), native[end:].lstrip()
    left = before[-1] if before and before[-1] in ".,;:!?)" else ""
    right = after[0] if after and after[0] in ".,;:!?)" else ""
    for position in range(1, len(source)):
        if not source[position - 1].isalnum():
            continue
        index = len(_key(source[:position]))
        if index > relative:
            break
        if index == relative:
            if left:
                if not source[position:].startswith(left):
                    return None
                position += 1
            if right and not source[position:].lstrip().startswith(right):
                return None
            return position
    return None


def _render_citation(literal, style, number):
    if style == "bracketed":
        return f"[{number}]"
    if style == "parenthesized":
        return f"({number})"
    if literal[0] in _DIGITS:
        return number.translate(_RAISE).replace("-", "⁻")
    if literal.startswith("<"):
        return f"<sup>{number}</sup>"
    if re.search(r"\^[1-9](?=\$|$)", literal):
        return re.sub(r"\^[1-9](?=\$|$)", "^{" + number + "}", literal)
    return re.sub(r"(?<=[{^])\s*\d[\d,;\s–—−-]*", number, literal, count=1)


def recover_printed_citations(path, page_index, source, translation, styles):
    """Recover marker-only corrections from a uniquely matched native PDF passage.

    Called by the offline repair path for one saved block. Return corrected source
    and a verified draft, an empty draft if its marker placement is unresolved, or
    None if the original page cannot establish which markers belong to the block.
    """
    from open_webui.utils.library.paragraphs import join_lines
    import pymupdf

    if not set(styles) & {"bracketed", "parenthesized", "superscript"}:
        return None
    original = list(_recovery_markers(source, styles))
    source_key, source_positions = _marker_offsets(source, original)
    if len(source_key) < 40:
        return None
    with pymupdf.open(path) as pdf:
        blocks = pdf[page_index].get_text("dict", flags=pymupdf.TEXTFLAGS_DICT & ~pymupdf.TEXT_PRESERVE_IMAGES)["blocks"]
    native = join_lines([_printed_span_text(line["spans"]) for block in blocks for line in block.get("lines", [])])
    if "superscript" in styles:
        native = native_citation_text(source, native)
    native_key, native_positions = _marker_offsets(native, _recovery_markers(native, styles, printed=True))
    offset = native_key.find(source_key)
    if offset < 0 or native_key.find(source_key, offset + 1) >= 0:
        return None
    by_position = defaultdict(list)
    for position, *marker in native_positions:
        relative = position - offset
        if 0 <= relative <= len(source_key):
            by_position[relative].append(marker)

    changes, original_sequence, verified_sequence = [], [], []
    for relative, start, end, style, number in source_positions:
        if not by_position[relative]:
            return None
        _, _, printed_style, printed_number = by_position[relative].pop(0)
        original_sequence.append((style, number))
        verified_sequence.append((printed_style, printed_number))
        if (style, number) != (printed_style, printed_number):
            changes.append((start, end, _render_citation(source[start:end], printed_style, printed_number)))
    missing = False
    for relative, markers in by_position.items():
        for start, end, style, number in markers:
            if relative == 0:
                # A preceding sentence's terminal citation can share the offset
                # of the first word in a saved fragment.
                continue
            if style != "bracketed" or (position := _missing_marker_position(source, native, relative, start, end)) is None:
                return None
            prefix = " " if native[start - 1:start].isspace() else ""
            changes.append((position, position, prefix + f"[{number}]"))
            missing = True
    for start, end, replacement in sorted(changes, reverse=True):
        source = source[:start] + replacement + source[end:]

    corrected_key, corrected_positions = _marker_offsets(source, _recovery_markers(source, styles))
    if corrected_key != source_key:
        return None
    corrected_sequence = [item[3:] for item in corrected_positions]
    if not missing and corrected_sequence != verified_sequence:
        return None
    if "author-year" in styles and Counter(citation_sequence(source, ("author-year",))) != Counter(citation_sequence(translation, ("author-year",))):
        return source, ""
    translated = list(_recovery_markers(translation, styles))
    translated_sequence = [(style, number) for _, _, style, number in translated]
    if Counter(translated_sequence) == Counter(corrected_sequence):
        return source, translation
    if missing or translated_sequence != original_sequence:
        return source, ""
    for (start, end, style, number), (printed_style, printed_number) in reversed(
            list(zip(translated, verified_sequence, strict=True))):
        if (style, number) != (printed_style, printed_number):
            replacement = _render_citation(translation[start:end], printed_style, printed_number)
            translation = translation[:start] + replacement + translation[end:]
    return source, translation if [marker[2:] for marker in _recovery_markers(translation, styles)] == corrected_sequence else ""


def _restore_inline_math(source, native, alignment):
    from open_webui.utils.library.geometry import _key

    # A numeric citation wrapped in LaTeX still takes its number from the PDF.
    formulas = [match for match in _MATH.finditer(source)
                if not (_bare_superscript(match[0]) or _SUPERSCRIPT_WRAPPER.fullmatch(match[0]))]
    if not formulas:
        return native
    native_offsets = [index for index, character in enumerate(native)
                      for _ in _key(character)]
    matches = alignment.get_matching_blocks()
    replacements = []
    for formula in formulas:
        start, end = (len(_key(source[:offset])) for offset in formula.span())
        if start == end:
            symbol = re.fullmatch(r"\^?\{?([+−±-]+)\}?", formula[0].strip("$"))
            offsets = {b + start - a for a, b, count in matches
                       if a <= max(0, start - 8) and min(len(_key(source)), end + 8) <= a + count}
            if not symbol or len(offsets) != 1:
                return None
            offset = offsets.pop()
            left = native_offsets[offset - 1] + 1 if offset else 0
            right = native_offsets[offset] if offset < len(native_offsets) else len(native)
            literal = native[left:right]
            if literal.strip() != symbol[1]:
                return None
            left += len(literal) - len(literal.lstrip())
            right -= len(literal) - len(literal.rstrip())
            replacements.append((left, right, formula[0]))
            continue
        starts = [b + start - a for a, b, count in matches if count and a <= start <= a + count]
        ends = [b + end - a for a, b, count in matches if count and a <= end <= a + count]
        if starts and ends and min(starts) == max(ends):
            # Some embedded math fonts expose only a private-use glyph. Keep the
            # visual formula at that glyph's aligned position in the printed prose.
            offset = min(starts)
            left = native_offsets[offset - 1] + 1 if offset else 0
            right = native_offsets[offset] if offset < len(native_offsets) else len(native)
            literal = native[left:right]
            glyphs = list(re.finditer(r"[\ue000-\uf8ff\U000f0000-\U000ffffd\U00100000-\U0010fffd]+", literal))
            if len(glyphs) != 1:
                return None
            left, right = left + glyphs[0].start(), left + glyphs[0].end()
            replacements.append((left, right, formula[0]))
            continue
        if not starts or not ends or not 0 <= min(starts) < max(ends) <= len(native_offsets):
            return None
        left, right = native_offsets[min(starts)], native_offsets[max(ends) - 1] + 1
        # Baseline symbols can extend beyond the aligned letters.
        remainder = re.match(r"[+−±]+", native[right:])
        if remainder and re.search(r"[+−±]", formula[0]):
            right += len(remainder[0])
        if left > 0 and native[left - 1] in "ˆˉ" and re.search(r"\\(?:hat|bar|overline)", formula[0]):
            left -= 1
        if replacements and left < replacements[-1][1]:
            return None
        replacements.append((left, right, formula[0]))
    for left, right, formula in reversed(replacements):
        native = native[:left] + formula + native[right:]
    return native


def verified_pdf_source(path, block, styles):
    """Select the printed passage for an existing paragraph or caption from native PDF text."""
    from open_webui.utils.library.geometry import _key
    from open_webui.utils.library.paragraphs import join_lines
    import pymupdf

    meta = block.get("meta") or block
    anchors = meta.get("source_lines") or []
    if block["kind"] not in {"paragraph", "caption", "heading", "footnote"} or not anchors:
        return None
    if meta.get("bbox_source") != "text_layer" or any(not line.get("bbox") for line in anchors):
        return None
    with pymupdf.open(path) as pdf:
        page = pdf[block["page_index"]]
        page.set_rotation(0)
        width, height = page.cropbox.width, page.cropbox.height
        printed_lines = []
        for entry in page.get_text("dict", flags=pymupdf.TEXTFLAGS_DICT & ~pymupdf.TEXT_PRESERVE_IMAGES)["blocks"]:
            for line in entry.get("lines", []):
                spans = line["spans"]
                plain = " ".join("".join(span["text"] for span in spans).split())
                printed = " ".join(_printed_span_text(spans).split()) if "superscript" in styles else plain
                box = [value / (width if index % 2 == 0 else height) for index, value in enumerate(line["bbox"])]
                printed_lines.append((box, plain, printed))
    lines = [printed_citation_line(anchor, printed_lines, require_match=True) for anchor in anchors]
    if any(line is None for line in lines):
        return None
    from open_webui.utils.library.layout import reading_order

    ordered = reading_order([{"text": text, "bbox": [anchor["bbox"][0], anchor["bbox"][3],
        anchor["bbox"][2], anchor["bbox"][3]]} for anchor, text in zip(anchors, lines, strict=True)],
        separate_footers=False)
    native = unicodedata.normalize("NFC", join_lines([line["text"] for line in ordered]).replace("\u00ad", ""))
    native = re.sub(r"˙([A-Za-z])", lambda match: unicodedata.normalize("NFC", match[1] + "\u0307"), native)
    native = re.sub(r"´([A-Za-zı])", lambda match: unicodedata.normalize("NFC", match[1].replace("ı", "i") + "\u0301"), native)
    if "author-year" in styles:
        native = re.sub(rf"(?<=[^\W\d_])-\s+(?={_SURNAME}\s+(?:et\s+al\.|and\b|&|[,\s]+{_PUBLICATION_YEAR}))", "-", native)
    source = block["text"]
    recovered = recover_printed_citations(path, block["page_index"], source, "", styles)
    if recovered and recovered[0] != source:
        return recovered[0]
    source_key, native_key = _key(source), _key(native)
    if not source_key or not native_key:
        return None
    alignment = SequenceMatcher(None, source_key, native_key, autojunk=False)
    if _MATH.search(source):
        native = _restore_inline_math(source, native, alignment)
        if native is None:
            return None
        native_key = _key(native)
        alignment = SequenceMatcher(None, source_key, native_key, autojunk=False)
    if alignment.ratio() < .97 or (min(len(source_key), len(native_key)) < 40 and source_key != native_key):
        return None
    if len(citation_sequence(source, styles)) > len(citation_sequence(native, styles)):
        return None
    if source == native:
        return source
    return native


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
                        if not re.search(r"(?:[^\W\d_]{2}|[\u3400-\u9fff])$", before):
                            continue
                        if not _usable_marker(before, after, match.lastgroup):
                            continue
                        if match.lastgroup == "parenthesized" and after and after[0] not in ".,;:，。；：":
                            continue
                        samples[match.lastgroup].add(match[0])
                    for match in _author_year_markers(prose):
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
