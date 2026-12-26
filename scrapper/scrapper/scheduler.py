"""
Daily pipeline orchestrator: AI topic selection -> multi-source scrape ->
LLM article generation -> automated validation -> editorial critic review ->
Supabase persistence.

Replaces Phase 0's hardcoded-topic runner (see docs/roadmap.md, Phase 4).
Human-in-the-loop review is explicitly deferred; ContentValidator's structural
checks and ArticleCritic's editorial review stand in for it for now.
"""

import logging
from asyncio import sleep
from datetime import date, timedelta
from time import perf_counter

from backend.services.article_service import ArticleService
from common.config import get_llm_settings
from common.models import Article, ArticleImage
from common.publishing import PUBLISHED, ist_today, next_sequence
from scrapper.article_critic import ArticleCritic, CriticIssue, CriticReview, critic_metrics, image_label
from scrapper.article_generator import ArticleGenerator
from scrapper.content_validator import ContentValidator, article_metrics
from scrapper.drafts import DRAFTS_BUCKET, Draft, DraftStore
from scrapper.image_sourcing import ImageSourcer
from scrapper.models.article import ScrapedContent
from scrapper.topic_generator import TopicGenerator
from scrapper.topic_recovery import is_covered, source_topic
from scrapper.web_scraper import WebScraper

logger = logging.getLogger(__name__)

SOURCES = ["wikipedia", "archive_org", "new_world_encyclopedia", "indian_culture"]
MAX_GENERATION_ATTEMPTS = 3
GENERATION_BACKOFF_SECONDS = 5  # doubles after each failed attempt: 5 s, then 10 s
CRITIC_MAX_ROUNDS = 4  # up to 3 revisions per generation attempt, before falling back to a fresh attempt


async def run_daily_pipeline(count: int = 1, publish_on: date | None = None, backlog: int = 0) -> int:
    """
    Generate and publish `count` new article(s) on `publish_on` (default: today in India; a later day schedules them),
    or with `backlog`, one on each of the next `backlog` days after today that have no published article. Each is on a
    topic not already covered by an existing article. Returns how many were published.

    A single topic failing (unscrapable, generation or validation failing on
    every attempt, or anything else going wrong) is logged with its traceback
    and skipped -- it never aborts the rest of the batch.
    """
    article_service = ArticleService()
    topic_generator = TopicGenerator()
    scraper = WebScraper()
    generator = ArticleGenerator()
    validator = ContentValidator()
    critic = ArticleCritic() if get_llm_settings().critic_enabled else None
    image_sourcer = ImageSourcer() if get_llm_settings().image_sourcing_enabled else None

    today = ist_today()
    schedule = await article_service.list_schedule(min(publish_on or today, today))
    slots = _backlog_slots(schedule, today, backlog) if backlog else _day_slots(schedule, publish_on or today, count)

    covered_topics = await article_service.list_topics()
    topics = await topic_generator.generate_topics(count=len(slots), covered_topics=covered_topics)

    published = 0
    for topic, (day, sequence) in zip(topics, slots):
        try:
            article = await _generate_and_publish_one(
                topic, day=day, sequence=sequence, scraper=scraper, generator=generator,
                validator=validator, critic=critic, image_sourcer=image_sourcer,
                article_service=article_service, covered_topics=covered_topics,
            )
        except Exception:
            logger.exception(f"Unexpected error on '{topic}', skipping")
            continue
        if article is not None:
            published += 1
            covered_topics = [*covered_topics, article.topic]
    return published


def _day_slots(schedule: list[dict], day: date, count: int) -> list[tuple[date, int]]:
    """`count` articles on `day`, numbered after any it already has, so none is overwritten."""
    first = next_sequence(schedule, day)
    return [(day, sequence) for sequence in range(first, first + count)]


def _backlog_slots(schedule: list[dict], today: date, count: int) -> list[tuple[date, int]]:
    """One article on each of the next `count` days after `today` with no published article (a withdrawn one leaves
    its day free)."""
    taken = {row["date"] for row in schedule if row["status"] == PUBLISHED}
    slots, day = [], today
    while len(slots) < count:
        day += timedelta(days=1)
        if day not in taken:
            slots.append((day, next_sequence(schedule, day)))
    return slots


async def _generate_and_publish_one(
    topic: str,
    day: date,
    sequence: int,
    scraper: WebScraper,
    generator: ArticleGenerator,
    validator: ContentValidator,
    critic: ArticleCritic | None,
    image_sourcer: ImageSourcer | None,
    article_service: ArticleService,
    covered_topics: list[str],
) -> Article | None:
    """Returns the published article, or None if the topic did not end in one."""
    logger.info(f"Scraping '{topic}' from {SOURCES}...")
    scraped = await scraper.search_and_scrape(topic, sources=SOURCES)
    if not scraped:
        logger.warning(f"No content scraped for '{topic}', skipping")
        return None
    logger.info(f"Scraped {len(scraped)} page(s) for '{topic}'")

    # Another name for a covered topic ("Rani Lakshmibai") shows only now, as the page it led to ("Rani of Jhansi")
    page_topic = source_topic(scraped)
    if page_topic is None:
        logger.warning(f"No Wikipedia page scraped for '{topic}', so it could be a repeat, skipping")
        return None
    if is_covered(page_topic, covered_topics):
        logger.warning(f"'{topic}' is '{page_topic}', which already has an article, skipping")
        return None

    drafts: list[Draft] = []
    article = await _generate_valid_article(
        scraped, topic, day, sequence, generator, validator, critic, image_sourcer, drafts
    )
    if article is None:
        logger.error(f"Giving up on '{topic}' after {MAX_GENERATION_ATTEMPTS} attempt(s)")
        _keep_best_draft(drafts, topic)
        return None

    await article_service.save_article(article)
    when = "" if day <= ist_today() else f", scheduled for {day.isoformat()}"
    logger.info(f"Published {article.id}: {article.title} ({len(article.images)} image(s){when})")
    return article


def _keep_best_draft(drafts: list[Draft], topic: str) -> None:
    """Keep the most publishable of a failed topic's drafts for the owner; readers never see it."""
    if not drafts:
        return
    try:
        name = DraftStore().save(min(drafts, key=lambda draft: draft.badness), topic)
    except Exception:
        logger.exception(f"Could not keep a draft of '{topic}'")
        return
    logger.warning(f"Kept the best draft of '{topic}', unpublished, as {name}.md in the {DRAFTS_BUCKET} bucket")


async def _generate_valid_article(
    scraped: list[ScrapedContent],
    topic: str,
    day: date,
    sequence: int,
    generator: ArticleGenerator,
    validator: ContentValidator,
    critic: ArticleCritic | None,
    image_sourcer: ImageSourcer | None,
    drafts: list[Draft],
) -> Article | None:
    """
    Generate an article, validate it, and (if a critic is configured) have it
    reviewed and revised until the critic approves, trying up to
    MAX_GENERATION_ATTEMPTS times. An error while generating or reviewing
    (unusable LLM output, or the provider itself failing, say a rate limit)
    waits with exponential backoff before the next attempt. An article that fails
    validation (too short, say) goes back to the writer once; if it still fails, or
    the critic rejects it, a fresh generation follows at once, since the output was
    delivered and the next draw may simply be better. The quality
    metrics of every attempt's article, accepted or not, are logged. Returns
    None if every attempt fails. Each structurally valid article that is not
    approved is added to `drafts`.
    """
    for attempt in range(1, MAX_GENERATION_ATTEMPTS + 1):
        started = perf_counter()
        try:
            article = await generator.generate_article(scraped, topic=topic, sequence=sequence, publication_date=day)
            valid, issues = validator.validate(article)
            if not valid:
                logger.warning(f"Draft of '{topic}' sent back to the writer (attempt {attempt}): {issues}")
                article = await generator.revise_article(
                    article, scraped_content=scraped, topic=topic, feedback=CriticReview(
                        approved=False, summary="Fails structural validation", issues=[_structural_issue(issues)]))
                valid, issues = validator.validate(article)
        except Exception as e:
            logger.warning(
                f"Generation failed for '{topic}' (attempt {attempt} of {MAX_GENERATION_ATTEMPTS}): {e}",
                exc_info=True,
            )
            await _back_off(attempt)
            continue

        if not valid:
            measured = {
                "topic": topic, "attempt": attempt, "valid": False, **article_metrics(article),
                "generation_seconds": round(perf_counter() - started, 1),
            }
            logger.warning(f"Validation failed for '{topic}' (attempt {attempt}): {issues}", extra=measured)
            continue

        review: CriticReview | None = None
        rounds = 0
        approved = True
        draft = Draft(article)
        if critic is not None:
            try:
                article, review, rounds = await run_critic_loop(
                    article, scraped, topic, generator, validator, critic, image_sourcer, draft=draft
                )
            except Exception as e:
                logger.warning(
                    f"Review or revision failed for '{topic}' (attempt {attempt} of {MAX_GENERATION_ATTEMPTS}): {e}",
                    exc_info=True,
                )
                draft.problem = f"The review or a revision failed: {e}"
                drafts.append(draft)
                await _back_off(attempt)
                continue
            approved = review.approved
        elif image_sourcer is not None:
            # No critic means no cohesion check to react to -- just source once, same as
            # before this pipeline could re-source on a cohesion failure.
            _set_images(article, await _source_images(image_sourcer, article, topic))

        measured = {
            "topic": topic, "attempt": attempt, "valid": approved, **article_metrics(article),
            "generation_seconds": round(perf_counter() - started, 1),
        }
        if review is not None:
            measured.update(critic_metrics(review, rounds))

        if approved:
            logger.info(f"Generated '{topic}' (attempt {attempt}): {measured['word_count']} words", extra=measured)
            return article
        logger.warning(
            f"Critic did not approve '{topic}' after {rounds} round(s) (attempt {attempt}): {review.summary}",
            extra=measured,
        )
        drafts.append(draft)

    return None


def _structural_issue(problems: list[str]) -> CriticIssue:
    """ContentValidator's findings as an issue the writer can act on."""
    return CriticIssue(
        category="structure", severity="major", location="overall",
        detail=f"Fails structural validation: {'; '.join(problems)}",
        suggestion="Fix each of these. If it is too short, develop the sections with more facts from the source material, "
                   "never with filler; if too long, trim. Take the era from the list.",
    )


async def _back_off(attempt: int) -> None:
    """Wait after a failed attempt, twice as long each time; not after the last, which nothing follows."""
    if attempt < MAX_GENERATION_ATTEMPTS:
        await sleep(GENERATION_BACKOFF_SECONDS * 2 ** (attempt - 1))


async def run_critic_loop(
    article: Article,
    scraped: list[ScrapedContent],
    topic: str,
    generator: ArticleGenerator,
    validator: ContentValidator,
    critic: ArticleCritic,
    image_sourcer: ImageSourcer | None = None,
    initial_images: list[ArticleImage] | None = None,
    draft: Draft | None = None,
) -> tuple[Article, CriticReview, int]:
    """
    Up to CRITIC_MAX_ROUNDS review/revise cycles. Public (not scheduler-internal) so
    reprocess_articles.py can run existing articles through the exact same loop.

    If image_sourcer is given, images are sourced (from initial_images if provided, else
    freshly) before the first round, and every round also runs critic.review_image_cohesion
    over all of them (not just the featured image) -- a cohesion failure is folded into the
    round's issues like any other major issue, and triggers a full re-source (excluding every
    filename rejected so far), not a partial swap. Images still rejected in the last round are
    dropped rather than losing an approved text over them. A text revision that breaks structural
    validity ends the loop early (rejected).

    `draft`, if given, follows the latest valid text and the last review, so neither is lost if this raises or a revision
    breaks the text.
    """
    draft = draft or Draft(article)
    if image_sourcer is not None:
        _set_images(article, (
            initial_images if initial_images is not None
            else await _source_images(image_sourcer, article, topic)
        ))

    excluded_filenames: set[str] = set()
    text_review: CriticReview | None = None  # kept until the text changes, so an approved text is not judged again
    for round_num in range(1, CRITIC_MAX_ROUNDS + 1):
        if text_review is None:
            text_review = await critic.review(article, scraped_content=scraped, topic=topic)

            # critic.review() only judges grounding/neutrality/etc., never word count or section
            # count -- the live pipeline's caller already guarantees the article is structurally
            # valid before the first round, but a caller starting from an existing article (e.g.
            # reprocess_articles.py, re-running one published before today's word-count bar) makes
            # no such guarantee, so check it here too rather than silently approving a too-short
            # or too-long draft the critic itself has no way to catch.
            struct_valid, struct_issues = validator.validate(article)
            if not struct_valid:
                text_review.approved = False
                text_review.issues = text_review.issues + [_structural_issue(struct_issues)]

            draft.review, draft.changed_since_review = text_review, False

        review = text_review.model_copy()
        image_issues: list[CriticIssue] = []
        if article.images:
            image_issues = await critic.review_image_cohesion(article, article.images)
            if image_issues:
                review.issues = review.issues + image_issues
                review.approved = False
        draft.review, draft.changed_since_review = review, False

        if round_num == CRITIC_MAX_ROUNDS and text_review.approved and image_issues:
            rejected = _rejected_images(article.images, image_issues)
            logger.warning(f"Dropping {len(rejected)} image(s) of '{topic}' still rejected in the last round")
            _set_images(article, [image for image in article.images if image not in rejected])
            return article, text_review, round_num

        if review.approved or round_num == CRITIC_MAX_ROUNDS:
            return article, review, round_num

        if not text_review.approved:
            current_images = article.images
            article = await generator.revise_article(article, scraped_content=scraped, topic=topic, feedback=review)
            # revise_article rebuilds the Article from scratch and doesn't carry images over.
            _set_images(article, current_images)
            text_review = None
            valid, issues = validator.validate(article)
            if not valid:
                logger.warning(f"Revision of '{topic}' broke structural validity (round {round_num}): {issues}")
                return article, review, round_num
            draft.article, draft.changed_since_review = article, True

        if image_issues and image_sourcer is not None:
            excluded_filenames.update(_commons_filename(i) for i in _rejected_images(article.images, image_issues))
            _set_images(article, await _source_images(image_sourcer, article, topic, exclude=excluded_filenames))
            draft.changed_since_review = True

    return article, review, round_num


async def _source_images(
    image_sourcer: ImageSourcer, article: Article, topic: str, exclude: set[str] = frozenset()
) -> list[ArticleImage]:
    """A sourcing failure (network error, nothing usable found) leaves the article with no
    images rather than losing an otherwise-good, critic-approved article over it."""
    try:
        return await image_sourcer.source_images(article, topic, exclude=exclude)
    except Exception:
        logger.warning(f"Image sourcing failed for '{topic}', publishing without images", exc_info=True)
        return []


def _set_images(article: Article, images: list[ArticleImage]) -> None:
    """Give the article these images, the first of them featured."""
    article.images = images
    article.image_url = images[0].url if images else None


def _rejected_images(images: list[ArticleImage], image_issues: list[CriticIssue]) -> list[ArticleImage]:
    """The images that review_image_cohesion's issues are about."""
    failing_locations = {issue.location for issue in image_issues}
    return [image for index, image in enumerate(images) if image_label(index) in failing_locations]


def _commons_filename(image: ArticleImage) -> str:
    """The Commons file title: the last path segment of source_url, as image_sourcing.py's _host built it."""
    return image.source_url.rsplit("/", 1)[-1]
