"""Exercise photos, for signed-in people only: they may be copyrighted (app/photos.py)."""

from typing import Annotated

from fastapi import APIRouter, HTTPException, Path
from fastapi.responses import FileResponse

from ..photos import photo_file, photo_map, with_photos
from ..schemas import ExercisePhotosOut

router = APIRouter(tags=["photos"])


@router.get("/exercise-photos", response_model=ExercisePhotosOut, summary="Which moves have photos")
def list_photos() -> ExercisePhotosOut:
    return ExercisePhotosOut(version=photo_map().version, exercises=with_photos())


@router.get("/exercise-photos/{exercise_id}/{pose}", response_class=FileResponse,
            responses={200: {"content": {"image/jpeg": {"schema": {"type": "string", "format": "binary"}}}}},
            summary="One of a move's two photos: pose 0 or 1")
def get_photo(exercise_id: str, pose: Annotated[int, Path(ge=0, le=1)]) -> FileResponse:
    path = photo_file(exercise_id, pose)
    if path is None:
        raise HTTPException(404, "No photo of that move")
    # The app keeps its own copy, under the version; nothing in between should.
    return FileResponse(path, media_type="image/jpeg", headers={"Cache-Control": "private, no-store"})
