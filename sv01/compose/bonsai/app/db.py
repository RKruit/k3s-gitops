"""SQLite helpers: paths, schema creation and species seeding.

Environment variables:
    BONSAI_DB      path to the SQLite database file (default: data/bonsai.db)
    BONSAI_PHOTOS  path to the photo directory (default: data/photos)
"""

from __future__ import annotations

import os
import sqlite3
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

from .species_data import SPECIES

BASE_DIR = Path(__file__).resolve().parent.parent


def db_path() -> Path:
    return Path(os.environ.get("BONSAI_DB", str(BASE_DIR / "data" / "bonsai.db")))


def photos_dir() -> Path:
    return Path(os.environ.get("BONSAI_PHOTOS", str(BASE_DIR / "data" / "photos")))


def thumbs_dir() -> Path:
    return photos_dir() / "thumbs"


def ensure_dirs() -> None:
    photos_dir().mkdir(parents=True, exist_ok=True)
    thumbs_dir().mkdir(parents=True, exist_ok=True)
    db_path().parent.mkdir(parents=True, exist_ok=True)


SCHEMA = """
CREATE TABLE IF NOT EXISTS species (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    slug          TEXT NOT NULL UNIQUE,
    name          TEXT NOT NULL,
    family        TEXT NOT NULL,
    aliases       TEXT NOT NULL DEFAULT '',
    summary       TEXT NOT NULL DEFAULT '',
    calendar_json TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS trees (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    name            TEXT NOT NULL,
    species_id      INTEGER REFERENCES species(id) ON DELETE SET NULL,
    pot             TEXT,
    substrate       TEXT,
    age_years       INTEGER,
    indoor_outdoor  TEXT NOT NULL DEFAULT 'buiten',
    last_repot      TEXT,
    last_fertilized TEXT,
    acquired        TEXT,
    notes           TEXT,
    archived        INTEGER NOT NULL DEFAULT 0,
    created_at      TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS notes (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    tree_id    INTEGER NOT NULL REFERENCES trees(id) ON DELETE CASCADE,
    date       TEXT NOT NULL,
    kind       TEXT NOT NULL DEFAULT 'notitie',
    text       TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS care_log (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    tree_id    INTEGER NOT NULL REFERENCES trees(id) ON DELETE CASCADE,
    date       TEXT NOT NULL,
    action     TEXT NOT NULL,
    details    TEXT,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS photos (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    tree_id       INTEGER NOT NULL REFERENCES trees(id) ON DELETE CASCADE,
    filename      TEXT NOT NULL,
    original_name TEXT,
    caption       TEXT,
    taken_at      TEXT,
    created_at    TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_notes_tree ON notes(tree_id);
CREATE INDEX IF NOT EXISTS idx_care_tree ON care_log(tree_id);
CREATE INDEX IF NOT EXISTS idx_photos_tree ON photos(tree_id);
"""


def now_iso() -> str:
    return datetime.now().isoformat(timespec="seconds")


def connect() -> sqlite3.Connection:
    ensure_dirs()
    conn = sqlite3.connect(db_path())
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL")
    return conn


@contextmanager
def get_db():
    conn = connect()
    try:
        yield conn
    finally:
        conn.close()


def seed_species(conn: sqlite3.Connection) -> None:
    """Upsert the seeded catalog by slug (idempotent)."""
    import json

    for entry in SPECIES:
        conn.execute(
            """
            INSERT INTO species (slug, name, family, aliases, summary, calendar_json)
            VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(slug) DO UPDATE SET
                name = excluded.name,
                family = excluded.family,
                aliases = excluded.aliases,
                summary = excluded.summary,
                calendar_json = excluded.calendar_json
            """,
            (
                entry["slug"],
                entry["name"],
                entry["family"],
                entry["aliases"],
                entry["summary"],
                json.dumps(entry["calendar"], ensure_ascii=False),
            ),
        )
    conn.commit()


def init_db(conn: sqlite3.Connection | None = None) -> None:
    """Create the schema if needed and seed species. Safe to call repeatedly."""
    ensure_dirs()
    own = conn is None
    if own:
        conn = connect()
    try:
        conn.executescript(SCHEMA)
        seed_species(conn)
    finally:
        if own:
            conn.close()
