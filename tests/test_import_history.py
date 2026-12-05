import sqlite3

from db_manager import DatabaseManager
from epic_client import classify_offer, parse_offer_iso_dates
from scripts.import_history import apply_history


def test_backfill_is_idempotent_across_offsets(tmp_path):
    path = tmp_path / "history.db"
    DatabaseManager(str(path))
    row = dict(id="offer", title="Test add-on", url="https://store.epicgames.com/",
               start="2023-10-26T16:00:00+01:00", end="2023-11-02T16:00:00Z",
               type="ADD_ON")
    with sqlite3.connect(path) as db:
        apply_history(db, [row])
        apply_history(db, [dict(row, start="2023-10-26T15:00:00Z")])
        assert db.execute("SELECT start_date, end_date FROM promotions").fetchall() == [
            ("2023-10-26T15:00:00+00:00", "2023-11-02T16:00:00+00:00")
        ]
        assert db.execute("SELECT offer_type FROM games").fetchone() == ("ADD_ON",)


def test_catalog_types_and_invalid_time_windows():
    assert classify_offer({"offerType": "OTHERS", "categories": [{"path": "addons/dlc"}]}) == "ADD_ON"
    assert classify_offer({"offerType": "BASE_GAME", "title": "Expansion Pack"}) == "BASE_GAME"
    assert parse_offer_iso_dates(dict(startDate="2026-12-18T16:00:00",
                                      endDate="2026-12-19T16:00:00Z")) == (None, None)
