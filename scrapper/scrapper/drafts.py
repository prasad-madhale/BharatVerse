"""
Articles the pipeline wrote but may not publish, because the reviewer rejected them or never answered, kept for the owner
to read, fix or publish (publish_draft.py).

They live in their own private Storage bucket and never in the `articles` table, so no date arriving can make one public.
Each is two files: `<name>.md`, the text to read and edit with the reviewer's notes under it, and `<name>.json`, the whole
article.
"""

import logging
import re
from dataclasses import dataclass
from datetime import datetime, timezone

from backend.database import get_supabase
from common.models import Article, Section, tag_slug
from scrapper.article_critic import CriticReview, image_label
from scrapper.article_generator import section_fields

logger = logging.getLogger(__name__)

DRAFTS_BUCKET = "article-drafts"
SOURCES_HEADING = "## Sources"
PROBE_FILE = "about-this-bucket.txt"
NOTES_MARKER = "<!-- From this line down is for you, not for readers. Delete a source's or picture's line to leave it out. -->"


class DraftError(Exception):
    """A draft that can't be kept safely, found or read."""


@dataclass
class Draft:
    """An article that is not approved, and why: run_critic_loop keeps it up to date as it reviews and revises."""

    article: Article
    review: CriticReview | None = None  # None: the reviewer never judged it
    changed_since_review: bool = False  # a later revision or new pictures, which the reviewer has not judged
    problem: str = ""  # the error that stopped the review, if one did

    @property
    def badness(self) -> tuple[bool, bool, int]:
        """Sorts the most publishable draft first: reviewed, unchanged since, then fewest major issues."""
        majors = sum(issue.severity == "major" for issue in self.review.issues) if self.review else 0
        return self.review is None, self.changed_since_review, majors


class DraftStore:
    """Keeps drafts in the private bucket, with the service role."""

    def save(self, draft: Draft, topic: str) -> str:
        """Keeps the draft and returns its name."""
        bucket = self._private_bucket()
        name = f"{datetime.now(timezone.utc):%Y%m%d-%H%M%S}-{tag_slug(topic)[:60]}"
        bucket.upload(f"{name}.json", draft.article.model_dump_json().encode(), {"content-type": "application/json"})
        # Not cached, so publishing reads the text as last edited
        bucket.upload(f"{name}.md", draft_text(draft).encode(),
                      {"content-type": "text/markdown;charset=utf-8", "cache-control": "0"})
        return name

    def load(self, name: str) -> Article:
        """The named draft's article, with whatever the owner changed in its text."""
        bucket = self._bucket()
        try:
            article = Article.model_validate_json(bucket.download(f"{name}.json"))
            text = bucket.download(f"{name}.md").decode("utf-8-sig")
        except Exception as e:
            raise DraftError(f"Could not read draft '{name}' from the {DRAFTS_BUCKET} bucket: {e}") from e
        return apply_text(article, text)

    def delete(self, name: str) -> None:
        self._bucket().remove([f"{name}.json", f"{name}.md"])

    @staticmethod
    def _bucket():
        return get_supabase().get_admin_client().storage.from_(DRAFTS_BUCKET)

    def _private_bucket(self):
        """The bucket, created on first use. Raises DraftError if the public key could read what is put in it."""
        storage = get_supabase().get_admin_client().storage
        existing = next((bucket for bucket in storage.list_buckets() if bucket.id == DRAFTS_BUCKET), None)
        if existing is None:
            storage.create_bucket(DRAFTS_BUCKET, options={"public": False})
        elif existing.public:
            raise DraftError(f"The {DRAFTS_BUCKET} bucket is public; make it private in Supabase to keep drafts")

        # A Storage policy written for every bucket would open this one too, so try the public key on a harmless file
        bucket = self._bucket()
        bucket.upload(PROBE_FILE, b"Unpublished article drafts. Keep this bucket private.",
                      {"content-type": "text/plain", "upsert": "true"})
        if get_supabase().get_client().storage.from_(DRAFTS_BUCKET).list():
            raise DraftError(f"A Storage policy lets the public key read the {DRAFTS_BUCKET} bucket; not keeping drafts there")
        return bucket


def draft_text(draft: Draft) -> str:
    """The draft as Markdown: the text to edit, then the marker, the reviewer's notes, sources and pictures."""
    article, review = draft.article, draft.review
    notes = [NOTES_MARKER, "## Why this was not published"]
    if draft.problem:
        notes.append(draft.problem)
    if draft.changed_since_review:
        notes.append("The text or pictures changed after the review below, and the reviewer never judged the change.")
    if review is None:
        notes.append("Neither this text nor its pictures passed a review: check the facts against the sources.")
    else:
        notes.append(review.summary)
        notes += [f"- **{issue.severity}, {issue.category}** ({issue.location}): {issue.detail} Fix: {issue.suggestion}"
                  for issue in review.issues]
    notes.append(SOURCES_HEADING)
    notes += [f"- {citation.text}: {citation.source_url}" for citation in article.citations]
    notes.append("## Pictures")
    notes += [f"- {image_label(index)}, {image.alt_text}: {image.url}" for index, image in enumerate(article.images)]
    return "\n\n".join([_editable_text(article), *notes]) + "\n"


def _lists(notes: str, url: str) -> bool:
    """Whether the notes still have this whole URL, however a Markdown editor bracketed or escaped it."""
    return re.search(re.escape(url) + r"(?![^\s<>()\[\]])", notes.replace("\\", "")) is not None


def _editable_text(article: Article) -> str:
    sections = [f"## {section.heading}\n\n{section.content}" for section in article.sections]
    return "\n\n".join([f"# {article.title}", article.summary, *sections])


def apply_text(article: Article, text: str) -> Article:
    """`article` with the title, summary and sections of an edited draft_text(), without the sources and pictures whose
    lines were deleted from it."""
    text, marker, notes = text.replace("\r\n", "\n").partition(NOTES_MARKER)
    _, heading, kept = notes.rpartition(SOURCES_HEADING)
    if not (marker and heading):
        raise DraftError(f"The draft's text has lost '{NOTES_MARKER}' or '{SOURCES_HEADING}'; put the line back")
    images = [image for image in article.images if _lists(kept, image.url)]
    citations = [citation for citation in article.citations if _lists(kept, citation.source_url)]
    logger.info(f"Sources kept: {len(citations)} of {len(article.citations)}")
    logger.info(f"Pictures kept: {len(images)} of {len(article.images)}")
    article = article.model_copy(update={
        "citations": citations, "images": images, "image_url": images[0].url if images else None,
    })
    if text.strip() == _editable_text(article).replace("\r\n", "\n").strip():
        logger.info(f"The text of '{article.title}' was not edited")
        return article

    head, *parts = f"\n{text.strip()}".split("\n## ")
    title, _, summary = head.strip().partition("\n")
    sections = []
    for order, part in enumerate(parts, start=1):
        heading, _, content = part.partition("\n")
        sections.append(Section(heading=heading.strip(), content=content.strip(), order=order))
    if not (title.startswith("# ") and summary.strip() and sections and all(s.heading and s.content for s in sections)):
        raise DraftError("The draft's text needs a '# ' title, a summary, and '## ' sections that each have text")
    return article.model_copy(update={
        "title": title.removeprefix("# ").strip(), "summary": summary.strip(), **section_fields(sections),
    })
