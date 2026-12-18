import base64
import shutil
from io import BytesIO
from pathlib import Path

import pytest
from PIL import Image, ImageDraw

from app.services import label_printer

WIDTH = label_printer._Y813_WIDTH_DOTS
HEIGHT = label_printer._Y813_HEIGHT_DOTS


def test_raster_keeps_white_unheated() -> None:
    page = Image.new("1", (WIDTH, HEIGHT), 1)
    assert set(label_printer._tspl_raster(page)) == {0xFF}


def test_raster_prints_black_and_leaves_row_padding_white() -> None:
    raster = label_printer._tspl_raster(Image.new("1", (WIDTH, HEIGHT), 0))
    row_bytes = (WIDTH + 7) // 8
    assert raster[0] == 0x00
    assert raster[row_bytes - 1] == 0x0F


def _png() -> bytes:
    image = Image.new("RGB", (400, 600), "white")
    ImageDraw.Draw(image).rectangle((20, 20, 200, 200), fill="black")
    buffer = BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


def test_an_image_becomes_one_compressed_tspl_job() -> None:
    jobs = label_printer.label_jobs(_png())

    assert len(jobs) == 1
    assert jobs[0].startswith(b"SIZE ")
    assert b"BITMAP 0,0,102,1218,3," in jobs[0]
    assert jobs[0].endswith(b"PRINT 1\r\n")


@pytest.mark.skipif(not shutil.which("pdftoppm"), reason="needs poppler")
def test_a_pdf_prints_page_by_page_and_is_kept_for_reprints(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(label_printer, "LABELS_DIR", tmp_path / "labels")
    pages = [Image.new("RGB", (288, 432), "white") for _ in range(2)]
    buffer = BytesIO()
    pages[0].save(buffer, format="PDF", save_all=True, append_images=pages[1:])
    pdf = buffer.getvalue()

    jobs = label_printer.label_jobs(pdf)

    assert len(jobs) == 2
    assert [path.read_bytes() for path in (tmp_path / "labels").glob("*.pdf")] == [pdf]


def test_rejects_a_payload_that_is_neither_pdf_nor_image() -> None:
    with pytest.raises(label_printer.PrinterError):
        label_printer.label_jobs(b"not a label")


def _saved_labels(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, texts: dict[int, str]) -> Path:
    labels = tmp_path / "labels"
    labels.mkdir()
    batch = labels / "batch.pdf"
    batch.write_bytes(b"%PDF-1.4 labels")
    monkeypatch.setattr(label_printer, "LABELS_DIR", labels)
    monkeypatch.setattr(label_printer, "_pdf_page_count", lambda path: len(texts))
    monkeypatch.setattr(label_printer, "_label_page_text", lambda path, page: texts[page])
    return batch


def test_finds_an_order_label_by_recipient_and_zip(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    batch = _saved_labels(
        monkeypatch,
        tmp_path,
        {
            1: "CASEY SAMPLE SHELBYVILLE OR 00017 9614",
            2: "JORDAN EXAMPLE SPRINGFIELD CO 00042 8736",
            3: "SOMEONE ELSE AUSTIN TX 78701 1234",
        },
    )

    assert label_printer.find_order_label_page("Jordan Example", "00042-8736") == (batch, 2)


def test_order_label_lookup_requires_the_zip_to_match(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    _saved_labels(monkeypatch, tmp_path, {1: "JORDAN EXAMPLE SPRINGFIELD CO 00042 8736"})

    with pytest.raises(label_printer.LabelNotFound):
        label_printer.find_order_label_page("Jordan Example", "99999")


def test_an_order_label_renders_only_its_page(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    batch = tmp_path / "batch.pdf"
    batch.write_bytes(b"%PDF-1.4 labels")
    monkeypatch.setattr(label_printer, "find_order_label_page", lambda name, zipcode: (batch, 5))
    rendered: dict = {}

    def fake_render(pdf_bytes, first=None, last=None):
        rendered["range"] = (first, last)
        return [Image.new("1", (WIDTH, HEIGHT), 1)]

    monkeypatch.setattr(label_printer, "_render_y813_pages", fake_render)

    job, page = label_printer.order_label_job("Casey Sample", "00017")

    assert rendered["range"] == (5, 5)
    assert page == 5
    assert job.endswith(b"PRINT 1\r\n")


def test_order_label_endpoint_asks_for_the_pdf_when_none_is_saved(
    app_client, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(label_printer, "LABELS_DIR", tmp_path / "labels")

    resp = app_client.post(
        "/api/inventory/orders/order-label-job",
        json={"ship_to_name": "Jordan Example", "ship_to_postal_code": "00042"},
    )

    assert resp.status_code == 404


def test_label_jobs_endpoint_returns_base64_jobs(app_client) -> None:
    resp = app_client.post(
        "/api/inventory/orders/label-jobs",
        json={"label_pdf_base64": base64.b64encode(_png()).decode()},
    )

    assert resp.status_code == 200
    jobs = resp.json()["jobs"]
    assert len(jobs) == 1
    assert base64.b64decode(jobs[0]).endswith(b"PRINT 1\r\n")
