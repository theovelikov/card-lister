"""JSON cache files under the app data directory.

Owns the load-with-default / mkdir-and-write boilerplate that every cache-
backed service used to reimplement. Domain semantics — TTL checks, version
stamps, payload shapes — stay with the caller.
"""

import json
from pathlib import Path
from typing import Any

from app.config import DATA_DIR
from app.infrastructure.atomic_file import atomic_write_text


class JsonCacheFile:
    """A single JSON file in DATA_DIR with forgiving load semantics.

    Accepts a bare filename (resolved under DATA_DIR) or a full Path
    (used as-is — handy for tests pointing at tmp_path).
    """

    def __init__(self, file: str | Path, *, indent: int | None = None, mode: int | None = None):
        self.path = file if isinstance(file, Path) else DATA_DIR / file
        self._indent = indent
        self._mode = mode

    def exists(self) -> bool:
        return self.path.exists()

    def load(self, default: Any = None) -> Any:
        """Parsed JSON, or ``default`` when the file is missing or corrupt."""
        if not self.path.exists():
            return default
        try:
            return json.loads(self.path.read_text())
        except (json.JSONDecodeError, OSError):
            return default

    def save(self, data: Any) -> None:
        atomic_write_text(self.path, json.dumps(data, indent=self._indent), mode=self._mode)

    def delete(self) -> None:
        self.path.unlink(missing_ok=True)
