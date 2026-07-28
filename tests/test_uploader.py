"""End-to-end checks against the real app, writing into a temporary folder."""

from __future__ import annotations

import importlib
import io
import struct
import zlib
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

PASSWORD = "hunter2"


def make_png(width: int = 4, height: int = 4) -> bytes:
    def chunk(kind: bytes, payload: bytes) -> bytes:
        body = kind + payload
        return struct.pack(">I", len(payload)) + body + struct.pack(">I", zlib.crc32(body))

    header = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    raw = b"".join(b"\x00" + b"\xff\x00\x00" * width for _ in range(height))
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", header)
        + chunk(b"IDAT", zlib.compress(raw))
        + chunk(b"IEND", b"")
    )


def make_jpeg(padding: int = 64) -> bytes:
    return b"\xff\xd8\xff\xe0" + b"\x00" * padding + b"\xff\xd9"


@pytest.fixture
def app_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    uploads = tmp_path / "uploads"
    monkeypatch.setenv("UPLOAD_DIR", str(uploads))
    monkeypatch.setenv("UPLOAD_PASSWORD", PASSWORD)
    monkeypatch.setenv("SECRET_KEY", "test-secret")
    monkeypatch.setenv("MAX_UPLOAD_MB", "1")
    import app.main as main

    module = importlib.reload(main)
    with TestClient(module.app) as client:
        client.post("/login", data={"password": PASSWORD}, follow_redirects=False)
        yield client, uploads


@pytest.fixture
def client(app_env):
    return app_env[0]


@pytest.fixture
def uploads(app_env) -> Path:
    return app_env[1]


def upload(client, name: str, data: bytes, album: str | None = None):
    files = {"file": (name, io.BytesIO(data), "application/octet-stream")}
    form = {"album": album} if album else {}
    return client.post("/api/upload", files=files, data=form)


def test_picture_lands_in_the_shared_folder(client, uploads):
    payload = make_png()
    response = upload(client, "sunset.png", payload)

    assert response.status_code == 200, response.text
    assert response.json()["filename"] == "sunset.png"
    assert (uploads / "sunset.png").read_bytes() == payload


def test_extension_is_corrected_to_match_the_content(client, uploads):
    response = upload(client, "actually-a-jpeg.png", make_jpeg())

    assert response.status_code == 200
    assert response.json()["filename"] == "actually-a-jpeg.jpg"
    assert (uploads / "actually-a-jpeg.jpg").exists()


def test_jpeg_keeps_a_jpeg_extension_it_already_has(client, uploads):
    assert upload(client, "holiday.jpeg", make_jpeg()).json()["filename"] == "holiday.jpeg"


def test_non_pictures_are_refused(client, uploads):
    response = upload(client, "notes.txt", b"just some text, definitely not a picture")

    assert response.status_code == 400
    assert "not a picture" in response.json()["error"]
    assert list(uploads.iterdir()) == [uploads / ".uploading"]


def test_disguised_script_is_refused(client, uploads):
    response = upload(client, "payload.png", b"<?php system($_GET['c']); ?>" + b"\x00" * 64)

    assert response.status_code == 400
    assert not (uploads / "payload.png").exists()


def test_oversized_picture_is_refused(client, uploads):
    big = make_jpeg(padding=2 * 1024 * 1024)

    response = upload(client, "huge.jpg", big)

    assert response.status_code == 413
    assert not (uploads / "huge.jpg").exists()


def test_identical_picture_is_reported_as_a_duplicate(client, uploads):
    payload = make_png()
    upload(client, "cat.png", payload)

    response = upload(client, "cat.png", payload)

    assert response.json()["duplicate"] is True
    assert sorted(p.name for p in uploads.glob("*.png")) == ["cat.png"]


def test_different_picture_with_the_same_name_gets_a_suffix(client, uploads):
    upload(client, "cat.png", make_png(4, 4))

    response = upload(client, "cat.png", make_png(8, 8))

    assert response.json()["duplicate"] is False
    assert response.json()["filename"] == "cat-1.png"
    assert (uploads / "cat-1.png").exists()


def test_album_creates_a_subfolder(client, uploads):
    response = upload(client, "beach.png", make_png(), album="Summer 2026")

    assert response.status_code == 200
    assert (uploads / "Summer 2026" / "beach.png").exists()
    assert "Summer 2026" in client.get("/api/config").json()["albums"]


@pytest.mark.parametrize(
    "hostile",
    ["../../etc", "/etc/passwd", "..", "nested/album", "..\\..\\windows"],
)
def test_album_names_cannot_escape_the_shared_folder(client, uploads, hostile):
    response = upload(client, "pic.png", make_png(), album=hostile)

    assert response.status_code in (200, 400)
    written = [p for p in uploads.rglob("*.png")]
    for path in written:
        assert uploads.resolve() in path.resolve().parents


@pytest.mark.parametrize(
    "hostile",
    ["../../../etc/passwd", "/absolute/path.png", "..\\..\\evil.png", "sub/dir/pic.png"],
)
def test_filenames_cannot_escape_the_shared_folder(client, uploads, hostile):
    response = upload(client, hostile, make_png())

    assert response.status_code == 200
    for path in uploads.rglob("*"):
        assert uploads.resolve() in path.resolve().parents


def test_unnamed_upload_still_gets_a_filename(client, uploads):
    response = upload(client, "...", make_png())

    assert response.status_code == 200
    assert response.json()["filename"].endswith(".png")


def test_staging_folder_is_empty_after_uploads(client, uploads):
    upload(client, "one.png", make_png())
    upload(client, "bad.txt", b"nope, not a picture at all")

    assert list((uploads / ".uploading").iterdir()) == []


def test_staging_folder_is_not_offered_as_an_album(client, uploads):
    assert ".uploading" not in client.get("/api/config").json()["albums"]


def test_uploads_require_a_session(app_env):
    client, _ = app_env
    client.cookies.clear()

    assert client.get("/", follow_redirects=False).status_code == 303
    assert upload(client, "pic.png", make_png()).status_code == 401


def test_wrong_password_is_rejected(app_env):
    client, uploads = app_env
    client.cookies.clear()

    response = client.post("/login", data={"password": "nope"}, follow_redirects=False)

    assert response.headers["location"] == "/login?error=bad"
    assert upload(client, "pic.png", make_png()).status_code == 401


def test_open_instance_needs_no_password(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("UPLOAD_DIR", str(tmp_path / "open"))
    monkeypatch.delenv("UPLOAD_PASSWORD", raising=False)
    import app.main as main

    module = importlib.reload(main)
    with TestClient(module.app) as client:
        assert client.get("/").status_code == 200
        assert upload(client, "pic.png", make_png()).status_code == 200
