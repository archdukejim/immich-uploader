# immich-uploader

A small web page for putting pictures into a folder.

It exists for one job: give people a browser they can drag photos into, and drop
those photos into a folder that some *other* tool already watches and imports
into Immich. This container never talks to Immich itself — it owns the folder
side of that handoff and nothing else.

```
browser ──▶ immich-uploader ──▶ /uploads (shared volume) ──▶ your scanner ──▶ Immich
```

- **Pictures only.** Every upload is identified by its magic bytes, not its
  extension, and anything that is not a still image is refused.
- **Never a half-written file.** Uploads are staged in `/uploads/.uploading` and
  moved into place with a single atomic rename, so the scanner can never pick up
  a partial picture.
- **Optional album folders.** Type a name and the picture lands in
  `/uploads/<name>/`, which is what folder-to-album tools key off.
- **Duplicates are skipped.** Re-uploading a byte-identical picture reports
  "already in the folder" instead of piling up `photo-1.jpg`, `photo-2.jpg`.
- **Optional shared password.** One password for everyone, remembered in a
  signed cookie.

## Running it

```yaml
services:
  immich-uploader:
    build: .
    container_name: immich-uploader
    restart: unless-stopped
    ports:
      - "8080:8000"
    user: "1000:1000"
    environment:
      UPLOAD_PASSWORD: "change-me"
      SECRET_KEY: "change-me-too"
      MAX_UPLOAD_MB: "200"
    volumes:
      - /srv/immich/inbox:/uploads
```

```
docker compose up -d --build
```

Then open `http://<host>:8080`.

Point the left side of the volume at whatever folder your scanning tool already
reads, and give the two containers the same `user:` so they can both work with
the files. That is the entire integration.

## Settings

| Variable | Default | What it does |
| --- | --- | --- |
| `UPLOAD_DIR` | `/uploads` | The shared folder. Uploads land here. |
| `STAGING_DIR` | `<UPLOAD_DIR>/.uploading` | Where uploads are staged. Must be on the same filesystem as `UPLOAD_DIR` for the rename to stay atomic. |
| `UPLOAD_PASSWORD` | *(unset)* | Shared password. Unset means no sign-in at all. |
| `SECRET_KEY` | *(random per start)* | Signs session cookies. Set it and sign-ins survive restarts. |
| `SESSION_HOURS` | `12` | How long a sign-in lasts. |
| `MAX_UPLOAD_MB` | `200` | Per-picture size limit. |
| `ALBUM_FOLDERS` | `true` | Show the album box. `false` puts everything in the top level. |
| `FILE_MODE` | `644` | Permissions on the written files. |
| `SECURE_COOKIE` | `false` | Set `true` when serving over HTTPS. |

## Wiring it to the scanner

The uploader only writes files; how they reach Immich is your scanner's job. The
two usual arrangements:

**Immich external library.** Add the same host folder as an external library in
Immich and let it scan. Add `.uploading/**` to the library's exclusion patterns
so Immich ignores the staging directory. Uploading into album folders gives you
one Immich folder per album.

**A folder-watching importer** (`immich-folder-album-creator` and friends). Point
it at the same volume. If it imports by *moving* files out, give it write access
to the folder — matching `user:` between the containers is enough. Empty album
folders left behind after a move are harmless; the uploader lists them so people
can add to the same album later.

Either way, keep the staging directory out of the scanner's path — either by the
exclusion pattern above, or by pointing `STAGING_DIR` at another directory on the
same filesystem.

If the container exits at startup with `Upload directory /uploads is not
writable`, the host folder is owned by someone other than the `user:` you gave
it — `chown` it to that uid/gid (`chown -R 1000:1000 /srv/immich/inbox`) and
start it again. Failing loudly here is deliberate: a running uploader that
cannot write is worse than one that refuses to start.

## Accepted formats

JPEG, PNG, GIF, WebP, BMP, TIFF, HEIC/HEIF, AVIF, JPEG XL, and the TIFF-based
raw formats (DNG, CR2, NEF, ARW, ORF, RW2, PEF, SRW) plus Fujifilm RAF and Sigma
X3F. Videos are refused — this is a picture uploader.

If the name disagrees with the contents, the contents win: a JPEG called
`photo.png` is saved as `photo.jpg`, so the scanner does not choke on it later.

## A note on exposure

There is no per-user account system here — a single shared password, or none at
all. That is fine on a home network. If you want it reachable from outside, put
it behind whatever reverse proxy and authentication you already use for Immich,
and set `SECURE_COOKIE=true`.

## Development

```
python -m venv .venv && .venv/bin/pip install -r requirements.txt pytest httpx
UPLOAD_DIR=./uploads .venv/bin/uvicorn app.main:app --reload
.venv/bin/python -m pytest tests -q
```

## Layout

| Path | Contents |
| --- | --- |
| `app/main.py` | Routes and the HTTP layer |
| `app/storage.py` | Naming, staging, and the atomic move into the shared folder |
| `app/imagecheck.py` | Magic-byte sniffing for the accepted formats |
| `app/auth.py` | Optional shared-password sessions |
| `app/config.py` | Environment settings |
| `app/static/` | The page itself |
| `tests/` | End-to-end tests against a temporary folder |

MIT licensed.
