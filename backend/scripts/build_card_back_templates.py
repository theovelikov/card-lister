#!/usr/bin/env python3
"""Build (and re-calibrate) the card-back templates from real session scans.

Samples the back scans the session store knows about, clusters them by
perceptual hash, and writes one template per distinct appearance. phash is not
crop-invariant and the capture paths frame a card differently, so the number of
templates is a property of the scanners in use, not a constant — re-run this
whenever a scanner or its framing changes.

Candidates are never shipped unhandled: ``--write`` renders a contact sheet of
every appearance it found and writes only the cluster indices named in
``--accept``. Look at the sheet first. A desynced run puts card *fronts* into
the back slots this mines from, and a front shipped as a template would flag
every real card resembling it.

``--report`` re-measures the separation the threshold rests on: it scores known
fronts (rows whose stored ``top_match.method`` mentions OCR, so the label is
trustworthy) against known backs and prints the false-positive and miss counts
per candidate threshold. Run it after writing templates to confirm the shipped
assets still reproduce zero false positives.

Usage:
    .venv/bin/python scripts/build_card_back_templates.py --write            # review the sheet
    .venv/bin/python scripts/build_card_back_templates.py --write --accept 0,1,2,3,9 --report
"""

from __future__ import annotations

import argparse
import json
import random
import sqlite3
import sys
from pathlib import Path

import imagehash
from PIL import Image

BACKEND_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND_DIR))

from app.services.identification.card_back import (
    _ROTATIONS,
    _TEMPLATE_DIR,
    MAX_BACK_DISTANCE,
)
from app.services.identification.hashing import _hamming, _hash_to_int

UPLOADS = BACKEND_DIR / "data" / "uploads"
SESSION_STORE = BACKEND_DIR / "data" / "session_store.db"
# Long edge of a written template. phash reduces to 32x32 anyway, and queries
# are decoded at this scale too, so anything larger is only repo weight.
TEMPLATE_LONG_EDGE = 256


def _resolve(preview: str | None) -> Path | None:
    """The file a stored preview URL points at, when it is a local upload."""
    if not preview or not preview.startswith("/uploads/"):
        return None
    path = UPLOADS / preview[len("/uploads/") :]
    return path if path.exists() else None


def _collect() -> tuple[list[Path], list[Path]]:
    """Known fronts and known backs across every stored session."""
    fronts: list[Path] = []
    backs: list[Path] = []
    con = sqlite3.connect(SESSION_STORE)
    try:
        for (data,) in con.execute("select data from session_store"):
            try:
                session = json.loads(data)
            except (TypeError, ValueError):
                continue
            for card in session.get("cards", []):
                top = (card.get("result") or {}).get("top_match") or {}
                # Only OCR-confirmed rows can be trusted to be fronts: a back
                # still produces a phash-only match, which is the whole bug.
                if "ocr" in (top.get("method") or "") and (front := _resolve(card.get("preview"))):
                    fronts.append(front)
                if back := _resolve(card.get("backPreview")):
                    backs.append(back)
    finally:
        con.close()
    return fronts, backs


def _rotated_hashes(image: Image.Image) -> list[int]:
    rgb = image.convert("RGB")
    return [_hash_to_int(imagehash.phash(rgb.rotate(a, expand=True), hash_size=8)) for a in _ROTATIONS]


def _phash(path: Path) -> int:
    with Image.open(path) as scan:
        scan.draft("RGB", (256, 256))
        return _hash_to_int(imagehash.phash(scan.convert("RGB"), hash_size=8))


def _stratified(backs: list[Path], limit: int) -> list[Path]:
    """A sample that gives each capture path equal weight.

    Sampling the corpus flat lets the busiest source drown out the others: the
    watcher has produced orders of magnitude more scans than the legacy browser
    uploads, so a flat sample of 2,000 can miss the phone-camera back entirely
    — and a back appearance with no template is a back that gets identified.
    """
    groups: dict[str, list[Path]] = {}
    for path in backs:
        try:
            source = path.relative_to(UPLOADS).parts[0]
        except ValueError:
            source = "other"
        groups.setdefault(source, []).append(path)

    rng = random.Random(0)
    for paths in groups.values():
        rng.shuffle(paths)
    print("  back scans by source: " + ", ".join(f"{k}={len(v)}" for k, v in sorted(groups.items())))

    sample: list[Path] = []
    queues = list(groups.values())
    while queues and len(sample) < limit:
        for paths in list(queues):
            if not paths:
                queues.remove(paths)
                continue
            sample.append(paths.pop())
            if len(sample) >= limit:
                break
    return sample


def _cluster(backs: list[Path]) -> list[tuple[Path, list[int], int]]:
    """Group backs by appearance; return (representative, its rotated hashes, size).

    A sample is enough and a full sweep is not worth its runtime: appearances
    are a property of the scanners in use, so even the rarest turns up within a
    few hundred scans, while hashing every back in the corpus takes tens of
    minutes.
    """
    clusters: list[tuple[Path, list[int], list[Path]]] = []
    for seen, path in enumerate(backs):
        if seen and seen % 250 == 0:
            print(f"  clustered {seen}/{len(backs)} ({len(clusters)} appearances so far)", flush=True)
        try:
            query = _phash(path)
        except (OSError, ValueError):
            continue
        for _, hashes, members in clusters:
            if min(_hamming(query, h) for h in hashes) <= MAX_BACK_DISTANCE:
                members.append(path)
                break
        else:
            with Image.open(path) as scan:
                clusters.append((path, _rotated_hashes(scan), [path]))
    clusters.sort(key=lambda c: -len(c[2]))
    return [(rep, hashes, len(members)) for rep, hashes, members in clusters]


def _write(clusters: list[tuple[Path, list[int], int]], accept: set[int], contact_sheet: Path) -> None:
    """Write the accepted clusters as templates, and a contact sheet of them all.

    Mining alone cannot decide this. A `backPreview` slot holds a card back only
    when the run it came from stayed in step, and desynced runs are exactly what
    fills those slots with card *fronts* — the first sweep of this corpus turned
    up eight of them among thirteen candidates. A front shipped as a template
    would flag every real card that looks like it, which is the one failure this
    guard must never have. So the accept list is chosen by eye, from the sheet.
    """
    _TEMPLATE_DIR.mkdir(parents=True, exist_ok=True)
    for stale in _TEMPLATE_DIR.glob("*.png"):
        stale.unlink()

    tile_w, tile_h, columns = 120, 165, 7
    rows = (len(clusters) + columns - 1) // columns
    sheet = Image.new("RGB", (tile_w * columns, (tile_h + 14) * rows), "white")

    for index, (rep, _, size) in enumerate(clusters):
        with Image.open(rep) as scan:
            image = scan.convert("RGB")
            sheet.paste(
                image.resize((tile_w, tile_h)),
                ((index % columns) * tile_w, (index // columns) * (tile_h + 14)),
            )
            if index not in accept:
                continue
            template = image.copy()
            template.thumbnail((TEMPLATE_LONG_EDGE, TEMPLATE_LONG_EDGE), Image.LANCZOS)
            dest = _TEMPLATE_DIR / f"back_{index:02d}.png"
            template.save(dest, optimize=True)
            print(f"  wrote {dest.name}  ({size} scans, from {rep.name})")

    sheet.save(contact_sheet)
    print(f"contact sheet of all {len(clusters)} candidates: {contact_sheet}")
    print(f"{len(accept)} templates written to {_TEMPLATE_DIR}")


def _report(fronts: list[Path], backs: list[Path], sample: int) -> None:
    """Re-measure separation using the detector exactly as it ships."""
    from app.services.identification.card_back import _load_template_hashes, back_distance

    templates = _load_template_hashes()
    if not templates:
        print("no templates on disk — run with --write first")
        return

    def distance(path: Path) -> int | None:
        try:
            with Image.open(path) as scan:
                return back_distance(scan.convert("RGB"))
        except (OSError, ValueError):
            return None

    rng = random.Random(0)
    rng.shuffle(fronts)
    rng.shuffle(backs)
    front_d = sorted(d for p in fronts[:sample] if (d := distance(p)) is not None)
    back_d = sorted(d for p in backs[: sample // 2] if (d := distance(p)) is not None)
    if not front_d or not back_d:
        print("not enough scans to report on")
        return

    print(
        f"\n{len(templates)} template hashes ({len(templates) // (len(_ROTATIONS) * 2)} images x 2 views x {len(_ROTATIONS)} rotations)"
    )
    print(f"fronts n={len(front_d):5d}  min={front_d[0]:2d}  median={front_d[len(front_d) // 2]:2d}")
    print(f"backs  n={len(back_d):5d}  median={back_d[len(back_d) // 2]:2d}  max={back_d[-1]:2d}")
    for threshold in (MAX_BACK_DISTANCE - 2, MAX_BACK_DISTANCE, MAX_BACK_DISTANCE + 4):
        flagged = sum(d <= threshold for d in front_d)
        missed = sum(d > threshold for d in back_d)
        marker = "  <- shipped" if threshold == MAX_BACK_DISTANCE else ""
        print(
            f"threshold {threshold:2d}: fronts flagged {flagged:4d}/{len(front_d)}   backs missed {missed:4d}/{len(back_d)}{marker}"
        )


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--write", action="store_true", help="replace the committed templates")
    ap.add_argument("--report", action="store_true", help="re-measure front/back separation")
    ap.add_argument("--accept", default="", help="comma-separated cluster indices to ship as templates")
    ap.add_argument(
        "--contact-sheet",
        type=Path,
        default=BACKEND_DIR / "data" / "card_back_candidates.png",
        help="where to write the candidate sheet to review before accepting",
    )
    ap.add_argument("--sample", type=int, default=1200, help="fronts to score in --report")
    ap.add_argument("--cluster-sample", type=int, default=2000, help="backs to cluster in --write")
    args = ap.parse_args()

    accept = {int(i) for i in args.accept.split(",") if i.strip()} if args.write else set()
    fronts, backs = _collect()
    print(f"found {len(fronts)} known fronts and {len(backs)} known backs")

    if args.write:
        clusters = _cluster(_stratified(backs, args.cluster_sample))
        print(f"{len(clusters)} distinct back appearances:")
        for index, (rep, _, size) in enumerate(clusters):
            print(f"  {index:2d}  n={size:4d}  {rep.relative_to(UPLOADS)}")
        _write(clusters, accept, args.contact_sheet)

    if args.report:
        _report(fronts, backs, args.sample)


if __name__ == "__main__":
    main()
