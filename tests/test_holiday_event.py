from datetime import datetime, timezone

from generate_website import holiday_event_banner


def test_holiday_banner_distinguishes_teaser_daily_and_weekly_offers():
    now = datetime(2026, 12, 20, 18, tzinfo=timezone.utc)
    offer = {
        "name": "Example",
        "startDate": "2026-12-20T16:00:00Z",
        "endDate": "2026-12-21T16:00:00Z",
    }
    assert "24-hour giveaway is live" in holiday_event_banner([offer], now)
    weekly = dict(offer, endDate="2026-12-27T16:00:00Z")
    assert not holiday_event_banner([weekly], now)
    teaser = dict(weekly, name="Mystery Game 1 - Holiday Sale 2026")
    assert "has been announced" in holiday_event_banner([teaser], now)
    assert not holiday_event_banner([offer], now.replace(day=22))
    assert not holiday_event_banner([offer], now.replace(month=11))
