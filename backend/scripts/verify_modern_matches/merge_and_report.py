#!/usr/bin/env python3
"""Merge OCR + vision verdicts into one apply-ready verdicts.jsonl and emit the
comprehensive error report.

Precedence per suspect:
  1. vision verdict (authoritative — it read the actual photo) if present & valid
  2. else OCR resolver verdict (remap only ever targets identical-art twins)
  3. else flag-in-place (ambiguous, no usable photo -> manual review)

Vision verdict -> apply action:
  set_mismatch & conf>=0.85 & correct_card_id is a real candidate & !needs_human -> remap
  set_mismatch & (conf<0.85 | needs_human)                                       -> flag (to proposed)
  !set_mismatch & conf>=0.85                                                      -> confirm
  needs_human / correct_card_id null / not-a-candidate                            -> flag (in place)
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

from scripts.verify_modern_matches import common

VISION_REMAP_MIN_CONF = 0.85


def _load_jsonl(path: Path) -> list[dict]:
    if not path.exists():
        return []
    return [json.loads(l) for l in open(path) if l.strip()]


def _load_manifest(path: Path) -> dict[str, dict]:
    out: dict[str, dict] = {}
    with open(path) as fh:
        for line in fh:
            s = json.loads(line)
            out[f"{s['session_id']}__{s['card_index']}"] = s
    return out


def _candidate_ids(suspect: dict) -> set[str]:
    return {c["id"] for c in suspect.get("candidates", [])}


def _candidate_rel(suspect: dict, cid: str) -> str | None:
    for c in suspect.get("candidates", []):
        if c["id"] == cid:
            return c.get("rel")
    return None


def _map_vision(v: dict, suspect: dict) -> dict | None:
    """Map a vision verdict to an apply action; None if it can't be used."""
    cur_id = suspect["current_match"]["id"]
    cid = v.get("correct_card_id")
    conf = v.get("confidence") or 0.0
    needs_human = bool(v.get("needs_human"))
    cand_ids = _candidate_ids(suspect)
    reason = (v.get("reason") or "").strip()
    reads = f"scan {v.get('scan_reads_number') or '?'} {v.get('scan_set_code') or ''}".strip()

    # Invalid / undecidable -> flag in place for manual review.
    if needs_human or not cid or cid not in cand_ids:
        return _verdict(suspect, "flag", None, "vision", conf, f"needs_human/undecidable: {reason} ({reads})")

    set_mismatch = cid != cur_id
    if set_mismatch:
        # Only AUTO-remap to an identical-art twin (same illustration, different
        # set — number/total is the only difference). A vision pick of a different-
        # artwork "alt" candidate (reachable when its number coincides) can be a
        # cross-Pokemon error (Magnemite->Riolu, Basic Fire->Basic Fighting), so
        # surface it for human review instead of corrupting a correct card.
        if _candidate_rel(suspect, cid) != "twin":
            # Keep the current match (don't risk a cross-Pokemon corruption); just
            # flag for review and surface the suggestion in the reason.
            return _verdict(
                suspect, "flag", None, "vision", conf, f"review — vision suggests {cid} (non-twin): {reason} ({reads})"
            )
        if conf >= VISION_REMAP_MIN_CONF:
            return _verdict(suspect, "remap", cid, "vision", conf, f"{reason} ({reads})")
        # Low-confidence but identical-art twin: swap to it but mark for review.
        return _verdict(suspect, "flag", cid, "vision", conf, f"low-conf twin mismatch: {reason} ({reads})")
    # set_mismatch False
    if conf >= VISION_REMAP_MIN_CONF:
        return _verdict(suspect, "confirm", cur_id, "vision", conf, f"confirmed: {reason} ({reads})")
    return _verdict(suspect, "flag", None, "vision", conf, f"low-conf confirm: {reason} ({reads})")


def _map_ocr(o: dict, suspect: dict) -> dict:
    action = o["action"]
    if action in ("remap_strong", "remap_medium"):
        return _verdict(suspect, "remap", o["to_card_id"], "ocr", o.get("confidence", 0.8), o.get("reason", ""))
    if action == "confirm":
        return _verdict(
            suspect, "confirm", suspect["current_match"]["id"], "ocr", o.get("confidence", 0.7), o.get("reason", "")
        )
    # ambiguous: cannot resolve from OCR
    return _verdict(suspect, "flag", None, "ocr", 0.0, o.get("reason", "ocr inconclusive"))


def _verdict(suspect: dict, action: str, to_id: str | None, source: str, conf: float, reason: str) -> dict:
    return {
        "key": f"{suspect['session_id']}__{suspect['card_index']}",
        "session_id": suspect["session_id"],
        "card_index": suspect["card_index"],
        "current_id": suspect["current_match"]["id"],
        "action": action,
        "to_card_id": to_id,
        "source": source,
        "confidence": round(conf, 3),
        "reason": reason,
        "band": suspect["band"],
    }


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--manifest", type=Path, default=common.SUSPECTS_PATH)
    ap.add_argument("--ocr", type=Path, default=common.OUT_DIR / "ocr_verdicts.jsonl")
    ap.add_argument("--vision", type=Path, nargs="*", default=[common.OUT_DIR / "vision_verdicts.jsonl"])
    ap.add_argument("--out", type=Path, default=common.VERDICTS_PATH)
    args = ap.parse_args()

    manifest = _load_manifest(args.manifest)
    ocr = {o["key"]: o for o in _load_jsonl(args.ocr) if "key" in o}
    vision: dict[str, dict] = {}
    for vf in args.vision:
        for v in _load_jsonl(vf):
            if v.get("key"):
                vision[v["key"]] = v  # later files / lines win

    merged: list[dict] = []
    src_counts: Counter[str] = Counter()
    action_counts: Counter[str] = Counter()
    for key, suspect in manifest.items():
        if key in vision:
            mv = _map_vision(vision[key], suspect)
            if mv is None and key in ocr:
                mv = _map_ocr(ocr[key], suspect)
            v = mv
        elif key in ocr:
            v = _map_ocr(ocr[key], suspect)
        else:
            v = _verdict(suspect, "flag", None, "none", 0.0, "no verdict")
        merged.append(v)
        src_counts[v["source"]] += 1
        action_counts[v["action"]] += 1

    common.ensure_out_dir()
    with open(args.out, "w") as fh:
        for v in merged:
            fh.write(json.dumps(v) + "\n")

    _write_report(merged, manifest, ocr, vision)

    print(f"[merge] {len(merged)} verdicts -> {args.out}")
    print(f"  actions: {dict(action_counts)}")
    print(f"  sources: {dict(src_counts)}")


def _write_report(merged: list[dict], manifest: dict, ocr: dict, vision: dict) -> None:
    """Comprehensive error report: every REMAP / FLAG with full evidence."""
    rows = []
    for v in merged:
        if v["action"] not in ("remap", "flag"):
            continue
        s = manifest[v["key"]]
        cur = s["current_match"]
        to = next((c for c in s["candidates"] if c["id"] == v["to_card_id"]), None) if v["to_card_id"] else None
        rows.append(
            {
                "key": v["key"],
                "ebay_listing_id": s.get("ebay_listing_id"),
                "ebay_live": bool(s.get("ebay_listing_id")),
                "band": v["band"],
                "action": v["action"].upper(),
                "source": v["source"],
                "confidence": v["confidence"],
                "photo_kind": s.get("photo_kind"),
                "flags": s.get("flags"),
                "current": {
                    "id": cur["id"],
                    "set": cur["set_name"],
                    "number": f"{cur['number']}/{cur.get('set_printed_total')}",
                    "name": cur["name"],
                },
                "proposed": (
                    {
                        "id": to["id"],
                        "set": to["set_name"],
                        "number": f"{to['number']}/{to.get('set_printed_total')}",
                        "name": to["name"],
                    }
                    if to
                    else None
                ),
                "sv": s.get("sv"),
                "reason": v["reason"],
            }
        )

    remaps = [r for r in rows if r["action"] == "REMAP"]
    flags = [r for r in rows if r["action"] == "FLAG"]
    live_remaps = [r for r in remaps if r["ebay_live"]]
    pair_counts: Counter[str] = Counter()
    for r in remaps:
        if r["proposed"]:
            pair_counts[f"{r['current']['set']} -> {r['proposed']['set']}"] += 1

    with open(common.REPORT_JSON_PATH, "w") as fh:
        json.dump(
            {
                "summary": {
                    "total_suspects": len(manifest),
                    "remaps": len(remaps),
                    "flags": len(flags),
                    "live_on_ebay_remaps": len(live_remaps),
                    "by_source": dict(Counter(r["source"] for r in rows)),
                    "by_band": dict(Counter(r["band"] for r in rows)),
                },
                "top_mislabel_pairs": pair_counts.most_common(25),
                "remaps": remaps,
                "flags": flags,
            },
            fh,
            indent=2,
        )

    lines = ["# Modern-era match verification — error report", ""]
    lines.append(f"- Suspects examined: **{len(manifest)}**")
    lines.append(f"- **REMAP** (wrong set/card, corrected): **{len(remaps)}**  ({len(live_remaps)} live on eBay)")
    lines.append(f"- **FLAG** (needs your review — couldn't confidently resolve): **{len(flags)}**")
    lines.append(f"- By source: {dict(Counter(r['source'] for r in rows))}")
    lines.append("")
    lines.append("## Top mislabeled set transitions (REMAP)")
    for pair, n in pair_counts.most_common(25):
        lines.append(f"- {pair}: {n}")
    lines.append("")
    lines.append("## REMAPs (corrected) — newest evidence first")
    lines.append("")
    lines.append("| eBay | band | from | -> to | conf | src | evidence |")
    lines.append("|---|---|---|---|---|---|---|")
    for r in sorted(remaps, key=lambda x: (not x["ebay_live"], -x["confidence"])):
        p = r["proposed"]
        lines.append(
            f"| {r['ebay_listing_id'] or '-'} | {r['band']} | {r['current']['name']} {r['current']['set']} {r['current']['number']} "
            f"| {p['name']} {p['set']} {p['number']} | {r['confidence']} | {r['source']} | {r['reason'][:80]} |"
        )
    lines.append("")
    lines.append("## FLAGs (need manual review)")
    lines.append("")
    lines.append("| eBay | band | current | proposed | photo | reason |")
    lines.append("|---|---|---|---|---|---|")
    for r in sorted(flags, key=lambda x: not x["ebay_live"]):
        p = r["proposed"]
        prop = f"{p['name']} {p['set']} {p['number']}" if p else "(keep current)"
        lines.append(
            f"| {r['ebay_listing_id'] or '-'} | {r['band']} | {r['current']['name']} {r['current']['set']} {r['current']['number']} "
            f"| {prop} | {r['photo_kind']} | {r['reason'][:70]} |"
        )
    common.REPORT_MD_PATH.write_text("\n".join(lines))
    print(f"[report] {common.REPORT_MD_PATH}  +  {common.REPORT_JSON_PATH}")


if __name__ == "__main__":
    main()
