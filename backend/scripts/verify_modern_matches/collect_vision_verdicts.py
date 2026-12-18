#!/usr/bin/env python3
"""Harvest vision verdicts from workflow agent transcripts.

The vision fleet runs as background Workflow agents; each agent's final
StructuredOutput (a ``{"verdicts": [...]}`` object) is persisted in its
``agent-*.jsonl`` transcript. Reading those directly is more robust than relying
on the workflow's returned-result payload (which can be large/truncated for big
runs). Dedups by packet key (last write wins) into ``vision_verdicts.jsonl``.

Usage:
    python -m scripts.verify_modern_matches.collect_vision_verdicts <transcript_dir> [<dir2> ...]
    # transcript_dir = .../subagents/workflows/wf_xxxx/
"""

from __future__ import annotations

import glob
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

from scripts.verify_modern_matches import common


def _find_verdict_lists(obj) -> list[list]:
    """Recursively collect every {"verdicts": [...]} list found in a JSON object."""
    found: list[list] = []

    def walk(x):
        if isinstance(x, dict):
            v = x.get("verdicts")
            if isinstance(v, list) and v and isinstance(v[0], dict) and "key" in v[0]:
                found.append(v)
            for val in x.values():
                walk(val)
        elif isinstance(x, list):
            for val in x:
                walk(val)

    walk(obj)
    return found


def harvest(transcript_dirs: list[str]) -> dict[str, dict]:
    verdicts: dict[str, dict] = {}
    n_files = 0
    for d in transcript_dirs:
        for f in glob.glob(str(Path(d) / "agent-*.jsonl")):
            n_files += 1
            with open(f) as fh:
                for line in fh:
                    line = line.strip()
                    if not line or "verdicts" not in line:
                        continue
                    try:
                        obj = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    for vlist in _find_verdict_lists(obj):
                        for v in vlist:
                            if v.get("key"):
                                verdicts[v["key"]] = v  # last wins
    print(f"[harvest] scanned {n_files} agent transcript(s) -> {len(verdicts)} unique verdict(s)")
    return verdicts


def main() -> None:
    if len(sys.argv) < 2:
        print(__doc__)
        sys.exit(1)
    dirs = sys.argv[1:]
    verdicts = harvest(dirs)
    common.ensure_out_dir()
    out = common.OUT_DIR / "vision_verdicts.jsonl"
    # Merge with any existing verdicts (append-only across chunks).
    existing: dict[str, dict] = {}
    if out.exists():
        with open(out) as fh:
            for line in fh:
                line = line.strip()
                if line:
                    v = json.loads(line)
                    if v.get("key"):
                        existing[v["key"]] = v
    existing.update(verdicts)
    with open(out, "w") as fh:
        for v in existing.values():
            fh.write(json.dumps(v) + "\n")
    mism = sum(1 for v in existing.values() if v.get("set_mismatch"))
    nh = sum(1 for v in existing.values() if v.get("needs_human"))
    print(f"[done] {len(existing)} total verdict(s) -> {out}  ({mism} set_mismatch, {nh} needs_human)")


if __name__ == "__main__":
    main()
