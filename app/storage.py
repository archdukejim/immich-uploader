"""Writing uploads into the folder shared with the scanner.

The folder is watched by another tool, so a picture must never be visible until
it is complete: every upload is streamed into a staging directory first and then
moved into place with a single atomic rename.
"""

from __future__ import annotations

import hashlib
import os
import re
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO

from .imagecheck import HEADER_BYTES, pick_extension, sniff

CHUNK = 1024 * 1024

_UNSAFE = re.compile(r"[^A-Za-z0-9._ -]+")
_DOTS = re.compile(r"\.{2,}")
_SPACES = re.compile(r"\s+")

MAX_NAME_LEN = 100
MAX_ALBUM_LEN = 64


class UploadError(Exception):
    """An upload the user can fix by picking a different file."""

    def __init__(self, message: str, status: int = 400) -> None:
        super().__init__(message)
        self.message = message
        self.status = status


@dataclass
class SavedFile:
    filename: str
    album: str | None
    size: int
    image_type: str
    duplicate: bool


def safe_stem(name: str) -> str:
    """Reduce a browser-supplied filename to a harmless stem."""
    # Browsers may send a path (directory uploads); keep the last component only.
    name = name.replace("\\", "/").rsplit("/", 1)[-1]
    stem = name.rsplit(".", 1)[0] if "." in name else name
    stem = _UNSAFE.sub("_", stem)
    stem = _DOTS.sub(".", stem)
    stem = _SPACES.sub(" ", stem).strip(" ._")
    return stem[:MAX_NAME_LEN]


def safe_album(name: str) -> str:
    """Reduce a user-supplied album to a single, flat directory name."""
    album = _UNSAFE.sub(" ", name.replace("\\", "/").replace("/", " "))
    album = _DOTS.sub(".", album)
    album = _SPACES.sub(" ", album).strip(" ._")
    if not album:
        raise UploadError("That album name has no usable characters in it.")
    return album[:MAX_ALBUM_LEN]


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(CHUNK):
            digest.update(chunk)
    return digest.hexdigest()


def _unique_target(directory: Path, stem: str, ext: str, digest: str) -> tuple[Path, bool]:
    """Pick a free path, or report that the identical picture is already there."""
    target = directory / f"{stem}.{ext}"
    counter = 1
    while target.exists():
        if target.is_file() and target.stat().st_size and _sha256(target) == digest:
            return target, True
        target = directory / f"{stem}-{counter}.{ext}"
        counter += 1
    return target, False


class Storage:
    def __init__(self, upload_dir: Path, staging_dir: Path, max_bytes: int, file_mode: int) -> None:
        self.upload_dir = upload_dir
        self.staging_dir = staging_dir
        self.max_bytes = max_bytes
        self.file_mode = file_mode

    def prepare(self) -> None:
        self.upload_dir.mkdir(parents=True, exist_ok=True)
        self.staging_dir.mkdir(parents=True, exist_ok=True)
        if not os.access(self.upload_dir, os.W_OK):
            raise RuntimeError(f"Upload directory {self.upload_dir} is not writable")
        # Anything left in staging is from an upload interrupted by a restart.
        for leftover in self.staging_dir.iterdir():
            if leftover.is_file():
                leftover.unlink(missing_ok=True)

    def albums(self) -> list[str]:
        try:
            entries = sorted(self.upload_dir.iterdir(), key=lambda p: p.name.lower())
        except OSError:
            return []
        return [
            entry.name
            for entry in entries
            if entry.is_dir() and entry != self.staging_dir and not entry.name.startswith(".")
        ]

    def save(self, source: BinaryIO, original_name: str, album: str | None) -> SavedFile:
        """Stream `source` into the shared folder. Runs in a worker thread."""
        destination = self.upload_dir
        if album:
            destination = self.upload_dir / album
            destination.mkdir(parents=True, exist_ok=True)

        head = source.read(HEADER_BYTES)
        image_type = sniff(head)
        if image_type is None:
            raise UploadError("That file is not a picture — only image files can be uploaded.")

        digest = hashlib.sha256()
        size = 0
        fd, temp_name = tempfile.mkstemp(dir=self.staging_dir, prefix="upload-", suffix=".part")
        temp_path = Path(temp_name)
        try:
            with os.fdopen(fd, "wb") as out:
                chunk = head
                while chunk:
                    size += len(chunk)
                    if size > self.max_bytes:
                        raise UploadError("That picture is larger than the upload limit.", status=413)
                    digest.update(chunk)
                    out.write(chunk)
                    chunk = source.read(CHUNK)
                out.flush()
                os.fsync(out.fileno())

            stem = safe_stem(original_name) or f"upload-{digest.hexdigest()[:12]}"
            ext = pick_extension(image_type, original_name)
            target, duplicate = _unique_target(destination, stem, ext, digest.hexdigest())
            if duplicate:
                temp_path.unlink(missing_ok=True)
                return SavedFile(target.name, album, size, image_type, duplicate=True)

            os.chmod(temp_path, self.file_mode)
            # Atomic within the shared folder's filesystem: the scanner sees the
            # finished picture or nothing at all, never a partial write.
            os.replace(temp_path, target)
            return SavedFile(target.name, album, size, image_type, duplicate=False)
        except BaseException:
            temp_path.unlink(missing_ok=True)
            raise
