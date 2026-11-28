"""Resolve printed affiliations against the packaged Research Organization Registry."""

import json
import re
import sqlite3
from contextlib import closing
from functools import lru_cache
from pathlib import Path
from unicodedata import normalize

REGISTRY = Path(__file__).with_name("data") / "ror-institutions.sqlite3"


def institution_key(name: str) -> str:
    return " ".join(re.findall(r"[^\W_]+", normalize("NFKC", name).casefold())).removeprefix("the ")


def institution_localities(identities):
    """Return the first available ROR locality for each requested organization."""
    ids = list(dict.fromkeys(identity for identity in identities if identity.startswith("https://ror.org/")))
    if not ids:
        return {}
    localities = {}
    with closing(sqlite3.connect(f"{REGISTRY.as_uri()}?mode=ro&immutable=1", uri=True)) as db:
        for offset in range(0, len(ids), 500):
            batch = ids[offset:offset + 500]
            placeholders = ",".join("?" for _ in batch)
            for identity, encoded in db.execute(
                f"SELECT id, locations FROM organization WHERE id IN ({placeholders})", batch
            ):
                if locality := next(filter(None, json.loads(encoded)), ""):
                    localities[identity] = locality
    return localities


def institution_short_names(identities):
    """Return an official acronym only when the resolved organization has one shorter candidate."""
    ids = [identity for identity in identities if identity.startswith("https://ror.org/")]
    if not ids:
        return {}
    short_names = {}
    with closing(sqlite3.connect(f"{REGISTRY.as_uri()}?mode=ro&immutable=1", uri=True)) as db:
        for offset in range(0, len(ids), 500):
            batch = ids[offset:offset + 500]
            placeholders = ",".join("?" for _ in batch)
            for identity, name, aliases in db.execute(
                f"SELECT id, name, aliases FROM organization WHERE id IN ({placeholders})", batch
            ):
                acronyms = [alias for alias in json.loads(aliases)
                            if len(alias) < len(name) and re.fullmatch(r"[A-Z][A-Z0-9&-]{1,9}", alias)]
                if len(acronyms) == 1:
                    short_names[identity] = acronyms[0]
    return short_names


def affiliation_evidence_locations(name, evidence):
    """Find address fields immediately after the named institution in saved quotations."""
    target = institution_key(name)
    locations = []
    for quote in evidence:
        parts = re.split(r"[,;，；]", quote)
        for index, part in enumerate(parts):
            if institution_key(part) == target:
                locality = tuple(institution_key(field.split("(", 1)[0]) for field in parts[index + 1:index + 4])
                if locality:
                    locations.append(locality)
    return tuple(dict.fromkeys(locations))


@lru_cache(maxsize=8192)
def registered_institution(name, parts, label, evidence_locations=()):
    address = institution_key(name)
    candidates = dict.fromkeys(filter(None, (institution_key(text) for text in
        (name, *(f"{a} {b}" for a, b in zip(parts, parts[1:])), label, *parts))))
    # Publishers sometimes print the entire address without delimiters. Probe only its
    # word spans, keeping more specific names ahead of any parent they contain.
    if len(parts) == 1 or not label:
        words = address.split()
        for width in range(min(12, len(words)), 1, -1):
            for start in range(len(words) - width + 1):
                candidates.setdefault(" ".join(words[start:start + width]))
    if not candidates:
        return None
    matches = {}
    keys = list(candidates)
    with closing(sqlite3.connect(f"{REGISTRY.as_uri()}?mode=ro&immutable=1", uri=True)) as db:
        for offset in range(0, len(keys), 500):
            batch = keys[offset:offset + 500]
            placeholders = ",".join("?" for _ in batch)
            rows = db.execute(f"""
                SELECT n.key, o.id, o.name, o.aliases, o.locations
                FROM name_lookup n JOIN organization o ON o.id = n.org_id
                WHERE n.key IN ({placeholders})
            """, batch)
            for key, identity, display, aliases, locations in rows:
                matches.setdefault(key, []).append((identity, display, aliases, locations))
    for key in keys:
        options = matches.get(key)
        if not options:
            continue
        if len(options) > 1:
            if key != address and len(key) <= 4:
                continue
            locations = [set(map(institution_key, json.loads(row[3]))) for row in options]
            scores = [sum(f" {place} " in f" {address} " for place in places) for places in locations]
            if max(scores) == 0 and evidence_locations:
                # Only consecutive address fields matching a known candidate count. This excludes a
                # second institution's location later in the same saved quotation.
                candidates = set()
                for fields in evidence_locations:
                    for field in fields:
                        matches_in_field = {index for index, places in enumerate(locations) if any(
                            len(place) > 2 and f" {place} " in f" {field} " for place in places)}
                        if not matches_in_field:
                            break
                        candidates.update(matches_in_field)
                if len(candidates) == 1:
                    scores[next(iter(candidates))] = 1
            best = max(scores)
            if best == 0 or scores.count(best) != 1:
                return "ambiguous:" + address, label or name, ()
            row = options[scores.index(best)]
        else:
            row = options[0]
        return row[0], row[1], tuple(json.loads(row[2]))
    return None
