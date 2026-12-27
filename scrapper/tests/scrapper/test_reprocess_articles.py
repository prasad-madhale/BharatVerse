"""
Unit tests for reprocess_articles.py. ArticleService, WebScraper, the other pipeline
collaborators, and scheduler.run_critic_loop are all mocked -- no live network, LLM, or
Supabase calls.
"""

import logging
from datetime import date, datetime, timezone
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from common.models import Article, ArticleImage, Citation
from scrapper.article_critic import CriticReview
import reprocess_articles


def make_article(article_id="art_20260101_001", title="Mohenjo-daro", images=()):
    return Article(
        id=article_id, title=title, summary="A summary.", content="...",
        citations=[Citation(
            text="Mohenjo-daro", source_url="https://en.wikipedia.org/wiki/Mohenjo-daro",
            source_name="wikipedia", accessed_date=datetime(2026, 1, 1, tzinfo=timezone.utc),
        )],
        images=list(images),
        publication_date=date(2026, 1, 1), reading_time_minutes=10,
    )


def make_image(index=0):
    return ArticleImage(
        url=f"https://storage.example/{index}", alt_text="a", credit="Someone via Wikimedia Commons",
        source_url="https://commons.wikimedia.org/wiki/File:X.jpg", license="CC BY-SA 4.0",
        width=1200, height=800,
    )


def _approved(article, rounds=1):
    return (article, CriticReview(approved=True, summary="ok", issues=[]), rounds)


@pytest.fixture
def services():
    with patch("reprocess_articles.ArticleService") as service_cls, \
            patch("reprocess_articles.WebScraper") as scraper_cls, \
            patch("reprocess_articles.SourceChecker") as checker_cls, \
            patch("reprocess_articles.ArticleGenerator") as generator_cls, \
            patch("reprocess_articles.ContentValidator"), \
            patch("reprocess_articles.ArticleCritic"), \
            patch("reprocess_articles.ImageSourcer"), \
            patch("scrapper.scheduler.run_critic_loop", new_callable=AsyncMock) as run_critic_loop:
        article = make_article()
        service = service_cls.return_value
        service.list_recent_articles = AsyncMock(side_effect=[[article], []])
        service.save_article = AsyncMock()
        scraper = scraper_cls.return_value
        scraper.search_and_scrape = AsyncMock(return_value=["scraped content", "pamphlet"])
        checker_cls.return_value.keep_usable = AsyncMock(side_effect=lambda scraped, topic: scraped[:1])
        run_critic_loop.return_value = _approved(article)
        generator = generator_cls.return_value
        generator.choose_era = AsyncMock(return_value="Indus Valley")
        yield MagicMock(service=service, scraper=scraper, run_critic_loop=run_critic_loop, article=article,
                        generator=generator)


class TestReprocess:
    async def test_reprocesses_and_saves_each_article(self, services):
        updated = await reprocess_articles.reprocess()

        # scheduled articles too, so one can be fixed before its day
        assert services.service.list_recent_articles.await_args.kwargs["include_unpublished"] is True
        services.scraper.search_and_scrape.assert_awaited_once()
        assert services.run_critic_loop.await_args.args[1] == ["scraped content"]  # what the source check kept
        services.run_critic_loop.assert_awaited_once()
        services.service.save_article.assert_awaited_once_with(services.article)
        assert updated == 1

    async def test_recovers_the_real_topic_via_the_wikipedia_citation_for_the_scrape(self, services):
        services.article.title = "Mohenjo-daro: A City Lost to Time"

        await reprocess_articles.reprocess()

        assert services.scraper.search_and_scrape.await_args.args[0] == "Mohenjo-daro"

    async def test_starts_from_the_articles_existing_images_not_a_fresh_source(self, services):
        image = make_image()
        services.article.images = [image]

        await reprocess_articles.reprocess()

        assert services.run_critic_loop.await_args.kwargs["initial_images"] == [image]

    async def test_an_article_with_no_images_sources_fresh_instead_of_staying_imageless(
        self, services
    ):
        """A pre-image-era article, or one left imageless by a save that failed part way before
        save_article became crash-safe, must get a real sourcing attempt -- not be treated as "no
        images" being the answer."""
        services.article.images = []

        await reprocess_articles.reprocess()

        assert services.run_critic_loop.await_args.kwargs["initial_images"] is None

    async def test_never_strips_a_published_article_of_all_its_images(self, services):
        services.article.images = [make_image()]
        services.run_critic_loop.return_value = _approved(make_article())

        await reprocess_articles.reprocess()

        services.service.save_article.assert_not_awaited()

    async def test_no_scraped_content_skips_the_article(self, services):
        services.scraper.search_and_scrape.return_value = []

        updated = await reprocess_articles.reprocess()

        services.run_critic_loop.assert_not_awaited()
        services.service.save_article.assert_not_awaited()
        assert updated == 0

    async def test_a_failure_for_one_article_does_not_stop_the_batch(self, services):
        second_article = make_article("art_20260102_001", "Second")
        services.service.list_recent_articles = AsyncMock(side_effect=[
            [services.article, second_article], [],
        ])
        services.run_critic_loop.side_effect = [Exception("LLM provider down"), _approved(second_article)]

        updated = await reprocess_articles.reprocess()

        assert services.service.save_article.await_count == 1
        services.service.save_article.assert_awaited_once_with(second_article)
        assert updated == 1

    async def test_a_save_failure_for_one_article_does_not_stop_the_batch(self, services):
        """E.g. a hosted project whose PostgREST schema cache hasn't picked up a new column
        yet -- must not abort articles after the one that failed to save."""
        second_article = make_article("art_20260102_001", "Second")
        services.service.list_recent_articles = AsyncMock(side_effect=[
            [services.article, second_article], [],
        ])
        services.run_critic_loop.side_effect = [
            _approved(services.article), _approved(second_article),
        ]
        services.service.save_article = AsyncMock(side_effect=[Exception("schema cache stale"), None])

        updated = await reprocess_articles.reprocess()

        assert services.service.save_article.await_count == 2
        assert updated == 1

    async def test_does_not_save_when_the_critic_does_not_approve_after_reprocessing(self, services):
        # A rejected round (never approved, or a revision that broke structural validity) must
        # never overwrite a working published article with a worse one.
        rejected = (services.article, CriticReview(approved=False, summary="still broken", issues=[]), 2)
        services.run_critic_loop.return_value = rejected

        updated = await reprocess_articles.reprocess()

        services.service.save_article.assert_not_awaited()
        assert updated == 0

    async def test_logs_whether_the_image_was_replaced(self, services, caplog):
        original_image = make_image(index=0)
        services.article.images = [original_image]
        replaced_article = make_article(images=[make_image(index=1)])
        services.run_critic_loop.return_value = _approved(replaced_article, rounds=2)

        with caplog.at_level(logging.INFO, logger="reprocess_articles"):
            await reprocess_articles.reprocess()

        [entry] = [r for r in caplog.records if "Reprocessed" in r.getMessage()]
        assert "image replaced" in entry.getMessage()
        assert "round 2" in entry.getMessage()

    async def test_logs_image_unchanged_when_it_was_not_replaced(self, services, caplog):
        with caplog.at_level(logging.INFO, logger="reprocess_articles"):
            await reprocess_articles.reprocess()

        [entry] = [r for r in caplog.records if "Reprocessed" in r.getMessage()]
        assert "image unchanged" in entry.getMessage()


class TestIds:
    async def test_reprocesses_only_the_named_articles(self, services):
        services.service.get_article_by_id = AsyncMock(side_effect=lambda article_id, include_unpublished: (
            services.article if article_id == services.article.id else None))

        updated = await reprocess_articles.reprocess(ids=[services.article.id, "art_missing"])

        services.service.list_recent_articles.assert_not_awaited()
        assert [c.args[0] for c in services.service.get_article_by_id.await_args_list] == [
            services.article.id, "art_missing"]
        services.service.save_article.assert_awaited_once_with(services.article)
        assert updated == 1


class TestAssignEras:
    async def test_gives_an_era_to_each_article_without_a_listed_one(self, services):
        services.article.era = "2600 BCE - 1900 BCE"

        updated = await reprocess_articles.assign_eras()

        services.generator.choose_era.assert_awaited_once_with(services.article)
        services.service.save_article.assert_awaited_once_with(services.article)
        assert services.article.era == "Indus Valley"
        assert updated == 1

    async def test_never_rescrapes_or_reviews(self, services):
        await reprocess_articles.assign_eras()

        services.scraper.search_and_scrape.assert_not_awaited()
        services.run_critic_loop.assert_not_awaited()

    async def test_leaves_an_article_with_a_listed_era_alone(self, services):
        services.article.era = "Maurya Empire"

        updated = await reprocess_articles.assign_eras()

        services.generator.choose_era.assert_not_awaited()
        services.service.save_article.assert_not_awaited()
        assert updated == 0

    async def test_a_failure_for_one_article_does_not_stop_the_batch(self, services):
        second = make_article("art_20260102_001", "Second")
        services.service.list_recent_articles = AsyncMock(side_effect=[[services.article, second], []])
        services.generator.choose_era.side_effect = [Exception("not an era on the list"), "Gupta Empire"]

        updated = await reprocess_articles.assign_eras()

        services.service.save_article.assert_awaited_once_with(second)
        assert services.article.era == ""
        assert updated == 1

    async def test_a_save_failure_is_not_counted(self, services):
        services.service.save_article = AsyncMock(side_effect=Exception("network"))

        assert await reprocess_articles.assign_eras() == 0

    async def test_only_the_named_articles(self, services):
        services.service.get_article_by_id = AsyncMock(return_value=services.article)

        await reprocess_articles.assign_eras(ids=[services.article.id])

        services.service.list_recent_articles.assert_not_awaited()
        services.service.get_article_by_id.assert_awaited_once_with(services.article.id, include_unpublished=True)


class TestMain:
    def test_exits_zero(self):
        with patch("reprocess_articles.reprocess", new_callable=AsyncMock) as reprocess, \
                patch("reprocess_articles.configure_logging"):
            reprocess.return_value = 0
            assert reprocess_articles.main([]) == 0
        reprocess.assert_awaited_once_with(None)

    def test_ids_are_passed_through(self):
        with patch("reprocess_articles.reprocess", new_callable=AsyncMock) as reprocess, \
                patch("reprocess_articles.configure_logging"):
            reprocess.return_value = 2
            reprocess_articles.main(["--ids", "art_1", "art_2"])
        reprocess.assert_awaited_once_with(["art_1", "art_2"])

    def test_eras_only_assigns_eras_instead_of_reprocessing(self):
        with patch("reprocess_articles.reprocess", new_callable=AsyncMock) as reprocess, \
                patch("reprocess_articles.assign_eras", new_callable=AsyncMock) as assign_eras, \
                patch("reprocess_articles.configure_logging"):
            assign_eras.return_value = 1
            assert reprocess_articles.main(["--eras-only", "--ids", "art_1"]) == 0
        assign_eras.assert_awaited_once_with(["art_1"])
        reprocess.assert_not_awaited()
