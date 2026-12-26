"""Unit tests for keeping rejected drafts (scrapper.drafts) and publishing them (publish_draft.py), over a fake Storage."""

from datetime import date, datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest

import publish_draft
from common.models import Article, ArticleImage, Citation, Section
from scrapper.article_critic import CriticIssue, CriticReview
from scrapper.drafts import DRAFTS_BUCKET, NOTES_MARKER, PROBE_FILE, Draft, DraftError, DraftStore, apply_text, draft_text

TODAY = date(2026, 12, 24)


class FakeStorage:
    """Storage as the service role sees it; `files` maps each bucket to its files."""

    def __init__(self):
        self.public = {}
        self.files = {}

    def list_buckets(self):
        return [SimpleNamespace(id=name, public=public) for name, public in self.public.items()]

    def create_bucket(self, name, options):
        self.public[name] = options["public"]
        self.files[name] = {}

    def from_(self, name):
        files = self.files[name]
        return SimpleNamespace(
            upload=lambda path, body, options: files.__setitem__(path, body),
            download=files.__getitem__,
            remove=lambda paths: [files.pop(path) for path in paths],
        )


@pytest.fixture
def storage():
    """The fake Storage; `storage.anon_sees` is what the public key gets when it lists the drafts bucket."""
    fake = FakeStorage()
    fake.anon_sees = []
    anon = SimpleNamespace(from_=lambda name: SimpleNamespace(list=lambda: fake.anon_sees))
    with patch("scrapper.drafts.get_supabase") as get_supabase:
        get_supabase.return_value.get_admin_client.return_value.storage = fake
        get_supabase.return_value.get_client.return_value.storage = anon
        yield fake


def _article():
    sections = [Section(heading="Origins", content="It began.\n\n### A detail\n\nMore.", order=1),
                Section(heading="Legacy", content="It ended.", order=2)]
    return Article(
        id="art_20261226_001", title="The Battle of Plassey", summary="A short battle.",
        content="\n\n".join(f"## {s.heading}\n\n{s.content}" for s in sections), sections=sections,
        citations=[Citation(text="Battle of Plassey", source_url="https://en.wikipedia.org/wiki/Battle_of_Plassey",
                            source_name="wikipedia", accessed_date=datetime(2026, 12, 24, tzinfo=timezone.utc))],
        publication_date=date(2026, 12, 26), reading_time_minutes=9, tags=["battle-of-plassey"], era="Company Rule",
        created_at=datetime(2026, 12, 24, tzinfo=timezone.utc), updated_at=datetime(2026, 12, 24, tzinfo=timezone.utc),
    )


def _with_pictures():
    images = [ArticleImage(url=f"https://s/{n}.jpg", alt_text=f"Picture {n}", credit="c", license="CC0",
                           source_url="https://commons.wikimedia.org/wiki/File:X.jpg", width=1200, height=800) for n in (0, 1)]
    return _article().model_copy(update={"images": images, "image_url": images[0].url})


def _review():
    return CriticReview(approved=False, summary="One date is wrong.", issues=[CriticIssue(
        category="grounding", severity="major", location="Origins", detail="1756 is not in the source.",
        suggestion="Say 1757.")])


def _edit(storage, name, old, new):
    files = storage.files[DRAFTS_BUCKET]
    text = files[f"{name}.md"].decode()
    assert old in text
    files[f"{name}.md"] = text.replace(old, new).encode()


class TestKeepingADraft:
    def test_goes_to_a_private_bucket_as_text_to_read_and_the_whole_article(self, storage):
        name = DraftStore().save(Draft(_article(), _review()), "Battle of Plassey")

        assert storage.public == {DRAFTS_BUCKET: False}
        assert name.endswith("-battle-of-plassey")
        assert set(storage.files[DRAFTS_BUCKET]) == {PROBE_FILE, f"{name}.md", f"{name}.json"}
        assert DraftStore().load(name) == _article()

    def test_the_notes_come_after_the_text(self):
        text, notes = draft_text(Draft(_article(), _review())).split(NOTES_MARKER)

        assert text.startswith("# The Battle of Plassey\n\nA short battle.\n\n## Origins")
        assert "1756 is not in the source. Fix: Say 1757." in notes
        assert "https://en.wikipedia.org/wiki/Battle_of_Plassey" in notes

    def test_says_when_nobody_reviewed_it(self):
        notes = draft_text(Draft(_article(), problem="The review failed: 503")).split(NOTES_MARKER)[1]

        assert "The review failed: 503" in notes and "check the facts" in notes

    def test_keeps_nothing_in_a_public_bucket(self, storage):
        storage.create_bucket(DRAFTS_BUCKET, {"public": True})

        with pytest.raises(DraftError, match="is public"):
            DraftStore().save(Draft(_article(), _review()), "Battle of Plassey")
        assert storage.files[DRAFTS_BUCKET] == {}

    def test_keeps_nothing_the_public_key_could_read(self, storage):
        storage.anon_sees = [{"name": PROBE_FILE}]

        with pytest.raises(DraftError, match="public key"):
            DraftStore().save(Draft(_article(), _review()), "Battle of Plassey")
        assert set(storage.files[DRAFTS_BUCKET]) == {PROBE_FILE}


class TestEditedText:
    def test_takes_in_the_changes_and_keeps_the_rest(self):
        text = draft_text(Draft(_article(), _review())).replace("A short battle.", "A brief battle.") \
            .replace("## Legacy\n\nIt ended.", "## Aftermath\n\nIt ended.\n\n## Memory\n\nRecalled.").replace("\n", "\r\n")

        edited = apply_text(_article(), text)

        assert edited.summary == "A brief battle."
        assert [(s.heading, s.order) for s in edited.sections] == [("Origins", 1), ("Aftermath", 2), ("Memory", 3)]
        assert edited.sections[0].content == _article().sections[0].content
        assert edited.content.endswith("## Memory\n\nRecalled.")
        assert "1756" not in edited.content
        assert (edited.citations, edited.era) == (_article().citations, "Company Rule")

    def test_a_picture_or_source_is_left_out_by_deleting_its_line(self):
        lines = draft_text(Draft(_with_pictures(), _review())).splitlines()
        kept = [line for line in lines if not line.startswith(("- featured image, Picture 0", "- Battle of Plassey:"))]
        assert len(kept) == len(lines) - 2

        edited = apply_text(_with_pictures(), "\n".join(kept))

        assert [image.url for image in edited.images] == ["https://s/1.jpg"]
        assert edited.image_url == "https://s/1.jpg"
        assert edited.citations == []

    @pytest.mark.parametrize("reformat", [
        lambda text: text,
        lambda text: text.replace("\n- ", "\n* ").replace("_", "\\_"),
        lambda text: text.replace("https://s/0.jpg", "<https://s/0.jpg>"),
    ])
    def test_pictures_and_sources_survive_a_markdown_editor(self, reformat):
        text, notes = draft_text(Draft(_with_pictures(), _review())).split(NOTES_MARKER)

        assert apply_text(_with_pictures(), text + NOTES_MARKER + reformat(notes)) == _with_pictures()

    @pytest.mark.parametrize("old, new", [
        (NOTES_MARKER, ""),
        ("## Sources", ""),
        ("# The Battle of Plassey", "The Battle of Plassey"),
        ("A short battle.", ""),
        ("It ended.", ""),
    ])
    def test_refuses_text_it_cannot_read(self, old, new):
        with pytest.raises(DraftError):
            apply_text(_article(), draft_text(Draft(_article(), _review())).replace(old, new, 1))


class TestPublishing:
    @pytest.fixture
    def service(self):
        with patch("publish_draft.ArticleService") as service_cls, patch("publish_draft.ist_today", return_value=TODAY), \
                patch("publish_draft.configure_logging"):
            service = service_cls.return_value
            service.list_schedule = AsyncMock(return_value=[])
            service.list_topics = AsyncMock(return_value=[])
            service.save_article = AsyncMock()
            yield service

    @pytest.fixture
    def name(self, storage):
        return DraftStore().save(Draft(_article(), _review()), "Battle of Plassey")

    def test_publishes_the_edited_text_today_and_deletes_the_draft(self, storage, service, name):
        _edit(storage, name, "It ended.", "It ended in 1757.")

        assert publish_draft.main([f"{name}.md"]) == 0

        saved = service.save_article.await_args.args[0]
        assert (saved.id, saved.publication_date) == ("art_20261224_001", TODAY)
        assert saved.sections[1].content == "It ended in 1757."
        assert set(storage.files[DRAFTS_BUCKET]) == {PROBE_FILE}

    def test_never_overwrites_an_article_already_on_that_day(self, service, name):
        service.list_schedule.return_value = [{"id": "art_20261226_001", "date": date(2026, 12, 26), "status": "published"}]

        assert publish_draft.main([name, "--publish-on", "2026-12-26"]) == 0
        assert service.save_article.await_args.args[0].id == "art_20261226_002"

    def test_a_failed_save_keeps_the_draft(self, storage, service, name):
        service.save_article.side_effect = RuntimeError("database down")

        with pytest.raises(RuntimeError):
            publish_draft.main([name])
        assert f"{name}.md" in storage.files[DRAFTS_BUCKET]

    def test_warns_that_the_topic_already_has_an_article(self, service, name, caplog):
        service.list_topics.return_value = ["Battle of Plassey"]

        publish_draft.main([name])

        assert "already has an article" in caplog.text

    def test_records_the_topic_of_a_draft_kept_without_one(self, service, name):
        publish_draft.main([name])

        assert service.save_article.await_args.args[0].topic == "Battle of Plassey"

    def test_a_past_day_is_refused(self, service, name):
        assert publish_draft.main([name, "--publish-on", "2025-12-26"]) == 1
        service.save_article.assert_not_awaited()

    def test_an_unknown_draft_fails(self, service, name):
        assert publish_draft.main(["nope"]) == 1
        service.save_article.assert_not_awaited()
