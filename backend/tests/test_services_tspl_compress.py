"""TSPL compressed-BITMAP (mode 3) encoding tests."""

from __future__ import annotations

import re
import zlib

import pytest

from app.services import tspl_compress as tc


def test_table_is_a_fixed_point_free_involution():
    table = tc.SUBSTITUTION_TABLE
    assert len(table) == 256
    assert len(set(table)) == 256
    assert all(table[table[i]] == i for i in range(256))
    assert not any(table[i] == i for i in range(256))


def test_table_spot_values_match_the_vendor():
    # Guards against a silent mis-transcription that would still deflate fine.
    assert tc.SUBSTITUTION_TABLE[0] == 0xDD
    assert tc.SUBSTITUTION_TABLE[1] == 0x5B
    assert tc.SUBSTITUTION_TABLE[255] == 0x5A


def test_calibration_job_measures_the_media_and_parks_it():
    job = tc.build_calibration_job(width_mm=101.6, height_mm=152.4)
    assert job == (b"SIZE 101.6 mm,152.4 mm\r\nSET GAP ON\r\nGAPDETECT\r\nHOME\r\n")
    # Calibration must never carry a raster; it is the printer measuring, not
    # printing, and a stray image would waste real label stock.
    assert b"BITMAP" not in job
    assert b"PRINT" not in job


def test_header_uses_bytes_per_row_and_decimal_ascii_length():
    raster = b"\xff" * (102 * 4)
    command = tc.encode_mode3_bitmap(raster, 812, 4)
    header = command[: command.index(b",", command.index(b",3,") + 3) + 1]
    match = re.fullmatch(rb"BITMAP 0,0,(\d+),(\d+),3,(\d+),", header)
    assert match, header
    stride, height, length = (int(g) for g in match.groups())
    # Standard TSPL width is bytes per row, not dots.
    assert stride == 102
    assert height == 4
    assert length == len(command) - len(header)


def test_payload_round_trips_through_inversion_and_substitution():
    raster = bytes((i * 31) & 0xFF for i in range(102 * 6))
    command = tc.encode_mode3_bitmap(raster, 812, 6)
    blob = command[command.index(b",3,") :]
    blob = blob[blob.index(b",", 3) + 1 :]
    recovered = zlib.decompress(blob)
    # The table is an involution, so applying it again undoes it.
    undone = bytes(tc.SUBSTITUTION_TABLE[b] for b in recovered)
    assert bytes(b ^ 0xFF for b in undone) == raster


def test_raster_size_is_validated():
    with pytest.raises(tc.TsplCompressError, match="expected"):
        tc.encode_mode3_bitmap(b"\x00" * 10, 812, 1218)


def test_page_puts_print_directly_after_the_blob():
    raster = b"\xff" * (102 * 8)
    page = tc.build_page(raster, 812, 8, width_mm=101.6, height_mm=152.4)
    assert page.endswith(b"PRINT 1\r\n")
    assert b"SET GAP ON\r\n" in page
    assert b"CLS\r\n" in page
    assert b"SIZE 101.6 mm,152.4 mm\r\n" in page
    # The vendor sends no REFERENCE and no GAP measurement on this path.
    assert b"REFERENCE" not in page
    assert b"\r\nGAP " not in page


def test_a_real_sized_label_compresses_far_below_the_raw_raster():
    # Mostly white, like a shipping label.
    raster = b"\xff" * (102 * 1218)
    command = tc.encode_mode3_bitmap(raster, 812, 1218)
    assert len(command) < len(raster) // 10
