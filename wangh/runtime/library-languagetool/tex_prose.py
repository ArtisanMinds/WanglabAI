"""English proofreading of LaTeX prose, with editable ranges in the original source."""
from bisect import bisect_right
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
import json
import re
from threading import Lock
from urllib.parse import urlencode
from urllib.request import urlopen

from yalafi import defs, parameters, parser, utils
from yalafi.packages import amsmath, graphicx


class TableBoundary(defs.TextToken):
    pass


def table_start(parser, buf, env, args, delimiters, pos):
    return [TableBoundary(pos, "start", pos_fix=True)]


def table_end(parser, buf, env, args, delimiters, pos):
    return [TableBoundary(pos, "end", pos_fix=True)]


def extract_prose(source):
    parms = parameters.Parameters("en")
    # Documents select TeX packages for compilation. Proofreading loads only its known parser modules.
    for name in (r"\usepackage", r"\RequirePackage", r"\documentclass", r"\LoadClass"):
        parms.macro_defs_python.append(defs.Macro(parms, name, args="OA"))
    parms.macro_defs_python.extend([
        defs.Macro(parms, r"\ensuremath", args="A", repl="0"),
        defs.Macro(parms, r"\multicolumn", args="AAA", repl="#3"),
        defs.Macro(parms, r"\multirow", args="OAOAOA", repl="#6"),
        defs.Macro(parms, r"\includegraphics", args="*OA"),
    ])
    for name, args in {"tabular": "OA", "tabular*": "AOA", "tabularx": "AOA",
                       "tabulary": "AOA", "longtable": "OA", "array": "OA"}.items():
        parms.environment_defs.append(defs.Environ(parms, name, args=args, repl=table_start,
                                                   end_func=table_end, add_pars=False))
    for name in ("verbatim", "verbatim*", "lstlisting", "minted", "tikzpicture", "thebibliography"):
        parms.environment_defs.append(defs.Environ(parms, name, remove=True))
    parms.math_displayed_simple = True
    for placeholders in (parms.lang_context.math_repl_inline, parms.lang_context.math_repl_display):
        placeholders[:] = ["0"]
    packages = [(mod.__name__.split(".")[-1], (mod.require_packages, mod.init_module))
                for mod in (amsmath, graphicx)]
    tokens = parser.Parser(parms, packages).parse(source)
    parts = []
    positions = []
    cell = []
    depth = 0

    def finish_cell():
        text, offsets = utils.get_txt_pos(cell)
        cell.clear()
        start = len(text) - len(text.lstrip())
        end = len(text.rstrip())
        # Scientific codes and values in a data cell do not form an English sentence.
        if re.search(r"[A-Za-z][a-z]", text):
            parts.append(text[start:end])
            positions.extend(offsets[start:end])
        parts.append("\n\n")
        positions.extend((-1, -1))

    for token in tokens:
        if isinstance(token, TableBoundary):
            finish_cell()
            depth += 1 if token.txt == "start" else -1
        elif depth > 0:
            if token.txt.isspace() and (source[token.pos:token.pos + 1] == "&"
                                        or source.startswith(r"\\", token.pos)):
                finish_cell()
            else:
                cell.append(token)
        else:
            parts.append(token.txt)
            positions.extend([token.pos] * len(token.txt) if token.pos_fix
                             else range(token.pos, token.pos + len(token.txt)))
    if cell:
        finish_cell()
    # Single-letter and Roman panel labels have number semantics, including in figure captions.
    text = re.sub(r"\(([a-z]|[ivxlcdm]+)\)", lambda match: "(" + "1" * len(match[1]) + ")",
                  "".join(parts), flags=re.I)
    return text, positions


BATCH_CHARS = 12000
CHECK_WORKERS = 4
CACHE_PARAGRAPHS = 20000
MAX_ITEMS = 500
# Most saves change one paragraph. Results are cached by paragraph text so a save rechecks only the
# paragraphs that changed, for every collaborator and file in this service.
_cache: OrderedDict[str, list] = OrderedDict()
_cache_lock = Lock()


def paragraphs(text, limit=BATCH_CHARS):
    for paragraph in re.finditer(r"(?:[^\n]|\n(?!\n))+", text):
        body = paragraph[0]
        if not body.strip():
            continue
        start = 0
        while start < len(body):
            end = min(start + limit, len(body))
            if end < len(body):
                for separator in (". ", "\n", " "):
                    cut = body.rfind(separator, start + limit // 2, end)
                    if cut >= 0:
                        end = cut + len(separator)
                        break
            yield paragraph.start() + start, body[start:end]
            start = end


def utf16_length(text):
    return len(text.encode("utf-16-le")) // 2


def check_batch(batch):
    """Check paragraphs in one request and return each paragraph's matches in its own UTF-16 offsets."""
    starts, units = [], 0
    for text in batch:
        starts.append(units)
        units += utf16_length(text) + 2
    results = {text: [] for text in batch}
    for match in check_english("\n\n".join(batch)):
        index = bisect_right(starts, match["offset"]) - 1
        offset = match["offset"] - starts[index]
        if offset + match["length"] <= utf16_length(batch[index]):
            results[batch[index]].append({"offset": offset, "length": match["length"], "rule": match["rule"],
                                          "message": match["message"], "replacements": match["replacements"]})
    return results


def paragraph_matches(texts):
    found, missing = {}, []
    with _cache_lock:
        for text in texts:
            if text in _cache:
                _cache.move_to_end(text)
                found[text] = _cache[text]
            elif text not in found:
                found[text] = None
                missing.append(text)
    batches, size = [], BATCH_CHARS
    for text in missing:
        if size + len(text) > BATCH_CHARS:
            batches.append([])
            size = 0
        batches[-1].append(text)
        size += len(text) + 2
    with ThreadPoolExecutor(CHECK_WORKERS) as pool:
        checked = {text: matches for result in pool.map(check_batch, batches) for text, matches in result.items()}
    with _cache_lock:
        for text, matches in checked.items():
            _cache[text] = matches
        while len(_cache) > CACHE_PARAGRAPHS:
            _cache.popitem(last=False)
    return {**found, **checked}


def check_english(text):
    body = urlencode({"language": "en-US", "text": text}).encode()
    with urlopen("http://127.0.0.1:8081/v2/check", body, timeout=30) as response:
        return json.load(response)["matches"]


def issue_kind(rule):
    issue = rule.get("issueType")
    category = rule["category"]["id"]
    if rule["id"].startswith("MORFOLOGIK_RULE_"):
        return "Spelling"
    if category == "PUNCTUATION" or rule["id"] == "COMMA_PARENTHESIS_WHITESPACE":
        return "Punctuation"
    if category == "TYPOGRAPHY":
        return "Typography"
    if issue == "misspelling" or category == "GRAMMAR":
        return "Grammar"
    return {"style": "Style", "register": "Style", "typographical": "Typography",
            "grammar": "Grammar", "duplication": "Grammar"}.get(issue, "Other")


def proofread(source):
    return proofread_prose(source, *extract_prose(source))


def proofread_prose(source, prose, positions):
    if not prose.strip():
        return []
    lines = [0, *(match.end() for match in re.finditer("\n", source))]
    chunks = list(paragraphs(prose))
    results = paragraph_matches([chunk for _, chunk in chunks])
    items = []
    for base, chunk in chunks:
        if not results[chunk]:
            continue
        # LanguageTool offsets count UTF-16 units. YaLafi and the writing API count code points.
        units = 0
        offsets = {0: base}
        for index, char in enumerate(chunk, base + 1):
            units += 2 if ord(char) > 0xffff else 1
            offsets[units] = index
        for match in results[chunk]:
            start = offsets[match["offset"]]
            end = offsets[match["offset"] + match["length"]]
            replacements = [item["value"] for item in match["replacements"]]
            if start == end:
                # Anchor insertions to one literal character so a collaborator can revalidate the edit.
                if start >= base + len(chunk):
                    continue
                end += 1
                replacements = [value + prose[start] for value in replacements]
            origin = positions[start]
            length = end - start
            matched = prose[start:end]
            if (origin < 0 or source[origin:origin + length] != matched
                    or any(positions[i] != origin + i - start for i in range(start, end))):
                continue
            line = bisect_right(lines, origin)
            items.append({"rule": match["rule"]["id"], "kind": issue_kind(match["rule"]),
                          "span": {"char_start": origin, "char_end": origin + length},
                          "line": line, "column": origin - lines[line - 1] + 1,
                          "matched_text": matched, "message": match["message"], "suggestions": replacements})
            if len(items) == MAX_ITEMS:
                return items
    return items
