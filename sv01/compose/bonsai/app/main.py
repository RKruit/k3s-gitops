"""FastAPI application for Bonsai Care (server-rendered pages + JSON API)."""

from __future__ import annotations

import json
import uuid
from contextlib import asynccontextmanager
from datetime import date, datetime
from io import BytesIO
from pathlib import Path
from typing import Any, Mapping
from urllib.parse import quote

from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import (
    FileResponse,
    HTMLResponse,
    JSONResponse,
    PlainTextResponse,
    RedirectResponse,
)
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from PIL import Image, ImageOps, UnidentifiedImageError
from starlette.datastructures import UploadFile as FormUploadFile
from starlette.exceptions import HTTPException as StarletteHTTPException

from . import db
from .species_data import (
    FAMILY_EMOJI,
    FAMILY_LABELS,
    MONTH_NAMES,
    REPOT_BY_SLUG,
    get_month,
    month_window_label,
)

APP_DIR = Path(__file__).resolve().parent
MAX_PHOTO_BYTES = 15 * 1024 * 1024
MAX_PHOTOS_PER_REQUEST = 10
ALLOWED_FORMATS = {"JPEG", "PNG", "WEBP"}

ACTIONS = ["verpotting", "snoei", "draad", "mest", "water", "overwintering", "overig"]
ACTION_LABELS = {
    "verpotting": "Verpotting",
    "snoei": "Snoei",
    "draad": "Draad",
    "mest": "Mest",
    "water": "Water",
    "overwintering": "Overwintering",
    "overig": "Overig",
}
KINDS = ["notitie", "waarneming", "verzorging"]
KIND_LABELS = {
    "notitie": "Notitie",
    "waarneming": "Waarneming",
    "verzorging": "Verzorging",
}


class ApiError(Exception):
    """Validation error that is rendered as {"error": ...} for API routes."""

    def __init__(self, status_code: int, message: str) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.message = message


@asynccontextmanager
async def lifespan(_: FastAPI):
    with db.get_db() as conn:
        db.init_db(conn)
    yield


app = FastAPI(title="Bonsai Care", lifespan=lifespan)
app.mount("/static", StaticFiles(directory=APP_DIR / "static"), name="static")
templates = Jinja2Templates(directory=APP_DIR / "templates")


# ---------------------------------------------------------------------------
# Small formatting / lookup helpers
# ---------------------------------------------------------------------------


def nl_date(value: Any) -> str:
    if value in (None, ""):
        return "—"
    try:
        parsed = date.fromisoformat(str(value)[:10])
    except ValueError:
        return str(value)
    return f"{parsed.day} {MONTH_NAMES[parsed.month - 1]} {parsed.year}"


def thumb_name(filename: str | None) -> str:
    if not filename:
        return ""
    return f"{Path(filename).stem}_thumb.jpg"


templates.env.filters["nl_date"] = nl_date
templates.env.filters["thumb"] = thumb_name


def nl_month(month: int) -> str:
    return MONTH_NAMES[(month - 1) % 12]


def parse_date(value: Any, field: str = "datum", required: bool = False) -> str | None:
    if value in (None, ""):
        if required:
            raise ApiError(400, f"{field} is verplicht")
        return None
    if isinstance(value, datetime):
        return value.date().isoformat()
    if isinstance(value, date):
        return value.isoformat()
    text = str(value).strip()
    try:
        return date.fromisoformat(text).isoformat()
    except ValueError:
        raise ApiError(400, f"{field} moet een geldige datum zijn (YYYY-MM-DD)")


def parse_int(value: Any, field: str) -> int | None:
    if value in (None, ""):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        raise ApiError(400, f"{field} moet een getal zijn")


def normalise_place(value: Any) -> str:
    text = str(value or "").strip().lower()
    if text in {"binnen", "indoor", "kas", "serre"}:
        return "binnen"
    return "buiten"


PLACE_LABELS = {"binnen": "Binnen", "buiten": "Buiten"}


def task_action(title: str) -> str:
    text = title.lower()
    if "verpot" in text:
        return "verpotting"
    if "mest" in text or "voed" in text:
        return "mest"
    if "draad" in text:
        return "draad"
    if any(word in text for word in ("snoei", "knip", "pincet", "knopselectie", "kaarsen", "uitgebloeide")):
        return "snoei"
    if any(word in text for word in ("water", "giet", "kalkvrij", "regenwater")):
        return "water"
    if any(word in text for word in ("overwinter", "vorst", "binnenhalen", "winterrust")):
        return "overwintering"
    return "overig"


TREE_SELECT = """
SELECT t.*, s.slug AS species_slug, s.name AS species_name, s.family AS species_family,
       s.summary AS species_summary, s.aliases AS species_aliases, s.calendar_json AS calendar_json
FROM trees t
LEFT JOIN species s ON s.id = t.species_id
"""


def fetch_tree(conn, tree_id: int):
    return conn.execute(TREE_SELECT + " WHERE t.id = ?", (tree_id,)).fetchone()


def require_tree(conn, tree_id: int):
    tree = fetch_tree(conn, tree_id)
    if tree is None:
        raise ApiError(404, "Boom niet gevonden")
    return tree


def tree_calendar(tree) -> dict:
    if not tree["calendar_json"]:
        return {}
    try:
        return json.loads(tree["calendar_json"])
    except (TypeError, ValueError):
        return {}


def tasks_for(tree, month: int) -> list[dict]:
    if not tree["calendar_json"]:
        return []
    return get_month(tree_calendar(tree), month).get("do", [])


def avoid_for(tree, month: int) -> list[str]:
    if not tree["calendar_json"]:
        return []
    return get_month(tree_calendar(tree), month).get("avoid", [])


def care_actions_in_month(conn, tree_id: int, month: int, year: int) -> set[str]:
    rows = conn.execute(
        "SELECT action FROM care_log WHERE tree_id = ? AND substr(date, 1, 7) = ?",
        (tree_id, f"{year:04d}-{month:02d}"),
    ).fetchall()
    return {row["action"] for row in rows}


def tasks_with_status(tasks: list[dict], done: set[str]) -> list[dict]:
    out = []
    for item in tasks:
        action = task_action(item["title"])
        out.append({**item, "action": action, "done": action in done})
    return out


def tree_warnings(tree, care_rows, today: date | None = None) -> list[dict]:
    today = today or date.today()
    warnings: list[dict] = []
    months = REPOT_BY_SLUG.get(tree["species_slug"] or "", [])
    if months:
        window = month_window_label(months)
        if today.month in months:
            warnings.append(
                {"level": "ok", "title": "Verpotvenster open", "detail": f"Verpotten kan nu ({window})."}
            )
        else:
            warnings.append(
                {
                    "level": "info",
                    "title": "Verpotvenster gesloten",
                    "detail": f"Verpotten kan in {window}; buiten dat venster alleen bij nood.",
                }
            )

    last_repot = parse_date(tree["last_repot"]) if tree["last_repot"] else None
    if last_repot is None:
        warnings.append(
            {
                "level": "info",
                "title": "Nog geen verpotting geregistreerd",
                "detail": "Plan de eerste verpotting in het geldende venster.",
            }
        )
    else:
        repot_day = date.fromisoformat(last_repot)
        if (today - repot_day).days < 42:
            warnings.append(
                {
                    "level": "warn",
                    "title": "Geen mest binnen 6 weken na verpotting",
                    "detail": f"Verpot op {nl_date(last_repot)}; wacht tot de wortels hersteld zijn.",
                }
            )

    draad_dates = [
        row["date"]
        for row in care_rows
        if row["action"] == "draad" and row["date"]
    ]
    if draad_dates:
        latest = max(draad_dates)
        try:
            wired = date.fromisoformat(latest)
        except ValueError:
            wired = None
        if wired and (today - wired).days > 182:
            warnings.append(
                {
                    "level": "warn",
                    "title": "Draad langer dan 6 maanden",
                    "detail": f"Laatste draad op {nl_date(latest)}; controleer op insnoering en verwijder zo nodig.",
                }
            )
    return warnings


def serialise_tree(tree, tasks_count: int, top_tasks: list[str], photo: str | None) -> dict:
    return {
        "id": tree["id"],
        "name": tree["name"],
        "species_id": tree["species_id"],
        "species": tree["species_name"],
        "species_slug": tree["species_slug"],
        "family": tree["species_family"],
        "pot": tree["pot"],
        "substrate": tree["substrate"],
        "age_years": tree["age_years"],
        "indoor_outdoor": tree["indoor_outdoor"],
        "last_repot": tree["last_repot"],
        "last_fertilized": tree["last_fertilized"],
        "acquired": tree["acquired"],
        "notes": tree["notes"],
        "archived": bool(tree["archived"]),
        "created_at": tree["created_at"],
        "tasks_this_month": tasks_count,
        "top_tasks": top_tasks,
        "photo": photo,
    }


def render(request: Request, name: str, status_code: int = 200, **context) -> HTMLResponse:
    context.setdefault("today", date.today())
    context.setdefault("month_names", MONTH_NAMES)
    context.setdefault("family_labels", FAMILY_LABELS)
    context.setdefault("family_emoji", FAMILY_EMOJI)
    context.setdefault("place_labels", PLACE_LABELS)
    context.setdefault("action_labels", ACTION_LABELS)
    context.setdefault("kind_labels", KIND_LABELS)
    context.setdefault("actions", ACTIONS)
    context.setdefault("kinds", KINDS)
    return templates.TemplateResponse(request=request, name=name, context=context, status_code=status_code)


# ---------------------------------------------------------------------------
# Photo handling
# ---------------------------------------------------------------------------


def _taken_at(img: Image.Image) -> str:
    try:
        exif = img.getexif()
        raw = exif.get_ifd(34665).get(36867) or exif.get(306)
        if raw:
            return datetime.strptime(str(raw).strip(), "%Y:%m:%d %H:%M:%S").date().isoformat()
    except Exception:  # noqa: BLE001 - malformed EXIF should never break an upload
        pass
    return date.today().isoformat()


def _to_rgb(img: Image.Image) -> Image.Image:
    if img.mode in ("RGBA", "LA", "P"):
        rgba = img.convert("RGBA")
        background = Image.new("RGB", rgba.size, (255, 255, 255))
        background.paste(rgba, mask=rgba.split()[-1])
        return background
    return img.convert("RGB")


def process_photo(data: bytes) -> tuple[str, str]:
    """Validate, orient, downscale and store one image. Returns (filename, taken_at)."""
    try:
        probe = Image.open(BytesIO(data))
        probe.load()
    except (UnidentifiedImageError, OSError, ValueError):
        raise ApiError(400, "Bestand is geen geldige afbeelding (jpeg/png/webp)")

    if probe.format not in ALLOWED_FORMATS:
        raise ApiError(400, "Alleen jpeg, png en webp zijn toegestaan")

    taken_at = _taken_at(probe)
    img = _to_rgb(ImageOps.exif_transpose(probe))
    if max(img.size) > 1600:
        img.thumbnail((1600, 1600), Image.Resampling.LANCZOS)

    filename = f"{uuid.uuid4().hex}.jpg"
    full_path = db.photos_dir() / filename
    thumb_path = db.thumbs_dir() / f"{Path(filename).stem}_thumb.jpg"
    img.save(full_path, format="JPEG", quality=85, optimize=True)

    thumb = img.copy()
    thumb.thumbnail((400, 400), Image.Resampling.LANCZOS)
    thumb.save(thumb_path, format="JPEG", quality=85, optimize=True)
    return filename, taken_at


def delete_photo_files(filename: str) -> None:
    if not filename:
        return
    safe = Path(filename).name
    (db.photos_dir() / safe).unlink(missing_ok=True)
    (db.thumbs_dir() / f"{Path(safe).stem}_thumb.jpg").unlink(missing_ok=True)


async def _uploaded_files(form) -> list[FormUploadFile]:
    files: list[FormUploadFile] = []
    for value in form.getlist("files"):
        if isinstance(value, FormUploadFile) and value.filename:
            files.append(value)
    if not files:
        # Be liberal about the field name: accept any multipart file field.
        for _, value in form.multi_items():
            if isinstance(value, FormUploadFile) and value.filename:
                files.append(value)
    return files


async def _read_uploads(request: Request) -> tuple[list[tuple[bytes, str]], str | None]:
    form = await request.form()
    caption = str(form.get("caption") or "").strip() or None
    files = await _uploaded_files(form)
    if not files:
        raise ApiError(400, "Geen bestanden ontvangen")
    if len(files) > MAX_PHOTOS_PER_REQUEST:
        raise ApiError(400, f"Maximaal {MAX_PHOTOS_PER_REQUEST} foto's per keer")
    payload: list[tuple[bytes, str]] = []
    for upload in files:
        data = await upload.read()
        if len(data) > MAX_PHOTO_BYTES:
            raise ApiError(400, "Bestand is groter dan 15 MB")
        payload.append((data, upload.filename or "upload"))
    return payload, caption


def store_uploads(conn, tree_id: int, payload: list[tuple[bytes, str]], caption: str | None = None) -> list[int]:
    processed: list[tuple[str, str, str]] = []
    try:
        for data, original in payload:
            filename, taken_at = process_photo(data)
            processed.append((filename, original, taken_at))
    except Exception:
        for filename, _, _ in processed:
            delete_photo_files(filename)
        raise

    ids: list[int] = []
    for filename, original, taken_at in processed:
        cur = conn.execute(
            """
            INSERT INTO photos (tree_id, filename, original_name, caption, taken_at, created_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (tree_id, filename, original, caption, taken_at, db.now_iso()),
        )
        ids.append(cur.lastrowid)
    return ids


# ---------------------------------------------------------------------------
# Database mutation helpers (shared by HTML forms and JSON API)
# ---------------------------------------------------------------------------


def resolve_species_id(conn, data: Mapping) -> int | None:
    slug = str(data.get("species_slug") or "").strip()
    if slug:
        row = conn.execute("SELECT id FROM species WHERE slug = ?", (slug,)).fetchone()
        if row is None:
            raise ApiError(400, "Onbekende soort")
        return row["id"]
    raw = data.get("species_id")
    if raw in (None, ""):
        return None
    try:
        species_id = int(raw)
    except (TypeError, ValueError):
        raise ApiError(400, "species_id moet een getal zijn")
    row = conn.execute("SELECT id FROM species WHERE id = ?", (species_id,)).fetchone()
    if row is None:
        raise ApiError(400, "Onbekende soort")
    return species_id


def create_tree(conn, data: Mapping) -> int:
    name = str(data.get("name") or "").strip()
    if not name:
        raise ApiError(400, "Naam is verplicht")
    species_id = resolve_species_id(conn, data)
    age = parse_int(data.get("age_years") or data.get("leeftijd_jaren"), "Leeftijd")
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
            (str(data.get("pot") or "").strip() or None),
            (str(data.get("substrate") or data.get("substraat") or "").strip() or None),
            age,
            normalise_place(data.get("indoor_outdoor") or data.get("binnen_buiten")),
            parse_date(data.get("last_repot") or data.get("laatste_verpotting"), "Laatste verpotting"),
            parse_date(data.get("last_fertilized") or data.get("laatste_mest"), "Laatste mest"),
            parse_date(data.get("acquired") or data.get("aangeschaft"), "Aangeschaft"),
            (str(data.get("notes") or "").strip() or None),
            db.now_iso(),
        ),
    )
    conn.commit()
    return cur.lastrowid


TREE_UPDATE_FIELDS = {
    "name": ("name", str),
    "species_id": ("species_id", int),
    "pot": ("pot", str),
    "substrate": ("substrate", str),
    "age_years": ("age_years", int),
    "indoor_outdoor": ("indoor_outdoor", str),
    "last_repot": ("last_repot", str),
    "last_fertilized": ("last_fertilized", str),
    "acquired": ("acquired", str),
    "notes": ("notes", str),
    "archived": ("archived", int),
}


def update_tree(conn, tree_id: int, data: Mapping) -> None:
    require_tree(conn, tree_id)
    updates: dict[str, Any] = {}

    if data.get("species_slug") and "species_id" not in data:
        updates["species_id"] = resolve_species_id(conn, data)

    for key, value in data.items():
        if key == "species_slug":
            continue
        if key not in TREE_UPDATE_FIELDS:
            continue
        column = TREE_UPDATE_FIELDS[key][0]
        if key == "species_id":
            updates["species_id"] = resolve_species_id(conn, {"species_id": value})
        elif key == "age_years":
            updates["age_years"] = parse_int(value, "Leeftijd")
        elif key in {"last_repot", "last_fertilized", "acquired"}:
            updates[column] = parse_date(value, key)
        elif key == "indoor_outdoor":
            updates[column] = normalise_place(value)
        elif key == "archived":
            updates[column] = 1 if str(value).lower() in {"1", "true", "ja", "on"} else 0
        else:
            text = str(value or "").strip()
            updates[column] = text or None

    if "name" in updates and not updates["name"]:
        raise ApiError(400, "Naam is verplicht")
    if not updates:
        return
    assignments = ", ".join(f"{column} = ?" for column in updates)
    conn.execute(
        f"UPDATE trees SET {assignments} WHERE id = ?",  # noqa: S608 - keys come from a fixed whitelist
        (*updates.values(), tree_id),
    )
    conn.commit()


def add_note(conn, tree_id: int, data: Mapping) -> int:
    require_tree(conn, tree_id)
    text = str(data.get("text") or "").strip()
    if not text:
        raise ApiError(400, "Tekst is verplicht")
    kind = str(data.get("kind") or "notitie").strip()
    if kind not in KINDS:
        raise ApiError(400, "Onbekende soort notitie")
    note_date = parse_date(data.get("date"), "Datum") or date.today().isoformat()
    cur = conn.execute(
        "INSERT INTO notes (tree_id, date, kind, text, created_at) VALUES (?, ?, ?, ?, ?)",
        (tree_id, note_date, kind, text, db.now_iso()),
    )
    conn.commit()
    return cur.lastrowid


def add_care(conn, tree_id: int, data: Mapping) -> int:
    require_tree(conn, tree_id)
    action = str(data.get("action") or "").strip()
    if action not in ACTIONS:
        raise ApiError(400, "Onbekende verzorgingsactie")
    care_date = parse_date(data.get("date"), "Datum") or date.today().isoformat()
    details = str(data.get("details") or "").strip() or None
    cur = conn.execute(
        "INSERT INTO care_log (tree_id, date, action, details, created_at) VALUES (?, ?, ?, ?, ?)",
        (tree_id, care_date, action, details, db.now_iso()),
    )
    # Keep the denormalised date columns on trees in sync.
    if action == "verpotting":
        conn.execute("UPDATE trees SET last_repot = ? WHERE id = ?", (care_date, tree_id))
    elif action == "mest":
        conn.execute("UPDATE trees SET last_fertilized = ? WHERE id = ?", (care_date, tree_id))
    conn.commit()
    return cur.lastrowid


def delete_tree(conn, tree_id: int) -> None:
    require_tree(conn, tree_id)
    photo_rows = conn.execute("SELECT filename FROM photos WHERE tree_id = ?", (tree_id,)).fetchall()
    for row in photo_rows:
        delete_photo_files(row["filename"])
    conn.execute("DELETE FROM trees WHERE id = ?", (tree_id,))
    conn.commit()


def delete_note(conn, note_id: int) -> None:
    cur = conn.execute("DELETE FROM notes WHERE id = ?", (note_id,))
    if cur.rowcount == 0:
        raise ApiError(404, "Notitie niet gevonden")
    conn.commit()


def delete_care(conn, care_id: int) -> None:
    cur = conn.execute("DELETE FROM care_log WHERE id = ?", (care_id,))
    if cur.rowcount == 0:
        raise ApiError(404, "Verzorging niet gevonden")
    conn.commit()


def delete_photo(conn, photo_id: int) -> None:
    row = conn.execute("SELECT filename FROM photos WHERE id = ?", (photo_id,)).fetchone()
    if row is None:
        raise ApiError(404, "Foto niet gevonden")
    delete_photo_files(row["filename"])
    conn.execute("DELETE FROM photos WHERE id = ?", (photo_id,))
    conn.commit()


# ---------------------------------------------------------------------------
# Page routes
# ---------------------------------------------------------------------------


@app.get("/", response_class=HTMLResponse)
def dashboard(request: Request):
    today = date.today()
    with db.get_db() as conn:
        rows = conn.execute(
            TREE_SELECT
            + """
            WHERE t.archived = 0
            ORDER BY t.name COLLATE NOCASE
            """
        ).fetchall()
        cards = []
        total_tasks = 0
        for tree in rows:
            tasks = tasks_for(tree, today.month)
            total_tasks += len(tasks)
            photo = conn.execute(
                "SELECT filename FROM photos WHERE tree_id = ? ORDER BY id LIMIT 1",
                (tree["id"],),
            ).fetchone()
            cards.append(
                {
                    "tree": tree,
                    "tasks": tasks,
                    "photo": photo["filename"] if photo else None,
                }
            )
        archived = conn.execute(
            "SELECT COUNT(*) FROM trees WHERE archived = 1"
        ).fetchone()[0]
        archived_rows = conn.execute(
            TREE_SELECT + " WHERE t.archived = 1 ORDER BY t.name COLLATE NOCASE"
        ).fetchall()
        species_rows = conn.execute(
            "SELECT * FROM species ORDER BY family, name COLLATE NOCASE"
        ).fetchall()

    return render(
        request,
        "index.html",
        active="dashboard",
        cards=cards,
        tree_count=len(rows),
        total_tasks=total_tasks,
        archived_count=archived,
        archived_rows=archived_rows,
        species_rows=species_rows,
        error=request.query_params.get("error"),
    )


@app.get("/trees/{tree_id}", response_class=HTMLResponse)
def tree_detail(request: Request, tree_id: int):
    today = date.today()
    with db.get_db() as conn:
        tree = fetch_tree(conn, tree_id)
        if tree is None:
            raise HTTPException(status_code=404, detail="Boom niet gevonden")
        tasks = tasks_with_status(
            tasks_for(tree, today.month),
            care_actions_in_month(conn, tree_id, today.month, today.year),
        )
        avoid = avoid_for(tree, today.month)
        notes = conn.execute(
            "SELECT * FROM notes WHERE tree_id = ? ORDER BY date DESC, id DESC", (tree_id,)
        ).fetchall()
        care_rows = conn.execute(
            "SELECT * FROM care_log WHERE tree_id = ? ORDER BY date DESC, id DESC", (tree_id,)
        ).fetchall()
        photos = conn.execute(
            "SELECT * FROM photos WHERE tree_id = ? ORDER BY COALESCE(taken_at, created_at) DESC, id DESC",
            (tree_id,),
        ).fetchall()
        warnings = tree_warnings(tree, care_rows, today)
        species_rows = conn.execute(
            "SELECT * FROM species ORDER BY family, name COLLATE NOCASE"
        ).fetchall()

    return render(
        request,
        "tree.html",
        active="dashboard",
        tree=tree,
        tasks=tasks,
        avoid=avoid,
        warnings=warnings,
        notes=notes,
        care_rows=care_rows,
        photos=photos,
        species_rows=species_rows,
        current_month=today.month,
        error=request.query_params.get("error"),
    )


@app.get("/calendar", response_class=HTMLResponse)
def calendar_page(request: Request, month: str | None = None):
    today = date.today()
    try:
        selected = int(month) if month is not None else today.month
    except ValueError:
        selected = today.month
    if not 1 <= selected <= 12:
        selected = ((selected - 1) % 12) + 1

    with db.get_db() as conn:
        trees = conn.execute(
            TREE_SELECT + " WHERE t.archived = 0 ORDER BY t.name COLLATE NOCASE"
        ).fetchall()
        groups: dict[str, list[dict]] = {family: [] for family in FAMILY_LABELS}
        for tree in trees:
            if not tree["species_family"]:
                continue
            done = care_actions_in_month(conn, tree["id"], selected, today.year)
            groups.setdefault(tree["species_family"], []).append(
                {
                    "tree": tree,
                    "tasks": tasks_with_status(tasks_for(tree, selected), done),
                    "avoid": avoid_for(tree, selected),
                }
            )
        reference = []
        for row in conn.execute(
            "SELECT * FROM species ORDER BY family, name COLLATE NOCASE"
        ).fetchall():
            entry = get_month(json.loads(row["calendar_json"]), selected)
            reference.append({"species": row, "do": entry.get("do", []), "avoid": entry.get("avoid", [])})

    prev_month = 12 if selected == 1 else selected - 1
    next_month = 1 if selected == 12 else selected + 1
    return render(
        request,
        "calendar.html",
        active="calendar",
        selected_month=selected,
        month_name=MONTH_NAMES[selected - 1],
        prev_month=prev_month,
        next_month=next_month,
        groups=groups,
        reference=reference,
        current_year=today.year,
    )


@app.get("/soorten", response_class=HTMLResponse)
def species_index(request: Request):
    with db.get_db() as conn:
        species_rows = conn.execute(
            "SELECT * FROM species ORDER BY family, name COLLATE NOCASE"
        ).fetchall()
        counts = {
            row["species_id"]: row["n"]
            for row in conn.execute(
                "SELECT species_id, COUNT(*) AS n FROM trees WHERE archived = 0 GROUP BY species_id"
            ).fetchall()
        }
    grouped: dict[str, list] = {family: [] for family in FAMILY_LABELS}
    for row in species_rows:
        grouped.setdefault(row["family"], []).append({"species": row, "trees": counts.get(row["id"], 0)})
    return render(
        request,
        "species.html",
        active="species",
        grouped=grouped,
        species_count=len(species_rows),
    )


@app.get("/soorten/{slug}", response_class=HTMLResponse)
def species_detail(request: Request, slug: str):
    with db.get_db() as conn:
        row = conn.execute("SELECT * FROM species WHERE slug = ?", (slug,)).fetchone()
        if row is None:
            raise HTTPException(status_code=404, detail="Soort niet gevonden")
        calendar = json.loads(row["calendar_json"])
        tree_count = conn.execute(
            "SELECT COUNT(*) FROM trees WHERE species_id = ? AND archived = 0", (row["id"],)
        ).fetchone()[0]
        tree_rows = conn.execute(
            TREE_SELECT + " WHERE t.species_id = ? AND t.archived = 0 ORDER BY t.name COLLATE NOCASE",
            (row["id"],),
        ).fetchall()
    months = [
        {"month": m, "name": MONTH_NAMES[m - 1], **get_month(calendar, m)} for m in range(1, 13)
    ]
    return render(
        request,
        "species_detail.html",
        active="species",
        species=row,
        months=months,
        tree_count=tree_count,
        trees=tree_rows,
        current_month=date.today().month,
        repot_months=REPOT_BY_SLUG.get(slug, []),
    )


@app.get("/health", response_class=PlainTextResponse)
def health():
    return PlainTextResponse("ok")


@app.get("/photos/thumbs/{filename}")
def serve_thumb(filename: str):
    name = Path(filename).name
    if name != filename:
        raise HTTPException(status_code=404, detail="Niet gevonden")
    path = db.thumbs_dir() / name
    if not path.is_file():
        raise HTTPException(status_code=404, detail="Niet gevonden")
    return FileResponse(path)


@app.get("/photos/{filename}")
def serve_photo(filename: str):
    name = Path(filename).name
    if name != filename:
        raise HTTPException(status_code=404, detail="Niet gevonden")
    path = db.photos_dir() / name
    if not path.is_file():
        raise HTTPException(status_code=404, detail="Niet gevonden")
    return FileResponse(path)


# ---------------------------------------------------------------------------
# HTML form routes (progressive enhancement; redirect back after success)
# ---------------------------------------------------------------------------


def _redirect(url: str, error: str | None = None) -> RedirectResponse:
    if error:
        separator = "&" if "?" in url else "?"
        url = f"{url}{separator}error={quote(error)}"
    return RedirectResponse(url, status_code=303)


@app.post("/trees")
async def form_create_tree(request: Request):
    form = await request.form()
    with db.get_db() as conn:
        try:
            tree_id = create_tree(conn, form)
        except ApiError as exc:
            return _redirect("/", exc.message)
    return _redirect(f"/trees/{tree_id}")


@app.post("/trees/{tree_id}/edit")
async def form_update_tree(request: Request, tree_id: int):
    form = await request.form()
    data = dict(form)
    with db.get_db() as conn:
        try:
            update_tree(conn, tree_id, data)
        except ApiError as exc:
            return _redirect(f"/trees/{tree_id}", exc.message)
    return _redirect(f"/trees/{tree_id}")


@app.post("/trees/{tree_id}/archive")
def form_archive_tree(tree_id: int):
    with db.get_db() as conn:
        try:
            update_tree(conn, tree_id, {"archived": 1})
        except ApiError as exc:
            return _redirect(f"/trees/{tree_id}", exc.message)
    return _redirect("/")


@app.post("/trees/{tree_id}/unarchive")
def form_unarchive_tree(tree_id: int):
    with db.get_db() as conn:
        try:
            update_tree(conn, tree_id, {"archived": 0})
        except ApiError as exc:
            return _redirect(f"/trees/{tree_id}", exc.message)
    return _redirect(f"/trees/{tree_id}")


@app.post("/trees/{tree_id}/delete")
def form_delete_tree(tree_id: int):
    with db.get_db() as conn:
        try:
            delete_tree(conn, tree_id)
        except ApiError as exc:
            return _redirect("/", exc.message)
    return _redirect("/")


@app.post("/trees/{tree_id}/notes")
async def form_add_note(request: Request, tree_id: int):
    form = await request.form()
    with db.get_db() as conn:
        try:
            add_note(conn, tree_id, form)
        except ApiError as exc:
            return _redirect(f"/trees/{tree_id}", exc.message)
    return _redirect(f"/trees/{tree_id}#notities")


@app.post("/notes/{note_id}/delete")
def form_delete_note(note_id: int):
    with db.get_db() as conn:
        row = conn.execute("SELECT tree_id FROM notes WHERE id = ?", (note_id,)).fetchone()
        if row:
            conn.execute("DELETE FROM notes WHERE id = ?", (note_id,))
            conn.commit()
    return _redirect(f"/trees/{row['tree_id']}#notities" if row else "/")


@app.post("/trees/{tree_id}/care")
async def form_add_care(request: Request, tree_id: int):
    form = await request.form()
    with db.get_db() as conn:
        try:
            add_care(conn, tree_id, form)
        except ApiError as exc:
            return _redirect(f"/trees/{tree_id}", exc.message)
    return _redirect(f"/trees/{tree_id}#verzorging")


@app.post("/care/{care_id}/delete")
def form_delete_care(care_id: int):
    with db.get_db() as conn:
        row = conn.execute("SELECT tree_id FROM care_log WHERE id = ?", (care_id,)).fetchone()
        if row:
            conn.execute("DELETE FROM care_log WHERE id = ?", (care_id,))
            conn.commit()
    return _redirect(f"/trees/{row['tree_id']}#verzorging" if row else "/")


@app.post("/trees/{tree_id}/photos")
async def form_upload_photos(request: Request, tree_id: int):
    with db.get_db() as conn:
        try:
            require_tree(conn, tree_id)
            payload = await _read_uploads(request)
            store_uploads(conn, tree_id, payload[0], payload[1])
            conn.commit()
        except ApiError as exc:
            conn.rollback()
            return _redirect(f"/trees/{tree_id}", exc.message)
    return _redirect(f"/trees/{tree_id}#fotos")


@app.post("/photos/{photo_id}/edit")
async def form_edit_photo(request: Request, photo_id: int):
    form = await request.form()
    with db.get_db() as conn:
        row = conn.execute("SELECT tree_id FROM photos WHERE id = ?", (photo_id,)).fetchone()
        if row is None:
            return _redirect("/", "Foto niet gevonden")
        caption = str(form.get("caption") or "").strip() or None
        taken_at = parse_date(form.get("taken_at"), "Datum") if form.get("taken_at") else None
        conn.execute(
            "UPDATE photos SET caption = ?, taken_at = COALESCE(?, taken_at) WHERE id = ?",
            (caption, taken_at, photo_id),
        )
        conn.commit()
        tree_id = row["tree_id"]
    return _redirect(f"/trees/{tree_id}#fotos")


@app.post("/photos/{photo_id}/delete")
def form_delete_photo(photo_id: int):
    with db.get_db() as conn:
        row = conn.execute("SELECT tree_id FROM photos WHERE id = ?", (photo_id,)).fetchone()
        if row is None:
            return _redirect("/", "Foto niet gevonden")
        tree_id = row["tree_id"]
        try:
            delete_photo(conn, photo_id)
        except ApiError as exc:
            return _redirect(f"/trees/{tree_id}", exc.message)
    return _redirect(f"/trees/{tree_id}#fotos")


# ---------------------------------------------------------------------------
# JSON API
# ---------------------------------------------------------------------------


async def json_body(request: Request) -> dict:
    try:
        payload = await request.json()
    except Exception:  # noqa: BLE001
        raise ApiError(400, "Ongeldige JSON")
    if not isinstance(payload, dict):
        raise ApiError(400, "JSON-object verwacht")
    return payload


@app.get("/api/trees")
def api_trees(include_archived: bool = False):
    today = date.today()
    with db.get_db() as conn:
        query = TREE_SELECT
        if not include_archived:
            query += " WHERE t.archived = 0"
        query += " ORDER BY t.name COLLATE NOCASE"
        rows = conn.execute(query).fetchall()
        result = []
        for tree in rows:
            tasks = tasks_for(tree, today.month)
            photo = conn.execute(
                "SELECT filename FROM photos WHERE tree_id = ? ORDER BY id LIMIT 1", (tree["id"],)
            ).fetchone()
            result.append(
                serialise_tree(tree, len(tasks), [t["title"] for t in tasks][:2], photo["filename"] if photo else None)
            )
    return result


@app.post("/api/trees", status_code=201)
async def api_create_tree(request: Request):
    data = await json_body(request)
    with db.get_db() as conn:
        tree_id = create_tree(conn, data)
        tree = fetch_tree(conn, tree_id)
        tasks = tasks_for(tree, date.today().month)
        return serialise_tree(tree, len(tasks), [t["title"] for t in tasks][:2], None)


@app.patch("/api/trees/{tree_id}")
async def api_update_tree(request: Request, tree_id: int):
    data = await json_body(request)
    with db.get_db() as conn:
        update_tree(conn, tree_id, data)
        tree = fetch_tree(conn, tree_id)
        tasks = tasks_for(tree, date.today().month)
        return serialise_tree(tree, len(tasks), [t["title"] for t in tasks][:2], None)


@app.delete("/api/trees/{tree_id}")
def api_delete_tree(tree_id: int):
    with db.get_db() as conn:
        delete_tree(conn, tree_id)
    return {"ok": True}


@app.post("/api/trees/{tree_id}/notes", status_code=201)
async def api_add_note(request: Request, tree_id: int):
    data = await json_body(request)
    with db.get_db() as conn:
        note_id = add_note(conn, tree_id, data)
        row = conn.execute("SELECT * FROM notes WHERE id = ?", (note_id,)).fetchone()
        return dict(row)


@app.delete("/api/notes/{note_id}")
def api_delete_note(note_id: int):
    with db.get_db() as conn:
        delete_note(conn, note_id)
    return {"ok": True}


@app.post("/api/trees/{tree_id}/care", status_code=201)
async def api_add_care(request: Request, tree_id: int):
    data = await json_body(request)
    with db.get_db() as conn:
        care_id = add_care(conn, tree_id, data)
        row = conn.execute("SELECT * FROM care_log WHERE id = ?", (care_id,)).fetchone()
        return dict(row)


@app.delete("/api/care/{care_id}")
def api_delete_care(care_id: int):
    with db.get_db() as conn:
        delete_care(conn, care_id)
    return {"ok": True}


@app.post("/api/trees/{tree_id}/photos", status_code=201)
async def api_upload_photos(request: Request, tree_id: int):
    payload, caption = await _read_uploads(request)
    with db.get_db() as conn:
        require_tree(conn, tree_id)
        try:
            ids = store_uploads(conn, tree_id, payload, caption)
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        rows = [
            dict(conn.execute("SELECT * FROM photos WHERE id = ?", (photo_id,)).fetchone())
            for photo_id in ids
        ]
    return rows


@app.patch("/api/photos/{photo_id}")
async def api_update_photo(request: Request, photo_id: int):
    data = await json_body(request)
    with db.get_db() as conn:
        row = conn.execute("SELECT * FROM photos WHERE id = ?", (photo_id,)).fetchone()
        if row is None:
            raise ApiError(404, "Foto niet gevonden")
        updates: dict[str, Any] = {}
        if "caption" in data:
            updates["caption"] = str(data["caption"] or "").strip() or None
        if "taken_at" in data:
            updates["taken_at"] = parse_date(data["taken_at"], "Datum")
        if updates:
            assignments = ", ".join(f"{column} = ?" for column in updates)
            conn.execute(
                f"UPDATE photos SET {assignments} WHERE id = ?",  # noqa: S608 - whitelisted keys
                (*updates.values(), photo_id),
            )
            conn.commit()
        return dict(conn.execute("SELECT * FROM photos WHERE id = ?", (photo_id,)).fetchone())


@app.delete("/api/photos/{photo_id}")
def api_delete_photo(photo_id: int):
    with db.get_db() as conn:
        delete_photo(conn, photo_id)
    return {"ok": True}


@app.get("/api/calendar")
def api_calendar(month: str | None = None):
    today = date.today()
    try:
        selected = int(month) if month is not None else today.month
    except ValueError:
        raise ApiError(400, "month moet een getal van 1 tot 12 zijn")
    if not 1 <= selected <= 12:
        raise ApiError(400, "month moet een getal van 1 tot 12 zijn")

    with db.get_db() as conn:
        months: dict[str, dict] = {}
        species_rows = conn.execute(
            "SELECT * FROM species ORDER BY family, name COLLATE NOCASE"
        ).fetchall()
        for month in range(1, 13):
            entries = []
            month_tasks = []
            month_avoid: list[str] = []
            for row in species_rows:
                entry = get_month(json.loads(row["calendar_json"]), month)
                entries.append(
                    {
                        "slug": row["slug"],
                        "name": row["name"],
                        "family": row["family"],
                        "do": entry.get("do", []),
                        "avoid": entry.get("avoid", []),
                    }
                )
                for item in entry.get("do", []):
                    month_tasks.append({**item, "species": row["slug"]})
                for item in entry.get("avoid", []):
                    if item not in month_avoid:
                        month_avoid.append(item)
            months[str(month)] = {
                "name": MONTH_NAMES[month - 1],
                "do": month_tasks,
                "avoid": month_avoid,
                "species": entries,
            }

        trees = conn.execute(
            TREE_SELECT + " WHERE t.archived = 0 ORDER BY t.name COLLATE NOCASE"
        ).fetchall()
        tree_entries = []
        for tree in trees:
            done = care_actions_in_month(conn, tree["id"], selected, today.year)
            tree_entries.append(
                {
                    "id": tree["id"],
                    "name": tree["name"],
                    "species": tree["species_name"],
                    "species_slug": tree["species_slug"],
                    "family": tree["species_family"],
                    "tasks": tasks_with_status(tasks_for(tree, selected), done),
                    "avoid": avoid_for(tree, selected),
                }
            )

    return {
        "month": selected,
        "month_name": MONTH_NAMES[selected - 1],
        "year": today.year,
        "months": months,
        "trees": tree_entries,
    }


# ---------------------------------------------------------------------------
# Error handlers
# ---------------------------------------------------------------------------


@app.exception_handler(ApiError)
async def api_error_handler(_: Request, exc: ApiError):
    return JSONResponse({"error": exc.message}, status_code=exc.status_code)


@app.exception_handler(StarletteHTTPException)
async def http_error_handler(request: Request, exc: StarletteHTTPException):
    if request.url.path.startswith("/api/"):
        return JSONResponse({"error": str(exc.detail)}, status_code=exc.status_code)
    message = {404: "Deze pagina bestaat niet.", 403: "Geen toegang.", 400: "Ongeldig verzoek."}.get(
        exc.status_code, str(exc.detail)
    )
    return render(
        request,
        "error.html",
        status_code=exc.status_code,
        status=exc.status_code,
        message=message,
    )


@app.exception_handler(RequestValidationError)
async def validation_error_handler(request: Request, exc: RequestValidationError):
    if request.url.path.startswith("/api/"):
        return JSONResponse({"error": "Ongeldige invoer"}, status_code=400)
    return render(
        request,
        "error.html",
        status_code=400,
        status="400",
        message="Ongeldige invoer.",
    )
