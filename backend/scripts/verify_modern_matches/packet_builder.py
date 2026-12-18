#!/usr/bin/env python3
"""Build per-suspect adjudication packets for the vision fleet.

A vision agent can only "see" by Reading a local image file, so for each suspect we
materialize on disk:
  * ``scan_front.jpg`` / ``scan_back.jpg`` — the user's actual photo. Three storage
    formats are handled: base64 ``data:`` URIs (manual uploads), ``/uploads/...``
    file paths (watcher sessions), and ``http(s)`` URLs.
  * ``scan_number.png`` — the bottom-left collector-number region of the front,
    cropped and 3x-upscaled. On these previews (~610px tall) the printed ``N/TOTAL``
    is the decisive set fingerprint but is illegible until zoomed; this crop is what
    lets the agent (and a human) actually read it.
  * ``cand_<rank>_<id>.jpg`` — each candidate correct card's catalog image, fetched
    once through the shared on-disk card-image cache.
  * ``packet.json`` — metadata (current match, candidates w/ set/number/total, OCR,
    flags) the agent needs to reason and the applier needs to act.

Scans are resolved one suspect at a time so the 30k base64 universe is never
materialized at once.
"""

from __future__ import annotations

import argparse
import base64
import binascii
import json
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

from app.config import DATA_DIR
from scripts.verify_modern_matches import common

# Lazily import the proxy cache so importing this module doesn't spin up its
# httpx client / thread pool unless we actually build packets.
_card_images = None


def _img_cache():
    global _card_images
    if _card_images is None:
        from app.routers import card_images

        _card_images = card_images
    return _card_images


def _packet_key(s: dict) -> str:
    return f"{s['session_id']}__{s['card_index']}"


def resolve_scan(uri: str | None, dst: Path) -> bool:
    """Materialize a scan image (data URI / /uploads path / http URL) to ``dst``."""
    if not uri or not isinstance(uri, str):
        return False
    try:
        if uri.startswith("data:"):
            _, _, b64 = uri.partition(",")
            if not b64:
                return False
            dst.write_bytes(base64.b64decode(b64))
            return True
        if uri.startswith("/uploads/"):
            src = DATA_DIR / uri.lstrip("/")
            if src.exists():
                shutil.copy(src, dst)
                return True
            return False
        if uri.startswith("http"):
            cached = _img_cache()._ensure_cached(uri)
            if cached:
                shutil.copy(cached, dst)
                return True
        return False
    except (binascii.Error, OSError, ValueError):
        return False


def crop_number_region(front: Path, dst: Path) -> bool:
    """Crop the bottom-left collector-number area and upscale 3x for legibility."""
    try:
        from PIL import Image
    except ImportError:
        return False
    try:
        im = Image.open(front).convert("RGB")
        w, h = im.size
        crop = im.crop((0, int(h * 0.84), int(w * 0.58), h))
        crop = crop.resize((crop.width * 3, crop.height * 3))
        crop.save(dst)
        return True
    except (OSError, ValueError):
        return False


def downscale(path: Path, max_w: int = 450) -> None:
    """Shrink a scan to ``max_w`` wide to cut vision token cost (the decisive
    number is in the separate scan_number crop; the full scan is only a sanity
    check on the Pokemon/art)."""
    try:
        from PIL import Image
    except ImportError:
        return
    try:
        im = Image.open(path).convert("RGB")
        if im.width > max_w:
            im = im.resize((max_w, round(im.height * max_w / im.width)))
            im.save(path, quality=85)
    except (OSError, ValueError):
        pass


def fetch_candidate_image(url: str | None, dst: Path) -> bool:
    """Fetch a catalog image to ``dst`` via the shared on-disk cache.

    ``url`` is a remote CDN URL (images.pokemontcg.io) or — for promo/reprint rows —
    a bare local filename under DATA_DIR/card_images.
    """
    if not url:
        return False
    try:
        if url.startswith("http"):
            cached = _img_cache()._ensure_cached(url)
            if cached:
                shutil.copy(cached, dst)
                return True
            return False
        # bare local filename
        local = common.DATA_DIR / "card_images" / Path(url).name
        if local.exists():
            shutil.copy(local, dst)
            return True
        return False
    except OSError:
        return False


def build_packet(s: dict, root: Path, *, candidate_images: bool = True) -> dict:
    """Build one packet directory; return a status record.

    When ``candidate_images`` is False, candidate catalog images are NOT fetched —
    the vision agent matches the scan's printed number/total/set-code against the
    candidate *metadata* (number/total/set in packet.json), which is the decisive
    signal and ~70% cheaper than reading every candidate image.
    """
    pdir = root / _packet_key(s)
    pdir.mkdir(parents=True, exist_ok=True)

    front_ok = resolve_scan(_scan_uri(s, "front"), pdir / "scan_front.jpg")
    back_ok = resolve_scan(_scan_uri(s, "back"), pdir / "scan_back.jpg")
    # Crop the number at full resolution FIRST, then downscale the full scan.
    number_ok = crop_number_region(pdir / "scan_front.jpg", pdir / "scan_number.png") if front_ok else False
    if front_ok:
        downscale(pdir / "scan_front.jpg")
    if back_ok:
        downscale(pdir / "scan_back.jpg")

    cand_files: list[dict] = []
    for rank, cand in enumerate(s.get("candidates", [])):
        if candidate_images:
            fname = f"cand_{rank}_{cand['id']}.jpg"
            ok = fetch_candidate_image(cand.get("image_url_large"), pdir / fname)
            cand_files.append({**cand, "file": fname if ok else None})
        else:
            cand_files.append({**cand, "file": None})

    packet = {
        "key": _packet_key(s),
        "session_id": s["session_id"],
        "card_index": s["card_index"],
        "scan_card_id": s.get("scan_card_id"),
        "band": s["band"],
        "flags": s["flags"],
        "ebay_listing_id": s.get("ebay_listing_id"),
        "current_match": s["current_match"],
        "sv": s.get("sv"),
        "candidates": cand_files,
        "files": {
            "scan_front": "scan_front.jpg" if front_ok else None,
            "scan_back": "scan_back.jpg" if back_ok else None,
            "scan_number": "scan_number.png" if number_ok else None,
        },
    }
    (pdir / "packet.json").write_text(json.dumps(packet, indent=2))
    return {
        "key": packet["key"],
        "front_ok": front_ok,
        "number_ok": number_ok,
        "n_candidate_images": sum(1 for c in cand_files if c["file"]),
    }


# The suspect manifest stores only pointers; the scan URIs live in the session.
# We attach them on-demand via _hydrate so build_packet stays format-agnostic.
def _scan_uri(s: dict, side: str) -> str | None:
    return s.get("_front_uri") if side == "front" else s.get("_back_uri")


def hydrate_scan_uris(suspects: list[dict]) -> None:
    """Attach each suspect's front/back scan URI from its session, opening each
    session row exactly once and never holding more than one session's JSON."""
    import sqlite3

    by_session: dict[str, list[dict]] = {}
    for s in suspects:
        by_session.setdefault(s["session_id"], []).append(s)

    store = sqlite3.connect(common.session_store_path(), timeout=30)
    store.row_factory = sqlite3.Row
    try:
        for sid, group in by_session.items():
            row = store.execute("SELECT data FROM session_store WHERE id=?", (sid,)).fetchone()
            if not row:
                continue
            try:
                cards = json.loads(row["data"]).get("cards", [])
            except (json.JSONDecodeError, TypeError):
                continue
            for s in group:
                idx = s["card_index"]
                if 0 <= idx < len(cards):
                    card = cards[idx]
                    s["_front_uri"] = card.get("preview")
                    s["_back_uri"] = card.get("backPreview")
    finally:
        store.close()


def load_suspects(path: Path, *, band: str | None = None, limit: int | None = None) -> list[dict]:
    out: list[dict] = []
    with open(path) as fh:
        for line in fh:
            s = json.loads(line)
            if band and s["band"] != band:
                continue
            out.append(s)
            if limit and len(out) >= limit:
                break
    return out


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--manifest", type=Path, default=common.SUSPECTS_PATH)
    ap.add_argument("--out", type=Path, default=common.PACKETS_DIR)
    ap.add_argument("--band", choices=["HOT", "WARM"], help="only build packets for one band")
    ap.add_argument("--limit", type=int, help="cap number of packets (for validation)")
    ap.add_argument("--keys", nargs="*", help="only build these packet keys (session__index)")
    ap.add_argument(
        "--no-candidate-images", action="store_true", help="skip fetching candidate catalog images (metadata-only)"
    )
    args = ap.parse_args()

    suspects = load_suspects(args.manifest, band=args.band, limit=None if args.keys else args.limit)
    if args.keys:
        wanted = set(args.keys)
        suspects = [s for s in suspects if _packet_key(s) in wanted]
        if args.limit:
            suspects = suspects[: args.limit]
    print(f"[packets] building {len(suspects)} packet(s) -> {args.out}")
    hydrate_scan_uris(suspects)
    args.out.mkdir(parents=True, exist_ok=True)

    front_fail = 0
    for i, s in enumerate(suspects, 1):
        st = build_packet(s, args.out, candidate_images=not args.no_candidate_images)
        if not st["front_ok"]:
            front_fail += 1
        if i % 50 == 0 or i == len(suspects):
            print(f"  {i}/{len(suspects)} built ({front_fail} missing scan)")
    print(f"[done] {len(suspects)} packets, {front_fail} with no scan photo")


if __name__ == "__main__":
    main()
