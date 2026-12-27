import sqlite3

from db_manager import DatabaseManager
from scripts.db_integrity_check import check_database, main


def _healthy_db(path):
    db = DatabaseManager(str(path))
    game_id = db.batch_insert_or_update_games([{
        "epic_id": "offer-1",
        "name": "Test Game",
        "link": "https://store.epicgames.com/en-GB/p/test-game",
        "platform": "PC",
    }])[("offer-1", "PC")]
    db.batch_insert_promotions([{
        "game_id": game_id,
        "start_date": "2026-12-18T16:00:00.000Z",
        "end_date": "2026-12-19T16:00:00.000Z",
        "status": "current",
        "platform": "PC",
    }])
    db.record_scrape_run(games_found=1, new_games=1, current=1, upcoming=0)
    return db


def test_healthy_database_passes(tmp_path):
    path = tmp_path / "healthy.db"
    _healthy_db(path)
    assert check_database(str(path)) == []
    assert main([str(path)]) == 0


def test_missing_and_empty_database_fail(tmp_path):
    missing = tmp_path / "missing.db"
    assert "not found" in check_database(str(missing))[0]
    empty = tmp_path / "empty.db"
    empty.write_bytes(b"")
    assert "empty" in check_database(str(empty))[0]


def test_corrupt_database_fails(tmp_path):
    path = tmp_path / "corrupt.db"
    path.write_bytes(b"THIS IS NOT A VALID SQLITE DATABASE FILE" * 20)
    problems = check_database(str(path))
    assert problems
    assert main([str(path)]) == 1


def test_orphan_promotion_fails(tmp_path):
    path = tmp_path / "orphan.db"
    _healthy_db(path)
    with sqlite3.connect(path) as conn:
        conn.execute(
            "INSERT INTO promotions (game_id, start_date, end_date, status, platform) "
            "VALUES (999999, '2026-01-01', '2026-01-02', 'expired', 'PC')"
        )
    problems = check_database(str(path))
    assert any("foreign_key_check" in p for p in problems)
    assert any("missing game" in p for p in problems)


def test_empty_table_and_duplicate_promotion_fail(tmp_path):
    path = tmp_path / "empty-table.db"
    db = _healthy_db(path)
    game_id = db.batch_insert_or_update_games([{
        "epic_id": "offer-1", "name": "Test Game",
        "link": "https://store.epicgames.com/en-GB/p/test-game", "platform": "PC",
    }])[("offer-1", "PC")]
    with sqlite3.connect(path) as conn:
        conn.execute(
            "INSERT INTO promotions (game_id, start_date, end_date, status, platform) "
            "SELECT game_id, start_date, end_date, status, platform FROM promotions WHERE game_id = ?",
            (game_id,),
        )
        conn.execute("DELETE FROM scrape_history")
    problems = check_database(str(path))
    assert any("table is empty: scrape_history" in p for p in problems)
    assert any("duplicate promotion" in p for p in problems)
