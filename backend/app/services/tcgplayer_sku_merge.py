"""Merge a TCGplayer Seller Portal pricing export into the bundled SKU catalogs.

The catalogs (app/db/tcgplayer_skus.csv, tcgplayer_skus_ja.csv) are static
Seller Portal pricing exports keyed by "TCGplayer Id" — the seller-side SKU.
They go stale when new sets release; this module lets the Chrome extension
push a fresh (usually set-filtered) export which is merged in place:

  * rows are routed to the en/ja file by their "Product Line" column
    ("Pokemon" vs "Pokemon Japan"), so one upload can refresh both
  * existing TCGplayer Ids are updated (only columns the export shares with
    the catalog), new Ids are appended
  * the catalog's exact header order and all-quoted row style are preserved
    so a merge produces a minimal git diff
  * writes are atomic (tmp + os.replace) with a timestamped backup under
    data/sku_backups/ (gitignored)
"""

from __future__ import annotations

import csv
import io
import logging
import os
import shutil
import threading
from datetime import datetime
from pathlib import Path

from app.config import DATA_DIR, sku_catalog_path, writable_sku_catalog_path
from app.services import tcgplayer_export

logger = logging.getLogger(__name__)

_BACKUP_DIR = DATA_DIR / "sku_backups"

REQUIRED_COLUMNS = {"TCGplayer Id", "Product Line", "Set Name", "Product Name", "Number", "Condition"}

# Product Line value -> catalog language key (reuses tcgplayer_export's filename map)
_PRODUCT_LINE_LANGUAGE = {
    "pokemon": "en",
    "pokemon japan": "ja",
}

_merge_lock = threading.Lock()


def _catalog_path(language: str) -> Path:
    filename = tcgplayer_export._SKU_CSV_FILENAMES[language]
    path = writable_sku_catalog_path(filename)
    if not path.exists():
        source = sku_catalog_path(filename)
        if source.exists() and source != path:
            path.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, path)
    return path


def _merge_into_catalog(path: Path, incoming_rows: list[dict]) -> dict:
    """Merge incoming rows into one catalog file. Returns counts + sets touched."""
    with open(path, newline="", encoding="utf-8") as f:
        header_line = f.readline().rstrip("\r\n")
        columns = next(csv.reader(io.StringIO(header_line)))
        reader = csv.reader(f)
        rows = [row for row in reader if row]

    id_idx = columns.index("TCGplayer Id")
    set_idx = columns.index("Set Name")
    index_by_id = {row[id_idx]: i for i, row in enumerate(rows) if len(row) > id_idx}

    updated = 0
    added = 0
    sets_touched: set[str] = set()

    for inc in incoming_rows:
        sku_id = (inc.get("TCGplayer Id") or "").strip()
        if not sku_id:
            continue
        values = [inc[c] if inc.get(c) is not None else None for c in columns]
        pos = index_by_id.get(sku_id)
        if pos is not None:
            row = rows[pos]
            changed = False
            for i, v in enumerate(values):
                # only overwrite columns the export actually carries
                if v is not None and i < len(row) and row[i] != v:
                    row[i] = v
                    changed = True
            if changed:
                updated += 1
                sets_touched.add(row[set_idx])
        else:
            new_row = [v if v is not None else "" for v in values]
            rows.append(new_row)
            index_by_id[sku_id] = len(rows) - 1
            added += 1
            sets_touched.add(new_row[set_idx])

    if updated or added:
        _BACKUP_DIR.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        shutil.copy2(path, _BACKUP_DIR / f"{path.name}.{stamp}")

        tmp_path = path.with_suffix(".csv.tmp")
        with open(tmp_path, "w", newline="", encoding="utf-8") as f:
            f.write(header_line + "\n")  # header stays unquoted, matching the portal export
            writer = csv.writer(f, quoting=csv.QUOTE_ALL, lineterminator="\n")
            writer.writerows(rows)
        os.replace(tmp_path, path)

    return {"new": added, "updated": updated, "sets": sorted(sets_touched)}


def merge_sku_csv(csv_text: str) -> dict:
    """Merge a Seller Portal pricing export (CSV text) into the SKU catalogs.

    Rows are routed by "Product Line". Returns per-language counts, e.g.
    {"en": {"new": 12, "updated": 3, "sets": [...]}, "skipped_rows": 0}.
    """
    reader = csv.DictReader(io.StringIO(csv_text))
    incoming_columns = set(reader.fieldnames or [])
    missing = REQUIRED_COLUMNS - incoming_columns
    if missing:
        raise ValueError(
            f"CSV is missing required columns: {', '.join(sorted(missing))}. Expected a Seller Portal pricing export."
        )

    buckets: dict[str, list[dict]] = {}
    skipped = 0
    for row in reader:
        language = _PRODUCT_LINE_LANGUAGE.get((row.get("Product Line") or "").strip().lower())
        if language is None:
            skipped += 1
            continue
        buckets.setdefault(language, []).append(row)

    if not buckets:
        raise ValueError("No Pokemon / Pokemon Japan rows found in the CSV.")

    result: dict = {"skipped_rows": skipped}
    with _merge_lock:
        for language, incoming_rows in buckets.items():
            path = _catalog_path(language)
            if not path.exists():
                logger.warning("SKU catalog %s missing — skipping %d rows", path, len(incoming_rows))
                continue
            result[language] = _merge_into_catalog(path, incoming_rows)
            logger.info(
                "SKU catalog %s merged: %d new, %d updated (%s)",
                path.name,
                result[language]["new"],
                result[language]["updated"],
                ", ".join(result[language]["sets"]) or "no sets",
            )

    if any(isinstance(v, dict) and (v["new"] or v["updated"]) for v in result.values()):
        tcgplayer_export.invalidate_sku_cache()

    return result
