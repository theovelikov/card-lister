#!/usr/bin/env python3
"""Post-process the listing-photo re-audit: map each transcribed set-code/number
to the correct twin candidate and flag listings whose label disagrees with the
photo. Read-only — produces a report + a self-contained HTML review. No eBay writes.

Inputs (in data/verify_modern_matches/listing_audit/):
  worklist.json   - the audit work items (from listing_audit_prep.py)
  results.json    - [{item_id,set_code,number,legible}] (from the agent fleet)
Outputs:
  mismatches.json - confirmed label≠photo listings, with the correct set
  audit_review.html
"""

from __future__ import annotations

import json
import re
import sys
from html import escape
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

from app.config import DATA_DIR

OUT = DATA_DIR / "verify_modern_matches" / "listing_audit"


def _num(n: str) -> str:
    """Numeric collector number, leading zeros stripped, total dropped: 015/162 -> 15."""
    if not n:
        return ""
    head = re.split(r"[/\s]", n.strip())[0]
    head = re.sub(r"[^0-9a-zA-Z]", "", head)
    return head.lstrip("0").lower() or head.lower()


def _total(n: str) -> str:
    """The printed set total: 015/162 -> 162 (empty if no slash)."""
    if not n or "/" not in n:
        return ""
    tail = n.split("/", 1)[1]
    tail = re.sub(r"[^0-9]", "", tail)
    return tail.lstrip("0") or tail


def _set_totals() -> dict[str, set[str]]:
    """set_name(lower) -> {printed_total, total} as strings, to match the /NNN on a card."""
    import sqlite3

    c = sqlite3.connect(DATA_DIR / "cards.db")
    out: dict[str, set[str]] = {}
    for name, pt, tot in c.execute("SELECT DISTINCT set_name,set_printed_total,set_total FROM cards"):
        s = out.setdefault(name.lower(), set())
        for v in (pt, tot):
            if v:
                s.add(str(v).lstrip("0") or str(v))
    return out


def _match_candidate(read_code: str, read_number: str, candidates: list[dict], totals: dict) -> dict | None:
    rc = (read_code or "").strip().lower()
    rn = _num(read_number)
    rt = _total(read_number)
    # Score each candidate: set code (strongest) + printed total (identifies the set) + number.
    best, best_score, tie = None, 0, False
    for c in candidates:
        score = 0
        if rc and c.get("code") and c["code"].strip().lower() == rc:
            score += 4
        if rt and rt in totals.get(c["set_name"].lower(), set()):
            score += 2
        if rn and _num(c["number"]) == rn:
            score += 1
        if score > best_score:
            best, best_score, tie = c, score, False
        elif score == best_score and score > 0:
            tie = True
    if best_score >= 2 and not tie:  # need more than a bare number match to be confident
        return best
    return None


def build() -> None:
    worklist = {w["item_id"]: w for w in json.loads((OUT / "worklist.json").read_text())}
    results = json.loads((OUT / "results.json").read_text())
    totals = _set_totals()

    mismatches, ok, illegible, ambiguous = [], 0, 0, 0
    for r in results:
        w = worklist.get(str(r.get("item_id")))
        if not w:
            continue
        if not r.get("legible"):
            illegible += 1
            continue
        cand = _match_candidate(r.get("set_code", ""), r.get("number", ""), w["candidates"], totals)
        if not cand:
            ambiguous += 1
            continue
        if cand["set_name"].lower() == w["labeled_set"].lower():
            ok += 1
            continue
        mismatches.append(
            {
                "item_id": w["item_id"],
                "card_name": w["card_name"],
                "labeled_set": w["labeled_set"],
                "labeled_number": w["labeled_number"],
                "actual_set": cand["set_name"],
                "actual_number": cand["number"],
                "read_code": r.get("set_code"),
                "read_number": r.get("number"),
                "row_ids": w["row_ids"],
                "storage": w["storage"],
                "image_url": w["image_url"],
                "crop_path": w.get("crop_path"),
            }
        )

    (OUT / "mismatches.json").write_text(json.dumps(mismatches, indent=2))
    print(
        f"[audit] {len(results)} read | OK(matches label): {ok} | "
        f"MISMATCH: {len(mismatches)} | illegible: {illegible} | ambiguous: {ambiguous}"
    )
    for m in mismatches[:40]:
        print(
            f"    {m['item_id']} {m['card_name']}: labeled {m['labeled_set']} {m['labeled_number']} "
            f"-> photo says {m['actual_set']} {m['actual_number']} (read {m['read_code']} {m['read_number']})"
        )
    _html(mismatches, ok, illegible, ambiguous)


def _crop_b64(path: str | None) -> str:
    if not path or not Path(path).exists():
        return ""
    import base64

    return base64.b64encode(Path(path).read_bytes()).decode()


def _html(mismatches: list[dict], ok: int, illegible: int, ambiguous: int) -> None:
    rows = []
    for m in mismatches:
        b64 = _crop_b64(m.get("crop_path"))
        img = f'<img src="data:image/jpeg;base64,{b64}"/>' if b64 else ""
        rows.append(
            f"""<div class="card">
  {img}
  <div class="info">
    <a class="ebay" href="https://www.ebay.com/itm/{m["item_id"]}" target="_blank">eBay {m["item_id"]}</a>
    <div class="nm">{escape(m["card_name"])}</div>
    <div class="bad">labeled: {escape(m["labeled_set"])} {escape(m["labeled_number"])}</div>
    <div class="good">photo: {escape(m["actual_set"])} {escape(m["actual_number"])} <span class="rd">(read {escape(str(m["read_code"]))} {escape(str(m["read_number"]))})</span></div>
    <div class="st">rows {", ".join(str(x) for x in m["row_ids"])} @ {escape("; ".join(str(s) for s in m["storage"]))}</div>
  </div>
</div>"""
        )
    html = f"""<!DOCTYPE html><meta charset="utf-8"><title>Listing photo re-audit</title>
<style>body{{background:#0e1116;color:#e6edf3;font:14px/1.5 -apple-system,sans-serif;padding:24px}}
h1{{font-size:18px}} .sub{{color:#8b97a7}}
.card{{background:#171c24;border:1px solid #262d38;border-left:3px solid #d1444c;border-radius:10px;padding:12px;margin:10px 0;display:flex;gap:14px;align-items:center}}
.card img{{width:260px;border-radius:6px;border:1px solid #262d38;flex:0 0 auto}}
.ebay{{color:#79c0ff;text-decoration:none}} .nm{{font-weight:700;margin:4px 0}}
.bad{{color:#ff7b72}} .good{{color:#5fd97a}} .rd{{color:#8b97a7}} .st{{color:#8b97a7;font-size:12px;margin-top:4px}}</style>
<h1>Listing-photo re-audit — twin mislabels</h1>
<div class="sub">Re-read the eBay photo of every listed card on a twin-ambiguous set/number.
Matches label: {ok} · <b style="color:#ff7b72">mislabeled: {len(mismatches)}</b> · illegible: {illegible} · ambiguous: {ambiguous}</div>
{"".join(rows)}"""
    (OUT / "audit_review.html").write_text(html)
    print(f"[audit] wrote {OUT / 'audit_review.html'}")


if __name__ == "__main__":
    build()
