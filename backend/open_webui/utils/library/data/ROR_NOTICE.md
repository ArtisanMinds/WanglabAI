# Research Organization Registry

`ror-institutions.sqlite3` comes from the ROR v2.16 public data release dated
2026-11-19. The upstream release uses CC0 1.0 Universal.
[Versioned data release](https://doi.org/10.5281/zenodo.24378467) ·
[CC0 1.0](https://creativecommons.org/publicdomain/zero/1.0/)

The index includes every active organization with its full ROR ID, official
display name, and official alternate names, labels, and acronyms. Location
strings include the city, country name and code, and subdivision where present.
Chinese names also include simplified and traditional forms generated with
OpenCC 1.4.2, distributed under Apache-2.0. The original ROR spellings are
preserved. [OpenCC license](https://github.com/BYVoid/OpenCC/blob/master/LICENSE)

The `organization` table holds the records. The `aliases` and `locations`
columns are JSON string arrays. The composite primary key on `name_lookup`
indexes each normalized name and its ROR ID. Matching names can point to
multiple organizations. The `metadata` table records the DOI, data version,
source archive SHA-256, and row counts.

Run `uv run scripts/build_ror_institutions.py` from the repository root to
reproduce the pinned snapshot. With the build dependencies already cached, use
`uv run --offline scripts/build_ror_institutions.py --archive /path/to/v2.16-2026-11-19-ror-data.zip`
to build without network access. For a new release, update the pinned Zenodo
record, ROR version, release date, and official ZIP SHA-256 in the script and
update this notice. WebUI reads the resulting SQLite file directly.
