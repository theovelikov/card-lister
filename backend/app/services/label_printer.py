from __future__ import annotations

import hashlib
import re
import shutil
import subprocess
import tempfile
from io import BytesIO
from pathlib import Path

from PIL import Image, ImageOps

from app.config import DATA_DIR
from app.services import tspl_compress

LABELS_DIR = DATA_DIR / "labels"
_TOOL_TIMEOUT_S = 30
_Y813_DPI = 203
_Y813_WIDTH_DOTS = 812
_Y813_HEIGHT_DOTS = 1218


class PrinterError(RuntimeError):
    pass


def is_pdf(data: bytes) -> bool:
    return data[:4] == b"%PDF"


def _render_y813_pages(pdf_bytes: bytes, first: int | None = None, last: int | None = None) -> list[Image.Image]:
    pdftoppm = shutil.which("pdftoppm")
    if not pdftoppm:
        raise PrinterError("pdftoppm is required to turn a label PDF into printer data.")

    with tempfile.TemporaryDirectory(prefix="pcl-y813-") as tmp_dir:
        work = Path(tmp_dir)
        pdf_path = work / "labels.pdf"
        prefix = work / "page"
        pdf_path.write_bytes(pdf_bytes)
        page_range = []
        if first is not None:
            page_range += ["-f", str(first)]
        if last is not None:
            page_range += ["-l", str(last)]
        try:
            rendered = subprocess.run(
                [pdftoppm, "-png", "-r", str(_Y813_DPI), *page_range, str(pdf_path), str(prefix)],
                capture_output=True,
                text=True,
                timeout=_TOOL_TIMEOUT_S,
            )
        except (subprocess.SubprocessError, OSError) as e:
            raise PrinterError(f"Could not rasterize the label PDF: {e}") from e
        if rendered.returncode != 0:
            msg = (rendered.stderr or rendered.stdout or "pdftoppm failed").strip()
            raise PrinterError(f"Could not rasterize the label PDF: {msg[-300:]}")

        paths = sorted(work.glob("page-*.png"), key=lambda path: int(path.stem.rsplit("-", 1)[1]))
        if not paths:
            raise PrinterError("The label PDF contained no printable pages.")

        pages: list[Image.Image] = []
        for path in paths:
            with Image.open(path) as source:
                pages.append(_fit_y813_page(source))
        return pages


def _fit_y813_page(source: Image.Image) -> Image.Image:
    gray = ImageOps.autocontrast(source.convert("L"))
    contained = ImageOps.contain(gray, (_Y813_WIDTH_DOTS, _Y813_HEIGHT_DOTS), method=Image.Resampling.LANCZOS)
    canvas = Image.new("L", (_Y813_WIDTH_DOTS, _Y813_HEIGHT_DOTS), 255)
    left = (_Y813_WIDTH_DOTS - contained.width) // 2
    top = (_Y813_HEIGHT_DOTS - contained.height) // 2
    canvas.paste(contained, (left, top))
    return canvas.convert("1")


def _open_label_image(image_bytes: bytes) -> Image.Image:
    try:
        with Image.open(BytesIO(image_bytes)) as source:
            source.load()
            if source.mode in ("RGBA", "LA", "P"):
                rgba = source.convert("RGBA")
                flat = Image.new("RGB", rgba.size, (255, 255, 255))
                flat.paste(rgba, mask=rgba.split()[3])
                return flat
            return source.convert("RGB")
    except OSError as e:
        raise PrinterError(f"Could not read that image: {e}") from e


def _tspl_raster(page: Image.Image) -> bytes:
    if page.mode != "1" or page.size != (_Y813_WIDTH_DOTS, _Y813_HEIGHT_DOTS):
        raise PrinterError("Internal error: Y813BT raster has the wrong format or dimensions.")
    raster = bytearray(page.tobytes())
    row_bytes = (_Y813_WIDTH_DOTS + 7) // 8
    pad_bits = _Y813_WIDTH_DOTS % 8
    pad_mask = (~(0xFF << (8 - pad_bits)) & 0xFF) if pad_bits else 0
    for row in range(_Y813_HEIGHT_DOTS):
        raster[((row + 1) * row_bytes) - 1] |= pad_mask
    return bytes(raster)


def _job_bytes(page: Image.Image) -> bytes:
    return tspl_compress.build_page(
        _tspl_raster(page),
        _Y813_WIDTH_DOTS,
        _Y813_HEIGHT_DOTS,
        width_mm=_Y813_WIDTH_DOTS / _Y813_DPI * 25.4,
        height_mm=_Y813_HEIGHT_DOTS / _Y813_DPI * 25.4,
    )


def store_label_pdf(pdf_bytes: bytes) -> Path:
    LABELS_DIR.mkdir(parents=True, exist_ok=True)
    path = LABELS_DIR / f"{hashlib.sha256(pdf_bytes).hexdigest()[:24]}.pdf"
    if not path.exists():
        tmp = path.with_suffix(".part")
        tmp.write_bytes(pdf_bytes)
        tmp.replace(path)
    return path


def label_jobs(data: bytes) -> list[bytes]:
    if not data:
        raise PrinterError("Empty label — nothing to print.")
    if is_pdf(data):
        pages = _render_y813_pages(data)
        store_label_pdf(data)
    else:
        pages = [_fit_y813_page(_open_label_image(data))]
    return [_job_bytes(page) for page in pages]


def _normalize_label_text(text: str) -> str:
    return re.sub(r"[^A-Z0-9]+", " ", text.upper()).strip()


def _pdf_page_count(pdf_path: Path) -> int:
    pdfinfo = shutil.which("pdfinfo")
    if not pdfinfo:
        return 1
    try:
        info = subprocess.run([pdfinfo, str(pdf_path)], capture_output=True, text=True, timeout=_TOOL_TIMEOUT_S)
        match = re.search(r"^Pages:\s+(\d+)", info.stdout, re.MULTILINE)
        return int(match.group(1)) if match else 1
    except (subprocess.SubprocessError, OSError, ValueError):
        return 1


def _label_page_text(pdf_path: Path, page: int) -> str:
    pdftotext = shutil.which("pdftotext")
    if not pdftotext:
        raise PrinterError("pdftotext is required to find an order's label page.")
    try:
        out = subprocess.run(
            [pdftotext, "-f", str(page), "-l", str(page), str(pdf_path), "-"],
            capture_output=True,
            text=True,
            timeout=_TOOL_TIMEOUT_S,
        )
    except (subprocess.SubprocessError, OSError):
        return ""
    return _normalize_label_text(out.stdout)


class LabelNotFound(PrinterError):
    pass


def find_order_label_page(ship_to_name: str, ship_to_postal_code: str) -> tuple[Path, int]:
    name = _normalize_label_text(ship_to_name or "")
    zip5 = re.sub(r"\D", "", ship_to_postal_code or "")[:5]
    if not name or not zip5:
        raise PrinterError("Need both a recipient name and ZIP to find the label.")

    stored = sorted(LABELS_DIR.glob("*.pdf"), key=lambda path: path.stat().st_mtime, reverse=True)
    for pdf_path in stored:
        for page in range(1, _pdf_page_count(pdf_path) + 1):
            text = _label_page_text(pdf_path, page)
            if name in text and zip5 in text:
                return pdf_path, page
    raise LabelNotFound(f"No saved label for {ship_to_name} ({zip5}). Choose the eBay label PDF to print it.")


def order_label_job(ship_to_name: str, ship_to_postal_code: str) -> tuple[bytes, int]:
    pdf_path, page = find_order_label_page(ship_to_name, ship_to_postal_code)
    pages = _render_y813_pages(pdf_path.read_bytes(), first=page, last=page)
    if not pages:
        raise PrinterError(f"The saved label has no page {page}.")
    return _job_bytes(pages[0]), page
