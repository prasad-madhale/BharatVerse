"""
Article data models shared by scrapper/ (generation) and backend/ (storage
and API responses) -- kept in one place so the two services can't drift
apart on what an "Article" looks like.
"""

from datetime import datetime, date
from typing import Optional, List
import re

from pydantic import BaseModel, Field, field_validator


class Citation(BaseModel):
    """
    Represents a citation/reference in an article.
    """
    text: str = Field(
        ...,
        description="The citation text or description",
    )
    source_url: str = Field(
        ...,
        description="The URL of the source",
    )
    source_name: str = Field(
        ...,
        description="The name of the source (e.g., 'Wikipedia', 'Archive.org')",
    )
    accessed_date: datetime = Field(
        ...,
        description="When the source was accessed",
    )


class ArticleImage(BaseModel):
    """
    An image attached to an article, sourced from an openly-licensed provider
    (Wikipedia/Wikimedia Commons) and re-hosted in our own Supabase Storage.
    """
    url: str = Field(
        ...,
        description="Our own Supabase Storage URL, not the source's",
    )
    alt_text: str = Field(
        ...,
        description="Accessible description of the image",
    )
    caption: Optional[str] = Field(
        default=None,
        description="Optional caption shown under the image",
    )
    credit: str = Field(
        ...,
        description="Human-readable credit, e.g. 'Artist Name via Wikimedia Commons'",
    )
    source_url: str = Field(
        ...,
        description="The Commons/Wikipedia file page, for attribution",
    )
    license: str = Field(
        ...,
        description="e.g. 'CC BY-SA 4.0', 'Public domain'",
    )
    width: int = Field(
        ...,
        description="The source image's real pixel width, for aspect-ratio-correct rendering",
    )
    height: int = Field(
        ...,
        description="The source image's real pixel height, for aspect-ratio-correct rendering",
    )


class Section(BaseModel):
    """
    Represents a section within an article.
    """
    heading: str = Field(
        ...,
        description="The section heading",
    )
    content: str = Field(
        ...,
        description="The section content in Markdown format",
    )
    order: int = Field(
        ...,
        description="The order of this section in the article",
    )


def tag_slug(tag: str) -> str:
    """A tag as it is stored: lowercase words joined by hyphens ("Mauryan Empire" -> "mauryan-empire")."""
    return "-".join(re.findall(r"[a-z0-9]+", tag.lower().replace("'", "").replace("’", "")))


class Article(BaseModel):
    """
    Represents a complete historical article with all metadata.
    Matches the design document schema for BharatVerse MVP.
    """
    id: str = Field(
        ...,
        description="Unique article identifier (format: art_YYYYMMDD_NNN)",
    )
    title: str = Field(
        ...,
        description="The title of the article",
    )
    summary: str = Field(
        ...,
        description="A 2-3 sentence summary of the article",
    )
    content: str = Field(
        ...,
        description="The full article content in Markdown format",
    )
    sections: List[Section] = Field(
        default_factory=list,
        description="Structured sections of the article",
    )
    citations: List[Citation] = Field(
        default_factory=list,
        description="Citations and references used in the article",
    )
    images: List[ArticleImage] = Field(
        default_factory=list,
        description="Images attached to the article: images[0], if present, is the featured image",
    )
    publication_date: date = Field(
        ...,
        description="Publication date of the article",
    )
    reading_time_minutes: int = Field(
        ...,
        description="Estimated reading time in minutes (10-15 for MVP)",
    )
    author: str = Field(
        default="BharatVerse AI",
        description="The author of the article",
    )
    tags: List[str] = Field(
        default_factory=list,
        description="Tags/keywords for categorization (e.g., ['ancient-india', 'mauryan-empire'])",
    )
    era: str = Field(
        default="",
        description="Short label for the historical period covered (e.g. 'Gupta Empire', "
        "'Colonial India'). Empty for articles published before this field existed.",
    )
    topic: str = Field(
        default="",
        description="What it is about: the title of the Wikipedia page it was written from (e.g. 'Battle of Plassey'), "
        "so the pipeline does not write about it again. Empty if not recorded.",
    )
    image_url: Optional[str] = Field(
        default=None,
        description="URL of the featured image for the article",
    )
    created_at: datetime = Field(
        default_factory=datetime.now,
        description="When the article was created",
    )
    updated_at: datetime = Field(
        default_factory=datetime.now,
        description="When the article was last updated",
    )

    @field_validator("tags")
    @classmethod
    def _tags_as_slugs(cls, tags: List[str]) -> List[str]:
        """Stores every tag as a slug, whatever case or spacing the model wrote, once each."""
        return list(dict.fromkeys(slug for slug in map(tag_slug, tags) if slug))
