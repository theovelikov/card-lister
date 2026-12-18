"""Remove all cards of a given set from local TCGplayer inventory and
generate a store removal (correction) CSV.

Only `available` rows are removed; sold/shipped rows are preserved. The CSV
carries negative `Add to Quantity` values so uploading it in the TCGplayer
Seller Portal zeroes out those SKUs on the live store.

Usage:
    # Dry run (preview, no changes) — default:
    python scripts/remove_set_from_tcgplayer.py --set 151

    # Actually delete locally and write the removal CSV:
    python scripts/remove_set_from_tcgplayer.py --set 151 --execute

    # Override CSV output path / language:
    python scripts/remove_set_from_tcgplayer.py --set 151 --execute --out /tmp/remove.csv --language ja
"""

import argparse
import re
import sys
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND_DIR))

from app.db.tcgplayer_db import delete_locations, get_locations_by_set
from app.services.tcgplayer_export import generate_correction_csv


def _slug(set_name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", set_name.lower()).strip("_") or "set"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--set", dest="set_name", default="151", help="Set name to remove (default: 151)")
    parser.add_argument(
        "--execute",
        action="store_true",
        help="Actually delete rows and write the CSV. Without this it's a dry run.",
    )
    parser.add_argument("--out", help="CSV output path (default: backend/data/tcgplayer_removal_<set>_<ts>.csv)")
    parser.add_argument("--language", default="en", help="SKU catalog language for the CSV (default: en)")
    args = parser.parse_args()

    set_name = args.set_name
    available = get_locations_by_set(set_name, status="available")
    preserved = [r for r in get_locations_by_set(set_name, status=None) if r["status"] != "available"]

    if not available:
        print(f"No available cards found for set '{set_name}'. Nothing to do.")
        if preserved:
            print(f"({len(preserved)} sold/shipped row(s) for this set are left untouched.)")
        sys.exit(0)

    # Summarise per SKU before deleting.
    sku_counts: Counter[str] = Counter(r["tcgplayer_sku_id"] for r in available)
    sample = {r["tcgplayer_sku_id"]: r for r in available}
    print(f"Set '{set_name}': {len(available)} available card(s) across {len(sku_counts)} SKU(s):\n")
    for sku_id, qty in sku_counts.items():
        r = sample[sku_id]
        print(f"  SKU {sku_id:>10}  x{qty}  {r['card_name']} #{r['card_number']} {r['condition']}/{r['finish']}")
    if preserved:
        print(f"\n{len(preserved)} sold/shipped row(s) for this set will be PRESERVED.")

    corrections = [{"old_sku_id": sku_id, "quantity": qty} for sku_id, qty in sku_counts.items()]

    if args.out:
        out_path = Path(args.out)
    else:
        ts = datetime.now(UTC).strftime("%Y%m%d-%H%M%S")
        out_path = BACKEND_DIR / "data" / f"tcgplayer_removal_{_slug(set_name)}_{ts}.csv"

    if not args.execute:
        print(f"\nDRY RUN — would delete {len(available)} row(s) and write CSV to:\n  {out_path}")
        print("Re-run with --execute to apply.")
        return

    deleted = delete_locations([r["id"] for r in available])
    csv_content = generate_correction_csv(corrections, language=args.language)

    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(csv_content, encoding="utf-8")

    # Header line + one row per SKU found in the catalog.
    csv_rows = max(0, csv_content.count("\n") - 1)
    print(f"\nDeleted {deleted} local row(s).")
    print(f"Removal CSV written to:\n  {out_path}")
    if csv_rows < len(corrections):
        print(
            f"NOTE: CSV has {csv_rows} row(s) but {len(corrections)} SKU(s) were deleted — "
            "SKUs missing from the TCGplayer catalog are skipped in the CSV."
        )
    print("\nUpload this CSV in the TCGplayer Seller Portal pricing import to apply the removal to your store.")


if __name__ == "__main__":
    main()
