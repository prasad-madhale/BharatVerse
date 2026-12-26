"""
CLI entrypoint to publish a draft the pipeline kept because its review failed (see scrapper/drafts.py), with any changes
the owner made to its text in Supabase. The "Publish a draft" workflow runs it; nothing runs it by itself.

Usage (from the repo root or from scrapper/):
    python scrapper/publish_draft.py 20261224-053000-battle-of-plassey
    python scrapper/publish_draft.py 20261224-053000-battle-of-plassey --publish-on 2026-12-26   # goes live that day (India)
"""

import argparse
import asyncio
import logging
import os
import sys
from datetime import date
from pathlib import Path

# Make both this package (`scrapper`) and the repo root (`common`, `backend`)
# importable regardless of which directory this script is invoked from.
_SCRAPPER_DIR = Path(__file__).resolve().parent
_REPO_ROOT = _SCRAPPER_DIR.parent
for _path in (_SCRAPPER_DIR, _REPO_ROOT):
    if str(_path) not in sys.path:
        sys.path.insert(0, str(_path))

from backend.services.article_service import ArticleService  # noqa: E402
from common.logging_config import configure_logging  # noqa: E402
from common.publishing import article_id, ist_today, next_sequence  # noqa: E402
from scrapper.content_validator import ContentValidator  # noqa: E402
from scrapper.drafts import DraftError, DraftStore  # noqa: E402
from scrapper.topic_recovery import is_covered, recover_topic  # noqa: E402

logger = logging.getLogger("publish_draft")  # not __name__, which is "__main__" when run directly


async def publish(name: str, publish_on: date | None = None) -> str:
    """Publishes the draft on `publish_on` (default: today in India), deletes it, and returns the article's id."""
    day = publish_on or ist_today()
    if day < ist_today():
        raise DraftError(f"{day} is in the past; give today or a later day")

    drafts, article_service = DraftStore(), ArticleService()
    article = drafts.load(name)
    valid, issues = ContentValidator().validate(article)
    if not valid:
        logger.warning(f"Publishing '{article.title}' as asked, though it misses the pipeline's own bar: {issues}")

    topic = recover_topic(article)
    if is_covered(topic, await article_service.list_topics()):
        logger.warning(f"Publishing '{article.title}' as asked, though '{topic}' already has an article")

    # Numbered afresh: another article may have taken the draft's own id since
    schedule = await article_service.list_schedule(day)
    article = article.model_copy(update={
        "id": article_id(day, next_sequence(schedule, day)), "publication_date": day, "topic": topic,
    })
    await article_service.save_article(article)
    try:
        drafts.delete(name)
    except Exception:
        logger.warning(f"Published {article.id}, but could not delete its draft {name}; delete it by hand", exc_info=True)
    return article.id


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Publish a draft the pipeline kept because its review failed.")
    parser.add_argument("name", help="The draft's file name in the article-drafts bucket, with or without .md.")
    parser.add_argument(
        "--publish-on", type=date.fromisoformat, metavar="YYYY-MM-DD",
        help="The day it goes live, in India (default: today); a later day schedules it.",
    )
    args = parser.parse_args(argv)
    configure_logging(os.environ.get("LOG_LEVEL", "INFO").upper(), "publish_draft", "scrapper", "backend", "common")
    try:
        published = asyncio.run(publish(args.name.strip().removesuffix(".md"), args.publish_on))
    except DraftError as e:
        logger.error(str(e))
        return 1
    logger.info(f"Published {published}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
