#!/usr/bin/env python3
"""Render the verification corrections as a self-contained HTML review page.

For each correction it shows the user's SCAN photo (+ the zoomed number crop)
beside the proposed catalog card, so a wrong-set fix can be eyeballed in seconds.
Scan thumbnails are embedded (base64) so the page is portable; catalog images load
from the CDN. Output: data/verify_modern_matches/review.html
"""

from __future__ import annotations

import base64
import io
import json
import sqlite3
import sys
from html import escape
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

from app.config import DATA_DIR
from scripts.verify_modern_matches import common
from scripts.verify_modern_matches.packet_builder import resolve_scan

PACKETS = common.PACKETS_DIR


def _thumb_b64(path: Path, max_w: int) -> str | None:
    try:
        from PIL import Image

        im = Image.open(path).convert("RGB")
        if im.width > max_w:
            im = im.resize((max_w, round(im.height * max_w / im.width)))
        buf = io.BytesIO()
        im.save(buf, "JPEG", quality=72)
        return base64.b64encode(buf.getvalue()).decode()
    except Exception:
        return None


def _b64_to_datauri(b64: str | None) -> str:
    return f"data:image/jpeg;base64,{b64}" if b64 else ""


def _session_index(key: str) -> tuple[str, int]:
    sid, _, idx = key.rpartition("__")
    return sid, int(idx)


def _scan_from_session(session_cards: list, idx: int, tmp: Path) -> str | None:
    """Decode a scan preview (data:/uploads) to a temp jpg and return base64 thumb."""
    if not (0 <= idx < len(session_cards)):
        return None
    uri = session_cards[idx].get("preview")
    if resolve_scan(uri, tmp):
        b = _thumb_b64(tmp, 170)
        tmp.unlink(missing_ok=True)
        return b
    return None


def build(limit_flags: int | None = None) -> Path:
    report = json.loads(common.REPORT_JSON_PATH.read_text())
    # Only show cards that are live on eBay — session-only (unpublished) cards are
    # corrected in their sessions and reviewed when the user pushes them.
    remaps = [r for r in report["remaps"] if r.get("ebay_live")]
    flags = [r for r in report["flags"] if r.get("ebay_live")]

    # Live eBay titles (read-only GetItem, written by check_ebay_live.py). Lets us
    # hide listings the user already corrected by hand — their live title reflects
    # the right set even if it doesn't byte-match our generated title.
    live_state: dict[str, dict] = {}
    lp = common.OUT_DIR / "ebay_live_state.json"
    if lp.exists():
        live_state = json.loads(lp.read_text())

    # Photo re-audit mislabels (listing photo disagrees with the label) — staged by
    # stage_photo_fixes.py. Shown as a third section on this same page.
    photo_fixes: list[dict] = []
    pf = common.OUT_DIR / "pending_photo_fixes.jsonl"
    if pf.exists():
        photo_fixes = [json.loads(line) for line in pf.read_text().splitlines() if line.strip()]

    # Per-card structural action from the corrected apply (move / new listing /
    # whole-listing rewrite). Keys absent here are session-only or manual-review.
    apply_actions: dict[str, dict] = {}
    whole_by_item: dict[str, dict] = {}  # all cards of a rewritten listing share one action
    ap = common.OUT_DIR / "apply_report.json"
    if ap.exists():
        for e in json.loads(ap.read_text()):
            apply_actions[e["key"]] = e
            if e["action"] == "REMAP_WHOLE_LISTING" and e.get("dest_item_id"):
                whole_by_item[str(e["dest_item_id"])] = e
    act_counts: dict[str, int] = {
        "REMAP_WHOLE_LISTING": 0,
        "MOVE_EXISTING": 0,
        "NEW_LISTING": 0,
        "SESSION_ONLY": 0,
        "REVIEW": 0,
    }

    pending = {}
    if (common.OUT_DIR / "pending_ebay_pushes.jsonl").exists():
        with open(common.OUT_DIR / "pending_ebay_pushes.jsonl") as fh:
            for line in fh:
                if line.strip():
                    p = json.loads(line)
                    pending[p["item_id"]] = p

    cards = common.cards_connection()

    def cat_img(cid: str) -> str:
        r = cards.execute("SELECT image_url_small, image_url_large FROM cards WHERE id=?", (cid,)).fetchone()
        if not r:
            return ""
        return r["image_url_small"] or r["image_url_large"] or ""

    def prop_set_code(cid: str | None) -> str:
        if not cid:
            return ""
        r = cards.execute("SELECT set_ptcgo_code FROM cards WHERE id=?", (cid,)).fetchone()
        return (r["set_ptcgo_code"] if r else "") or ""

    def _remap_action(r: dict) -> str | None:
        a = apply_actions.get(r["key"])
        item = r.get("ebay_listing_id")
        if a is None and item and str(item) in whole_by_item:
            a = whole_by_item[str(item)]
        return a["action"] if a else None

    def is_already_fixed(r: dict) -> bool:
        # Only whole-listing title rewrites are detectable from the live title.
        if _remap_action(r) != "REMAP_WHOLE_LISTING":
            return False
        item = str(r.get("ebay_listing_id") or "")
        st = live_state.get(item)
        if not st:
            return False
        if st.get("status") == "error":
            return True  # listing gone/changed — nothing left to push here
        title = st.get("title") or ""
        if not title:
            return False
        tl = title.lower()
        tl_nospace = tl.replace(" ", "")
        prop = r.get("proposed") or {}
        number = (prop.get("number") or "").strip().lower()
        setname = (prop.get("set") or "").strip().lower()
        code = prop_set_code(prop.get("id")).strip().lower()
        # Strongest signal: the corrected printed number/total (e.g. "59/132").
        if "/" in number and number.replace(" ", "") in tl_nospace:
            return True
        # The corrected set name spelled out.
        if len(setname) >= 4 and setname in tl:
            return True
        # The corrected set's ptcgo abbreviation as a standalone token (JTG, PAF…).
        if len(code) >= 2:
            toks = set(tl.replace("/", " ").replace("-", " ").split())
            if code in toks:
                return True
        return False

    # Group keys needing session fallback by session, open each once.
    tmp = DATA_DIR / "verify_modern_matches" / "_thumbtmp.jpg"
    store = sqlite3.connect(common.session_store_path(), timeout=30)
    store.row_factory = sqlite3.Row
    session_cache: dict[str, list] = {}

    def session_cards(sid: str) -> list:
        if sid not in session_cache:
            row = store.execute("SELECT data FROM session_store WHERE id=?", (sid,)).fetchone()
            try:
                session_cache[sid] = json.loads(row["data"]).get("cards", []) if row else []
            except (json.JSONDecodeError, TypeError):
                session_cache[sid] = []
        return session_cache[sid]

    def scan_thumb(key: str) -> str:
        pf = PACKETS / key / "scan_front.jpg"
        if pf.exists():
            return _b64_to_datauri(_thumb_b64(pf, 170))
        sid, idx = _session_index(key)
        return _b64_to_datauri(_scan_from_session(session_cards(sid), idx, tmp))

    def number_crop(key: str) -> str:
        pc = PACKETS / key / "scan_number.png"
        if pc.exists():
            return _b64_to_datauri(_thumb_b64(pc, 300))
        return ""

    # Sold/shipped physical cards are gone — exclude them from the review.
    inv = sqlite3.connect(DATA_DIR / "inventory.db", timeout=30)

    def _storage_key(key: str) -> str | None:
        sid, idx = _session_index(key)
        cs = session_cards(sid)
        if 0 <= idx < len(cs):
            st = cs[idx].get("storage") or {}
            if st.get("locationLabel") is not None and st.get("position") is not None:
                return f"{st['locationLabel']}-{st['position']}"
        return None

    def is_unlocatable(r: dict) -> bool:
        # No live inventory row at this card's storage anywhere → there's no eBay
        # item to fix/move (a separately-scanned card mis-attached to a listing
        # whose real copies are a different, correct card). Not an eBay action.
        sk = _storage_key(r["key"])
        if not sk:
            return True
        return not inv.execute("SELECT 1 FROM inventory WHERE storage_location=? LIMIT 1", (sk,)).fetchall()

    def is_tcgplayer(r: dict) -> bool:
        # Storage like "tcg1-16-27" is a TCGplayer-channel slot, not an eBay row;
        # such cards are mis-linked to an eBay listing and don't belong in this review.
        sk = _storage_key(r["key"]) or ""
        return sk.lower().startswith("tcg")

    def is_sold(r: dict) -> bool:
        # Storage-level: the exact physical slot.
        sk = _storage_key(r["key"])
        if sk:
            rows = inv.execute("SELECT status FROM inventory WHERE storage_location=?", (sk,)).fetchall()
            if rows:
                st = {x[0] for x in rows}
                if "available" in st:
                    return False  # still has a live copy at this slot -> keep
                if st & {"sold", "shipped"}:
                    return True
        # Listing-level fallback (handles storage drift): whole listing sold/ended.
        item = r.get("ebay_listing_id")
        if item:
            rows = inv.execute("SELECT status FROM inventory WHERE ebay_item_id=?", (item,)).fetchall()
            if rows:
                st = {x[0] for x in rows}
                if "available" not in st and st & {"sold", "shipped", "ended"}:
                    return True
        return False

    def card_html(row: dict, kind: str) -> str:
        scan = scan_thumb(row["key"])
        num = number_crop(row["key"])
        cur = row["current"]
        prop = row["proposed"]
        live = bool(row.get("ebay_live"))
        item = row.get("ebay_listing_id")
        cur_img = cat_img(cur["id"])
        prop_img = cat_img(prop["id"]) if prop else ""
        conf = row.get("confidence")
        conf_pct = f"{round(conf * 100)}%" if isinstance(conf, (int, float)) else "—"
        ebay_badge = (
            f'<a class="ebay" href="https://www.ebay.com/itm/{item}" target="_blank">eBay {item}</a>'
            if live and item
            else '<span class="nolive">not listed</span>'
        )
        live_title_html = ""
        st = live_state.get(str(item or "")) if item else None
        if kind == "remap" and st and st.get("title"):
            live_title_html = f'<div class="livetitle">eBay title now: <i>{escape(st["title"])}</i></div>'
        # Structural action badge + the exact eBay effect of clicking Approve.
        act_badge = ""
        act_filter = ""
        approve_action = ""  # rewrite | move | new (empty = nothing to approve)
        approve_desc = ""  # plain-English "what happens on approve"
        if kind == "remap":
            a = apply_actions.get(row["key"])
            if a is None and item and str(item) in whole_by_item:
                a = whole_by_item[str(item)]  # sibling card of a rewritten listing
            act = a["action"] if a else None
            if act == "MOVE_EXISTING":
                dest = a.get("dest_item_id")
                act_badge = (
                    f'<a class="act act-move" href="https://www.ebay.com/itm/{dest}" target="_blank">MOVED → {dest}</a>'
                )
                act_filter = "move"
                approve_action = "move"
                approve_desc = (
                    f"This card is already moved to the correct listing ({dest}) in your inventory. "
                    f"<b>Approve syncs eBay quantities</b>: −1 on the old listing ({item}), +1 on {dest}. "
                    "No title change. Nothing else touched."
                )
                act_counts["MOVE_EXISTING"] += 1
            elif act == "NEW_LISTING":
                act_badge = '<span class="act act-new">NEW LISTING — approve disabled</span>'
                act_filter = "new"
                approve_action = ""  # DISABLED: bulk_publish corrupts the source listing (see verify_review.py)
                approve_desc = (
                    f"No existing listing for <b>{escape(prop['name'])} · {escape(prop['set'])} {escape(prop['number'])}</b>. "
                    "<b>Approve is disabled here</b> — the automatic create-listing path revised the source listing on "
                    "eBay instead of making a new one. List this card manually in the app, then Dismiss."
                )
                act_counts["NEW_LISTING"] += 1
            elif act == "REMAP_WHOLE_LISTING":
                act_badge = '<span class="act act-rewrite">REWROTE LISTING</span>'
                act_filter = "rewrite"
                approve_action = "rewrite"
                newt = (pending.get(str(item)) or {}).get("new_title", "")
                approve_desc = (
                    "Every copy under this listing is this same card — already corrected in your inventory. "
                    f"<b>Approve updates the eBay title</b> of listing {item} to:<br><b>{escape(newt)}</b><br>"
                    "Only the title changes; the listing and its copies stay."
                )
                act_counts["REMAP_WHOLE_LISTING"] += 1
            elif not live:
                act_badge = '<span class="act act-session">SESSION-ONLY (push to list)</span>'
                act_filter = "session"
                act_counts["SESSION_ONLY"] += 1
            else:
                act_badge = '<span class="act act-review">NEEDS MANUAL REVIEW</span>'
                act_filter = "review"
                approve_desc = (
                    "Couldn't auto-locate this physical card (storage moved, or no live row). "
                    "<b>No automatic action</b> — fix it in the app, then Dismiss here."
                )
                act_counts["REVIEW"] += 1
        # Approve / Dismiss controls (only meaningful for remap cards).
        controls = ""
        if kind == "remap":
            approve_btn = (
                f'<button class="btn approve" data-key="{escape(row["key"])}" data-item="{escape(str(item or ""))}" '
                f'data-action="{approve_action}">✓ Approve</button>'
                if approve_action
                else ""
            )
            controls = (
                f'<div class="whathappens"><span class="wh-lbl">On approve →</span> {approve_desc}</div>'
                f'<div class="ctrls">{approve_btn}'
                f'<button class="btn dismiss" data-key="{escape(row["key"])}">Dismiss</button>'
                f'<span class="result"></span></div>'
            )
        prop_block = (
            f"""<div class="side correct">
                  <div class="lbl">PROPOSED ✓</div>
                  <img loading="lazy" src="{escape(prop_img)}" onerror="this.classList.add('noimg')"/>
                  <div class="meta"><b>{escape(prop["name"])}</b><br>{escape(prop["set"])} · {escape(prop["number"])}</div>
                </div>"""
            if prop
            else '<div class="side correct empty"><div class="lbl">PROPOSED</div><div class="meta">(keep current — review)</div></div>'
        )
        arrow = "→"
        return f"""
        <div class="card {kind}" data-card-key="{escape(row["key"])}" data-pair="{escape(cur["set"])} → {escape(prop["set"]) if prop else "?"}" data-band="{row.get("band", "")}" data-src="{row.get("source", "")}" data-live="{int(live)}" data-act="{act_filter}" data-text="{escape((cur["name"] + " " + cur["set"] + " " + (prop["set"] if prop else "")).lower())}">
          <div class="row">
            <div class="scan">
              <div class="lbl">SCAN</div>
              <img loading="lazy" src="{scan}" onerror="this.classList.add('noimg')"/>
              {f'<img class="crop" loading="lazy" src="{num}"/>' if num else ""}
            </div>
            <div class="side wrong">
              <div class="lbl">CURRENT ✗</div>
              <img loading="lazy" src="{escape(cur_img)}" onerror="this.classList.add('noimg')"/>
              <div class="meta"><b>{escape(cur["name"])}</b><br>{escape(cur["set"])} · {escape(cur["number"])}</div>
            </div>
            <div class="arrow">{arrow}</div>
            {prop_block}
            <div class="info">
              <div class="badges"><span class="conf">{conf_pct}</span><span class="band b-{row.get("band", "")}">{row.get("band", "")}</span><span class="src">{row.get("source", "")}</span>{ebay_badge}{act_badge}</div>
              <div class="reason">{escape(row.get("reason", ""))}</div>
              {live_title_html}
              {controls}
            </div>
          </div>
        </div>"""

    def _drop(r: dict) -> bool:
        return is_sold(r) or is_tcgplayer(r) or is_unlocatable(r) or is_already_fixed(r)

    sold_skipped = sum(1 for r in remaps + flags if is_sold(r))
    tcg_skipped = sum(1 for r in remaps + flags if is_tcgplayer(r) and not is_sold(r))
    nolive_skipped = sum(1 for r in remaps + flags if is_unlocatable(r) and not is_sold(r) and not is_tcgplayer(r))
    fixed_rows = [
        r for r in remaps if is_already_fixed(r) and not is_sold(r) and not is_tcgplayer(r) and not is_unlocatable(r)
    ]
    remaps = [r for r in remaps if not _drop(r)]
    flags = [r for r in flags if not _drop(r)]
    print(
        f"[review] excluded {sold_skipped} sold/shipped + {tcg_skipped} TCGplayer + "
        f"{nolive_skipped} not-on-eBay + {len(fixed_rows)} already-fixed-on-eBay card(s)"
    )
    for r in fixed_rows[:40]:
        item = r.get("ebay_listing_id")
        print(f"    already-fixed: {item} {(live_state.get(str(item)) or {}).get('title', '')!r}")

    # One review card per rewritten listing — multiple physical copies of the same
    # whole-listing rewrite would otherwise show as identical duplicate cards.
    seen_whole: set[str] = set()
    deduped_remaps = []
    for r in sorted(remaps, key=lambda x: (not x["ebay_live"], -(x.get("confidence") or 0))):
        item = str(r.get("ebay_listing_id") or "")
        if _remap_action(r) == "REMAP_WHOLE_LISTING" and item:
            if item in seen_whole:
                continue
            seen_whole.add(item)
        deduped_remaps.append(r)
    remaps = deduped_remaps

    flag_rows = flags[:limit_flags] if limit_flags else flags
    remap_cards = "\n".join(card_html(r, "remap") for r in remaps)
    flag_cards = "\n".join(card_html(r, "flag") for r in sorted(flag_rows, key=lambda x: not x["ebay_live"]))

    def _crop_datauri(path: str | None) -> str:
        if not path or not Path(path).exists():
            return ""
        import base64

        return "data:image/jpeg;base64," + base64.b64encode(Path(path).read_bytes()).decode()

    def photofix_html(f: dict) -> str:
        crop = _crop_datauri(f.get("crop_path"))
        item = f["item_id"]
        txt = f"{f['card_name']} {f['labeled_set']} {f['actual_set']}".lower()
        return f"""
        <div class="card remap" data-card-key="{escape(f["key"])}" data-act="photofix" data-live="1" data-text="{escape(txt)}">
          <div class="row" style="grid-template-columns:300px 1fr">
            <div class="scan">
              <div class="lbl">EBAY PHOTO — set code + number</div>
              {f'<img loading="lazy" src="{crop}"/>' if crop else '<div class="meta">(no crop)</div>'}
            </div>
            <div class="info">
              <div class="badges">
                <a class="ebay" href="https://www.ebay.com/itm/{item}" target="_blank">eBay {item}</a>
                <span class="act act-rewrite">PHOTO MISLABEL</span>
              </div>
              <div class="meta"><b>{escape(f["card_name"])}</b></div>
              <div class="reason" style="color:#ff7b72">labeled: {escape(f["labeled_set"])} {escape(f["labeled_number"])}</div>
              <div class="reason" style="color:#5fd97a">photo says: {escape(f["actual_set"])} {escape(f["actual_number"])} <span style="color:var(--mut)">(read {escape(str(f.get("read_code") or ""))} {escape(str(f.get("read_number") or ""))})</span></div>
              <div class="whathappens"><span class="wh-lbl">On approve →</span> <b>Retitles listing {item}</b> to the correct card (<b>{escape(f["actual_set"])} {escape(f["actual_number"])}</b>) and corrects the {len(f["row_ids"])} local row(s). Only the title changes; quantities/listing stay.</div>
              <div class="ctrls">
                <button class="btn approve" data-key="{escape(f["key"])}" data-item="{escape(str(item))}" data-action="photo_retitle">✓ Approve</button>
                <button class="btn dismiss" data-key="{escape(f["key"])}">Dismiss</button>
                <span class="result"></span>
              </div>
            </div>
          </div>
        </div>"""

    photofix_cards = "\n".join(photofix_html(f) for f in photo_fixes)

    pairs = report.get("top_mislabel_pairs", [])
    pair_chips = "".join(f'<span class="chip">{escape(p)} <b>{n}</b></span>' for p, n in pairs[:20])

    html = f"""<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Modern-era match verification</title>
<style>
:root{{--bg:#0e1116;--panel:#171c24;--line:#262d38;--txt:#e6edf3;--mut:#8b97a7;--good:#2ea043;--bad:#d1444c;--warn:#d29922;--accent:#3b82f6}}
*{{box-sizing:border-box}}
body{{margin:0;background:var(--bg);color:var(--txt);font:14px/1.5 -apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,sans-serif}}
header{{position:sticky;top:0;z-index:10;background:rgba(14,17,22,.95);backdrop-filter:blur(8px);border-bottom:1px solid var(--line);padding:16px 24px}}
h1{{margin:0 0 4px;font-size:18px;letter-spacing:.2px}}
.sub{{color:var(--mut);font-size:13px}}
.stats{{display:flex;gap:10px;margin-top:12px;flex-wrap:wrap}}
.stat{{background:var(--panel);border:1px solid var(--line);border-radius:10px;padding:10px 14px;min-width:120px}}
.stat .n{{font-size:22px;font-weight:700}}
.stat .l{{color:var(--mut);font-size:12px;text-transform:uppercase;letter-spacing:.5px}}
.stat.good .n{{color:var(--good)}} .stat.warn .n{{color:var(--warn)}} .stat.acc .n{{color:var(--accent)}}
.controls{{display:flex;gap:10px;margin-top:12px;flex-wrap:wrap;align-items:center}}
input[type=search]{{background:var(--panel);border:1px solid var(--line);border-radius:8px;color:var(--txt);padding:8px 12px;width:280px}}
.tab{{background:var(--panel);border:1px solid var(--line);color:var(--mut);border-radius:8px;padding:8px 14px;cursor:pointer}}
.tab.on{{color:var(--txt);border-color:var(--accent)}}
.chips{{padding:10px 24px;display:flex;gap:6px;flex-wrap:wrap;border-bottom:1px solid var(--line)}}
.chip{{background:var(--panel);border:1px solid var(--line);border-radius:20px;padding:3px 10px;font-size:12px;color:var(--mut)}}
.chip b{{color:var(--txt)}}
main{{padding:18px 24px;max-width:1200px;margin:0 auto}}
.section-title{{font-size:15px;font-weight:700;margin:18px 0 10px;display:flex;gap:8px;align-items:center}}
.card{{background:var(--panel);border:1px solid var(--line);border-radius:12px;margin-bottom:12px;overflow:hidden}}
.card.flag{{border-left:3px solid var(--warn)}}
.card.remap{{border-left:3px solid var(--good)}}
.row{{display:grid;grid-template-columns:160px 130px 28px 130px 1fr;gap:14px;align-items:start;padding:14px}}
.scan,.side{{text-align:center}}
.scan img,.side img{{width:100%;border-radius:8px;background:#0a0d12;border:1px solid var(--line);aspect-ratio:.72;object-fit:contain}}
.scan .crop{{margin-top:6px;aspect-ratio:auto;height:auto}}
img.noimg{{opacity:.25}}
.lbl{{font-size:10px;letter-spacing:1px;color:var(--mut);margin-bottom:5px;font-weight:700}}
.side.wrong .lbl{{color:var(--bad)}} .side.correct .lbl{{color:var(--good)}}
.meta{{margin-top:6px;font-size:12px;line-height:1.4}}
.meta b{{font-size:13px}}
.arrow{{align-self:center;font-size:22px;color:var(--mut)}}
.info{{font-size:12px}}
.badges{{display:flex;gap:6px;flex-wrap:wrap;margin-bottom:8px;align-items:center}}
.conf{{background:#1f6feb22;color:#79c0ff;border:1px solid #1f6feb55;border-radius:6px;padding:2px 7px;font-weight:700}}
.band{{border-radius:6px;padding:2px 7px;font-size:11px}}
.b-HOT{{background:#d1444c22;color:#ff7b72;border:1px solid #d1444c55}}
.b-WARM{{background:#d2992222;color:#e3b341;border:1px solid #d2992255}}
.src{{color:var(--mut);border:1px solid var(--line);border-radius:6px;padding:2px 7px;font-size:11px}}
.ebay{{background:#3b82f622;color:#79c0ff;border:1px solid #3b82f655;border-radius:6px;padding:2px 7px;text-decoration:none}}
.nolive{{color:var(--mut);font-size:11px}}
.act{{border-radius:6px;padding:2px 8px;font-size:11px;font-weight:700;text-decoration:none}}
.act-move{{background:#3b82f622;color:#79c0ff;border:1px solid #3b82f655}}
.act-new{{background:#a371f722;color:#d2a8ff;border:1px solid #a371f755}}
.act-rewrite{{background:#2ea04322;color:#5fd97a;border:1px solid #2ea04355}}
.act-session{{background:#8b949e22;color:#adbac7;border:1px solid #8b949e55}}
.act-review{{background:#d1444c22;color:#ff7b72;border:1px solid #d1444c55}}
.whathappens{{margin-top:8px;padding:8px 10px;background:#0b0e13;border:1px solid var(--line);border-radius:8px;font-size:12px;color:var(--mut);line-height:1.5}}
.wh-lbl{{color:var(--accent);font-weight:700;margin-right:4px}}
.whathappens b{{color:var(--txt)}}
.ctrls{{margin-top:8px;display:flex;gap:8px;align-items:center;flex-wrap:wrap}}
.btn{{border:1px solid var(--line);background:var(--panel);color:var(--txt);border-radius:8px;padding:6px 14px;cursor:pointer;font-size:13px;font-weight:600}}
.btn.approve{{background:#2ea04322;border-color:#2ea04366;color:#5fd97a}}
.btn.approve:hover{{background:#2ea04344}}
.btn.dismiss{{color:var(--mut)}}
.btn:disabled{{opacity:.5;cursor:default}}
.result{{font-size:12px}}
.result.ok{{color:var(--good)}} .result.err{{color:var(--bad)}}
.card.done{{opacity:.5}}
.offline-note{{background:#d2992222;border:1px solid #d2992255;color:#e3b341;border-radius:8px;padding:8px 12px;margin-top:10px;font-size:12px}}
.reason{{color:var(--mut)}}
.livetitle{{margin-top:6px;font-size:11px;color:var(--mut)}} .livetitle i{{color:#adbac7}}
.side.empty img{{display:none}}
.hidden{{display:none}}
@media(max-width:760px){{.row{{grid-template-columns:1fr 1fr;}}.arrow{{display:none}}.info{{grid-column:1/-1}}}}
</style></head><body>
<header>
  <h1>Modern-era match verification — corrections</h1>
  <div class="sub">Live eBay listings only — re-checked against the scan photo. Scan ↔ wrong card ↔ proposed correct card. The right badge shows what happens to the physical card:
    <span class="act act-rewrite">REWROTE LISTING</span> (whole listing was this mislabel) ·
    <span class="act act-move">MOVED → listing</span> (one misfiled copy moved to the correct listing) ·
    <span class="act act-new">NEW LISTING</span> (no correct listing existed) ·
    <span class="act act-review">MANUAL REVIEW</span> (couldn't auto-locate).</div>
  <div class="stats">
    <div class="stat good"><div class="n">{act_counts["REMAP_WHOLE_LISTING"]}</div><div class="l">Rewrote listing</div></div>
    <div class="stat acc"><div class="n">{act_counts["MOVE_EXISTING"]}</div><div class="l">Moved → correct listing</div></div>
    <div class="stat"><div class="n" style="color:#d2a8ff">{act_counts["NEW_LISTING"]}</div><div class="l">New listing (staged)</div></div>
    <div class="stat warn"><div class="n">{act_counts["REVIEW"]}</div><div class="l">Manual review</div></div>
    <div class="stat warn"><div class="n">{len(flags)}</div><div class="l">Flags (review)</div></div>
    <div class="stat"><div class="n" style="color:var(--mut)">{len(fixed_rows)}</div><div class="l">Already fixed on eBay (hidden)</div></div>
    <div class="stat warn"><div class="n">{len(photo_fixes)}</div><div class="l">Photo mislabels (new audit)</div></div>
  </div>
  <div class="offline-note">Approve buttons act on eBay live. They work only when you open this page from the running app at <b>http://localhost:8000/verify-review</b> (not the file://). Nothing is sent until you click Approve. {len(fixed_rows)} listing(s) you already corrected by hand were detected from their live eBay title and hidden.</div>
  <div class="controls">
    <input id="q" type="search" placeholder="filter by name / set…">
    <button class="tab on" data-tab="remap">Remaps ({len(remaps)})</button>
    <button class="tab" data-tab="photofix">📸 Photo mislabels ({len(photo_fixes)})</button>
    <button class="tab" data-tab="flag">Flags ({len(flags)})</button>
    <select id="actsel" class="tab"><option value="">All actions</option><option value="rewrite">Rewrote listing</option><option value="move">Moved</option><option value="new">New listing</option><option value="review">Manual review</option></select>
  </div>
</header>
<div class="chips">{pair_chips}</div>
<main>
  <div id="remap-sec"><div class="section-title">✅ Corrections applied — sessions + inventory updated, eBay staged (see badge per card)</div>{remap_cards}</div>
  <div id="photofix-sec" class="hidden"><div class="section-title">📸 Photo re-audit — listing photo disagrees with the label (identical-art twins the scan audit missed). Approve retitles the listing to match the photo.</div>{photofix_cards}</div>
  <div id="flag-sec" class="hidden"><div class="section-title">⚠️ Flagged for your review — match left as-is, vision's suggestion shown</div>{flag_cards}</div>
</main>
<script>
const q=document.getElementById('q'), tabs=[...document.querySelectorAll('.tab[data-tab]')];
const actsel=document.getElementById('actsel');
let mode='remap', liveOnly=false;
function apply(){{
  ['remap','photofix','flag'].forEach(s=>document.getElementById(s+'-sec').classList.toggle('hidden', mode!==s));
  const term=q.value.trim().toLowerCase();
  const act=actsel.value;
  const sec=mode+'-sec';
  document.querySelectorAll('#'+sec+' .card').forEach(c=>{{
    let ok=true;
    if(term && !c.dataset.text.includes(term)) ok=false;
    if(liveOnly && c.dataset.live!=='1') ok=false;
    if(act && c.dataset.act!==act) ok=false;
    c.classList.toggle('hidden', !ok);
  }});
}}
actsel.onchange=apply;
tabs.forEach(t=>t.onclick=()=>{{
  if(t.dataset.tab==='live'){{liveOnly=!liveOnly;t.classList.toggle('on',liveOnly);}}
  else{{mode=t.dataset.tab;tabs.forEach(x=>{{if(x.dataset.tab!=='live')x.classList.toggle('on',x.dataset.tab===mode)}});}}
  apply();
}});
q.oninput=apply; apply();

// --- per-card Approve / Dismiss (requires opening this page from the running app) ---
const API = location.origin && location.protocol.startsWith('http') ? '' : null;
async function post(url, body){{
  const r = await fetch(url, {{method:'POST', headers:{{'Content-Type':'application/json'}}, body:JSON.stringify(body)}});
  let j={{}}; try{{ j=await r.json(); }}catch(e){{}}
  if(!r.ok) throw new Error(j.detail || ('HTTP '+r.status));
  return j;
}}
function markDone(card, text, ok){{
  card.classList.add('done');
  const res=card.querySelector('.result'); if(res){{ res.textContent=text; res.className='result '+(ok?'ok':'err'); }}
  card.querySelectorAll('.btn').forEach(b=>b.disabled=true);
}}
document.addEventListener('click', async (e)=>{{
  const card=e.target.closest('.card'); if(!card) return;
  if(e.target.classList.contains('approve')){{
    const b=e.target, res=card.querySelector('.result');
    if(API===null){{ res.textContent='Open this page at the app URL (…/verify-review) to approve'; res.className='result err'; return; }}
    b.disabled=true; res.textContent='working…'; res.className='result';
    try{{ const j=await post('/verify-review/approve', {{key:b.dataset.key, item_id:b.dataset.item, action:b.dataset.action}});
      markDone(card, '✓ '+(j.detail||j.status), true);
    }}catch(err){{ b.disabled=false; res.textContent='✗ '+err.message; res.className='result err'; }}
  }} else if(e.target.classList.contains('dismiss')){{
    const res=card.querySelector('.result');
    if(API===null){{ markDone(card,'dismissed (local only)',true); return; }}
    try{{ await post('/verify-review/dismiss', {{key:e.target.dataset.key}}); markDone(card,'dismissed',true); }}
    catch(err){{ res.textContent='✗ '+err.message; res.className='result err'; }}
  }}
}});
// reflect already approved/dismissed on load
fetch('/verify-review/approved').then(r=>r.ok?r.json():null).then(d=>{{
  if(!d) return;
  Object.entries(d.approved||{{}}).forEach(([key,e])=>{{
    const card=document.querySelector('.card[data-card-key="'+(window.CSS&&CSS.escape?CSS.escape(key):key)+'"]');
    if(card) markDone(card, e.action==='dismissed'?'dismissed':('✓ '+(e.detail||'approved')), true);
  }});
}}).catch(()=>{{}});
</script>
</body></html>"""

    store.close()
    cards.close()
    tmp.unlink(missing_ok=True)
    out = common.OUT_DIR / "review.html"
    out.write_text(html)
    print(f"[review] wrote {out} ({out.stat().st_size // 1024} KB)")
    return out


if __name__ == "__main__":
    import argparse

    ap = argparse.ArgumentParser()
    ap.add_argument("--limit-flags", type=int, help="cap flag cards rendered (smaller file)")
    args = ap.parse_args()
    build(limit_flags=args.limit_flags)
