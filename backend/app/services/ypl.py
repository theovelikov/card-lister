"""YPL: a binary label protocol used by FlashLabel Pro, and its job builder.

NOT FOR THE Y813BT. Keep this module, but do not put it in that printer's print
path — see below.

The implementation is correct and corroborated by vendor source: the opcodes
here match the decompiled `easy_printer/isa/ypl/ypl.dart` function names
one-for-one, and the unusual CRC-32 initial register 0xCA896ADE appears
literally in `ypl_crc_util.dart`. The framing and CRC are additionally confirmed
against real hardware — the Y813BT answers a printerStatus request built here
with a frame whose own CRC validates under :func:`ypl_crc32`.

What it cannot do is print on a Y813BT. The vendor's own device templates
(`printer_info_template_Y813BT.dart`, `..._Y813BT_KNAON.dart`) declare
``DeviceISA = TSPL``; only the FlashToy U8 template declares YPL. That printer
never implemented these commands, which is exactly why it rejects every opcode
>= 0x36 outright.

Beware the trap that cost a night here: the Y813BT's firmware blind-ACKs
(status=1) *every* command byte <= 0x35, meaningful or not, and returns the same
content byte 0x02 for all of them. A success reply proves only that the framing
parsed. It is not evidence that a command exists, and it is certainly not
evidence that anything printed — only physical output is.

Kept for a future U8-class device. Y813BT labels go out over TSPL; see
:mod:`app.services.label_printer`.

Protocol recovery credit: https://github.com/Souukou/OpenBluetoothPrinter
(Apache-2.0), whose README correctly scopes it to the FlashToy U8.
"""

from __future__ import annotations

import struct
import zlib
from dataclasses import dataclass

START = 0x1A
END = 0xA1
GROUP = 0x05

# Protocol version rides in the frame header. The raster commands are v2; the
# control commands the recovered client sends are all v1.
VERSION_1 = 0x01
VERSION_2 = 0x02

IO_REQUEST = 0x01
IO_RESPONSE = 0x02
IO_REPORT = 0x03
IO_SETTING = 0x04

CMD_PRINTER_STATUS = 0x0B
CMD_DENSITY = 0x11
CMD_START_PRINT = 0x19
CMD_END_PRINT = 0x1A
CMD_ZLIB_PRINT = 0x1B
CMD_PAPER_TYPE = 0x20
CMD_PAPER_LOCATE = 0x21
CMD_FIRST_TASK_PAPER_WITHDRAWAL = 0x36
CMD_END_TASK_FORMFEED = 0x37
CMD_PRINT_WIDTH = 0x38
CMD_COMPRESSION_RATE = 0x39
CMD_X_REFERENCE = 0x40
CMD_CANVAS_WIDTH = 0x41

PAPER_TYPE_LABEL = 0
PAPER_TYPE_BLACK_MARK = 1
PAPER_TYPE_CONTINUOUS = 2

# Status content is a bitfield. Note the printer's TSPL status byte reported 0
# in the same session where the YPL byte reported 0x02, so these names come from
# the recovery and are NOT corroborated on this hardware — do not surface them
# to users as fact without checking against the physical printer first.
STATUS_PRINTING = 0x01
STATUS_LID_OPEN = 0x02
STATUS_OUT_OF_PAPER = 0x04
STATUS_UNDER_VOLTAGE = 0x08
STATUS_OVERHEAT = 0x10

# zlibPrint chunks are capped at 1 KiB of compressed bytes each.
ZLIB_CHUNK_BYTES = 0x400
# The app advertises a 1 KiB window (zlib header 0x28 0x15) rather than the
# usual 32 KiB. The printer's inflate buffer is presumably that small, so a
# stream compressed with a wider window would overrun it.
ZLIB_WINDOW_BITS = 10

DPI = 203
MM_PER_INCH = 25.4


class YplError(RuntimeError):
    """A malformed YPL frame, or a printer rejection."""


def ypl_crc32(body: bytes) -> int:
    """Reflected CRC-32 over a frame body.

    Standard polynomial and final xor, but the initial register is 0xCA896ADE
    rather than 0xFFFFFFFF. Confirmed: the printer's own replies validate.
    """
    crc = 0xCA896ADE
    for byte in body:
        crc ^= byte
        for _ in range(8):
            crc = (crc >> 1) ^ (0xEDB88320 if crc & 1 else 0)
    return (crc ^ 0xFFFFFFFF) & 0xFFFFFFFF


def build_frame(command: int, payload: bytes = b"", *, io: int = IO_REQUEST, version: int = VERSION_1) -> bytes:
    """Frame one command: 0x1A | version | bodyLen | body | crc32 | 0xA1."""
    if len(payload) > 0xFFFF - 5:
        raise YplError("YPL payload is too large for one frame.")
    body = bytes([GROUP, command, io]) + struct.pack("<H", len(payload)) + payload
    return (
        bytes([START, version])
        + struct.pack("<H", len(body))
        + body
        + struct.pack("<I", ypl_crc32(body))
        + bytes([END])
    )


@dataclass(frozen=True)
class YplFrame:
    version: int
    command: int
    io: int
    payload: bytes


def parse_frame(data: bytes) -> YplFrame:
    """Parse one complete frame, validating length, CRC and terminator."""
    if len(data) < 10 or data[0] != START:
        raise YplError("Not a YPL frame.")
    body_len = struct.unpack("<H", data[2:4])[0]
    total = body_len + 9
    if len(data) < total:
        raise YplError("Truncated YPL frame.")
    body = data[4 : 4 + body_len]
    if data[total - 1] != END:
        raise YplError("YPL frame is missing its terminator.")
    expected = struct.unpack("<I", data[4 + body_len : 8 + body_len])[0]
    if ypl_crc32(body) != expected:
        raise YplError("YPL frame CRC mismatch.")
    payload_len = struct.unpack("<H", body[3:5])[0]
    if payload_len != body_len - 5:
        raise YplError("YPL payload length disagrees with its body length.")
    return YplFrame(version=data[1], command=body[1], io=body[2], payload=body[5 : 5 + payload_len])


def parse_response_envelope(payload: bytes) -> tuple[int, bytes]:
    """Responses nest ``status | contentLen | content`` inside the payload."""
    if len(payload) < 3:
        raise YplError("Malformed YPL response envelope.")
    content_len = struct.unpack("<H", payload[1:3])[0]
    if content_len != len(payload) - 3:
        raise YplError("YPL response content length does not match its envelope.")
    return payload[0], payload[3 : 3 + content_len]


def pack_raster(page_bytes: bytes, width_dots: int, height_dots: int) -> bytes:
    """Convert a PIL mode-1 raster to YPL's convention.

    Pillow packs mode 1 with a *set* bit meaning white; YPL wants a set bit to
    mean a heated (black) dot, so every byte is inverted. Inverting also flips
    the row's padding bits, which Pillow leaves clear — left alone they would
    become black and print a solid stripe down the edge of every label.
    """
    row_bytes = (width_dots + 7) // 8
    if len(page_bytes) != row_bytes * height_dots:
        raise YplError("Raster size does not match the given dimensions.")
    pad_bits = width_dots % 8
    keep_mask = ((0xFF << (8 - pad_bits)) & 0xFF) if pad_bits else 0xFF
    out = bytearray(len(page_bytes))
    for index, byte in enumerate(page_bytes):
        out[index] = (~byte) & 0xFF
    for row in range(height_dots):
        last = ((row + 1) * row_bytes) - 1
        out[last] &= keep_mask
    return bytes(out)


def deflate_window10(raw: bytes) -> bytes:
    """zlib-wrapped deflate with the 1 KiB window the printer expects."""
    compressor = zlib.compressobj(9, zlib.DEFLATED, ZLIB_WINDOW_BITS)
    return compressor.compress(raw) + compressor.flush()


def compression_rate(raw_len: int, encoded_len: int) -> int:
    """The percentage byte the printer is told to expect, truncated, capped."""
    if raw_len == 0:
        return 0
    return min(255, int(encoded_len / raw_len * 100))


def dots_to_mm(dots: int) -> int:
    """Geometry commands take whole millimetres."""
    return round(dots / DPI * MM_PER_INCH)


# One record of a job file: bytes to write, and whether to wait for the
# printer's response before moving on.
@dataclass(frozen=True)
class Record:
    data: bytes
    await_response: bool


AWAIT = True
STREAM = False


def _request(command: int, payload: bytes = b"") -> Record:
    return Record(build_frame(command, payload, io=IO_REQUEST, version=VERSION_1), AWAIT)


def _setting(command: int, payload: bytes = b"") -> Record:
    # Settings are written without waiting, matching the recovered client.
    return Record(build_frame(command, payload, io=IO_SETTING, version=VERSION_1), STREAM)


def build_page_records(
    page_bytes: bytes,
    width_dots: int,
    height_dots: int,
    *,
    canvas_width_mm: int | None = None,
    print_width_mm: int | None = None,
    x_reference_mm: int = 0,
) -> list[Record]:
    """Geometry, compression rate, the zlib chunk stream, then paper locate."""
    raster = pack_raster(page_bytes, width_dots, height_dots)
    compressed = deflate_window10(raster)
    width_mm = dots_to_mm(width_dots)
    canvas_mm = canvas_width_mm if canvas_width_mm is not None else width_mm
    print_mm = print_width_mm if print_width_mm is not None else width_mm

    records = [
        _setting(CMD_CANVAS_WIDTH, struct.pack("<H", canvas_mm)),
        _setting(CMD_PRINT_WIDTH, struct.pack("<H", print_mm)),
        _setting(CMD_X_REFERENCE, struct.pack("<H", x_reference_mm)),
        _setting(CMD_COMPRESSION_RATE, bytes([compression_rate(len(raster), len(compressed))])),
    ]
    for offset in range(0, len(compressed), ZLIB_CHUNK_BYTES):
        chunk = compressed[offset : offset + ZLIB_CHUNK_BYTES]
        payload = (
            bytes([0x01])
            + struct.pack("<H", width_dots)
            + bytes([0x00, 0x00, 0x01])
            + struct.pack("<H", len(chunk))
            + chunk
        )
        # Chunks are streamed; the printer acknowledges none of them.
        records.append(Record(build_frame(CMD_ZLIB_PRINT, payload, io=IO_REQUEST, version=VERSION_2), STREAM))
    # Paper locate is deliberately not awaited: the printer goes quiet while it
    # physically feeds the label and answers late or not at all.
    records.append(Record(build_frame(CMD_PAPER_LOCATE, io=IO_REQUEST, version=VERSION_1), STREAM))
    return records


def encode_dymo_row(row: bytes, width_dots: int) -> bytes:
    """DYMO-style bit-run encoding for one scanline.

    Each output byte is ``(bit << 7) | (runLength - 1)``, so a run is at most
    128 dots. On a shipping label most rows are one long white run, which is why
    this beats sending the row raw even though it is far weaker than deflate.
    """
    if width_dots < 1 or width_dots > len(row) * 8:
        raise YplError("Invalid scanline width.")
    output = bytearray()
    current = 0 if (row[0] & 0x80) == 0 else 1
    run_length = 1
    for x in range(1, width_dots):
        bit = (row[x >> 3] >> (7 - (x & 7))) & 1
        if bit == current and run_length < 128:
            run_length += 1
            continue
        output.append((current << 7) | (run_length - 1))
        current = bit
        run_length = 1
    output.append((current << 7) | (run_length - 1))
    return bytes(output)


def build_page_records_v1(
    page_bytes: bytes,
    width_dots: int,
    height_dots: int,
    *,
    canvas_width_mm: int | None = None,
    print_width_mm: int | None = None,
    x_reference_mm: int = 0,
) -> list[Record]:
    """The v1 raster path: per-scanline RLE, written as bare bytes.

    Unlike v2's zlibPrint, the scanlines are NOT wrapped in YPL frames — they
    are appended raw after the compression-rate frame. Each line is prefixed
    0x18 when its RLE encoding is shorter than the raw row, else 0x16 and the
    raw row. This is the path the recovery project actually validated on
    hardware; v2 was implemented but never run.
    """
    raster = pack_raster(page_bytes, width_dots, height_dots)
    row_bytes = (width_dots + 7) // 8
    width_mm = dots_to_mm(width_dots)
    canvas_mm = canvas_width_mm if canvas_width_mm is not None else width_mm
    print_mm = print_width_mm if print_width_mm is not None else width_mm

    lines = bytearray()
    encoded_len = 0
    for row_index in range(height_dots):
        row = raster[row_index * row_bytes : (row_index + 1) * row_bytes]
        encoded = encode_dymo_row(row, width_dots)
        use_rle = len(encoded) < len(row)
        data = encoded if use_rle else row
        lines += bytes([0x18 if use_rle else 0x16]) + data
        # The rate the printer is told excludes the per-line marker byte.
        encoded_len += len(data)

    return [
        _setting(CMD_CANVAS_WIDTH, struct.pack("<H", canvas_mm)),
        _setting(CMD_PRINT_WIDTH, struct.pack("<H", print_mm)),
        _setting(CMD_X_REFERENCE, struct.pack("<H", x_reference_mm)),
        _setting(CMD_COMPRESSION_RATE, bytes([compression_rate(len(raster), encoded_len)])),
        Record(bytes(lines), STREAM),
        Record(build_frame(CMD_PAPER_LOCATE, io=IO_REQUEST, version=VERSION_1), STREAM),
    ]


def build_job_open(
    *,
    paper_type: int = PAPER_TYPE_LABEL,
    density: int = 8,
    paper_withdrawal: bool = False,
) -> list[Record]:
    """Open the print lifecycle.

    ``paper_withdrawal`` sends firstTaskPaperWithdrawal (0x36), which the
    recovered client always issues. The Y813BT rejects it outright with status
    3, so it is off by default here — that printer has no withdrawal mechanism
    to drive. Kept as a flag because it is part of the documented sequence and
    other hardware in this family may need it.
    """
    records = [
        _request(CMD_PRINTER_STATUS),
        _request(CMD_PAPER_TYPE, bytes([paper_type])),
        _request(CMD_DENSITY, bytes([density & 0xFF])),
        _request(CMD_PRINTER_STATUS),
        _request(CMD_START_PRINT),
    ]
    if paper_withdrawal:
        records.append(_request(CMD_FIRST_TASK_PAPER_WITHDRAWAL))
    return records


def build_job_close(*, formfeed: bool = False) -> list[Record]:
    """Close the print lifecycle.

    ``formfeed`` sends endTaskFormfeed (0x37). Like firstTaskPaperWithdrawal it
    is rejected with status 3 on the Y813BT: gap-label stock is positioned by
    paperLocate, so there is no trailing feed to perform.
    """
    records = [_request(CMD_END_TASK_FORMFEED)] if formfeed else []
    # endPrint is not awaited: once a raster has landed the printer stops
    # answering while it feeds the label, so waiting on it times out on exactly
    # the runs that worked. paperLocate is left unawaited for the same reason.
    return [*records, Record(build_frame(CMD_END_PRINT, io=IO_REQUEST, version=VERSION_1), STREAM)]


def encode_job_file(records: list[Record]) -> bytes:
    """Serialize records for the bridge: [flags u8][len u32 LE][bytes]."""
    out = bytearray()
    for record in records:
        out += bytes([0x01 if record.await_response else 0x00])
        out += struct.pack("<I", len(record.data))
        out += record.data
    return bytes(out)


def decode_job_file(blob: bytes) -> list[Record]:
    """Inverse of :func:`encode_job_file`; used by the tests."""
    records: list[Record] = []
    offset = 0
    while offset < len(blob):
        if offset + 5 > len(blob):
            raise YplError("Truncated job record header.")
        flags = blob[offset]
        length = struct.unpack("<I", blob[offset + 1 : offset + 5])[0]
        offset += 5
        if offset + length > len(blob):
            raise YplError("Job record overruns the file.")
        records.append(Record(blob[offset : offset + length], bool(flags & 0x01)))
        offset += length
    return records
