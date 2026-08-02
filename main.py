"""
Rugrene Metal Arts Design — Photo Admin Backend
------------------------------------------------
A small FastAPI service that lets you upload, categorize, and delete
portfolio photos through a simple admin page, and serves them to the
public website via a JSON API.

Images are compressed and stored as base64 inside SQLite, so there is
no dependency on external file storage or a persistent disk — this
keeps the free Render tier simple. If your gallery grows past a few
hundred photos, migrate image storage to Cloudinary/S3 and keep only
the metadata + URL here.
"""

import base64
import io
import os
import sqlite3
import time
import uuid

from fastapi import FastAPI, File, Form, HTTPException, UploadFile, Header
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse
from PIL import Image

DB_PATH = os.environ.get("DB_PATH", "rugrene.db")
ADMIN_TOKEN = os.environ.get("ADMIN_TOKEN", "changeme123")
MAX_DIMENSION = 1600  # resize long edge to this many px
JPEG_QUALITY = 78

ALLOWED_CATEGORIES = {"fab", "int", "cab"}

app = FastAPI(title="Rugrene Photo Admin API")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],  # tighten to your Vercel domain once live
    allow_methods=["*"],
    allow_headers=["*"],
)


def get_db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def init_db():
    conn = get_db()
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS photos (
            id TEXT PRIMARY KEY,
            title TEXT NOT NULL,
            category TEXT NOT NULL,
            caption TEXT,
            image_data TEXT NOT NULL,
            featured INTEGER DEFAULT 0,
            created_at INTEGER
        )
        """
    )
    conn.commit()
    conn.close()


init_db()


def require_admin(authorization: str | None):
    if authorization != f"Bearer {ADMIN_TOKEN}":
        raise HTTPException(status_code=401, detail="Invalid or missing admin token")


def compress_image(raw_bytes: bytes) -> str:
    """Resize + compress an uploaded image, return a data: URL string."""
    try:
        img = Image.open(io.BytesIO(raw_bytes))
        img = img.convert("RGB")
    except Exception:
        raise HTTPException(status_code=400, detail="Uploaded file is not a valid image")

    w, h = img.size
    longest = max(w, h)
    if longest > MAX_DIMENSION:
        scale = MAX_DIMENSION / longest
        img = img.resize((int(w * scale), int(h * scale)))

    buffer = io.BytesIO()
    img.save(buffer, format="JPEG", quality=JPEG_QUALITY, optimize=True)
    encoded = base64.b64encode(buffer.getvalue()).decode("utf-8")

    if len(encoded) > 4_500_000:  # keep well under the 5MB field ceiling
        raise HTTPException(status_code=400, detail="Image too large even after compression")

    return f"data:image/jpeg;base64,{encoded}"


@app.get("/api/photos")
def list_photos(category: str | None = None):
    conn = get_db()
    if category and category != "all":
        rows = conn.execute(
            "SELECT id, title, category, caption, image_data, featured, created_at "
            "FROM photos WHERE category = ? ORDER BY created_at DESC",
            (category,),
        ).fetchall()
    else:
        rows = conn.execute(
            "SELECT id, title, category, caption, image_data, featured, created_at "
            "FROM photos ORDER BY created_at DESC"
        ).fetchall()
    conn.close()
    return [dict(r) for r in rows]


@app.post("/api/photos")
async def upload_photo(
    title: str = Form(...),
    category: str = Form(...),
    caption: str = Form(""),
    featured: bool = Form(False),
    file: UploadFile = File(...),
    authorization: str | None = Header(None),
):
    require_admin(authorization)

    if category not in ALLOWED_CATEGORIES:
        raise HTTPException(status_code=400, detail="category must be one of: fab, int, cab")

    raw = await file.read()
    if len(raw) > 20 * 1024 * 1024:
        raise HTTPException(status_code=400, detail="File too large (max 20MB before compression)")

    data_url = compress_image(raw)
    photo_id = str(uuid.uuid4())

    conn = get_db()
    conn.execute(
        "INSERT INTO photos (id, title, category, caption, image_data, featured, created_at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?)",
        (photo_id, title, category, caption, data_url, int(featured), int(time.time())),
    )
    conn.commit()
    conn.close()

    return {"id": photo_id, "message": "Photo uploaded"}


@app.delete("/api/photos/{photo_id}")
def delete_photo(photo_id: str, authorization: str | None = Header(None)):
    require_admin(authorization)
    conn = get_db()
    cur = conn.execute("DELETE FROM photos WHERE id = ?", (photo_id,))
    conn.commit()
    conn.close()
    if cur.rowcount == 0:
        raise HTTPException(status_code=404, detail="Photo not found")
    return {"message": "Photo deleted"}


@app.get("/", response_class=HTMLResponse)
def root():
    return "<h3>Rugrene Photo Admin API is running.</h3><p>Visit /admin to manage photos.</p>"


@app.get("/admin", response_class=HTMLResponse)
def admin_page():
    with open(os.path.join(os.path.dirname(__file__), "admin.html"), "r") as f:
        return f.read()
