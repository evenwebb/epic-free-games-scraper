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


def test_holiday_placeholder_hash_detection(tmp_path, monkeypatch):
    from image_processor import HOLIDAY_PLACEHOLDER_MD5S, is_holiday_placeholder_image

    path = tmp_path / "teaser.jpg"
    path.write_bytes(b"teaser")
    placeholder = next(iter(HOLIDAY_PLACEHOLDER_MD5S))
    monkeypatch.setattr("image_processor._md5_of_file", lambda _: placeholder)
    assert is_holiday_placeholder_image(str(path))

    monkeypatch.setattr("image_processor._md5_of_file", lambda _: "0" * 32)
    assert not is_holiday_placeholder_image(str(path))


def test_force_redownload_replaces_a_valid_cached_image(tmp_path, monkeypatch):
    from PIL import Image
    from image_processor import download_and_convert_image

    output = tmp_path / "cover.jpg"
    Image.new("RGB", (400, 300), (120, 40, 200)).save(output, "JPEG", quality=90)

    source = BytesIO()
    Image.new("RGB", (1600, 900), (20, 100, 150)).save(source, "PNG")
    url = "https://example.com/real-cover.png"
    response = MagicMock()
    response.__enter__.return_value = response
    response.url = url
    response.headers = {}
    response.iter_content.return_value = [source.getvalue()]
    session = MagicMock()
    session.get.return_value = response
    monkeypatch.setattr("image_processor.validate_url", lambda _: True)

    # Normal mode keeps the cached image without touching the network.
    assert download_and_convert_image(url, str(output), session=session)
    session.get.assert_not_called()

    # Force mode replaces the teaser/placeholder art with the real cover.
    assert download_and_convert_image(url, str(output), session=session, force=True)
    session.get.assert_called_once()
    with Image.open(output) as image:
        assert image.size == (1600, 900)


def test_mystery_reveal_and_self_heal_force_image_redownload(tmp_path, monkeypatch):
    from scrape_epic_games import collect_retry_and_mystery_download_tasks

    monkeypatch.setattr("epic_client.Config.IMAGES_DIR", str(tmp_path))
    monkeypatch.setattr("scrape_epic_games.Config.IMAGES_DIR", str(tmp_path))
    monkeypatch.setattr("scrape_epic_games.get_game_image_url", lambda _: "https://example.com/cover.jpg")
    monkeypatch.setattr("scrape_epic_games.is_valid_cached_image", lambda _: True)
    monkeypatch.setattr("scrape_epic_games.is_holiday_placeholder_image", lambda _: True)

    all_games = [
        {
            "epic_id": "revealed",
            "name": "Mystery Game 1 - Holiday Sale 2026",
            "image_filename": "revealed.jpg",
        },
        {
            "epic_id": "healed",
            "name": "Real Game",
            "image_filename": "healed.jpg",
        },
        {
            "epic_id": "still-mystery",
            "name": "Mystery Game 2 - Holiday Sale 2026",
            "image_filename": "still-mystery.jpg",
        },
    ]
    api_games = [
        {"id": "revealed", "title": "Actual Game"},
        {"id": "healed", "title": "Real Game"},
        {"id": "still-mystery", "title": "Mystery Game 2 - Holiday Sale 2026"},
    ]
    tasks, updates = collect_retry_and_mystery_download_tasks(all_games, api_games)
    by_epic_id = {task["epic_id"]: task for task in tasks}

    assert by_epic_id["revealed"]["force"] is True
    assert "update_name" not in by_epic_id["revealed"]
    assert updates["revealed"]["update_name"] is True
    assert updates["revealed"]["new_name"] == "Actual Game"

    assert by_epic_id["healed"]["force"] is True
    assert updates["healed"]["update_name"] is False

    assert by_epic_id["still-mystery"]["force"] is False
    assert updates["still-mystery"]["update_name"] is False
