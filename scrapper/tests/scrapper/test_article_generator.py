"""
Unit tests for ArticleGenerator.

Tests prompt construction, LLM response parsing, and article assembly
with a mocked LLM provider (no real API calls).
"""

import json
from datetime import date, datetime, timezone

from unittest.mock import MagicMock

import pytest

from common.eras import ERAS
from common.models import Article
from common.publishing import ist_today
from scrapper.article_critic import CriticIssue, CriticReview
from scrapper.article_generator import ArticleGenerationError, ArticleGenerator
from scrapper.models.article import ScrapedContent

VALID_LLM_RESPONSE = json.dumps({
    "title": "The Rise of the Mauryan Empire",
    "summary": "A look at how Chandragupta Maurya unified much of India.",
    "sections": [
        {"heading": "Origins", "content": "The Mauryan Empire began " + ("word " * 800)},
        {"heading": "Legacy", "content": "Its legacy shaped India " + ("word " * 800)},
    ],
    "tags": ["mauryan-empire", "ancient-india"],
})


def make_scraped_content(source_url="https://en.wikipedia.org/wiki/Mauryan_Empire", source="wikipedia"):
    return ScrapedContent(
        source_url=source_url,
        title="Mauryan Empire",
        raw_text="The Mauryan Empire was a geographically extensive empire in ancient India.",
        images=[],
        metadata={"source": source},
        scraped_at=datetime(2026, 1, 1, tzinfo=timezone.utc),
    )


class FakeLLMProvider:
    """Minimal stand-in for common.llm_provider.LLMProvider."""

    def __init__(self, response: str):
        self.response = response
        self.last_prompt = None
        self.last_effort = None
        self.last_max_tokens = None

    async def generate_text(self, prompt: str, max_tokens: int = 4000, effort: str | None = None) -> str:
        self.last_prompt = prompt
        self.last_effort = effort
        self.last_max_tokens = max_tokens
        return self.response


class TestGenerateArticle:
    @pytest.mark.asyncio
    async def test_generates_article_from_valid_response(self):
        generator = ArticleGenerator(llm_provider=FakeLLMProvider(VALID_LLM_RESPONSE))
        scraped = [make_scraped_content()]

        article = await generator.generate_article(scraped, topic="Mauryan Empire")

        assert article.title == "The Rise of the Mauryan Empire"
        assert article.summary.startswith("A look at how Chandragupta")
        assert len(article.sections) == 2
        assert article.sections[0].order == 1
        assert article.sections[1].order == 2
        assert "Origins" in article.content
        assert "Legacy" in article.content
        assert article.tags == ["mauryan-empire", "ancient-india"]
        assert article.publication_date == ist_today()  # the day turns for readers in India
        assert article.id == f"art_{ist_today().strftime('%Y%m%d')}_001"

    @pytest.mark.asyncio
    async def test_reading_time_derived_from_word_count(self):
        generator = ArticleGenerator(llm_provider=FakeLLMProvider(VALID_LLM_RESPONSE))
        article = await generator.generate_article([make_scraped_content()], topic="Mauryan Empire")

        # ~1600 words of content -> reading_time_minutes should be > 0 and roughly proportional
        assert article.reading_time_minutes >= 1

    @pytest.mark.asyncio
    async def test_records_the_wikipedia_page_title_as_the_topic(self):
        generator = ArticleGenerator(llm_provider=FakeLLMProvider(VALID_LLM_RESPONSE))

        article = await generator.generate_article([make_scraped_content()], topic="Mauryas")

        assert article.topic == "Mauryan Empire"

    @pytest.mark.asyncio
    async def test_citations_built_from_scraped_content_not_llm(self):
        generator = ArticleGenerator(llm_provider=FakeLLMProvider(VALID_LLM_RESPONSE))
        scraped = [
            make_scraped_content("https://en.wikipedia.org/wiki/X", "wikipedia"),
            make_scraped_content("https://archive.org/details/Y", "archive_org"),
        ]

        article = await generator.generate_article(scraped, topic="X")

        assert len(article.citations) == 2
        assert article.citations[0].source_url == "https://en.wikipedia.org/wiki/X"
        assert article.citations[0].source_name == "wikipedia"
        assert article.citations[1].source_url == "https://archive.org/details/Y"
        assert article.citations[1].source_name == "archive_org"

    @pytest.mark.asyncio
    @pytest.mark.parametrize("named, cited", [
        (["https://en.wikipedia.org/wiki/X"], ["https://en.wikipedia.org/wiki/X"]),
        (["https://archive.org/details/Y"], ["https://en.wikipedia.org/wiki/X", "https://archive.org/details/Y"]),
        ("https://en.wikipedia.org/wiki/X", ["https://en.wikipedia.org/wiki/X", "https://archive.org/details/Y"]),
        (["https://invented.example"], ["https://en.wikipedia.org/wiki/X", "https://archive.org/details/Y"]),
    ])
    async def test_cites_the_scraped_sources_the_writer_names_or_all_if_it_names_none(self, named, cited):
        response = json.dumps({**json.loads(VALID_LLM_RESPONSE), "sources": named})
        generator = ArticleGenerator(llm_provider=FakeLLMProvider(response))
        scraped = [
            make_scraped_content("https://en.wikipedia.org/wiki/X", "wikipedia"),
            make_scraped_content("https://archive.org/details/Y", "archive_org"),
        ]

        article = await generator.generate_article(scraped, topic="X")

        assert [c.source_url for c in article.citations] == cited

    @pytest.mark.asyncio
    async def test_deduplicates_citations_with_same_source_url(self):
        generator = ArticleGenerator(llm_provider=FakeLLMProvider(VALID_LLM_RESPONSE))
        scraped = [
            make_scraped_content("https://en.wikipedia.org/wiki/Dup", "wikipedia"),
            make_scraped_content("https://en.wikipedia.org/wiki/Dup", "wikipedia"),
        ]

        article = await generator.generate_article(scraped, topic="Dup")

        assert len(article.citations) == 1
        assert article.citations[0].source_url == "https://en.wikipedia.org/wiki/Dup"

    @pytest.mark.asyncio
    async def test_strips_markdown_code_fences_from_response(self):
        fenced_response = f"```json\n{VALID_LLM_RESPONSE}\n```"
        generator = ArticleGenerator(llm_provider=FakeLLMProvider(fenced_response))

        article = await generator.generate_article([make_scraped_content()], topic="Mauryan Empire")

        assert article.title == "The Rise of the Mauryan Empire"

    @pytest.mark.asyncio
    async def test_tolerates_literal_newline_inside_json_string_value(self):
        # Regression test: LLMs sometimes emit a raw newline inside a JSON string
        # value instead of the properly-escaped \n -- strict JSON parsing rejects
        # this outright even though the content itself is perfectly usable.
        response_with_raw_newline = VALID_LLM_RESPONSE.replace("shaped India", "shaped\nIndia")
        generator = ArticleGenerator(llm_provider=FakeLLMProvider(response_with_raw_newline))

        article = await generator.generate_article([make_scraped_content()], topic="Mauryan Empire")

        assert "shaped\nIndia" in article.content

    @pytest.mark.asyncio
    async def test_sequence_number_used_in_id(self):
        generator = ArticleGenerator(llm_provider=FakeLLMProvider(VALID_LLM_RESPONSE))

        article = await generator.generate_article([make_scraped_content()], topic="Mauryan Empire", sequence=7)

        assert article.id == f"art_{ist_today().strftime('%Y%m%d')}_007"

    @pytest.mark.asyncio
    async def test_a_scheduled_article_carries_its_day_in_date_and_id(self):
        generator = ArticleGenerator(llm_provider=FakeLLMProvider(VALID_LLM_RESPONSE))

        article = await generator.generate_article(
            [make_scraped_content()], topic="Mauryan Empire", sequence=2, publication_date=date(2026, 10, 20))

        assert article.publication_date == date(2026, 10, 20)
        assert article.id == "art_20261020_002"

    @pytest.mark.asyncio
    async def test_raises_on_empty_scraped_content(self):
        generator = ArticleGenerator(llm_provider=FakeLLMProvider(VALID_LLM_RESPONSE))

        with pytest.raises(ArticleGenerationError, match="no scraped content"):
            await generator.generate_article([], topic="Mauryan Empire")

    @pytest.mark.asyncio
    async def test_raises_on_invalid_json_response(self):
        generator = ArticleGenerator(llm_provider=FakeLLMProvider("not json at all"))

        with pytest.raises(ArticleGenerationError, match="not valid JSON"):
            await generator.generate_article([make_scraped_content()], topic="Mauryan Empire")

    @pytest.mark.asyncio
    async def test_raises_on_missing_required_fields(self):
        incomplete = json.dumps({"title": "Only a title"})
        generator = ArticleGenerator(llm_provider=FakeLLMProvider(incomplete))

        with pytest.raises(ArticleGenerationError, match="missing required field"):
            await generator.generate_article([make_scraped_content()], topic="Mauryan Empire")

    @pytest.mark.asyncio
    async def test_raises_on_malformed_section(self):
        malformed = json.dumps({
            "title": "Title",
            "summary": "Summary",
            "sections": [{"heading": "Only heading, no content"}],
        })
        generator = ArticleGenerator(llm_provider=FakeLLMProvider(malformed))

        with pytest.raises(ArticleGenerationError, match="Section missing"):
            await generator.generate_article([make_scraped_content()], topic="Mauryan Empire")

    @pytest.mark.asyncio
    async def test_prompt_includes_topic_and_source_text(self):
        llm = FakeLLMProvider(VALID_LLM_RESPONSE)
        generator = ArticleGenerator(llm_provider=llm)

        await generator.generate_article([make_scraped_content()], topic="Mauryan Empire")

        assert "Mauryan Empire" in llm.last_prompt
        assert "geographically extensive empire" in llm.last_prompt

    @pytest.mark.asyncio
    async def test_prompt_lists_every_era_oldest_first(self):
        llm = FakeLLMProvider(VALID_LLM_RESPONSE)

        await ArticleGenerator(llm_provider=llm).generate_article([make_scraped_content()], topic="Mauryan Empire")

        assert "; ".join(ERAS) in llm.last_prompt

    @pytest.mark.asyncio
    async def test_era_is_stored_as_the_listed_label(self):
        response = json.loads(VALID_LLM_RESPONSE) | {"era": " maurya  EMPIRE."}
        generator = ArticleGenerator(llm_provider=FakeLLMProvider(json.dumps(response)))

        article = await generator.generate_article([make_scraped_content()], topic="Mauryan Empire")

        assert article.era == "Maurya Empire"

    @pytest.mark.asyncio
    async def test_era_off_the_list_is_kept_for_the_validator_to_reject(self):
        response = json.loads(VALID_LLM_RESPONSE) | {"era": "3rd Century BCE"}
        generator = ArticleGenerator(llm_provider=FakeLLMProvider(json.dumps(response)))

        article = await generator.generate_article([make_scraped_content()], topic="Mauryan Empire")

        assert article.era == "3rd Century BCE"

    @pytest.mark.asyncio
    async def test_prompt_gives_each_source_a_fair_share_of_the_char_budget(self):
        # Regression test: a single oversized source used to be able to consume the
        # entire MAX_SOURCE_CHARS budget via naive concatenate-then-truncate,
        # silently dropping every other source's content from the prompt.
        from scrapper.source_text import MAX_SOURCE_CHARS

        oversized = make_scraped_content(
            source_url="https://en.wikipedia.org/wiki/Some_Unrelated_Long_Page",
            source="wikipedia",
        )
        oversized.raw_text = "x" * (MAX_SOURCE_CHARS * 2)

        distinctive_marker = "THIS_IS_THE_SECOND_SOURCE_CONTENT"
        second_source = make_scraped_content(
            source_url="https://www.newworldencyclopedia.org/entry/Some_Topic",
            source="new_world_encyclopedia",
        )
        second_source.raw_text = distinctive_marker

        llm = FakeLLMProvider(VALID_LLM_RESPONSE)
        generator = ArticleGenerator(llm_provider=llm)

        await generator.generate_article([oversized, second_source], topic="Some Topic")

        assert distinctive_marker in llm.last_prompt

    @pytest.mark.asyncio
    async def test_defaults_to_shared_llm_provider_singleton(self, monkeypatch):
        fake = FakeLLMProvider(VALID_LLM_RESPONSE)
        monkeypatch.setattr("scrapper.article_generator.get_llm_provider", lambda: fake)

        generator = ArticleGenerator()

        assert generator.llm_provider is fake


REVISED_LLM_RESPONSE = json.dumps({
    "title": "The Rise of the Mauryan Empire (Revised)",
    "summary": "A more carefully hedged look at how Chandragupta Maurya unified much of India.",
    "sections": [
        {"heading": "Origins", "content": "The Mauryan Empire began " + ("revised-word " * 800)},
        {"heading": "Legacy", "content": "Its legacy shaped India " + ("revised-word " * 800)},
    ],
    "tags": ["mauryan-empire", "ancient-india"],
})


def make_feedback(detail="An invented statistic appears in Origins"):
    return CriticReview(
        approved=False,
        summary="Needs a grounding fix",
        issues=[
            CriticIssue(
                category="grounding", severity="major", location="Origins",
                detail=detail, suggestion="Remove or soften the unsupported figure",
            )
        ],
    )


class TestMaxTokens:
    @pytest.mark.asyncio
    async def test_generation_and_revision_use_the_configured_ceiling(self, monkeypatch):
        monkeypatch.setattr("scrapper.article_generator.get_llm_settings",
                            lambda: MagicMock(generation_max_tokens=6000))
        llm = FakeLLMProvider(VALID_LLM_RESPONSE)
        generator = ArticleGenerator(llm_provider=llm)

        draft = await generator.generate_article([make_scraped_content()], topic="Mauryan Empire")
        assert llm.last_max_tokens == 6000
        llm.response = REVISED_LLM_RESPONSE
        await generator.revise_article(draft, [make_scraped_content()], topic="Mauryan Empire",
                                       feedback=make_feedback())
        assert llm.last_max_tokens == 6000


class TestReviseArticle:
    @pytest.mark.asyncio
    async def test_preserves_id_and_publication_date(self):
        generator = ArticleGenerator(llm_provider=FakeLLMProvider(VALID_LLM_RESPONSE))
        draft = await generator.generate_article([make_scraped_content()], topic="Mauryan Empire", sequence=3)
        generator.llm_provider.response = REVISED_LLM_RESPONSE

        revised = await generator.revise_article(
            draft, [make_scraped_content()], topic="Mauryan Empire", feedback=make_feedback()
        )

        assert revised.id == draft.id
        assert revised.publication_date == draft.publication_date

    @pytest.mark.asyncio
    async def test_keeps_the_topic(self):
        generator = ArticleGenerator(llm_provider=FakeLLMProvider(VALID_LLM_RESPONSE))
        draft = await generator.generate_article([make_scraped_content()], topic="Mauryas")

        revised = await generator.revise_article(
            draft, [make_scraped_content()], topic="Mauryas", feedback=make_feedback()
        )

        assert revised.topic == "Mauryan Empire"

    @pytest.mark.asyncio
    async def test_produces_the_revised_content(self):
        generator = ArticleGenerator(llm_provider=FakeLLMProvider(VALID_LLM_RESPONSE))
        draft = await generator.generate_article([make_scraped_content()], topic="Mauryan Empire")
        generator.llm_provider.response = REVISED_LLM_RESPONSE

        revised = await generator.revise_article(
            draft, [make_scraped_content()], topic="Mauryan Empire", feedback=make_feedback()
        )

        assert revised.title == "The Rise of the Mauryan Empire (Revised)"
        assert "revised-word" in revised.content

    @pytest.mark.asyncio
    async def test_citations_rebuilt_from_scraped_content_not_llm(self):
        generator = ArticleGenerator(llm_provider=FakeLLMProvider(VALID_LLM_RESPONSE))
        draft = await generator.generate_article([make_scraped_content()], topic="Mauryan Empire")
        generator.llm_provider.response = REVISED_LLM_RESPONSE
        scraped = [make_scraped_content("https://en.wikipedia.org/wiki/Revised", "wikipedia")]

        revised = await generator.revise_article(draft, scraped, topic="Mauryan Empire", feedback=make_feedback())

        assert len(revised.citations) == 1
        assert revised.citations[0].source_url == "https://en.wikipedia.org/wiki/Revised"

    @pytest.mark.asyncio
    async def test_a_revision_can_drop_a_source(self):
        """A live draft was rejected for a source list that no revision was able to change."""
        scraped = [make_scraped_content(), make_scraped_content("https://archive.org/details/Off", "archive_org")]
        generator = ArticleGenerator(llm_provider=FakeLLMProvider(VALID_LLM_RESPONSE))
        draft = await generator.generate_article(scraped, topic="Mauryan Empire")
        generator.llm_provider.response = json.dumps(
            {**json.loads(REVISED_LLM_RESPONSE), "sources": [scraped[0].source_url]})

        revised = await generator.revise_article(draft, scraped, topic="Mauryan Empire", feedback=make_feedback())

        assert [c.source_url for c in revised.citations] == [scraped[0].source_url]

    @pytest.mark.asyncio
    async def test_a_revision_that_names_no_source_keeps_the_drafts(self):
        """Otherwise a source dropped in one round would come back in the next."""
        scraped = [make_scraped_content(), make_scraped_content("https://archive.org/details/Off", "archive_org")]
        only_wikipedia = json.dumps({**json.loads(VALID_LLM_RESPONSE), "sources": [scraped[0].source_url]})
        generator = ArticleGenerator(llm_provider=FakeLLMProvider(only_wikipedia))
        draft = await generator.generate_article(scraped, topic="Mauryan Empire")
        generator.llm_provider.response = REVISED_LLM_RESPONSE

        revised = await generator.revise_article(draft, scraped, topic="Mauryan Empire", feedback=make_feedback())

        assert [c.source_url for c in revised.citations] == [scraped[0].source_url]

    @pytest.mark.asyncio
    async def test_prompt_includes_feedback_and_original_draft(self):
        generator = ArticleGenerator(llm_provider=FakeLLMProvider(VALID_LLM_RESPONSE))
        draft = await generator.generate_article([make_scraped_content()], topic="Mauryan Empire")
        llm = FakeLLMProvider(REVISED_LLM_RESPONSE)
        generator.llm_provider = llm

        await generator.revise_article(
            draft, [make_scraped_content()], topic="Mauryan Empire",
            feedback=make_feedback("An invented statistic appears in Origins"),
        )

        assert "An invented statistic appears in Origins" in llm.last_prompt
        assert draft.title in llm.last_prompt
        assert "; ".join(ERAS) in llm.last_prompt

    @pytest.mark.asyncio
    async def test_revision_picks_an_era_from_the_list(self):
        generator = ArticleGenerator(llm_provider=FakeLLMProvider(VALID_LLM_RESPONSE))
        draft = await generator.generate_article([make_scraped_content()], topic="Mauryan Empire")
        generator.llm_provider.response = json.dumps(json.loads(REVISED_LLM_RESPONSE) | {"era": "maurya empire"})

        revised = await generator.revise_article(
            draft, [make_scraped_content()], topic="Mauryan Empire", feedback=make_feedback()
        )

        assert revised.era == "Maurya Empire"

    @pytest.mark.asyncio
    async def test_caps_thinking_depth_for_this_bounded_fix_it_task(self):
        """A well-specified "fix these listed issues" task doesn't need open-ended exploratory
        reasoning -- effort="medium" bounds it (see article_generator.py's revise_article)."""
        generator = ArticleGenerator(llm_provider=FakeLLMProvider(VALID_LLM_RESPONSE))
        draft = await generator.generate_article([make_scraped_content()], topic="Mauryan Empire")
        llm = FakeLLMProvider(REVISED_LLM_RESPONSE)
        generator.llm_provider = llm

        await generator.revise_article(
            draft, [make_scraped_content()], topic="Mauryan Empire", feedback=make_feedback()
        )

        assert llm.last_effort == "medium"

    @pytest.mark.asyncio
    async def test_raises_on_invalid_json_response(self):
        generator = ArticleGenerator(llm_provider=FakeLLMProvider(VALID_LLM_RESPONSE))
        draft = await generator.generate_article([make_scraped_content()], topic="Mauryan Empire")
        generator.llm_provider = FakeLLMProvider("not json at all")

        with pytest.raises(ArticleGenerationError, match="not valid JSON"):
            await generator.revise_article(
                draft, [make_scraped_content()], topic="Mauryan Empire", feedback=make_feedback()
            )


def make_published_article(title="The King Who Quit War", summary="Ashoka turned from conquest to dhamma."):
    return Article(
        id="art_20261005_001", title=title, summary=summary, content="Body", sections=[],
        publication_date=date(2026, 10, 5), reading_time_minutes=12, era="3rd Century BCE",
    )


class TestChooseEra:
    @pytest.mark.asyncio
    async def test_returns_the_listed_era_named_in_the_answer(self):
        llm = FakeLLMProvider("Maurya Empire\n")

        era = await ArticleGenerator(llm_provider=llm).choose_era(make_published_article())

        assert era == "Maurya Empire"

    @pytest.mark.asyncio
    async def test_asks_with_the_title_summary_and_every_era(self):
        llm = FakeLLMProvider("Maurya Empire")

        await ArticleGenerator(llm_provider=llm).choose_era(make_published_article())

        assert "The King Who Quit War" in llm.last_prompt
        assert "Ashoka turned from conquest to dhamma." in llm.last_prompt
        assert "; ".join(ERAS) in llm.last_prompt
        assert llm.last_effort == "low"

    @pytest.mark.asyncio
    async def test_raises_when_the_answer_is_not_on_the_list(self):
        generator = ArticleGenerator(llm_provider=FakeLLMProvider("The Mauryan period, roughly 268-232 BCE"))

        with pytest.raises(ArticleGenerationError, match="not an era on the list"):
            await generator.choose_era(make_published_article())
