"""Modern-era card match verification: re-check every modern session card's
match against its actual scan photo, fix wrong-set mislabels, and surface a
comprehensive error report.

Pipeline (each stage is a runnable module):
  1. ``tier1_flag``           — cheap deterministic suspect flagging from stored
                                OCR evidence + identical-art twin index. No agents.
  2. ``packet_builder``       — materialize a scan jpg + candidate catalog jpgs per
                                suspect so a vision agent can adjudicate it.
  3. (vision fleet, external) — agents read the packets, emit ``verdicts.jsonl``.
  4. ``apply_match_verdicts`` — apply REMAP/FLAG to sessions + inventory, regenerate
                                titles, stage (not send) eBay revisions, build report.

See ``scripts/fix_session_ascended_heroes_reprints.py`` — this generalizes its
me2pt5-only repair to all modern sets and replaces its OCR-text classifier with a
photo-evidence vision adjudicator.
"""
