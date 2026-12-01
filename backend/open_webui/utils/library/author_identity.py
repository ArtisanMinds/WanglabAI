"""Resolve author mentions using bibliographic evidence from the visible papers."""
from __future__ import annotations

import re
import unicodedata
from collections import Counter, defaultdict
from dataclasses import dataclass
from itertools import chain, combinations
from functools import lru_cache

from open_webui.utils.library.bibliography import _email, display_name, valid_orcid


_HAN = re.compile(r"[\u3400-\u9fff\uf900-\ufaff]+")
_ADDRESS = re.compile(r"[^\s<>()@,;]+@[^\s<>()@,;]+")
_FAMILY_PARTICLES = {"da", "de", "del", "der", "di", "du", "la", "le", "van", "von"}
_ROLE_MAILBOXES = {
    "admin", "contact", "correspondence", "corresponding", "editorial",
    "group", "info", "lab", "laboratory", "office", "secretariat", "support", "team",
}


@dataclass(frozen=True)
class AuthorIdentity:
    id: str
    name: str
    aliases: tuple[str, ...]


@dataclass(frozen=True)
class _Mention:
    paper_id: str
    index: int
    name: str
    forms: tuple[tuple[str, tuple[str, ...]], ...]
    compound_forms: tuple[tuple[str, tuple[str, ...]], ...]
    structured: bool
    orcid: str | None
    email: str | None
    institutions: frozenset[str]


def _tokens(text):
    text = unicodedata.normalize("NFKC", text).casefold()
    pieces = []
    for char in text:
        if unicodedata.name(char, "").startswith("LATIN"):
            pieces.extend(part for part in unicodedata.normalize("NFD", char) if part.isalpha())
        elif char.isalnum() or unicodedata.category(char).startswith("M"):
            pieces.append(char)
        elif char not in "'\u2019":
            pieces.append(" ")
    return tuple("".join(pieces).split())


def _forms(name, author):
    words = _tokens(name)
    compact = "".join(words)
    if len(compact) > 1 and _HAN.fullmatch(compact):
        return ((compact, ()),), (), True
    family = _tokens(str(author.get("family") or ""))
    given = _tokens(str(author.get("given") or ""))
    if family and given:
        return ((" ".join(family), given),), (), True
    if "," in name:
        before, after = map(_tokens, name.split(",", 1))
        if before and after:
            return ((" ".join(before), after),), (), True
    if len(words) < 2:
        return (((compact, ()),) if len(compact) > 1 else ()), (), True
    last = len(words) - 1
    while last > 1 and words[last - 1] in _FAMILY_PARTICLES:
        last -= 1
    first = 1
    while first < len(words) - 1 and words[first - 1] in _FAMILY_PARTICLES:
        first += 1
    forms = ((" ".join(words[last:]), words[:last]), (" ".join(words[:first]), words[first:]))
    # Only an explicit surname on the opposite byline can establish a different split.
    compound = tuple((" ".join(words[-size:]), words[:-size]) for size in range(2, len(words)))
    compound += tuple((" ".join(words[:size]), words[size:]) for size in range(2, len(words)))
    return forms, compound, False


def _author_email(value):
    value = _email(value)
    if value:
        tokens = set(_tokens(value.split("@", 1)[0].split("+", 1)[0]))
        if not tokens.intersection(_ROLE_MAILBOXES):
            return value.casefold()
    return None


def _initial_key(form):
    family, given = form
    return family, tuple(word[0] for word in given)


def _full_form(form):
    family, given = form
    return all(len(word) > 1 for word in (*family.split(), *given))


def _name_match(left, right):
    left_forms = left.forms + (left.compound_forms if right.structured else ())
    right_forms = right.forms + (right.compound_forms if left.structured else ())
    strength = 0
    for left_family, left_given in left_forms:
        for right_family, right_given in right_forms:
            if left_family != right_family or len(left_given) != len(right_given):
                continue
            if left_given == right_given and _full_form((left_family, left_given)):
                return 2
            if all(len(word) > 1 for word in left_family.split()) and all(
                a == b or (min(len(a), len(b)) == 1 and a[0] == b[0])
                for a, b in zip(left_given, right_given)
            ):
                strength = 1
    return strength


@lru_cache(maxsize=1024)
def _member_spellings(name):
    words = _tokens(name)
    forms = {words: (name,)}
    if len(words) == 1 and _HAN.fullmatch(words[0]) and 2 <= len(words[0]) <= 6:
        from pypinyin import lazy_pinyin

        syllables = lazy_pinyin(words[0])
        if len(syllables) == len(words[0]):
            # Let the printed family/given boundary establish how many characters belong to the surname.
            for split in range(1, min(3, len(syllables))):
                surname, given = "".join(syllables[:split]), "".join(syllables[split:])
                variants = (name, name[split:] + name[:split],
                            f"{surname.title()} {given.title()}", f"{given.title()} {surname.title()}")
                forms[(surname, given)] = variants
                forms[(given, surname)] = variants
    elif len(words) == 2 and all(len(word) > 1 for word in words):
        forms[words[::-1]] = (name,)
    return forms


def resolve_authors(papers, institutions, *, roster=()):
    """Map (paper ID, byline index) to identity within these visible papers.

    Institution keys are aligned to each paper's author list. Email stays local to
    this call. The caller owns scope authorization and the returned labels.
    """
    mentions = []
    paper_members = defaultdict(list)
    by_orcid, by_email = defaultdict(list), defaultdict(list)
    public_names = defaultdict(dict)
    for member_id, names in roster:
        for name in names:
            for form, aliases in _member_spellings(name.strip()).items():
                public_names[form][member_id] = aliases
    members_by_mention, aliases_by_mention = {}, {}
    for paper in sorted(papers, key=lambda value: value["id"]):
        paper_id = paper["id"]
        known_institutions = institutions.get(paper_id, ())
        byline = paper["bib"].get("authors") or []
        selected = {item["index"]: _tokens(item["name"]) for item in paper.get("member_authors") or []
                    if isinstance(item, dict) and type(item.get("index")) is int and isinstance(item.get("name"), str)}
        candidates = defaultdict(list)
        for index, author in enumerate(byline):
            if not isinstance(author, dict):
                continue
            source = author.get("name") or display_name(author.get("given"), author.get("family"))
            name = " ".join(_ADDRESS.sub("", str(source)).split()).strip(" ()<>")
            if not name or "@" in name:
                continue
            forms, compound, structured = _forms(name, author)
            orcid = valid_orcid(author.get("orcid"))
            email = _author_email(author.get("email"))
            affiliation = frozenset(filter(None, known_institutions[index])) if index < len(known_institutions) else frozenset()
            mention_id = len(mentions)
            mentions.append(_Mention(paper_id, index, name, forms, compound, structured, orcid, email, affiliation))
            if public_names and selected:
                spelling = _tokens(name)
                matches = public_names.get(spelling, {})
                if len(matches) == 1:
                    member_id, aliases = next(iter(matches.items()))
                    candidates[member_id].append((mention_id, aliases, selected.get(index) == spelling))
            paper_members[paper_id].append(mention_id)
            if orcid:
                by_orcid[orcid].append(mention_id)
            if email:
                by_email[email].append(mention_id)
        for member_id, matches in candidates.items():
            if len(matches) == 1 and matches[0][2]:
                mention_id, aliases, _ = matches[0]
                members_by_mention[mention_id] = member_id
                aliases_by_mention[mention_id] = aliases

    roots = list(range(len(mentions)))
    components = {index: {index} for index in roots}

    matched = {}

    def name_match(first, second):
        # Components are rechecked on every merge; a pair of mentions always compares the same way.
        pair = (first, second) if first < second else (second, first)
        if pair not in matched:
            matched[pair] = _name_match(mentions[pair[0]], mentions[pair[1]])
        return matched[pair]

    def compatible_members(members, *, check_names):
        indexed = [(index, mentions[index]) for index in members]
        entries = [entry for _, entry in indexed]
        return (len({entry.paper_id for entry in entries}) == len(entries)
                and len({entry.orcid for entry in entries if entry.orcid}) <= 1
                and len({members_by_mention[i] for i in members if i in members_by_mention}) <= 1
                and (not check_names or all(
                    (left.orcid and left.orcid == right.orcid) or name_match(i, j)
                    or (i in members_by_mention and members_by_mention[i] == members_by_mention.get(j))
                    for (i, left), (j, right) in combinations(indexed, 2)
                )))

    def merge(groups):
        root = min(groups)
        for other in groups - {root}:
            members = components.pop(other)
            components[root].update(members)
            for index in members:
                roots[index] = root

    repeated_orcids = set()
    for orcid, indices in by_orcid.items():
        if compatible_members(indices, check_names=False):
            merge(set(indices))
        else:
            repeated_orcids.add(orcid)

    by_member = defaultdict(set)
    for index, member_id in members_by_mention.items():
        by_member[member_id].add(roots[index])
    for groups in by_member.values():
        members = set().union(*(components[root] for root in groups))
        if compatible_members(members, check_names=True):
            merge(groups)
        else:
            for index in members:
                aliases_by_mention.pop(index, None)

    for indices in by_email.values():
        groups = {roots[index] for index in indices}
        if len(groups) < 2:
            continue
        members = set().union(*(components[root] for root in groups))
        if compatible_members(members, check_names=True):
            merge(groups)

    blocked = set()

    def merge_candidates(pairs):
        neighbors = defaultdict(set)
        for first, second in pairs:
            left, right = roots[first], roots[second]
            if (left != right and blocked.isdisjoint(components[left]) and blocked.isdisjoint(components[right])
                    and compatible_members(components[left] | components[right], check_names=True)):
                neighbors[left].add(right)
                neighbors[right].add(left)
        while neighbors:
            pending = [next(iter(neighbors))]
            groups = set()
            while pending:
                group = pending.pop()
                if group not in groups:
                    groups.add(group)
                    pending.extend(neighbors.pop(group))
            members = set().union(*(components[root] for root in groups))
            if compatible_members(members, check_names=True):
                merge(groups)
            else:
                blocked.update(members)

    # Exact name and institution keys avoid forming pairs across a common surname.
    by_institution = defaultdict(list)
    for index, row in enumerate(mentions):
        for institution in row.institutions:
            for form in set((*row.forms, *row.compound_forms)):
                if _full_form(form):
                    by_institution[institution, form].append(index)
    merge_candidates({
        (first, second)
        for indices in by_institution.values() for first, second in combinations(indices, 2)
        if mentions[first].paper_id != mentions[second].paper_id and name_match(first, second) == 2
    })

    # Count distinct, independently resolved coauthor identities once per paper pair.
    shared = defaultdict(set)
    for root, members in components.items():
        if len(members) > 1:
            for pair in combinations(sorted(mentions[index].paper_id for index in members), 2):
                shared[pair].add(root)
    linked_papers = {paper_id for pair in shared for paper_id in pair}
    by_name = {}
    for paper_id in linked_papers:
        exact, initials, abbreviated = defaultdict(set), defaultdict(set), defaultdict(set)
        by_name[paper_id] = exact, initials, abbreviated
        for index in paper_members[paper_id]:
            row = mentions[index]
            for form in (*row.forms, *row.compound_forms):
                key = _initial_key(form)
                initials[key].add(index)
                if _full_form(form):
                    exact[form].add(index)
                else:
                    abbreviated[key].add(index)

    strengths = defaultdict(set)
    for (first_paper, second_paper), coauthors in shared.items():
        left_exact, left_initials, left_short = by_name[first_paper]
        right_exact, right_initials, right_short = by_name[second_paper]
        candidates = chain.from_iterable(
            ((first, second) for key in left.keys() & right.keys() for first in left[key] for second in right[key])
            for left, right in ((left_exact, right_exact), (left_short, right_initials), (left_initials, right_short))
        )
        for first, second in candidates:
            left_root, right_root = roots[first], roots[second]
            if left_root == right_root:
                continue
            count = len(coauthors) - (left_root in coauthors) - (right_root in coauthors)
            left, right = mentions[first], mentions[second]
            same_institution = not left.institutions.isdisjoint(right.institutions)
            if count < 2 and not (count == 1 and same_institution):
                continue
            if strength := _name_match(left, right):
                strengths[(strength, count, same_institution)].add((first, second))
    for strength in sorted(strengths, reverse=True):
        merge_candidates(strengths[strength])

    resolved = {}
    for members in components.values():
        entries = [mentions[index] for index in sorted(members)]
        anchor = entries[0]
        orcid = next((entry.orcid for entry in entries if entry.orcid not in repeated_orcids and entry.orcid), None)
        identity = f"author:orcid:{orcid}" if orcid else f"author:{anchor.paper_id}:{anchor.index}"
        display = Counter(entry.name for entry in entries)
        names = sorted(display, key=lambda name: (
            -sum(len(word) > 1 for word in _tokens(name)), -display[name], -len(name), name,
        ))
        variants = (alias for index in sorted(members) for alias in aliases_by_mention.get(index, ()))
        aliases = tuple(dict.fromkeys(name for name in chain(names[1:], variants) if name.casefold() != names[0].casefold()))
        value = AuthorIdentity(identity, names[0], aliases)
        for entry in entries:
            resolved[entry.paper_id, entry.index] = value
    return resolved
