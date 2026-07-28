"""A small web UI for dropping pictures into a folder Immich already watches.

Uploads land in UPLOAD_DIR, which is shared with the tool that scans the folder
and imports into Immich. This app never talks to Immich itself.
"""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Form, Request, UploadFile
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from starlette.concurrency import run_in_threadpool

from . import auth
from .config import Settings, load_settings
from .imagecheck import accepted_extensions
from .storage import Storage, UploadError, safe_album

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("uploader")

BASE_DIR = Path(__file__).parent
STATIC_DIR = BASE_DIR / "static"

settings: Settings = load_settings()
storage = Storage(
    upload_dir=settings.upload_dir,
    staging_dir=settings.staging_dir,
    max_bytes=settings.max_bytes,
    file_mode=settings.file_mode,
)

@asynccontextmanager
async def lifespan(_: FastAPI):
    storage.prepare()
    log.info("Serving uploads into %s (limit %s MiB)", settings.upload_dir, settings.max_bytes // 1024 // 1024)
    if not settings.auth_required:
        log.warning("UPLOAD_PASSWORD is not set — anyone who can reach this page can upload")
    yield


app = FastAPI(title="Immich Uploader", docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)
app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")


def _client(request: Request) -> str:
    return request.client.host if request.client else "unknown"


def _authenticated(request: Request) -> bool:
    if not settings.auth_required:
        return True
    return auth.token_valid(settings.secret_key, request.cookies.get(auth.COOKIE_NAME))


def _page(name: str, status: int = 200) -> HTMLResponse:
    html = (STATIC_DIR / name).read_text(encoding="utf-8")
    response = HTMLResponse(html, status_code=status)
    response.headers["Cache-Control"] = "no-store"
    return response


# Room for the multipart envelope around a maximum-sized picture.
_MULTIPART_SLACK = 1024 * 1024


@app.middleware("http")
async def security_headers(request: Request, call_next):
    if request.url.path == "/api/upload":
        declared = request.headers.get("content-length", "")
        if declared.isdigit() and int(declared) > settings.max_bytes + _MULTIPART_SLACK:
            # Refuse before the body is buffered to disk.
            return JSONResponse({"error": "That picture is larger than the upload limit."}, status_code=413)
    response = await call_next(request)
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "same-origin")
    return response


@app.get("/healthz", include_in_schema=False)
def healthz() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/", response_class=HTMLResponse)
def index(request: Request) -> Response:
    if not _authenticated(request):
        return RedirectResponse("/login", status_code=303)
    return _page("index.html")


@app.get("/login", response_class=HTMLResponse)
def login_page(request: Request) -> Response:
    if not settings.auth_required or _authenticated(request):
        return RedirectResponse("/", status_code=303)
    return _page("login.html")


@app.post("/login")
def login(request: Request, password: str = Form("")) -> Response:
    if not settings.auth_required:
        return RedirectResponse("/", status_code=303)

    client = _client(request)
    if auth.throttled(client):
        return RedirectResponse("/login?error=throttled", status_code=303)

    if not auth.password_matches(settings.password, password):
        auth.record_failure(client)
        log.warning("Failed login from %s", client)
        return RedirectResponse("/login?error=bad", status_code=303)

    auth.clear_failures(client)
    token, max_age = auth.issue_token(settings.secret_key, settings.session_hours)
    response = RedirectResponse("/", status_code=303)
    response.set_cookie(
        auth.COOKIE_NAME,
        token,
        max_age=max_age,
        httponly=True,
        samesite="lax",
        secure=settings.secure_cookie,
        path="/",
    )
    return response


@app.post("/logout")
def logout() -> Response:
    response = RedirectResponse("/login", status_code=303)
    response.delete_cookie(auth.COOKIE_NAME, path="/")
    return response


@app.get("/api/config")
def api_config(request: Request) -> Response:
    if not _authenticated(request):
        return JSONResponse({"error": "Not signed in."}, status_code=401)
    return JSONResponse(
        {
            "maxBytes": settings.max_bytes,
            "extensions": accepted_extensions(),
            "albumsEnabled": settings.albums_enabled,
            "albums": storage.albums() if settings.albums_enabled else [],
            "authRequired": settings.auth_required,
        }
    )


@app.post("/api/upload")
async def api_upload(request: Request, file: UploadFile, album: str = Form("")) -> Response:
    if not _authenticated(request):
        return JSONResponse({"error": "Your session expired — sign in again."}, status_code=401)

    try:
        folder = safe_album(album) if (album.strip() and settings.albums_enabled) else None
        saved = await run_in_threadpool(storage.save, file.file, file.filename or "picture", folder)
    except UploadError as exc:
        return JSONResponse({"error": exc.message}, status_code=exc.status)
    except OSError as exc:
        log.exception("Failed to store %s", file.filename)
        return JSONResponse({"error": f"Could not write the file: {exc.strerror or exc}"}, status_code=500)
    finally:
        await file.close()

    where = f"{saved.album}/{saved.filename}" if saved.album else saved.filename
    log.info("%s %s (%s bytes)", "Duplicate, skipped" if saved.duplicate else "Stored", where, saved.size)
    return JSONResponse(
        {
            "filename": saved.filename,
            "album": saved.album,
            "size": saved.size,
            "type": saved.image_type,
            "duplicate": saved.duplicate,
        }
    )
