from datetime import datetime, timezone

from generate_website import generate_daily_events_html, group_daily_giveaway_events


def _row(game_id, epic_id, name, start, end, image=None):
    return {
        "id": game_id,
        "epic_id": epic_id,
        "name": name,
        "image_filename": image if image is not None else f"{epic_id}.jpg",
        "link": f"https://store.epicgames.com/en-GB/p/{epic_id}",
        "start_date": start,
        "end_date": end,
    }


def test_groups_christmas_daily_giveaways_and_themed_24h_events():
    rows = [
        _row(1, "xmas-a", "Christmas One", "2026-12-17T16:00:00Z", "2026-12-18T16:00:00Z"),
        _row(2, "xmas-b", "Christmas Two", "2026-12-18T16:00:00Z", "2026-12-19T16:00:00Z"),
        _row(3, "xmas-c", "Christmas Three", "2026-12-19T16:00:00Z", "2026-12-20T16:00:00Z"),
        # Weekly holiday offer is not a game-a-day giveaway.
        _row(4, "weekly", "Weekly Holiday", "2026-12-17T16:00:00Z", "2026-12-24T16:00:00Z"),
        _row(5, "may4", "LEGO Star Wars", "2025-05-04T15:00:00Z", "2025-05-05T15:00:00Z"),
        _row(6, "launch", "Troy", "2020-08-13T15:00:00Z", "2020-08-14T15:00:00Z"),
        _row(7, "surprise", "2064", "2021-09-28T15:00:00Z", "2021-09-29T15:00:00Z"),
        # Too short a holiday run to count as a game-a-day event.
        _row(8, "short-a", "Short One", "2024-12-20T16:00:00Z", "2024-12-21T16:00:00Z"),
        _row(9, "short-b", "Short Two", "2024-12-21T16:00:00Z", "2024-12-22T16:00:00Z"),
    ]
    now = datetime(2026, 12, 18, 18, tzinfo=timezone.utc)
    events = group_daily_giveaway_events(rows, now=now)

    ids = [event["id"] for event in events]
    assert ids[0] == "holiday-2026"
    assert "holiday-2024" not in ids
    assert set(ids) == {
        "holiday-2026",
        "event-2025-05-04",
        "event-2021-09-28",
        "event-2020-08-13",
    }

    holiday = events[0]
    assert holiday["kind"] == "holiday"
    assert holiday["theme"] == "christmas"
    assert holiday["status"] == "live"
    assert holiday["dayCount"] == 3
    assert holiday["gameCount"] == 3
    assert holiday["dateRange"] == "17 Dec - 20 Dec 2026"
    assert [game["name"] for game in holiday["games"]] == [
        "Christmas One",
        "Christmas Two",
        "Christmas Three",
    ]
    assert [game["status"] for game in holiday["games"]] == ["past", "live", "upcoming"]
    assert holiday["games"][0]["detailSlug"] == "christmas-one-xmas-a"
    assert holiday["games"][0]["image"] == "images/xmas-a.jpg"

    by_id = {event["id"]: event for event in events}
    assert by_id["event-2025-05-04"]["theme"] == "starwars"
    assert by_id["event-2025-05-04"]["title"] == "May the 4th"
    assert by_id["event-2020-08-13"]["theme"] == "launch"
    assert by_id["event-2021-09-28"]["theme"] == "surprise"
    assert all(event["status"] == "past" for event in events[1:])


def test_holiday_season_groups_new_year_days_with_december():
    rows = [
        _row(1, "a", "A", "2025-12-30T16:00:00Z", "2025-12-31T16:00:00Z"),
        _row(2, "b", "B", "2025-12-31T16:00:00Z", "2026-01-01T16:00:00Z"),
        _row(3, "c", "C", "2026-01-01T16:00:00Z", "2026-01-02T16:00:00Z"),
    ]
    events = group_daily_giveaway_events(
        rows, now=datetime(2026, 1, 1, 12, tzinfo=timezone.utc)
    )
    assert len(events) == 1
    assert events[0]["id"] == "holiday-2025"
    assert events[0]["dateRange"] == "30 Dec 2025 - 2 Jan 2026"
    assert events[0]["status"] == "live"


def test_generate_daily_events_html_renders_themes_badges_and_escaping():
    rows = [
        _row(1, "xmas-a", "A <Game>", "2026-12-17T16:00:00Z", "2026-12-18T16:00:00Z"),
        _row(2, "xmas-b", "B Game", "2026-12-18T16:00:00Z", "2026-12-19T16:00:00Z"),
        _row(3, "xmas-c", "C Game", "2026-12-19T16:00:00Z", "2026-12-20T16:00:00Z"),
        _row(4, "may4", "Star Wars Game", "2025-05-04T15:00:00Z", "2025-05-05T15:00:00Z"),
    ]
    events = group_daily_giveaway_events(
        rows, now=datetime(2026, 12, 18, 18, tzinfo=timezone.utc)
    )
    html = generate_daily_events_html(events)

    assert 'id="game-a-day-events"' in html
    assert "Game-a-Day Events" in html
    assert "1 Christmas event" in html
    assert "1 themed event" in html
    assert "4 daily games" in html
    assert "event-card--christmas" in html
    assert "event-card--starwars" in html
    assert "event-card--featured" in html
    assert "Live now" in html
    assert "event-game-badge--live" in html
    assert "event-game-badge--soon" in html
    assert "A &lt;Game&gt;" in html
    assert "A <Game>" not in html
    assert "images/xmas-a.jpg" in html
    assert 'href="game/a-game-xmas-a.html"' in html
    assert "1 game" in html
    assert "1 games" not in html


def test_generate_daily_events_html_empty():
    assert generate_daily_events_html([]) == ""
