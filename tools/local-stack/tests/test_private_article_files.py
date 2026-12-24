"""
Only the service role can list or change the article files in Storage, even where another policy lets everyone in. Runs the
migration and schema.sql against a stand-in for Supabase's storage.objects. Needs the stand-in's Postgres running; skipped
without it.
"""

from pathlib import Path

import pytest

from pgscratch import SCHEMA, apply

MIGRATION = Path(__file__).resolve().parents[3] / "backend" / "database" / "migrations" / "2026-12-private-article-files.sql"
OBJECTS = """
CREATE SCHEMA storage;
CREATE TABLE storage.objects (bucket_id TEXT NOT NULL, name TEXT NOT NULL);
ALTER TABLE storage.objects ENABLE ROW LEVEL SECURITY;
GRANT USAGE ON SCHEMA storage TO anon, authenticated, service_role;
GRANT ALL ON storage.objects TO anon, authenticated, service_role;
CREATE POLICY "Everyone" ON storage.objects FOR ALL USING (true) WITH CHECK (true);
INSERT INTO storage.objects VALUES ('articles', 'a.json'), ('article-drafts', 'b.md'), ('avatars', 'c.png');
"""


@pytest.fixture(params=["schema.sql", "migration, run twice"])
def db(request, new_database):
    if request.param == "schema.sql":
        return new_database(OBJECTS + SCHEMA.read_text())
    db = new_database(OBJECTS)
    apply(db, MIGRATION.read_text())
    apply(db, MIGRATION.read_text())
    return db


@pytest.mark.parametrize("role", ["anon", "authenticated"])
def test_the_public_can_neither_list_nor_delete_article_files(db, role):
    db.run(f"SET ROLE {role}")
    listed = db.run("SELECT bucket_id FROM storage.objects")
    db.run("DELETE FROM storage.objects")
    db.run("RESET ROLE")

    assert listed == [["avatars"]]
    assert db.run("SELECT bucket_id FROM storage.objects ORDER BY 1") == [["article-drafts"], ["articles"]]


@pytest.mark.parametrize("role", ["anon", "authenticated"])
def test_the_public_cannot_add_an_article_file(db, role):
    db.run(f"SET ROLE {role}")
    with pytest.raises(Exception, match="row-level security"):
        db.run("INSERT INTO storage.objects VALUES ('articles', 'fake.json')")


def test_the_pipeline_sees_every_file(db):
    db.run("SET ROLE service_role")
    assert len(db.run("SELECT 1 FROM storage.objects")) == 3
