"""Settings, all supplied through the container's environment."""

from __future__ import annotations

import os
import secrets
from dataclasses import dataclass
from pathlib import Path


def _env_int(name: str, default: int) -> int:
    raw = os.environ.get(name, "").strip()
    if not raw:
        return default
    try:
        return int(raw)
    except ValueError as exc:
        raise RuntimeError(f"{name} must be a whole number, got {raw!r}") from exc


def _env_bool(name: str, default: bool) -> bool:
    raw = os.environ.get(name, "").strip().lower()
    if not raw:
        return default
    return raw in {"1", "true", "yes", "on"}


@dataclass(frozen=True)
class Settings:
    upload_dir: Path
    staging_dir: Path
    max_bytes: int
    file_mode: int
    password: str
    secret_key: bytes
    session_hours: int
    albums_enabled: bool
    secure_cookie: bool

    @property
    def auth_required(self) -> bool:
        return bool(self.password)


def load_settings() -> Settings:
    upload_dir = Path(os.environ.get("UPLOAD_DIR", "/uploads")).resolve()
    staging = os.environ.get("STAGING_DIR", "").strip()
    staging_dir = Path(staging).resolve() if staging else upload_dir / ".uploading"

    file_mode_raw = os.environ.get("FILE_MODE", "644").strip() or "644"
    try:
        file_mode = int(file_mode_raw, 8)
    except ValueError as exc:
        raise RuntimeError(f"FILE_MODE must be an octal mode like 644, got {file_mode_raw!r}") from exc

    secret = os.environ.get("SECRET_KEY", "").strip()
    return Settings(
        upload_dir=upload_dir,
        staging_dir=staging_dir,
        max_bytes=_env_int("MAX_UPLOAD_MB", 200) * 1024 * 1024,
        file_mode=file_mode,
        password=os.environ.get("UPLOAD_PASSWORD", ""),
        # Without an explicit key, sessions simply end when the container restarts.
        secret_key=secret.encode() if secret else secrets.token_bytes(32),
        session_hours=_env_int("SESSION_HOURS", 12),
        albums_enabled=_env_bool("ALBUM_FOLDERS", True),
        secure_cookie=_env_bool("SECURE_COOKIE", False),
    )
