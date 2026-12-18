"""
Card identification engine using perceptual hashing with BK-tree indexing.

Multi-stage pipeline:
1. Extract card from scan
2. Crop artwork region
3. Compute pHash
4. Find nearest match via BK-tree
5. OCR fallback for disambiguation

This package __init__ is a thin façade; the CardIdentifier engine and
reprint-twin helpers live in ``identifier.py``.
"""

from __future__ import annotations

# refactor-shim — re-exports preserving the names previously defined here.
import atexit
import logging
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Optional

import cv2
import numpy as np
from PIL import Image

from app.config import settings
from app.db.database import get_connection
from app.models.card import Card, IdentificationResponse, IdentificationResult
from app.services.ocr import extract_card_text, extract_set_number_only
from app.services.preprocessing import (
    FULLART_CROP,
    POKEMON_CARD_ASPECT,
    STANDARD_CROP,
    detect_card_border_insets,
    extract_card_from_scan,
)

from .bktree import BKTree, _hamming
from .energy_color import _card_energy_type, rerank_energy_by_color
from .hash_index import HashIndex
from .hashing import (
    MAX_SEARCH_DISTANCE,
    StrategyResult,
    compute_combined_distance,
    compute_confidence,
    compute_query_hashes,
    distance_to_confidence,
    hex_to_int,
)
from .identifier import (
    _REPRINT_TWIN_SET_IDS,
    CardIdentifier,
    _ocr_pool,
    _strategy_pool,
    _twin_number_key,
    find_reprint_twins,
)
from .ocr_number_matching import normalize_card_number
from .ocr_reranking import (
    ocr_only_identification,
    ocr_verify_and_rerank,
    set_number_lookup,
    verify_and_rerank_by_set,
)
from .pipeline import (
    _REPRINT_PENALTY,
    _REPRINT_SET_IDS,
    _STAMPED_PENALTY,
    apply_energy_reranking,
    apply_ocr_reranking,
    apply_set_verification,
    apply_supertype_guard,
    infer_supertype,
    merge_strategy_results,
)

logger = logging.getLogger(__name__)
