"""
Unit tests for topic_recovery: an article's topic, from the pages scraped for it or from the
article itself, and whether a topic already has an article.
"""

from datetime import date, datetime, timezone

from common.models import Article, Citation
from scrapper.models.article import ScrapedContent
from scrapper.topic_recovery import is_covered, recover_topic, source_topic


def make_article(title="Mohenjo-daro", citations=()):
    return Article(
        id="art_20260101_001", title=title, summary="A summary.", content="...",
        citations=list(citations),
        publication_date=date(2026, 1, 1), reading_time_minutes=10,
    )


def wikipedia_citation(url="https://en.wikipedia.org/wiki/Mohenjo-daro"):
    return Citation(
        text="Mohenjo-daro", source_url=url, source_name="wikipedia",
        accessed_date=datetime(2026, 1, 1, tzinfo=timezone.utc),
    )


def test_recovers_the_real_title_from_the_wikipedia_citation():
    article = make_article(
        title="Haldighati, 1576: The Battle Nobody Can Agree On",
        citations=[wikipedia_citation("https://en.wikipedia.org/wiki/Battle_of_Haldighati")],
    )

    assert recover_topic(article) == "Battle of Haldighati"


def test_url_decodes_the_title():
    article = make_article(citations=[
        wikipedia_citation("https://en.wikipedia.org/wiki/Rani_ki_Vav%20Stepwell"),
    ])

    assert recover_topic(article) == "Rani ki Vav Stepwell"


def test_falls_back_to_the_articles_own_title_with_no_wikipedia_citation():
    article = make_article(title="A Title With No Wikipedia Source", citations=[
        Citation(text="x", source_url="https://archive.org/details/x", source_name="archive_org",
                 accessed_date=datetime(2026, 1, 1, tzinfo=timezone.utc)),
    ])

    assert recover_topic(article) == "A Title With No Wikipedia Source"


def test_prefers_the_recorded_topic():
    article = make_article(citations=[wikipedia_citation()]).model_copy(update={"topic": "Indus Valley Civilisation"})

    assert recover_topic(article) == "Indus Valley Civilisation"


def scraped_page(title, source):
    return ScrapedContent(source_url="https://example.org", title=title, raw_text="...", metadata={"source": source})


def test_the_source_topic_is_the_wikipedia_page_title():
    pages = [scraped_page("Jhansi ki Rani, a novel", "archive_org"), scraped_page("Rani of Jhansi", "wikipedia")]

    assert source_topic(pages) == "Rani of Jhansi"


def test_there_is_no_source_topic_without_a_wikipedia_page():
    assert source_topic([scraped_page("A pamphlet", "archive_org")]) is None


def test_a_topic_is_covered_whatever_its_case_and_punctuation():
    assert is_covered("mohenjo daro", ["Ashoka", "Mohenjo-daro"])


def test_a_topic_that_only_shares_words_is_not_covered():
    assert not is_covered("Battle of Panipat", ["Battle of Plassey"])
