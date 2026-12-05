from io import BytesIO
from unittest.mock import MagicMock

from PIL import Image

from image_processor import download_and_convert_image


def test_optimised_formats_keep_downloaded_dimensions(tmp_path, monkeypatch):
    source = BytesIO()
    Image.new("RGBA", (1600, 900), (20, 100, 150, 200)).save(source, "PNG")
    url = "https://example.com/cover.png"
    response = MagicMock()
    response.__enter__.return_value = response
    response.url = url
    response.headers = {}
    response.iter_content.return_value = [source.getvalue()]
    session = MagicMock()
    session.get.return_value = response
    monkeypatch.setattr("image_processor.validate_url", lambda _: True)
    output = tmp_path / "cover.jpg"
    assert download_and_convert_image(url, str(output), session)
    for path in (output, output.with_suffix(".webp")):
        with Image.open(path) as image:
            assert image.size == (1600, 900)
