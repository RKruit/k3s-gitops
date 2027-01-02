"""CLI helpers: create the database, seed species and import legacy data.

Usage:
    python -m app.seed
    python -m app.seed --legacy /home/rkruit/bonsai/verzorging.json
"""

from __future__ import annotations

import argparse
import json
import re
import sqlite3
from datetime import date, datetime
from pathlib import Path

from . import db
from .species_data import SPECIES, SPECIES_BY_SLUG

# Explicit mapping for the species names used by the legacy JSON.
LEGACY_SPECIES = {
    "pinus (witte den)": "pinus",
    "pinus parviflora": "pinus",
    "witte den": "pinus",
    "pinus nigra (zwarte den)": "pinus-nigra",
    "zwarte den": "pinus-nigra",
    "pinus sylvestris (grove den)": "pinus-sylvestris",
    "grove den": "pinus-sylvestris",
    "juniperus (jeneverbes)": "juniperus",
    "jeneverbes": "juniperus",
    "picea (spar)": "picea",
    "spar": "picea",
    "larix (lariks)": "larix",
    "lariks": "larix",
    "taxus": "taxus",
    "acer (esdoorn)": "acer-palmatum",
    "acer palmatum": "acer-palmatum",
    "esdoorn": "acer-palmatum",
    "fagus (beuk)": "fagus-carpinus",
    "beuk": "fagus-carpinus",
    "carpinus (haagbeuk)": "fagus-carpinus",
    "haagbeuk": "fagus-carpinus",
    "ulmus / zelkova (iep)": "ulmus-zelkova",
    "iep": "ulmus-zelkova",
    "pyracantha (vuurdorn)": "pyracantha",
    "vuurdorn": "pyracantha",
    "prunus mume": "prunus-mume",
    "prunus mahaleb (weichsel)": "prunus-mahaleb",
    "weichsel": "prunus-mahaleb",
    "ficus": "ficus",
    "portulacaria / crassula (jade)": "portulacaria-crassula",
    "jade": "portulacaria-crassula",
    "serissa (sneeuwroosje)": "serissa",
    "sneeuwroosje": "serissa",
    "carmona": "carmona",
    "olea (olijf)": "olea",
    "olijf": "olea",
    "azalea (satsuki / kurume)": "azalea",
    "azalea": "azalea",
    "camellia": "camellia",
}

FAMILY_DEFAULT_SLUG = {
    "conifer": "pinus",
    "bladvalder": "acer-palmatum",
    "tropisch": "ficus",
}


def _normalise(value: str) -> str:
    return re.sub(r"\s+", " ", (value or "").strip().lower())


def map_species(soort: str, familie: str | None = None) -> str:
    """Map a legacy ``soort`` string to the closest seeded species slug."""
    text = _normalise(soort)
    if text in LEGACY_SPECIES:
        return LEGACY_SPECIES[text]

    # Try a keyword match against the aliases of every seeded species.
    for entry in SPECIES:
        words = {_normalise(part) for part in entry["aliases"].split(",")}
        words.add(_normalise(entry["name"]))
        for word in words:
            if word and (word in text or text in word):
                return entry["slug"]

    return FAMILY_DEFAULT_SLUG.get((familie or "").strip().lower(), "pinus")


def _parse_legacy_date(value) -> str | None:
    if not value:
        return None
    if isinstance(value, (date, datetime)):
        return value.isoformat()[:10]
    text = str(value).strip()
    if not text:
        return None
    for fmt in ("%Y-%m-%d", "%d-%m-%Y", "%d/%m/%Y", "%Y/%m/%d"):
        try:
            return datetime.strptime(text[:10] if fmt == "%Y-%m-%d" else text, fmt).date().isoformat()
        except ValueError:
            continue
    try:
        return date.fromisoformat(text).isoformat()
    except ValueError:
        return None


def _normalise_indoor(value) -> str:
    text = _normalise(str(value or ""))
    if text in {"binnen", "indoor", "kas", "serre"}:
        return "binnen"
    return "buiten"


def import_legacy(conn: sqlite3.Connection, path: str | Path, today: str | None = None) -> dict:
    """Import trees from the legacy verzorging.json. Idempotent by tree name."""
    path = Path(path)
    with path.open(encoding="utf-8") as handle:
        payload = json.load(handle)

    trees = payload.get("bomen", payload if isinstance(payload, list) else [])
    today = today or date.today().isoformat()
    created = 0
    skipped: list[str] = []
    missing_species: list[str] = []

    slug_to_id = {
        row["slug"]: row["id"] for row in conn.execute("SELECT id, slug FROM species")
    }

    for item in trees:
        name = (item.get("naam") or "").strip()
        if not name:
            continue
        existing = conn.execute("SELECT id FROM trees WHERE name = ?", (name,)).fetchone()
        if existing:
            skipped.append(name)
            continue

        slug = map_species(item.get("soort", ""), item.get("familie"))
        species_id = slug_to_id.get(slug)
        if species_id is None:
            missing_species.append(slug)
            continue

        cur = conn.execute(
            """
            INSERT INTO trees (
                name, species_id, pot, substrate, age_years, indoor_outdoor,
                last_repot, last_fertilized, acquired, notes, archived, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?)
            """,
            (
                name,
                species_id,
                item.get("pot") or None,
                item.get("substraat") or None,
                item.get("leeftijd_jaren") or None,
                _normalise_indoor(item.get("binnen_buiten")),
                _parse_legacy_date(item.get("laatste_verpotting")),
                _parse_legacy_date(item.get("laatste_mest")),
                _parse_legacy_date(item.get("aangeschaft") or item.get("acquired")),
                None,
                db.now_iso(),
            ),
        )
        tree_id = cur.lastrowid
        created += 1

        for note_text in item.get("notities") or []:
            text = str(note_text).strip()
            if not text:
                continue
            conn.execute(
                "INSERT INTO notes (tree_id, date, kind, text, created_at) VALUES (?, ?, ?, ?, ?)",
                (tree_id, today, "notitie", text, db.now_iso()),
            )

        legacy_log = item.get("log") or []
        for entry in legacy_log:
            if not isinstance(entry, dict):
                continue
            action = (entry.get("actie") or entry.get("action") or "overig").strip().lower()
            if action not in {
                "verpotting",
                "snoei",
                "draad",
                "mest",
                "water",
                "overwintering",
                "overig",
            }:
                action = "overig"
            conn.execute(
                "INSERT INTO care_log (tree_id, date, action, details, created_at) VALUES (?, ?, ?, ?, ?)",
                (
                    tree_id,
                    _parse_legacy_date(entry.get("datum") or entry.get("date")) or today,
                    action,
                    entry.get("details") or None,
                    db.now_iso(),
                ),
            )

    conn.commit()
    return {
        "created": created,
        "skipped": skipped,
        "missing_species": missing_species,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Create the Bonsai Care database and seed data.")
    parser.add_argument("--legacy", help="path to the legacy verzorging.json file")
    parser.add_argument("--reset", action="store_true", help="delete the existing database first")
    args = parser.parse_args()

    if args.reset and db.db_path().exists():
        db.db_path().unlink()

    with db.get_db() as conn:
        db.init_db(conn)
        print(f"Database: {db.db_path()}")
        print(f"Species:  {len(SPECIES)}")
        if args.legacy:
            result = import_legacy(conn, args.legacy)
            print(f"Legacy import: {result['created']} trees created")
            if result["skipped"]:
                print(f"  skipped (already present): {', '.join(result['skipped'])}")
            if result["missing_species"]:
                print(f"  unmapped species: {', '.join(result['missing_species'])}")
        count = conn.execute("SELECT COUNT(*) FROM trees").fetchone()[0]
        print(f"Trees in database: {count}")


if __name__ == "__main__":
    main()
