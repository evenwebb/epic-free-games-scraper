"""Apply reviewed Epic promotion windows. Run from the repository root."""
import argparse
import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path


def utc(value):
    stamp = datetime.fromisoformat(value)
    if stamp.utcoffset() is None:
        raise ValueError("Promotion timestamps must include an offset")
    return stamp.astimezone(timezone.utc)


def apply_history(db, records):
    db.execute("PRAGMA foreign_keys=ON")
    with db:
        for record in records:
            start, end = utc(record["start"]), utc(record["end"])
            if end <= start or end > datetime.now(timezone.utc):
                raise ValueError("Expected a completed promotion with a positive duration")
            db.execute(
                """INSERT INTO games (epic_id, platform, name, link, offer_type)
                   VALUES (?, 'PC', ?, ?, ?) ON CONFLICT(epic_id, platform) DO NOTHING""",
                (record["id"], record["title"], record["url"], record["type"]),
            )
            game_id, = db.execute(
                "SELECT id FROM games WHERE epic_id=? AND platform='PC'", (record["id"],)
            ).fetchone()
            replacements = [record.get("replaces"), record.get("also_replaces")]
            for replacement in filter(None, replacements):
                old_title, old_start = replacement
                db.execute(
                    """DELETE FROM promotions WHERE platform='PC'
                       AND julianday(start_date)=julianday(?)
                       AND game_id IN (SELECT id FROM games WHERE name=? AND platform='PC')""",
                    (old_start, old_title),
                )
            exists = db.execute(
                """SELECT 1 FROM promotions WHERE game_id=? AND platform='PC'
                   AND julianday(start_date)=julianday(?)""",
                (game_id, start.isoformat()),
            ).fetchone()
            if not exists:
                db.execute(
                    """INSERT INTO promotions (game_id, start_date, end_date, status, platform)
                       VALUES (?, ?, ?, 'expired', 'PC')""",
                    (game_id, start.isoformat(), end.isoformat()),
                )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", type=Path)
    parser.add_argument("--database", default="output/epic_games.db")
    args = parser.parse_args()
    with sqlite3.connect(args.database) as conn:
        apply_history(conn, json.loads(args.manifest.read_text(encoding="utf-8")))
        print(conn.execute("PRAGMA integrity_check").fetchone()[0])
