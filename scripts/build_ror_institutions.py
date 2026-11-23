# /// script
# requires-python = ">=3.10"
# dependencies = ["ijson==3.6.0", "OpenCC==1.4.2"]
# ///
"""Build the Library's read-only Research Organization Registry index."""

import argparse
from contextlib import closing
import json
from pathlib import Path
import re
import shutil
import sqlite3
import tempfile
from unicodedata import normalize
from urllib.request import urlopen
from zipfile import ZipFile

import ijson
from opencc import OpenCC


ROOT = Path(__file__).resolve().parents[1]
OUTPUT = ROOT / "backend/open_webui/utils/library/data/ror-institutions.sqlite3"
VERSION = "v2.16"
PUBLICATION_DATE = "2026-11-19"
ZENODO_RECORD = "24378467"
ARCHIVE_SHA256 = "40bdfe53bcf8c5216ce9f1af35ab07b4851aa6083738654ac6c570834f98136b"
RELEASE_NAME = f"{VERSION}-{PUBLICATION_DATE}-ror-data"
DOWNLOAD_URL = f"https://zenodo.org/api/records/{ZENODO_RECORD}/files/{RELEASE_NAME}.zip/content"
SCHEMA_VERSION = 1
LOCATION_FIELDS = ("name", "country_name", "country_code", "country_subdivision_name")


def name_key(name):
    return " ".join(re.findall(r"[^\W_]+", normalize("NFKC", name).casefold())).removeprefix("the ")


def build_index(archive, output):
    simplified = OpenCC("t2s.json")
    traditional = OpenCC("s2t.json")
    with (
        ZipFile(archive) as source,
        source.open(f"{RELEASE_NAME}.json") as records,
        closing(sqlite3.connect(output)) as database,
    ):
        database.execute("PRAGMA foreign_keys = ON")
        with database:
            database.executescript("""
                CREATE TABLE organization (
                    id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    aliases TEXT NOT NULL,
                    locations TEXT NOT NULL
                ) WITHOUT ROWID;
                CREATE TABLE name_lookup (
                    key TEXT NOT NULL,
                    org_id TEXT NOT NULL REFERENCES organization(id),
                    PRIMARY KEY (key, org_id)
                ) WITHOUT ROWID;
                CREATE TABLE metadata (key TEXT PRIMARY KEY, value TEXT NOT NULL) WITHOUT ROWID;
            """)
            for entry in ijson.items(records, "item"):
                if entry["status"] != "active":
                    continue
                names = entry["names"]
                (display_name,) = (
                    name["value"] for name in names if "ror_display" in name["types"]
                )
                aliases = {name["value"] for name in names}
                for name in names:
                    if (name["lang"] or "").split("-")[0] == "zh":
                        value = name["value"]
                        aliases.update((simplified.convert(value), traditional.convert(value)))
                location_details = (location["geonames_details"] for location in entry["locations"])
                locations = dict.fromkeys(
                    detail[field]
                    for detail in location_details
                    for field in LOCATION_FIELDS
                    if detail[field]
                )
                database.execute(
                    "INSERT INTO organization VALUES (?, ?, ?, ?)",
                    (entry["id"], display_name,
                     json.dumps(sorted(aliases - {display_name}), ensure_ascii=False, separators=(",", ":")),
                     json.dumps(list(locations), ensure_ascii=False, separators=(",", ":"))),
                )
                keys = {name_key(name) for name in aliases} - {""}
                database.executemany(
                    "INSERT INTO name_lookup VALUES (?, ?)",
                    ((key, entry["id"]) for key in sorted(keys)),
                )
            organizations = database.execute("SELECT count(*) FROM organization").fetchone()[0]
            lookup_rows = database.execute("SELECT count(*) FROM name_lookup").fetchone()[0]
            database.executemany("INSERT INTO metadata VALUES (?, ?)", {
                "source": "Research Organization Registry (ROR)",
                "version": VERSION,
                "publication_date": PUBLICATION_DATE,
                "doi": f"https://doi.org/10.5281/zenodo.{ZENODO_RECORD}",
                "archive_url": DOWNLOAD_URL,
                "archive_sha256": ARCHIVE_SHA256,
                "license": "CC0-1.0",
                "chinese_variants": "OpenCC 1.4.2",
                "schema_version": str(SCHEMA_VERSION),
                "organization_count": str(organizations),
                "lookup_count": str(lookup_rows),
            }.items())
            database.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
        database.execute("VACUUM")
        result = database.execute("PRAGMA integrity_check").fetchone()
    if result != ("ok",):
        raise ValueError(f"SQLite integrity check failed: {result}")
    return organizations, lookup_rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", type=Path, help="Use an already downloaded official ROR ZIP")
    parser.add_argument("--output", type=Path, default=OUTPUT)
    args = parser.parse_args()

    args.output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".ror-build-", dir=args.output.parent) as directory:
        work = Path(directory)
        archive = args.archive
        if archive is None:
            archive = work / f"{RELEASE_NAME}.zip"
            with urlopen(DOWNLOAD_URL, timeout=60) as source, archive.open("wb") as destination:
                shutil.copyfileobj(source, destination)
        database = work / args.output.name
        organizations, lookup_rows = build_index(archive, database)
        database.chmod(0o644)
        database.replace(args.output)
    print(f"{args.output} contains {organizations:,} active ROR organizations and {lookup_rows:,} lookup rows.")


if __name__ == "__main__":
    main()
