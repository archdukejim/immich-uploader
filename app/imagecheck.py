"""Content sniffing for still-image uploads.

The web UI only accepts pictures, and we do not trust the extension the browser
sends. Every upload is identified by its magic bytes; anything we cannot
recognise as a still image is rejected before it reaches the shared folder.
"""

from __future__ import annotations

# Number of leading bytes needed to identify every format below.
HEADER_BYTES = 32

# Canonical type -> extensions we are happy to keep on disk. The first entry is
# the extension used when the uploaded name has a misleading (or missing) one.
EXTENSIONS: dict[str, tuple[str, ...]] = {
    "jpg": ("jpg", "jpeg", "jpe"),
    "png": ("png",),
    "gif": ("gif",),
    "webp": ("webp",),
    "bmp": ("bmp",),
    "heic": ("heic", "heif"),
    "avif": ("avif",),
    "jxl": ("jxl",),
    # TIFF container: also covers the TIFF-based raw formats Immich handles.
    "tif": ("tif", "tiff", "dng", "cr2", "nef", "arw", "orf", "rw2", "pef", "srw"),
    "raf": ("raf",),
    "x3f": ("x3f",),
}

# ISO base media file format brands that mean "still image", not video.
_HEIF_BRANDS = {b"heic", b"heix", b"heim", b"heis", b"hevc", b"hevx", b"mif1", b"msf1"}
_AVIF_BRANDS = {b"avif", b"avis"}


def sniff(head: bytes) -> str | None:
    """Return the canonical image type for `head`, or None if it is not an image."""
    if len(head) < 12:
        return None

    if head.startswith(b"\xff\xd8\xff"):
        return "jpg"
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if head.startswith((b"GIF87a", b"GIF89a")):
        return "gif"
    if head.startswith(b"RIFF") and head[8:12] == b"WEBP":
        return "webp"
    if head.startswith(b"BM"):
        return "bmp"
    if head.startswith((b"II\x2a\x00", b"MM\x00\x2a", b"II\x2b\x00", b"MM\x00\x2b")):
        return "tif"
    if head.startswith(b"FUJIFILMCCD-RAW"):
        return "raf"
    if head.startswith((b"FOVb", b"X3F")):
        return "x3f"
    # JPEG XL: raw codestream, or the ISOBMFF-wrapped variant.
    if head.startswith(b"\xff\x0a") or head.startswith(b"\x00\x00\x00\x0cJXL \r\n\x87\n"):
        return "jxl"
    if head[4:8] == b"ftyp":
        brand = head[8:12]
        if brand in _AVIF_BRANDS:
            return "avif"
        if brand in _HEIF_BRANDS:
            return "heic"
    return None


def pick_extension(image_type: str, original_name: str) -> str:
    """Keep the uploader's extension when it matches the sniffed type."""
    allowed = EXTENSIONS[image_type]
    _, _, ext = original_name.rpartition(".")
    ext = ext.lower()
    if ext and ext in allowed:
        return ext
    return allowed[0]


def accepted_extensions() -> list[str]:
    """Every extension the UI advertises in its file picker."""
    return sorted({ext for exts in EXTENSIONS.values() for ext in exts})
