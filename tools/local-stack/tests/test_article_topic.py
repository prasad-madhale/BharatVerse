"""
backend/database/migrations/2026-12-article-topic.sql adds `topic` to an older project's `articles` table, fills it for
the articles already there, matches schema.sql, and can be run twice. Needs the stand-in's Postgres running; skipped
without it.
"""

from pathlib import Path

from pgscratch import SCHEMA, apply

MIGRATION = Path(__file__).resolve().parents[3] / "backend" / "database" / "migrations" / "2026-12-article-topic.sql"
TOPIC_LINE = next(line for line in SCHEMA.read_text().splitlines(keepends=True) if line.startswith("    topic TEXT"))
INSERT = ("INSERT INTO articles (id, title, summary, date, reading_time_minutes, author, content_file_path) "
          "VALUES ('{}', 'T', 'S', '2026-07-09', 5, 'x', 'p')")


def topic_column(conn):
    return conn.run("SELECT is_nullable, column_default FROM information_schema.columns "
                    "WHERE table_schema = 'public' AND table_name = 'articles' AND column_name = 'topic'")


def test_the_migration_adds_topic_like_schema_sql_and_fills_it_and_can_be_run_twice(new_database):
    older = new_database(SCHEMA.read_text().replace(TOPIC_LINE, ""))
    assert topic_column(older) == []
    older.run(INSERT.format("art_20261226_001"))
    older.run(INSERT.format("art_unknown"))

    apply(older, MIGRATION.read_text())
    older.run("UPDATE articles SET topic = 'Set since' WHERE id = 'art_unknown'")
    apply(older, MIGRATION.read_text())

    assert topic_column(older) == topic_column(new_database(SCHEMA.read_text())) == [["NO", "''::text"]]
    assert older.run("SELECT id, topic FROM articles ORDER BY id") == [
        ["art_20261226_001", "Battle of Plassey"], ["art_unknown", "Set since"]]
