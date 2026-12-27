#!/usr/bin/env python3
"""Validate output/epic_games.db before the weekly integrity workflow reports success.

Checks PRAGMA integrity_check, PRAGMA foreign_key_check, the tables the scraper
and website rely on, and the data invariants the scraper assumes. Exits non-zero
with a clear message on any failure so the workflow actually fails.
"""
from __future__ import annotations

import argparse
import os
import sqlite3
import sys

REQUIRED_TABLES = ("games", "promotions", "scrape_history")


def check_database(db_path: str) -> list[str]:
    """Return a list of human-readable problems (empty when the database is healthy)."""
    problems: list[str] = []
    if not os.path.isfile(db_path):
        return [f"database not found: {db_path}"]
    if os.path.getsize(db_path) == 0:
        return [f"database is empty: {db_path}"]

    try:
        conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    except sqlite3.Error as exc:
        return [f"cannot open database: {exc}"]

    try:
        integrity = [row[0] for row in conn.execute("PRAGMA integrity_check")]
        if integrity != ["ok"]:
            problems.append("integrity_check: " + "; ".join(str(x) for x in integrity[:5]))

        fk_violations = conn.execute("PRAGMA foreign_key_check").fetchall()
        if fk_violations:
            problems.append(
                f"foreign_key_check: {len(fk_violations)} violation(s), first: {fk_violations[0]}"
            )

        tables = {
            row[0]
            for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
        }
        for table in REQUIRED_TABLES:
            if table not in tables:
                problems.append(f"missing table: {table}")
                continue
            count = conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
            if count == 0:
                problems.append(f"table is empty: {table}")

        if "games" in tables and "promotions" in tables:
            orphans = conn.execute(
                "SELECT COUNT(*) FROM promotions p "
                "LEFT JOIN games g ON g.id = p.game_id WHERE g.id IS NULL"
            ).fetchone()[0]
            if orphans:
                problems.append(f"{orphans} promotion(s) reference a missing game")

        if "promotions" in tables:
            duplicates = conn.execute(
                "SELECT COUNT(*) FROM ("
                "  SELECT 1 FROM promotions "
                "  GROUP BY game_id, start_date, end_date, platform HAVING COUNT(*) > 1"
                ")"
            ).fetchone()[0]
            if duplicates:
                problems.append(f"{duplicates} duplicate promotion group(s)")

        if "games" in tables:
            bad_games = conn.execute(
                "SELECT COUNT(*) FROM games "
                "WHERE name IS NULL OR name = '' OR link IS NULL OR link = ''"
            ).fetchone()[0]
            if bad_games:
                problems.append(f"{bad_games} game(s) missing a name or link")
    except sqlite3.DatabaseError as exc:
        problems.append(f"sqlite error: {exc}")
    finally:
        conn.close()

    return problems


def main(argv: list[str] | None = None) -> int:
    repo_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    default_db = os.path.join(repo_root, "output", "epic_games.db")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("db", nargs="?", default=default_db)
    args = parser.parse_args(argv)

    problems = check_database(args.db)
    if problems:
        for problem in problems:
            print(f"FAIL: {problem}", file=sys.stderr)
        return 1
    print(f"Database integrity check passed: {args.db}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
