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


@lru_cache(maxsize=8192)
def registered_institution(name, parts, label):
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
            scores = [sum(f" {institution_key(place)} " in f" {address} " for place in json.loads(row[3]))
                      for row in options]
            best = max(scores)
            if best == 0 or scores.count(best) != 1:
                return "ambiguous:" + address, label or name, ()
            row = options[scores.index(best)]
        else:
            row = options[0]
        return row[0], row[1], tuple(json.loads(row[2]))
    return None
