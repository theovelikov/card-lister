"""Retrain the suggest-only scan estimators from the user's own grades.

Both learned models improve as the user grades cards in review sessions:

* the **back-wear (condition) model** learns from ``listing.condition``
  (NM = clean vs anything else = worn), read off the raw BACK scans;
* the **body-finish (holo / reverse-holo) model** learns from
  ``listing.finish`` (Reverse-family = foiled body vs Holo/Normal = matte),
  read off the raw FRONT scans, ON TOP OF the committed vision-audited label
  files so the hard-won matte negatives are never lost.

Raw scans come from ``data/raw_cache/<box>-raw`` (the same cache the backfill
and trainers use). This module is the single source of truth for both the CLI
trainers (``scripts/train_back_wear.py`` / ``scripts/train_body_finish.py``)
and the ``/api/settings/estimators/retrain`` endpoint, so a UI retrain and a
command-line retrain produce byte-identical models.

Training is CPU-heavy (the finish model is ~80s), so the endpoint runs it in a
background thread tracked by :data:`_JOBS`; the UI polls status.
"""

from __future__ import annotations

import json
import logging
import sqlite3
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC
from pathlib import Path

import numpy as np
from PIL import Image

from app.config import DATA_DIR, shipped_data_path

logger = logging.getLogger(__name__)

RAW_CACHE_DIR = DATA_DIR / "raw_cache"
SESSION_DB = DATA_DIR / "session_store.db"
BACK_WEAR_MODEL_PATH = DATA_DIR / "back_wear_model.npz"
BACK_WEAR_LABELS_PATH = DATA_DIR / "back_wear_labels.json"

# Curated finish label files (vision-audited, user-corrected) that must always
# be part of the finish training set — the tcg4-15 all-matte batch especially
# supplies the true-normal negatives a session grade set alone lacks.
FINISH_LABEL_FILES = [
    shipped_data_path("finish_labels_box5_27.json"),
    shipped_data_path("finish_labels_box1_28.json"),
    shipped_data_path("finish_labels_tcg4_15.json"),
    shipped_data_path("finish_labels_tcg_confirmed.json"),
]

CONDITION_IDS = {"NM", "LP", "MP", "HP", "DMG"}

# Sample weight for labels that are the user's own explicit call (they changed
# the dropdown, clicked a scan chip, or overrode the model's estimate) versus
# labels that merely echo the model's pre-filled suggestion. Corrections are
# the whole point of retraining — they carry the signal the model got wrong —
# so they count this many times harder in the fit.
CORRECTION_WEIGHT = 3.0


# --------------------------------------------------------------------------- #
# raw-scan / session resolution
# --------------------------------------------------------------------------- #
def _session_conn() -> sqlite3.Connection:
    conn = sqlite3.connect(SESSION_DB)
    conn.row_factory = sqlite3.Row
    return conn


def _load_session(session_id: str, user_id: str = "dev-user") -> dict | None:
    conn = _session_conn()
    try:
        row = conn.execute(
            "SELECT data FROM session_store WHERE id = ? AND user_id = ?", (session_id, user_id)
        ).fetchone()
    finally:
        conn.close()
    return json.loads(row["data"]) if row else None


def _raw_dir_candidate(session_id: str) -> Path:
    """The ``data/raw_cache`` folder this session id maps to (unverified).

    Derived from the session id alone (``watcher-w1-box1-28`` -> ``box1-28-raw``)
    so callers can rule sessions out with a single ``is_dir`` check before
    paying to parse their (multi-MB) card payloads."""
    base = session_id
    for prefix in ("watcher-w1-", "watcher-", "combined-", "session-"):
        if base.startswith(prefix):
            base = base[len(prefix) :]
            break
    return RAW_CACHE_DIR / f"{base}-raw"


def _watcher_raw_dir_candidate(session_id: str) -> Path | None:
    """Recover the original directory for watcher sessions created before
    automatic raw-cache archiving was added.

    watcher.db records the source pathname before successful files are moved,
    so check both that directory and its conventional ``_processed`` child.
    """
    if not session_id.startswith("watcher-") or not SESSION_DB.is_file():
        return None
    try:
        from app.db import watcher_db

        watcher_db._ensure_init()
        conn = watcher_db._get_conn()
        try:
            rows = conn.execute(
                """SELECT file_path FROM watcher_processed_files
                   WHERE session_id = ? AND status = 'success'
                   ORDER BY file_path LIMIT 12""",
                (session_id,),
            ).fetchall()
        finally:
            conn.close()
    except (OSError, sqlite3.Error):
        return None
    if not rows:
        return None
    parent = Path(rows[0]["file_path"]).parent
    for candidate in (parent / "_processed", parent):
        if candidate.is_dir() and all((candidate / Path(r["file_path"]).name).is_file() for r in rows):
            return candidate
    return None


def _available_raw_dir(session_id: str) -> Path | None:
    cached = _raw_dir_candidate(session_id)
    if cached.is_dir():
        return cached
    return _watcher_raw_dir_candidate(session_id)


def _resolve_raw_dir(session_id: str, cards: list[dict], candidate: Path | None = None) -> Path | None:
    """The ``data/raw_cache`` folder holding this session's raw scans.

    The id-derived candidate dir is VERIFIED by requiring a spread sample of
    the session's own preview filenames to all exist in it — ``img_NNNN.png``
    names collide across boxes, so name-matching alone is not enough."""
    names = [Path(c["preview"]).name for c in cards if c.get("preview") and not str(c["preview"]).startswith("data:")]
    if not names:
        return None
    # Spread the sample across the session (first / middle / last) so a box with
    # a shorter numbering range can't masquerade as the match.
    step = max(1, len(names) // 12)
    sample = names[::step][:12]
    candidate = candidate or _available_raw_dir(session_id)
    if candidate is not None and candidate.is_dir() and all((candidate / n).is_file() for n in sample):
        return candidate
    return None


def _resolve_back(card: dict, raw_dir: Path, front_names: set[str]) -> Path | None:
    """Raw BACK scan: backPreview basename, else the front's scan-number + 1
    (watcher pairs), never a file that is some other card's front."""
    bp = card.get("backPreview") or ""
    if bp and not str(bp).startswith("data:"):
        p = raw_dir / Path(bp).name
        if p.is_file():
            return p
    fp = card.get("preview") or ""
    if not fp or str(fp).startswith("data:"):
        return None
    stem = Path(fp).stem
    prefix, _, num = stem.rpartition("_")
    if not num.isdigit():
        return None
    cand = f"{prefix}_{int(num) + 1:0{len(num)}d}{Path(fp).suffix}"
    if cand in front_names:
        return None
    p = raw_dir / cand
    return p if p.is_file() else None


def _resolve_front(card: dict, raw_dir: Path) -> Path | None:
    fp = card.get("preview") or ""
    if not fp or str(fp).startswith("data:"):
        return None
    p = raw_dir / Path(fp).name
    return p if p.is_file() else None


@dataclass
class LabeledSession:
    session_id: str
    raw_dir: Path
    n_cards: int
    n_condition: int  # cards with a listing.condition + resolvable back
    n_worn: int
    n_finish: int  # cards with an unambiguous listing.finish + resolvable front


def discover_labeled_sessions(user_id: str = "dev-user") -> list[LabeledSession]:
    """Every review session whose raw scans are cached locally, with the count
    of usable condition / finish labels it contributes."""
    conn = _session_conn()
    try:
        ids = [r["id"] for r in conn.execute("SELECT id FROM session_store WHERE user_id = ?", (user_id,)).fetchall()]
        # Only sessions whose id maps to an existing raw-cache dir can train;
        # checking that BEFORE fetching/parsing data keeps this from chewing
        # through hundreds of MB of card payloads for unrelated sessions.
        raw_dirs = {sid: _available_raw_dir(sid) for sid in ids}
        candidates = [sid for sid in ids if raw_dirs[sid] is not None]
        rows = [
            conn.execute("SELECT id, data FROM session_store WHERE id = ? AND user_id = ?", (sid, user_id)).fetchone()
            for sid in candidates
        ]
    finally:
        conn.close()
    out: list[LabeledSession] = []
    for row in rows:
        if row is None:
            continue
        try:
            cards = (json.loads(row["data"]) or {}).get("cards") or []
        except (ValueError, TypeError):
            continue
        if not cards:
            continue
        raw_dir = _resolve_raw_dir(row["id"], cards, raw_dirs[row["id"]])
        if raw_dir is None:
            continue
        front_names = {
            Path(c["preview"]).name for c in cards if c.get("preview") and not str(c["preview"]).startswith("data:")
        }
        n_cond = n_worn = n_fin = 0
        for c in cards:
            if c.get("status") != "identified":
                continue
            listing = c.get("listing") or {}
            cond = listing.get("condition")
            if cond in CONDITION_IDS and _resolve_back(c, raw_dir, front_names) is not None:
                n_cond += 1
                if cond != "NM":
                    n_worn += 1
            if _finish_class(listing.get("finish")) is not None and _resolve_front(c, raw_dir) is not None:
                n_fin += 1
        if n_cond == 0 and n_fin == 0:
            continue
        out.append(LabeledSession(row["id"], raw_dir, len(cards), n_cond, n_worn, n_fin))
    out.sort(key=lambda s: s.session_id)
    return out


def _is_condition_correction(card: dict, cond: str) -> bool:
    """True when the condition label is the user's own call rather than an echo
    of the scan estimate: they touched the dropdown/chip (manual flag, newer
    sessions), the label disagrees with the stored estimate, or they graded
    sub-NM with no estimate pre-filled (the default is NM, so someone chose it)."""
    if (card.get("listing") or {}).get("condition_manually_set"):
        return True
    est = (card.get("result") or {}).get("condition_estimate") or {}
    est_cond = est.get("condition")
    if est_cond:
        return est_cond != cond
    return cond != "NM"


def _is_finish_correction(card: dict, cls: str) -> bool:
    """True when the finish label is the user's own call: manual flag (newer
    sessions) or disagreement with the stored front-scan estimate. With no
    estimate stored we can't tell a user pick from the rarity-guess pre-fill."""
    if (card.get("listing") or {}).get("finish_manually_set"):
        return True
    est = (card.get("result") or {}).get("finish_estimate") or {}
    est_cls = _finish_class(est.get("finish"))
    if est_cls is not None:
        return est_cls != cls
    return False


def _finish_class(finish: str | None) -> str | None:
    """Map a listing finish to a body-finish class, or None when ambiguous.

    Only UNAMBIGUOUS finishes become session labels — exotic ball/cosmos
    patterns and full-art cards are left to the curated label files, which
    already handle their body-vs-artwork foil subtleties."""
    if not finish:
        return None
    f = finish.strip().lower()
    if f == "reverse holo":
        return "reverse_holo"
    if f == "holo":
        return "holo"
    if f == "normal":
        return "normal"
    return None


# --------------------------------------------------------------------------- #
# condition (back-wear) training
# --------------------------------------------------------------------------- #
def _condition_features(back_path: Path) -> list[float] | None:
    """(border_lstd, scuff_median) via the estimator's own selection + probes —
    identical to what runs at inference, so train/serve cannot drift."""
    from app.services import condition_estimation as ce

    try:
        img = Image.open(back_path).convert("RGB")
    except Exception:
        return None
    selected = ce._select_card(img, ce.DEFAULT_THRESHOLDS)
    if selected is None:
        return None
    lab, _blue, views, starts, inner_ends, _canonical, _flags = selected
    border_lstd = ce._border_lstd(lab, views, starts, inner_ends)
    scuffed = ce._border_scuff(lab, views, starts, inner_ends, ce.DEFAULT_THRESHOLDS)
    scuff_median = 0.0
    if scuffed is not None:
        _blend, fracs = scuffed
        sv = sorted(fracs.values())
        if len(sv) >= 2:
            scuff_median = 0.5 * (sv[len(sv) // 2 - 1] + sv[len(sv) // 2])
    return [border_lstd, scuff_median]


def _logit_fit(
    X: np.ndarray,
    y: np.ndarray,
    sample_w: np.ndarray | None = None,
    l2: float = 1.5,
    iters: int = 12000,
    lr: float = 0.3,
):
    mu = X.mean(0)
    sd = X.std(0) + 1e-6
    Xs = (X - mu) / sd
    Xb = np.hstack([np.ones((len(Xs), 1)), Xs])
    w = np.zeros(Xb.shape[1])
    pos_weight = (y == 0).sum() / max((y == 1).sum(), 1)
    sw = np.where(y == 1, pos_weight, 1.0)
    if sample_w is not None:
        sw = sw * sample_w
    for _ in range(iters):
        p = 1.0 / (1.0 + np.exp(-(Xb @ w)))
        grad = Xb.T @ ((p - y) * sw) / len(y)
        grad[1:] += l2 * w[1:] / len(y)
        w -= lr * grad
    return w, mu, sd


def _auc(scores: np.ndarray, y: np.ndarray) -> float:
    pos, neg = scores[y == 1], scores[y == 0]
    if len(pos) == 0 or len(neg) == 0:
        return float("nan")
    return float((pos[:, None] > neg[None, :]).mean() + 0.5 * (pos[:, None] == neg[None, :]).mean())


def _cv_auc_logit(X: np.ndarray, y: np.ndarray, sample_w: np.ndarray | None = None, k: int = 5, seed: int = 3) -> float:
    rng = np.random.RandomState(seed)
    idx = np.arange(len(y))
    folds: list[list[int]] = [[] for _ in range(k)]
    for cls in (0, 1):
        ci = idx[y == cls]
        rng.shuffle(ci)
        for i, c in enumerate(ci):
            folds[i % k].append(c)
    oof = np.zeros(len(y))
    for i in range(k):
        te = np.array(folds[i])
        tr = np.concatenate([np.array(folds[j]) for j in range(k) if j != i])
        if len(tr) < 8 or len(te) == 0:
            continue
        w, mu, sd = _logit_fit(X[tr], y[tr], None if sample_w is None else sample_w[tr])
        Xs = (X[te] - mu) / sd
        oof[te] = 1.0 / (1.0 + np.exp(-(w[0] + Xs @ w[1:])))
    return _auc(oof, y)


def train_condition(
    session_ids: list[str] | None = None,
    threshold: float = 0.6,
    dump_labels: bool = True,
    progress_cb: Callable[[float, str], None] | None = None,
) -> dict:
    """Retrain and save the back-wear model from graded sessions' back scans."""

    def _p(frac: float, stage: str) -> None:
        if progress_cb:
            progress_cb(frac, stage)

    _p(0.02, "collecting labels")
    sessions = discover_labeled_sessions()
    if session_ids is not None:
        sessions = [s for s in sessions if s.session_id in session_ids]
    # Feature extraction dominates wall time; scale its share of the bar by the
    # known-resolvable label count (n_condition uses the same resolution rules).
    total_labels = sum(s.n_condition for s in sessions) or 1
    processed = 0
    X: list[list[float]] = []
    y: list[int] = []
    wts: list[float] = []
    labels_dump: dict[str, dict] = {}
    used: list[str] = []
    for s in sessions:
        if s.n_condition == 0:
            continue
        session = _load_session(s.session_id)
        if not session:
            continue
        cards = session.get("cards") or []
        front_names = {
            Path(c["preview"]).name for c in cards if c.get("preview") and not str(c["preview"]).startswith("data:")
        }
        n = 0
        for c in cards:
            if c.get("status") != "identified":
                continue
            cond = (c.get("listing") or {}).get("condition")
            if cond not in CONDITION_IDS:
                continue
            back = _resolve_back(c, s.raw_dir, front_names)
            if back is None:
                continue
            feats = _condition_features(back)
            processed += 1
            _p(0.05 + 0.80 * processed / total_labels, "extracting wear features")
            if feats is None:
                continue
            corrected = _is_condition_correction(c, cond)
            X.append(feats)
            y.append(0 if cond == "NM" else 1)
            wts.append(CORRECTION_WEIGHT if corrected else 1.0)
            labels_dump[f"{s.session_id}/{back.name}"] = {
                "condition": cond,
                "worn": int(cond != "NM"),
                "correction": corrected,
            }
            n += 1
        if n:
            used.append(s.session_id)
    Xa = np.array(X, dtype=np.float64)
    ya = np.array(y, dtype=int)
    wa = np.array(wts, dtype=np.float64)
    if len(Xa) < 20 or ya.sum() < 5:
        raise ValueError(f"too few labeled backs to train ({len(Xa)} total, {int(ya.sum())} worn)")
    _p(0.88, "cross-validating")
    cv_auc = _cv_auc_logit(Xa, ya, wa)
    _p(0.95, "fitting final model")
    w, mu, sd = _logit_fit(Xa, ya, wa)
    scores = 1.0 / (1.0 + np.exp(-(w[0] + ((Xa - mu) / sd) @ w[1:])))
    pred = scores >= threshold
    tp = int((pred & (ya == 1)).sum())
    fp = int((pred & (ya == 0)).sum())
    np.savez(
        BACK_WEAR_MODEL_PATH,
        w=w,
        mu=mu,
        sd=sd,
        features=np.array(["border_lstd", "scuff_median"]),
        threshold=np.array(threshold),
        version=np.array(1),
        cv_auc=np.array(round(float(cv_auc), 4)),
        n_train=np.array(len(Xa)),
        n_worn=np.array(int(ya.sum())),
        trained_at=np.array(_now()),
    )
    if dump_labels:
        BACK_WEAR_LABELS_PATH.write_text(json.dumps(labels_dump, indent=2))
    from app.services import condition_estimation as ce

    ce._back_wear_model = ce._UNLOADED  # force reload of the fresh model
    return {
        "model": "condition",
        "cv_auc": round(float(cv_auc), 4),
        "n_train": len(Xa),
        "n_worn": int(ya.sum()),
        "n_clean": int((ya == 0).sum()),
        "recall": round(tp / max(int(ya.sum()), 1), 3),
        "precision": round(tp / max(tp + fp, 1), 3),
        "n_corrections": int((wa > 1.0).sum()),
        "sessions": used,
    }


# --------------------------------------------------------------------------- #
# finish (holo / reverse-holo) training
# --------------------------------------------------------------------------- #
_FINISH_FULL_ART = {54, 55, 56, 57, 113}


def _finish_rows_from_sessions(session_ids: list[str] | None) -> list[dict]:
    """Extra body-finish label rows derived from graded sessions' front scans.
    idx is 900000+ so it never collides with the curated files' index space.
    Rows carry a sample ``weight`` — user corrections of the scan estimate get
    CORRECTION_WEIGHT so the model leans hardest on what it got wrong."""
    rows: list[dict] = []
    idx = 900000
    for s in discover_labeled_sessions():
        if session_ids is not None and s.session_id not in session_ids:
            continue
        session = _load_session(s.session_id)
        if not session:
            continue
        for c in session.get("cards") or []:
            if c.get("status") != "identified":
                continue
            cls = _finish_class((c.get("listing") or {}).get("finish"))
            if cls is None:
                continue
            front = _resolve_front(c, s.raw_dir)
            if front is None:
                continue
            corrected = _is_finish_correction(c, cls)
            rows.append(
                {
                    "idx": idx,
                    "label": cls,
                    "front": str(front),
                    "weight": CORRECTION_WEIGHT if corrected else 1.0,
                    "correction": corrected,
                }
            )
            idx += 1
    return rows


def train_finish(
    session_ids: list[str] | None = None,
    seed: int = 13,
    progress_cb: Callable[[float, str], None] | None = None,
) -> dict:
    """Retrain and save the body-finish model from the curated label files PLUS
    graded sessions' front scans. Mirrors ``scripts/train_body_finish.py``."""

    def _p(frac: float, stage: str) -> None:
        if progress_cb:
            progress_cb(frac, stage)

    _p(0.02, "collecting labels")
    from app.services.body_finish import (
        BAND,
        GRID,
        MODEL_PATH,
        PATCH,
        TARGET_H,
        card_patches,
        feature_map,
        patch_features,
        reset_model_cache,
    )

    rows: list[dict] = []
    for lf in FINISH_LABEL_FILES:
        if lf.is_file():
            with open(lf) as fh:
                rows.extend(json.load(fh))
    curated = len(rows)
    session_rows = _finish_rows_from_sessions(session_ids)
    rows.extend(session_rows)
    # De-dup idx defensively (curated files already guarantee uniqueness).
    seen: set = set()
    rows = [r for r in rows if not (r["idx"] in seen or seen.add(r["idx"]))]
    rows = [r for r in rows if r["idx"] not in _FINISH_FULL_ART and r["label"] in ("reverse_holo", "holo", "normal")]
    rng = np.random.default_rng(seed)
    rng.shuffle(rows)

    X: list[np.ndarray] = []
    y: list[int] = []
    wts: list[float] = []
    card_of: list[int] = []
    for row_i, r in enumerate(rows):
        _p(0.04 + 0.56 * row_i / max(len(rows), 1), "extracting patches")
        cls = 1 if r["label"] == "reverse_holo" else 0
        row_w = float(r.get("weight", 1.0))
        try:
            img = Image.open(r["front"]).convert("RGB")
        except Exception:
            continue
        w0, h0 = img.size
        variants = [
            img,
            img.crop((int(0.015 * w0), int(0.01 * h0), w0, h0)),
            img.crop((0, 0, int(0.985 * w0), int(0.99 * h0))),
        ]
        for v in variants:
            for p in card_patches(v):
                X.append(patch_features(p))
                y.append(cls)
                wts.append(row_w)
                card_of.append(r["idx"])
    if not X:
        raise ValueError("no finish training patches produced")
    Xarr = np.stack(X)
    yarr = np.array(y)
    warr = np.array(wts, dtype=np.float64)
    card_of_arr = np.array(card_of)
    n_cards = len({int(c) for c in card_of})

    def fit(Xt: np.ndarray, yt: np.ndarray, wt: np.ndarray | None = None):
        w = np.zeros(Xt.shape[1], dtype=np.float64)
        b0 = 0.0
        pos_w = (yt == 0).sum() / max((yt == 1).sum(), 1)
        sample_w = np.where(yt == 1, pos_w, 1.0)
        if wt is not None:
            sample_w = sample_w * wt
        lr, lam = 0.1, 1e-3
        for _ in range(3000):
            p = 1.0 / (1.0 + np.exp(-(Xt @ w + b0)))
            w -= lr * (((p - yt) * sample_w) @ Xt / len(yt) + lam * w)
            b0 -= lr * float(((p - yt) * sample_w).mean())
        return w, b0

    def card_score(p: np.ndarray) -> float:
        return float(0.5 * p.mean() + 0.5 * np.quantile(p, 0.75))

    truth = {r["idx"]: (1 if r["label"] == "reverse_holo" else 0) for r in rows}
    cards = np.array([r["idx"] for r in rows])
    folds = np.array_split(cards, 5)
    accs: list[float] = []
    for fold_i, fold in enumerate(folds):
        _p(0.60 + 0.30 * fold_i / len(folds), "cross-validating")
        hold = np.isin(card_of_arr, fold)
        if hold.all() or (~hold).sum() < 10:
            continue
        mu = Xarr[~hold].mean(axis=0)
        sd = Xarr[~hold].std(axis=0) + 1e-6
        Xn = feature_map((Xarr - mu) / sd)
        w, b0 = fit(Xn[~hold], yarr[~hold].astype(np.float32), warr[~hold])
        wrong = 0
        for cidx in fold:
            m = card_of_arr == cidx
            if not m.any():
                continue
            with np.errstate(over="ignore"):
                p_log = 1.0 / (1.0 + np.exp(-(Xn[m] @ w + b0)))
            d = ((Xn[m][:, None, :] - Xn[~hold][None, :, :]) ** 2).sum(-1)
            nn = np.argsort(d, axis=1)[:, :15]
            p_knn = yarr[~hold][nn].mean(axis=1)
            p = 0.5 * p_log + 0.5 * p_knn
            if (1 if card_score(p) >= 0.5 else 0) != truth[int(cidx)]:
                wrong += 1
        accs.append(1 - wrong / max(len(fold), 1))
    cv_acc = float(np.mean(accs)) if accs else float("nan")

    _p(0.92, "fitting final model")
    mu = Xarr.mean(axis=0)
    sd = Xarr.std(axis=0) + 1e-6
    Xn = feature_map((Xarr - mu) / sd)
    w, b0 = fit(Xn, yarr.astype(np.float32), warr)
    np.savez_compressed(
        MODEL_PATH,
        weights=w,
        bias=np.array([b0]),
        knn_X=Xn.astype(np.float32),
        knn_y=yarr.astype(np.uint8),
        mu=mu,
        sd=sd,
        patch=PATCH,
        band=np.array(BAND, dtype=np.float32),
        grid=np.array(GRID),
        target_h=TARGET_H,
        cv_acc=np.array(round(cv_acc, 4)),
        n_train=np.array(n_cards),
        trained_at=np.array(_now()),
    )
    reset_model_cache()
    return {
        "model": "finish",
        "cv_acc": round(cv_acc, 4),
        "n_train": n_cards,
        "n_curated": curated,
        "n_session": len(session_rows),
        "n_corrections": sum(1 for r in session_rows if r.get("correction")),
        "n_reverse": int(yarr.sum() // 3),  # /3 for the 3 augmentation variants
    }


# --------------------------------------------------------------------------- #
# model status
# --------------------------------------------------------------------------- #
def _now() -> str:
    from datetime import datetime

    return datetime.now(UTC).isoformat(timespec="seconds")


def _npz_meta(path: Path, keys: list[str]) -> dict:
    if not path.is_file():
        return {"exists": False}
    meta: dict = {"exists": True, "mtime": _now_from_mtime(path)}
    try:
        z = np.load(path, allow_pickle=False)
        for k in keys:
            if k in z:
                v = z[k]
                meta[k] = v.item() if getattr(v, "ndim", 1) == 0 else v.tolist()
    except Exception:
        pass
    return meta


def _now_from_mtime(path: Path) -> str:
    from datetime import datetime

    return datetime.fromtimestamp(path.stat().st_mtime, UTC).isoformat(timespec="seconds")


def model_status() -> dict:
    from app.services.body_finish import MODEL_PATH as FINISH_PATH

    return {
        "condition": _npz_meta(BACK_WEAR_MODEL_PATH, ["cv_auc", "n_train", "n_worn", "threshold", "trained_at"]),
        "finish": _npz_meta(FINISH_PATH, ["cv_acc", "n_train", "trained_at"]),
    }


# --------------------------------------------------------------------------- #
# background job runner
# --------------------------------------------------------------------------- #
@dataclass
class _Job:
    status: str = "idle"  # idle | running | done | error
    started_at: float = 0.0
    finished_at: float = 0.0
    result: dict | None = None
    error: str | None = None
    progress: float = 0.0  # 0..1, only meaningful while running
    stage: str | None = None


_JOBS: dict[str, _Job] = {"condition": _Job(), "finish": _Job()}
_JOBS_LOCK = threading.Lock()


def _set_progress(model: str, frac: float, stage: str) -> None:
    with _JOBS_LOCK:
        job = _JOBS[model]
        job.progress = min(max(frac, 0.0), 1.0)
        job.stage = stage


def _run_job(model: str, session_ids: list[str] | None) -> None:
    fn = train_condition if model == "condition" else train_finish
    try:
        result = fn(session_ids, progress_cb=lambda f, s: _set_progress(model, f, s))
        with _JOBS_LOCK:
            job = _JOBS[model]
            job.status = "done"
            job.result = result
            job.error = None
            job.progress = 1.0
            job.stage = None
            job.finished_at = time.time()
    except Exception as exc:
        logger.exception("estimator retrain failed: %s", model)
        with _JOBS_LOCK:
            job = _JOBS[model]
            job.status = "error"
            job.error = str(exc)
            job.finished_at = time.time()


def start_retrain(model: str, session_ids: list[str] | None = None) -> dict:
    """Kick off a retrain in a background thread. Returns the current job state
    (``already_running`` when one is in flight)."""
    if model not in _JOBS:
        raise ValueError(f"unknown model: {model}")
    with _JOBS_LOCK:
        job = _JOBS[model]
        if job.status == "running":
            return {"status": "already_running"}
        job.status = "running"
        job.started_at = time.time()
        job.finished_at = 0.0
        job.result = None
        job.error = None
        job.progress = 0.0
        job.stage = "starting"
    threading.Thread(target=_run_job, args=(model, session_ids), daemon=True).start()
    return {"status": "started"}


def job_status() -> dict:
    with _JOBS_LOCK:
        return {
            model: {
                "status": job.status,
                "started_at": job.started_at or None,
                "finished_at": job.finished_at or None,
                "result": job.result,
                "error": job.error,
                "progress": job.progress,
                "stage": job.stage,
            }
            for model, job in _JOBS.items()
        }
