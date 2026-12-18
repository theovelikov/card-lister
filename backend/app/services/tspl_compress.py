"""TSPL compressed graphics (``BITMAP`` mode 3) for the Y813BT.

The Y813BT is a TSPL device — the vendor's own device templates declare
``DeviceISA = TSPL`` for it, and its firmware rejects the YPL command set
outright (see :mod:`app.services.ypl`). So the way to stop sending 124 KB per
label is not a different protocol, it is TSPL's own compressed graphics mode.

``BITMAP x,y,widthBytes,height,3,deflatedLength,<blob>`` carries the raster
deflated rather than raw. A shipping label is ~94% white and deflates ~18x, so a
4x6 label goes from ~124 KB to ~7 KB, which at BLE's ~7.4 KB/s is the difference
between seventeen seconds and one.

Mode 3 differs from the uncompressed path in two ways that are easy to get
wrong and produce a plausible-looking but wrong label:

1. **Polarity is inverted.** The uncompressed path sets a bit for white; mode 3
   sets a bit for a black dot.
2. **The bytes are substituted** through a fixed 256-entry table before being
   deflated. The table is an arbitrary bijection with no generating rule; it is
   a fixed-point-free involution, so the firmware uses the same table to undo it
   after inflating.

Source: the vendor's Chrome extension (``printerLib.js`` for the table and
``printImageF``; ``index.js`` for the command layout). The encoder here was
diffed byte-for-byte against the vendor's own ``printImageF`` output.
"""

from __future__ import annotations

import zlib

# From `const _tspl_bitmap_zlib_table` in the vendor's printerLib.js. Do not
# confuse it with the A80 table declared immediately after it in the same file.
_TABLE_HEX = (
    "dd5bf2bd0e26428df6f7bbd76cea048b11102b8cba8a646e7ec055ec714190be"
    "2a25c4cdb92105e49ae3201235a64fa353ed3f65672c857a46aebfc7d17fef32"
    "9b1d06b4dc5438a7d5a0cc7dbc9c872ee6d4f930451adbfe9863ff016fb8e8e2"
    "8670da591633c634f173e5800cfd175c611cb76978b695a574d037f8f34b183d"
    "6bfbadb28f36604e97a9150f130793841ee1e08eee76cf8858b528404daaaba8"
    "49afb32fd9772d479f899d9ee98239a1d2de83a2439975725d24140a4c031f3a"
    "19c3fcc122ce663bcadfc8d34a23c596793cb0cb5148e70bfaa462564400b1c9"
    "92915f29276a50d65eac0df51b31943ef468027cf0eb08097b52d881c26d575a"
)
SUBSTITUTION_TABLE = bytes.fromhex(_TABLE_HEX)

# A mis-transcribed table would still deflate and still print — just garbage —
# so the structural properties are asserted at import rather than trusted.
assert len(SUBSTITUTION_TABLE) == 256, "substitution table must have 256 entries"
assert len(set(SUBSTITUTION_TABLE)) == 256, "substitution table must be a bijection"
assert all(SUBSTITUTION_TABLE[SUBSTITUTION_TABLE[i]] == i for i in range(256)), (
    "substitution table must be an involution"
)
assert not any(SUBSTITUTION_TABLE[i] == i for i in range(256)), "substitution table has a fixed point"

_INVERT = bytes.maketrans(bytes(range(256)), bytes(b ^ 0xFF for b in range(256)))
_SUBSTITUTE = bytes.maketrans(bytes(range(256)), SUBSTITUTION_TABLE)


class TsplCompressError(ValueError):
    """The raster did not match the geometry it was described with."""


def encode_mode3_bitmap(raster: bytes, width_dots: int, height_dots: int, *, x: int = 0, y: int = 0) -> bytes:
    """Build one compressed ``BITMAP`` command.

    ``raster`` is packed 1bpp MSB-first in the *uncompressed* path's polarity —
    a set bit is white, a clear bit is a printed dot, row padding left white.
    This function performs the inversion mode 3 wants.

    The returned command is not newline-terminated: the length field delimits
    the blob, and the next command follows immediately. Appending a ``\\r\\n``
    here would be read as raster data.
    """
    stride = (width_dots + 7) // 8
    expected = stride * height_dots
    if len(raster) != expected:
        raise TsplCompressError(f"raster is {len(raster)} bytes, expected {expected} for {width_dots}x{height_dots}")

    # Invert to mode 3's polarity, then substitute. Inverting first also leaves
    # the row padding (white, bits set) correct in the inverted domain.
    blob = zlib.compress(raster.translate(_INVERT).translate(_SUBSTITUTE))
    header = f"BITMAP {x},{y},{stride},{height_dots},3,{len(blob)},".encode("ascii")
    return header + blob


def build_calibration_job(*, width_mm: float, height_mm: float) -> bytes:
    """A media-calibration job: make the printer measure the loaded stock.

    ``SET GAP ON`` only tells the firmware to *look* for a die-cut gap; it uses
    stored sensor thresholds to decide what counts as one. On stock it has never
    measured, a marginal gap reading makes the seek occasionally overshoot to the
    next gap, which both misregisters that label and stretches the feed past the
    bridge's inter-label window. ``GAPDETECT`` feeds a few labels, measures the
    real label and gap lengths, and persists the result across power cycles, so
    this is a one-time cost of two or three blank labels.

    ``HOME`` afterwards parks the media at the top of the next label so the run
    does not start mid-label.
    """
    return b"".join(
        [
            f"SIZE {width_mm:g} mm,{height_mm:g} mm\r\n".encode(),
            b"SET GAP ON\r\n",
            b"GAPDETECT\r\n",
            b"HOME\r\n",
        ]
    )


def build_page(
    raster: bytes,
    width_dots: int,
    height_dots: int,
    *,
    width_mm: float,
    height_mm: float,
    density: int = 8,
    speed: int = 4,
    direction: int = 0,
) -> bytes:
    """One label: the vendor's preamble, a compressed BITMAP, and PRINT.

    The preamble mirrors what the vendor's own driver sends for this printer.
    Notably it uses ``SET GAP ON`` and issues neither ``REFERENCE`` nor a
    ``GAP`` measurement, and ``SIZE`` is in millimetres rather than dots.
    """
    return b"".join(
        [
            f"SIZE {width_mm:g} mm,{height_mm:g} mm\r\n".encode(),
            f"DIRECTION {direction},0\r\n".encode(),
            b"SET GAP ON\r\n",
            f"SPEED {speed}\r\n".encode(),
            f"DENSITY {density}\r\n".encode(),
            b"CLS\r\n",
            encode_mode3_bitmap(raster, width_dots, height_dots),
            # Directly abutting the blob, exactly as the vendor concatenates it.
            b"PRINT 1\r\n",
        ]
    )
