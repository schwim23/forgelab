"""Exercise photos: which free-exercise-db photos show which move (shared/exercise-photos.yaml), and fetching
them. They may be copyrighted, so they live only in the server's `photos` volume, never in the repo or the image,
and only routes/photos.py serves them, to signed-in people. The MCP server's container doesn't have the volume.

A move with no photo there can have two AI-made images instead, put by hand in the volume as ai/<move id>/0.jpg and
1.jpg. The app labels them. Nothing here makes, changes or deletes them: they can't be downloaded again.

    python -m app.photos        download what's missing or changed, and drop what's no longer used (make photos)
    python -m app.photos lock   after changing the yaml: print the checksums for exercise-photos.sha256
"""

from __future__ import annotations

import hashlib
import re
import sys
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import httpx
import yaml

from .config import get_settings
from .exercise_library import yaml_path

POSES = (0, 1)
MAX_BYTES = 2 * 1024 * 1024
AI = "ai"  # no free-exercise-db id is this; a test checks


@dataclass(frozen=True)
class PhotoMap:
    commit: str
    photos: dict[str, str]  # our move -> free-exercise-db's id
    none: dict[str, str]    # moves with no photos, and why

    @property
    def version(self) -> str:
        """Changes whenever any move's photos might have, so the app knows to fetch them again."""
        return hashlib.sha256(repr((self.commit, sorted(self.photos.items()))).encode()).hexdigest()[:12]

    @property
    def files(self) -> list[str]:
        return [f"{source}/{pose}.jpg" for source in sorted(set(self.photos.values())) for pose in POSES]


@lru_cache
def photo_map() -> PhotoMap:
    data = yaml.safe_load((yaml_path().parent / "exercise-photos.yaml").read_text())
    found = PhotoMap(data["commit"], data["photos"], data["none"])
    if not re.fullmatch(r"[0-9a-f]{40}", found.commit):
        raise ValueError("exercise-photos.yaml: commit must be a full commit id, not a branch or tag")
    if bad := [s for s in found.photos.values() if not re.fullmatch(r"[A-Za-z0-9_-]+", s)]:
        raise ValueError(f"exercise-photos.yaml: not an id: {bad}")
    return found


def checksums() -> dict[str, str]:
    lines = (yaml_path().parent / "exercise-photos.sha256").read_text().splitlines()
    return {name: digest for digest, name in (line.split("  ", 1) for line in lines)}


def photo_file(exercise_id: str, pose: int) -> Path | None:
    """Where a move's photo is, if it has one and it's been fetched; or its AI image, if that's been put there.
    Only ids from the mapping become part of a path."""
    m = photo_map()
    source = m.photos.get(exercise_id) or (f"{AI}/{exercise_id}" if exercise_id in m.none else None)
    path = Path(get_settings().photos_dir) / f"{source}/{pose}.jpg"
    return path if source and path.is_file() else None


def with_photos() -> list[str]:
    return [e for e in photo_map().photos if all(photo_file(e, pose) for pose in POSES)]


def ai_images() -> list[str]:
    return [e for e in photo_map().none if all(photo_file(e, pose) for pose in POSES)]


def version() -> str:
    """The mapping's version, and the AI images' too, so putting in or replacing one reaches the phones."""
    files = [(e, pose, photo_file(e, pose).stat()) for e in ai_images() for pose in POSES]
    if not files:
        return photo_map().version
    seen = [(e, pose, st.st_size, st.st_mtime_ns) for e, pose, st in files]
    return hashlib.sha256(repr((photo_map().version, seen)).encode()).hexdigest()[:12]


def _digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _download(http: httpx.Client, name: str) -> bytes:
    r = http.get(f"https://raw.githubusercontent.com/yuhonas/free-exercise-db/{photo_map().commit}/exercises/{name}")
    r.raise_for_status()
    if not r.content.startswith(b"\xff\xd8") or len(r.content) > MAX_BYTES:
        raise ValueError(f"{name} isn't a JPEG of a sensible size")
    return r.content


def fetch(http: httpx.Client, folder: Path) -> tuple[int, int]:
    """(downloaded, dropped). Safe to run again; a photo that doesn't match its checksum is never kept."""
    want, got, dropped = checksums(), 0, 0
    if set(want) != set(photo_map().files):
        raise ValueError("exercise-photos.sha256 doesn't go with exercise-photos.yaml; see README.md, “Exercise photos”")
    for name, digest in want.items():
        path = folder / name
        if path.is_file() and _digest(path.read_bytes()) == digest:
            continue
        data = _download(http, name)
        if _digest(data) != digest:
            raise ValueError(f"{name} isn't the photo that was reviewed")
        path.parent.mkdir(parents=True, exist_ok=True)
        part = path.with_suffix(".part")
        part.write_bytes(data)
        part.replace(path)
        got += 1
    for path in folder.glob("*/*"):
        if path.parent.name == AI:
            continue
        if path.relative_to(folder).as_posix() not in want:
            path.unlink()
            dropped += 1
    return got, dropped


def main(args: list[str]) -> int:
    with httpx.Client(timeout=30) as http:
        if args == ["lock"]:
            print("".join(f"{_digest(_download(http, n))}  {n}\n" for n in photo_map().files), end="")
            return 0
        if args:
            print(__doc__, file=sys.stderr)
            return 2
        got, dropped = fetch(http, Path(get_settings().photos_dir))
    print(f"{len(with_photos())} moves have photos; {got} downloaded, {dropped} dropped. "
          f"{len(ai_images())} more have AI images.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
