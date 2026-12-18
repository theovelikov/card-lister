"""Card image download and artwork perceptual-hash helpers.

Extracted verbatim from scripts/build_card_db.py (which re-exports them) so
other scripts can share them.
"""

import sys
from pathlib import Path

import imagehash
import numpy as np
import requests
from PIL import Image

_BACKEND_DIR = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(_BACKEND_DIR))

from app.services.preprocessing import STANDARD_CROP

IMAGES_DIR = _BACKEND_DIR / "data" / "card_images"

SESSION = requests.Session()
SESSION.headers.update({"User-Agent": "PokemonCardLister/1.0"})


def download_image(card_id: str, url: str, images_dir: Path) -> tuple[str, bool]:
    """Download a single card image. Returns (card_id, success)."""
    if not url:
        return card_id, False

    filepath = images_dir / f"{card_id.replace('/', '_')}.png"
    if filepath.exists() and filepath.stat().st_size > 0:
        return card_id, True

    try:
        resp = SESSION.get(url, timeout=30)
        resp.raise_for_status()
        filepath.write_bytes(resp.content)
        return card_id, True
    except Exception:
        return card_id, False


def compute_artwork_phash(image: Image.Image) -> tuple[str, str, str, str]:
    """
    Compute perceptual hashes for the artwork region of a card image.
    Returns (phash, phash_r, phash_g, phash_b).
    """
    w, h = image.size
    sl, st, sr, sb = STANDARD_CROP

    left = int(w * sl)
    right = int(w * sr)
    top = int(h * st)
    bottom = int(h * sb)

    artwork = image.crop((left, top, right, bottom))
    artwork = artwork.resize((128, 128), Image.LANCZOS)

    main_hash = str(imagehash.phash(artwork, hash_size=8))

    r, g, b = artwork.split()[:3]
    hash_r = str(imagehash.phash(r, hash_size=8))
    hash_g = str(imagehash.phash(g, hash_size=8))
    hash_b = str(imagehash.phash(b, hash_size=8))

    return main_hash, hash_r, hash_g, hash_b


def compute_artwork_hue_phash(image: Image.Image) -> str:
    """Compute phash of the Hue channel for holo-robust matching."""
    import cv2

    w, h = image.size
    sl, st, sr, sb = STANDARD_CROP
    artwork = image.crop((int(w * sl), int(h * st), int(w * sr), int(h * sb)))
    artwork = artwork.resize((128, 128), Image.LANCZOS)
    hsv = cv2.cvtColor(np.array(artwork), cv2.COLOR_RGB2HSV)
    hue_img = Image.fromarray(hsv[:, :, 0])
    return str(imagehash.phash(hue_img, hash_size=8))


def compute_artwork_dhash(image: Image.Image) -> tuple[str, str, str, str]:
    """Compute difference hashes for the artwork region of a card image."""
    w, h = image.size
    sl, st, sr, sb = STANDARD_CROP

    left = int(w * sl)
    right = int(w * sr)
    top = int(h * st)
    bottom = int(h * sb)

    artwork = image.crop((left, top, right, bottom))
    artwork = artwork.resize((128, 128), Image.LANCZOS)

    main_hash = str(imagehash.dhash(artwork, hash_size=8))

    r, g, b = artwork.split()[:3]
    hash_r = str(imagehash.dhash(r, hash_size=8))
    hash_g = str(imagehash.dhash(g, hash_size=8))
    hash_b = str(imagehash.dhash(b, hash_size=8))

    return main_hash, hash_r, hash_g, hash_b
