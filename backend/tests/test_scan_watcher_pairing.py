"""Tests for front/back pairing when the scanner drops a frame.

Pairing on position alone assumes a perfect front-back alternation, and one
missing capture breaks that assumption for every card after it: a single lost
frame in a 211-card run left its last 67 cards identified off their backs.

These drive ``_pair_files`` against a stubbed detector, so no images are needed
— what is being tested is the realignment, not the detection.
"""

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from app.services.scan_watcher import ScanWatcher


def _files(*names: str) -> list[Path]:
    return [Path(f"/scans/{n}.png") for n in names]


@pytest.fixture
def pair():
    """``_pair_files`` bound to a watcher whose backs are the files named 'b*'."""

    def run(files: list[Path], mode: str = "front-back") -> list[tuple[Path, Path | None]]:
        watcher = SimpleNamespace(_mode=mode, _unpaired_fronts={})
        with patch(
            "app.services.scan_watcher.is_card_back_file",
            side_effect=lambda p: p.name.startswith("b"),
        ):
            pairs = ScanWatcher._pair_files(watcher, files, "Box1")
        return pairs, watcher._unpaired_fronts

    return run


class TestCleanRun:
    def test_alternating_files_pair_up(self, pair):
        pairs, held = pair(_files("f1", "b1", "f2", "b2", "f3", "b3"))
        assert pairs == [
            (Path("/scans/f1.png"), Path("/scans/b1.png")),
            (Path("/scans/f2.png"), Path("/scans/b2.png")),
            (Path("/scans/f3.png"), Path("/scans/b3.png")),
        ]
        assert held == {}


class TestResync:
    def test_a_lost_back_costs_only_its_own_card(self, pair):
        """The MTG2-18 case: a front turns up where a back was expected."""
        # f2's back was never written, so f3 sits in the back slot.
        pairs, _ = pair(_files("f1", "b1", "f2", "f3", "b3", "f4", "b4"))
        assert pairs == [
            (Path("/scans/f1.png"), Path("/scans/b1.png")),
            (Path("/scans/f2.png"), None),  # the card that lost its back
            (Path("/scans/f3.png"), Path("/scans/b3.png")),  # realigned
            (Path("/scans/f4.png"), Path("/scans/b4.png")),
        ]

    def test_an_unrecognised_back_does_not_trigger_a_resync(self, pair):
        """A detector miss must cost nothing.

        "Not a back" is the absence of evidence — a sleeved card or a back style
        with no template reads the same as a front. If that alone realigned the
        run, one miss would cost a good card its back scan and shift everything
        after it. Here nothing is detectable at all, and the pairing is
        untouched.
        """
        files = [Path(f"/scans/x{n}.png") for n in range(1, 7)]
        pairs, _ = pair(files)  # 'x*' names, so the stub calls none of them backs
        assert pairs == [(files[0], files[1]), (files[2], files[3]), (files[4], files[5])]

    def test_a_lost_front_costs_only_its_own_card(self, pair):
        # f2's front was never written, so its back leads the next slot.
        pairs, _ = pair(_files("f1", "b1", "b2", "f3", "b3", "f4", "b4"))
        assert pairs == [
            (Path("/scans/f1.png"), Path("/scans/b1.png")),
            (Path("/scans/b2.png"), None),  # the orphaned back, kept not dropped
            (Path("/scans/f3.png"), Path("/scans/b3.png")),  # realigned
            (Path("/scans/f4.png"), Path("/scans/b4.png")),
        ]

    def test_nothing_is_ever_discarded(self, pair):
        """Every input file appears in the output, paired or alone.

        This is what keeps a detector false positive cheap: the worst it can do
        is give one card an odd pairing the user can see and fix, never make a
        scan disappear.
        """
        files = _files("f1", "b1", "b2", "f3", "f4", "b4", "f5")
        pairs, held = pair(files)
        seen = [p for front, back in pairs for p in (front, back) if p is not None]
        assert sorted(seen + list(held.values())) == sorted(files)

    def test_a_run_of_backs_does_not_swallow_the_next_front(self, pair):
        pairs, _ = pair(_files("b1", "b2", "f3", "b3"))
        assert pairs == [
            (Path("/scans/b1.png"), None),
            (Path("/scans/b2.png"), None),
            (Path("/scans/f3.png"), Path("/scans/b3.png")),
        ]
