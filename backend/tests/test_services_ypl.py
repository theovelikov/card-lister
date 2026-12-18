"""YPL wire-format tests.

The two hardware vectors below are the only parts of this protocol confirmed
against a real Y813BT; everything else is checked for internal consistency.
"""

from __future__ import annotations

import struct
import zlib

import pytest

from app.services import ypl

# Captured from a live Y813BT. The request is what we sent; the reply is what
# the printer answered, CRC and all. If a change breaks either of these, the
# framing or the CRC is wrong and no label will ever print.
HARDWARE_REQUEST = bytes.fromhex("1A010500050B0100002D54735CA1")
HARDWARE_REPLY = bytes.fromhex("1A010900050B020400010100028C2D6F83A1")


def test_status_request_matches_hardware_capture():
    assert ypl.build_frame(ypl.CMD_PRINTER_STATUS) == HARDWARE_REQUEST


def test_printer_reply_validates():
    frame = ypl.parse_frame(HARDWARE_REPLY)
    assert frame.command == ypl.CMD_PRINTER_STATUS
    assert frame.io == ypl.IO_RESPONSE
    status, content = ypl.parse_response_envelope(frame.payload)
    assert status == 1
    assert len(content) == 1


def test_crc_rejects_a_flipped_bit():
    corrupted = bytearray(HARDWARE_REPLY)
    corrupted[6] ^= 0x01
    with pytest.raises(ypl.YplError, match="CRC"):
        ypl.parse_frame(bytes(corrupted))


def test_frame_round_trips():
    payload = bytes(range(40))
    frame = ypl.build_frame(ypl.CMD_DENSITY, payload, io=ypl.IO_SETTING, version=ypl.VERSION_2)
    parsed = ypl.parse_frame(frame)
    assert (parsed.command, parsed.io, parsed.version, parsed.payload) == (
        ypl.CMD_DENSITY,
        ypl.IO_SETTING,
        ypl.VERSION_2,
        payload,
    )


def test_frame_rejects_a_missing_terminator():
    frame = bytearray(ypl.build_frame(ypl.CMD_START_PRINT))
    frame[-1] = 0x00
    with pytest.raises(ypl.YplError, match="terminator"):
        ypl.parse_frame(bytes(frame))


def test_raster_inverts_pillow_polarity():
    # Pillow mode 1: a set bit is white. YPL: a set bit is a black dot.
    packed = ypl.pack_raster(b"\xff", 8, 1)
    assert packed == b"\x00"
    packed = ypl.pack_raster(b"\x00", 8, 1)
    assert packed == b"\xff"


def test_raster_clears_row_padding():
    # 12 dots per row -> 2 bytes, 4 padding bits. An all-white Pillow row is
    # 0xFF 0xF0 (padding left clear); naive inversion would set those padding
    # bits and print a black stripe. They must come back clear.
    packed = ypl.pack_raster(b"\xff\xf0", 12, 1)
    assert packed == b"\x00\x00"


def test_raster_rejects_a_size_mismatch():
    with pytest.raises(ypl.YplError, match="does not match"):
        ypl.pack_raster(b"\x00" * 10, 812, 1218)


def test_deflate_advertises_the_1kib_window():
    # The printer's inflate buffer is 1 KiB; a wider window would overrun it.
    stream = ypl.deflate_window10(b"\x00" * 4096)
    assert stream[0] == 0x28
    assert zlib.decompress(stream) == b"\x00" * 4096


def test_zlib_chunks_never_exceed_the_cap():
    page = b"\xff" * (102 * 1218)
    records = ypl.build_page_records(page, 812, 1218)
    chunks = [r for r in records if ypl.parse_frame(r.data).command == ypl.CMD_ZLIB_PRINT]
    assert chunks
    for record in chunks:
        payload = ypl.parse_frame(record.data).payload
        declared = struct.unpack("<H", payload[6:8])[0]
        assert declared <= ypl.ZLIB_CHUNK_BYTES
        assert declared == len(payload) - 8


def test_page_reassembles_to_the_original_raster():
    page = bytes((index * 7) & 0xFF for index in range(102 * 40))
    records = ypl.build_page_records(page, 812, 40)
    compressed = b""
    for record in records:
        frame = ypl.parse_frame(record.data)
        if frame.command != ypl.CMD_ZLIB_PRINT:
            continue
        assert frame.version == ypl.VERSION_2
        compressed += frame.payload[8:]
    assert zlib.decompress(compressed) == ypl.pack_raster(page, 812, 40)


def test_page_streams_rather_than_waiting():
    # Waiting on chunks the printer never acknowledges would hang the job.
    records = ypl.build_page_records(b"\xff" * (102 * 40), 812, 40)
    assert not any(record.await_response for record in records)


def test_control_commands_wait_for_their_response():
    assert all(record.await_response for record in ypl.build_job_open())


def test_end_print_does_not_wait():
    # Once a raster has landed the printer stops answering while it feeds, so
    # awaiting endPrint times out on exactly the runs that did the most work.
    assert not any(record.await_response for record in ypl.build_job_close())


def test_job_file_round_trips():
    records = ypl.build_job_open() + ypl.build_page_records(b"\xff" * (102 * 40), 812, 40)
    assert ypl.decode_job_file(ypl.encode_job_file(records)) == records


def test_job_file_rejects_an_overrunning_record():
    blob = bytes([0x00]) + struct.pack("<I", 99) + b"\x1a\x01"
    with pytest.raises(ypl.YplError, match="overruns"):
        ypl.decode_job_file(blob)


def test_geometry_is_whole_millimetres():
    # 812 dots at 203 dpi is exactly 4 inches.
    assert ypl.dots_to_mm(812) == 102
    records = ypl.build_page_records(b"\xff" * (102 * 40), 812, 40)
    canvas = next(r for r in records if ypl.parse_frame(r.data).command == ypl.CMD_CANVAS_WIDTH)
    assert struct.unpack("<H", ypl.parse_frame(canvas.data).payload)[0] == 102


def test_compression_rate_is_truncated_percent():
    assert ypl.compression_rate(1000, 55) == 5
    assert ypl.compression_rate(0, 0) == 0
