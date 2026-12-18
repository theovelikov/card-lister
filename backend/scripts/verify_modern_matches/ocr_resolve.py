#!/usr/bin/env python3
"""Deterministic OCR-evidence resolver for modern-match suspects.

Re-derives each suspect's identity from the stored ``ocr_number``/``ocr_total``
(comparing against the current match AND every candidate from scratch — the stored
``number_matches``/``verified`` flags are NOT trusted, since a card can be
"verified" against the wrong twin, e.g. the Arven sv1-166 case that OCR'd 186/197).

This is the generalized form of ``fix_session_ascended_heroes_reprints.classify``,
extended from me2pt5-vs-217 to an arbitrary candidate set. It produces a verdict
per suspect:

  remap_strong   one candidate matches OCR number AND total, current does not
  remap_medium   OCR total absent/garbled, but OCR number strong-matches exactly
                 one candidate (and not current) — decisive for identical-art twins
  confirm        OCR confirms the current match and no candidate beats it
  ambiguous      OCR absent / matches neither cleanly / multiple candidates tie

For full-res suspects the vision fleet is authoritative and overrides this; for
thumbnail / no-photo suspects (which vision cannot read) the strong/medium remaps
and confirms are taken as final and ``ambiguous`` is escalated to manual review.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

from app.services.identification.ocr_number_matching import (
    _ocr_number_fuzzy_match,
    _ocr_number_strong_match,
)
from scripts.verify_modern_matches import common


def _s(v) -> str | None:
    return v.strip() if isinstance(v, str) and v.strip() else None


def _num_ok(ocr_number: str | None, number: str | None) -> bool:
    return bool(ocr_number and number and _ocr_number_strong_match(ocr_number, number))


def _tot_ok(ocr_total: str | None, total) -> bool:
    if not ocr_total or total in (None, ""):
        return False
    return _ocr_number_strong_match(ocr_total, str(total))


def resolve(suspect: dict) -> dict:
    """Return a verdict dict (no I/O)."""
    sv = suspect.get("sv") or {}
    ocr_number = _s(sv.get("ocr_number"))
    ocr_total = _s(sv.get("ocr_total"))
    cur = suspect["current_match"]
    cur_id = cur["id"]

    cur_num = _num_ok(ocr_number, cur.get("number"))
    cur_tot = _tot_ok(ocr_total, cur.get("set_printed_total"))
    cur_full = cur_num and cur_tot

    # Score every *identical-art twin* against the OCR. Only twins (same Pokemon /
    # same artwork, different set) are safe OCR-remap targets — a bare card-number
    # match against a different-Pokemon "alt" candidate (e.g. "22" suffix-matching
    # "SM222") would remap Snover->Mismagius. Those are vision-only.
    full_hits: list[dict] = []
    num_hits: list[dict] = []
    for c in suspect.get("candidates", []):
        if c["id"] == cur_id or c.get("rel") != "twin":
            continue
        n = _num_ok(ocr_number, c.get("number"))
        t = _tot_ok(ocr_total, c.get("set_printed_total"))
        if n and t:
            full_hits.append(c)
        elif n:
            num_hits.append(c)

    def verdict(action, to_id, reason, conf):
        return {
            "key": f"{suspect['session_id']}__{suspect['card_index']}",
            "session_id": suspect["session_id"],
            "card_index": suspect["card_index"],
            "current_id": cur_id,
            "action": action,
            "to_card_id": to_id,
            "source": "ocr",
            "confidence": conf,
            "reason": reason,
        }

    ocr_repr = f"{ocr_number or '-'}/{ocr_total or '-'}"

    # STRONG remap: exactly one candidate matches number+total, current does not.
    if len(full_hits) == 1 and not cur_full:
        t = full_hits[0]
        return verdict(
            "remap_strong",
            t["id"],
            f"ocr {ocr_repr} == {t['id']} {t['number']}/{t['set_printed_total']}, not {cur_id} {cur['number']}/{cur['set_printed_total']}",
            0.95,
        )

    # CONFIRM: OCR backs the current match and nothing fully beats it.
    if cur_full and not full_hits:
        return verdict("confirm", cur_id, f"ocr {ocr_repr} confirms {cur_id}", 0.9)

    # MEDIUM remap: total absent/garbled but number strong-matches exactly one
    # candidate (and not current). Decisive for identical-art twins where the
    # number alone separates them.
    if not full_hits and len(num_hits) == 1 and not cur_num and not _tot_matches_any(ocr_total, suspect):
        t = num_hits[0]
        return verdict(
            "remap_medium",
            t["id"],
            f"ocr number {ocr_number} -> {t['id']} #{t['number']} (total {ocr_total or 'unread'} inconclusive)",
            0.75,
        )

    # CONFIRM (number-only): OCR number backs current and no candidate ties it.
    if cur_num and not full_hits and not num_hits:
        return verdict("confirm", cur_id, f"ocr number {ocr_number} confirms {cur_id}", 0.7)

    return verdict(
        "ambiguous",
        None,
        f"ocr {ocr_repr} inconclusive (full_hits={len(full_hits)} num_hits={len(num_hits)} cur_full={cur_full})",
        0.0,
    )


def _tot_matches_any(ocr_total: str | None, suspect: dict) -> bool:
    """Whether the OCR total fuzzy-matches the current match's total (used to avoid
    a medium remap when the total actually still supports staying put)."""
    if not ocr_total:
        return False
    cur = suspect["current_match"]
    return bool(cur.get("set_printed_total") and _ocr_number_fuzzy_match(ocr_total, str(cur["set_printed_total"])))


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--manifest", type=Path, default=common.SUSPECTS_PATH)
    ap.add_argument("--out", type=Path, default=common.OUT_DIR / "ocr_verdicts.jsonl")
    args = ap.parse_args()

    from collections import Counter

    counts: Counter[str] = Counter()
    band_action: Counter[str] = Counter()
    common.ensure_out_dir()
    n = 0
    with open(args.manifest) as fh, open(args.out, "w") as out:
        for line in fh:
            s = json.loads(line)
            v = resolve(s)
            v["band"] = s["band"]
            v["has_preview"] = s.get("has_preview", False)
            out.write(json.dumps(v) + "\n")
            counts[v["action"]] += 1
            band_action[f"{s['band']}:{v['action']}"] += 1
            n += 1

    print(f"[ocr-resolve] {n} suspects ->")
    for a, c in counts.most_common():
        print(f"    {a}: {c}")
    print("[by band]")
    for k, c in sorted(band_action.items()):
        print(f"    {k}: {c}")
    print(f"[done] wrote {args.out}")


if __name__ == "__main__":
    main()
