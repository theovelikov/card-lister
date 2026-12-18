from PIL import Image
from starlette.applications import Starlette
from starlette.routing import Mount
from starlette.testclient import TestClient

from app.main import RevalidatingStaticFiles


def test_jpeg_preview_with_png_name_is_served_as_jpeg(tmp_path):
    Image.new("RGB", (40, 60), "red").save(tmp_path / "jpeg.png", format="JPEG")
    Image.new("RGB", (40, 60), "red").save(tmp_path / "real.png", format="PNG")
    client = TestClient(Starlette(routes=[Mount("/uploads", RevalidatingStaticFiles(directory=str(tmp_path)))]))

    assert client.get("/uploads/jpeg.png").headers["content-type"] == "image/jpeg"
    assert client.get("/uploads/real.png").headers["content-type"] == "image/png"
