"""
What an article is about, as opposed to its title.

An article's .title is an LLM-written headline (e.g. "Haldighati, 1576: The Battle Nobody Can
Agree On"), not the title of the Wikipedia page it was generated from ("Battle of Haldighati").
The pipeline needs the real one to never repeat a topic, and image_sourcing.py's Wikipedia lookup
and a re-scrape for reprocess_articles.py need it to find the page again.
"""

from urllib.parse import unquote

from common.models import Article, tag_slug
from scrapper.models.article import ScrapedContent


def source_topic(scraped_content: list[ScrapedContent]) -> str | None:
    """The title of the scraped Wikipedia page, or None if there is none."""
    return next((page.title for page in scraped_content if page.metadata.get("source") == "wikipedia"), None)


def is_covered(topic: str, covered_topics: list[str]) -> bool:
    """Whether `topic` is one of `covered_topics`, however either is capitalised or punctuated."""
    return tag_slug(topic) in map(tag_slug, covered_topics)


def recover_topic(article: Article) -> str:
    """The article's recorded topic, or for one without it, the title in its Wikipedia citation, or
    failing that, its own (LLM-written headline) title."""
    if article.topic:
        return article.topic
    for citation in article.citations:
        if citation.source_name == "wikipedia":
            title = citation.source_url.rstrip("/").rsplit("/", 1)[-1]
            return unquote(title).replace("_", " ")
    return article.title
