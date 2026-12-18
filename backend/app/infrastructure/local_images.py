from __future__ import annotations

from pathlib import Path, PurePosixPath, PureWindowsPath

from app.config import DATA_DIR

UPLOADS_DIR = DATA_DIR / "uploads"
ASSETS_DIR = Path(__file__).resolve().parent.parent / "assets"
_PREFIXES = ("/uploads/", "/assets/")


class UnsafeImagePath(ValueError):
    pass


def is_local_ref(reference: str) -> bool:
    return reference.startswith(_PREFIXES)


def _relative_parts(relative: str) -> tuple[str, ...]:
    if not relative or "\x00" in relative:
        raise UnsafeImagePath("empty image path")
    if PureWindowsPath(relative).anchor or PurePosixPath(relative).is_absolute():
        raise UnsafeImagePath("absolute image path")
    parts = tuple(part for part in relative.replace("\\", "/").split("/") if part)
    if not parts or ".." in parts:
        raise UnsafeImagePath("image path leaves its folder")
    return parts


def resolve_local_image(reference: str) -> Path:
    for prefix, root in (("/uploads/", UPLOADS_DIR), ("/assets/", ASSETS_DIR)):
        if reference.startswith(prefix):
            parts = _relative_parts(reference[len(prefix) :])
            base = root.resolve()
            path = base.joinpath(*parts).resolve()
            if not path.is_relative_to(base):
                raise UnsafeImagePath("image path leaves its folder")
            return path
    raise UnsafeImagePath("not a local image reference")


def uploads_ref(preview: str) -> str | None:
    if "/uploads/" not in preview:
        return None
    return "/uploads/" + preview.split("/uploads/", 1)[1]
