"""
LLM-powered article generation for the BharatVerse content pipeline.

Turns raw ScrapedContent into a structured, citable Article by prompting
an LLM (via common.llm_provider) for the creative parts (title, summary,
sections, tags) and which sources it used, while this module derives
everything else -- the citations themselves, reading time, content assembly --
directly from the scraped source data rather than trusting the LLM to produce
it accurately.
"""

import logging
from datetime import date, datetime, timezone
from urllib.parse import unquote

import json_repair

from common.config import get_llm_settings
from common.eras import ERAS, canonical_era
from common.llm_provider import LLMProvider, get_llm_provider
from common.models import Article, Citation, Section
from common.publishing import article_id, ist_today
from scrapper.article_critic import CriticReview
from scrapper.models.article import ScrapedContent
from scrapper.source_text import build_source_text
from scrapper.topic_recovery import source_topic

logger = logging.getLogger(__name__)

# Rough words-per-minute reading speed used to derive reading_time_minutes.
# Chosen so the BRD's stated 1500-2500 word target maps to ~10-15 minutes.
WORDS_PER_MINUTE = 150

PROMPT_TEMPLATE = """<source_material>
{source_text}
</source_material>

<role>
You are a historical content curator for BharatVerse, specializing in Indian history. You write for
a Gen Z / young-adult audience who are curious but time-poor: they'll drop off if an article reads
like a textbook, but they'll stay for surprising, vivid, well-told history -- as long as every claim
is true.
</role>

<grounding_rules>
Every factual claim (names, dates, numbers, quotes, cause-and-effect) must be directly supported by
the source material above. Do not add, embellish, or "round up" facts that aren't there.
If the source material is ambiguous, incomplete, or conflicting on a point, say so plainly or omit
the point -- do not resolve the gap by inventing specifics.
Do not invent quotes, statistics, or named individuals that do not appear in the source material.
Vivid language, framing, and narrative structure are encouraged; invented facts are not. When in
doubt, prefer a true, less dramatic sentence over a false, more dramatic one.
</grounding_rules>

<voice_and_style>
Hook readers in the first two sentences -- lead with the most striking, human, or surprising detail
from the source material, not with dynasties/dates/background first.
Write like a smart friend explaining something fascinating, not like an encyclopedia: short,
punchy sentences mixed with longer ones; active voice; concrete imagery over abstract summary.
Connect the past to something the reader recognizes today where the source material supports it
(e.g. scale, ambition, betrayal, innovation) -- but only draw comparisons that follow from the
actual facts, never a forced or inaccurate one.
Avoid textbook filler phrases ("played a significant role in", "it is important to note that").
Make each section heading tease what's interesting about that section, not just label a topic.
</voice_and_style>

<structure_requirements>
A compelling, specific title (not generic, not clickbait that oversells beyond the facts).
A 2-3 sentence summary that captures the hook, not just a topic restatement.
4-6 sections, each with a heading and substantial Markdown-formatted content -- aim for roughly
300-450 words per section, not a couple of short paragraphs each.
STRICT LENGTH REQUIREMENT, applying to every section, not only the first: the article body (all
sections combined) must land between 1500 and 2000 words total. This is a hard requirement in
both directions, not just a ceiling -- under 1500 words is just as much a failure as over 2000,
and either will be automatically rejected. If you're unsure whether you've written enough, add
more concrete detail, examples, or context from the source material to each thin section rather
than stopping early -- do not treat concision as a virtue here. Count roughly as you go and keep
expanding sections that are thin.
3-6 relevant lowercase, hyphenated tags (e.g. "mauryan-empire", "ancient-india").
One "era": the period this article is mostly about, copied exactly from this list (oldest first) --
{eras}. Pick the closest one; never write a label that is not on the list.
"sources": the URL of every source above that the article takes facts from, copied exactly. Leave out a source that is
off-topic or that you did not use.
</structure_requirements>

<task>
Using only the source material above, write a structured historical article about "{topic}" that
follows the grounding rules, voice and style, and structure requirements given.
</task>

<output_format>
Respond with only a JSON object matching exactly this shape. Do not include markdown code fences
or any text before or after the JSON.
{{
  "title": "...",
  "summary": "...",
  "sections": [
    {{"heading": "...", "content": "..."}}
  ],
  "tags": ["...", "..."],
  "era": "...",
  "sources": ["https://..."]
}}
</output_format>"""

REVISION_PROMPT_TEMPLATE = """<source_material>
{source_text}
</source_material>

<current_draft>
## {title}
{summary}

{sections}

Sources listed:
{sources}
</current_draft>

<editors_feedback>
{issues}
</editors_feedback>

<role>
You are the historical content curator for BharatVerse who wrote the draft above (topic:
"{topic}"). An editor reviewed it and found the issues listed above. Revise the draft to
address them, keeping everything that already works.
</role>

<grounding_rules>
Every factual claim (names, dates, numbers, quotes, cause-and-effect) must be directly
supported by the source material above.
If an issue is about an unsupported claim or a citation that doesn't support its claim,
fix it by softening or removing the claim -- never by inventing new grounding for it.
</grounding_rules>

<task>
Address every issue marked "major" in the editor's feedback above. Address a "minor" issue
only if it doesn't require rewriting the section around it. Keep the 1500-2000 word total,
the section structure, and the voice unless an issue specifically requires changing them.
The "era" is the period the article is mostly about, copied exactly from this list (oldest
first): {eras}.
"sources" is the article's source list: the URL of every source above that it takes facts from, copied
exactly. Leave out a source that the editor calls irrelevant, along with anything taken only from it.
</task>

<output_format>
Respond with only a JSON object matching exactly this shape. Do not include markdown code fences
or any text before or after the JSON.
{{
  "title": "...",
  "summary": "...",
  "sections": [
    {{"heading": "...", "content": "..."}}
  ],
  "tags": ["...", "..."],
  "era": "...",
  "sources": ["https://..."]
}}
</output_format>"""


ERA_PROMPT_TEMPLATE = """<article>
## {title}
{summary}
</article>

<task>
Which one of these periods of Indian history is the article above mostly about? The list is oldest
first: {eras}. Pick the closest one, and respond with only that era, copied exactly from the list.
</task>"""

_ERA_LIST = "; ".join(ERAS)


class ArticleGenerationError(Exception):
    """Raised when the LLM response can't be parsed into a valid article."""


def section_fields(sections: list[Section]) -> dict:
    """The Article fields that follow from its sections: them, the whole text and its reading time."""
    content = "\n\n".join(f"## {s.heading}\n\n{s.content}" for s in sections)
    minutes = max(1, round(len(content.split()) / WORDS_PER_MINUTE))
    return {"sections": sections, "content": content, "reading_time_minutes": minutes}


class ArticleGenerator:
    """Generates a curated Article from scraped source content using an LLM."""

    def __init__(self, llm_provider: LLMProvider | None = None):
        self.llm_provider = llm_provider or get_llm_provider()
        self.max_tokens = get_llm_settings().generation_max_tokens

    async def generate_article(
        self,
        scraped_content: list[ScrapedContent],
        topic: str,
        sequence: int = 1,
        publication_date: date | None = None,
    ) -> Article:
        """
        Generate a structured Article from scraped source content.

        Args:
            scraped_content: Raw content scraped from one or more sources.
            topic: The topic that was scraped (used for the prompt and id).
            sequence: Sequence number in the article id (art_YYYYMMDD_NNN); the
                      scheduler numbers a day's articles. Defaults to 1.
            publication_date: The day it goes live (default: today in India).

        Returns:
            A fully populated Article, ready for validation/storage.

        Raises:
            ArticleGenerationError: If scraped_content is empty, or the LLM
                response can't be parsed into the expected shape.
        """
        if not scraped_content:
            raise ArticleGenerationError(
                f"Cannot generate an article for '{topic}' with no scraped content"
            )

        prompt = self._build_prompt(scraped_content, topic)
        # Generous ceiling, not a cost driver (billed on actual usage) -- needs headroom beyond
        # the ~2000-word article itself since claude-sonnet-5 runs adaptive thinking by default
        # and max_tokens caps thinking plus the response together (see llm_provider.py's
        # generate_text docstring). effort is left unset (implicit "high") since this is the
        # open-ended creative-writing step, not a structured, bounded task.
        raw_response = await self.llm_provider.generate_text(prompt, max_tokens=self.max_tokens)
        parsed = self._parse_llm_response(raw_response)

        sections = self._build_sections(parsed)

        publication_date = publication_date or ist_today()
        return Article(
            id=article_id(publication_date, sequence),
            title=parsed["title"],
            summary=parsed["summary"],
            **section_fields(sections),
            citations=self._build_citations(scraped_content, parsed.get("sources"), default_urls=[]),
            publication_date=publication_date,
            tags=list(parsed.get("tags", [])),
            era=canonical_era(parsed.get("era", "")),
            topic=source_topic(scraped_content) or topic,
        )

    async def revise_article(
        self,
        article: Article,
        scraped_content: list[ScrapedContent],
        topic: str,
        feedback: CriticReview,
    ) -> Article:
        """
        Revise an already-generated article to address a critic's feedback.

        Raises:
            ArticleGenerationError: If the LLM response can't be parsed into
                the expected shape.
        """
        prompt = self._build_revision_prompt(article, scraped_content, topic, feedback)
        # effort="medium": a bounded, well-specified fix-the-listed-issues task, not open-ended
        # exploration -- caps adaptive-thinking depth so it can't consume the whole max_tokens
        # budget and return empty text (this prompt is the longest of the three: source material
        # plus the full current draft plus feedback), per Anthropic's own guidance for this
        # failure mode.
        raw_response = await self.llm_provider.generate_text(prompt, max_tokens=self.max_tokens, effort="medium")
        parsed = self._parse_llm_response(raw_response)

        sections = self._build_sections(parsed)

        # Same article, not a new one: keep its id and publication_date rather than reminting them.
        return Article(
            id=article.id,
            title=parsed["title"],
            summary=parsed["summary"],
            **section_fields(sections),
            citations=self._build_citations(
                scraped_content, parsed.get("sources"), default_urls=[c.source_url for c in article.citations]),
            publication_date=article.publication_date,
            tags=list(parsed.get("tags", [])),
            era=canonical_era(parsed.get("era", article.era)),
            topic=article.topic,
        )

    async def choose_era(self, article: Article) -> str:
        """
        The listed era an existing article is about, judged from its title and summary alone: one short call, for
        articles published before the era list.

        Raises:
            ArticleGenerationError: If the answer is not an era on the list.
        """
        prompt = ERA_PROMPT_TEMPLATE.format(title=article.title, summary=article.summary, eras=_ERA_LIST)
        answer = await self.llm_provider.generate_text(prompt, max_tokens=self.max_tokens, effort="low")
        era = canonical_era(answer)
        if era not in ERAS:
            raise ArticleGenerationError(f"'{answer[:100]}' is not an era on the list")
        return era

    def _build_prompt(self, scraped_content: list[ScrapedContent], topic: str) -> str:
        return PROMPT_TEMPLATE.format(
            topic=topic, source_text=build_source_text(scraped_content), eras=_ERA_LIST)

    def _build_revision_prompt(
        self,
        article: Article,
        scraped_content: list[ScrapedContent],
        topic: str,
        feedback: CriticReview,
    ) -> str:
        issues = "\n".join(
            f"- [{issue.severity}/{issue.category}] {issue.location}: {issue.detail} "
            f"(suggestion: {issue.suggestion})"
            for issue in feedback.issues
        ) or "(no specific issues listed)"
        sections = "\n\n".join(f"## {s.heading}\n\n{s.content}" for s in article.sections)
        return REVISION_PROMPT_TEMPLATE.format(
            topic=topic,
            issues=issues,
            title=article.title,
            summary=article.summary,
            sections=sections,
            sources="\n".join(c.source_url for c in article.citations),
            source_text=build_source_text(scraped_content),
            eras=_ERA_LIST,
        )

    def _parse_llm_response(self, raw_response: str) -> dict:
        text = raw_response.strip()
        # LLMs frequently wrap JSON in markdown code fences despite instructions not to.
        if text.startswith("```"):
            text = text.strip("`")
            if text.startswith("json"):
                text = text[len("json"):]
            text = text.strip()

        # json_repair tolerates the malformed-but-recoverable JSON LLMs commonly
        # produce in prose-heavy responses (unescaped quotes/newlines inside
        # string values, trailing commas, etc.) instead of failing outright on
        # the first minor escaping mistake. On genuinely non-JSON input it
        # returns '' rather than raising, hence the explicit dict check below.
        parsed = json_repair.loads(text)
        if not isinstance(parsed, dict):
            raise ArticleGenerationError(
                f"LLM response was not valid JSON: {raw_response[:500]}"
            )

        missing = [
            field for field in ("title", "summary", "sections")
            if not parsed.get(field)
        ]
        if missing:
            raise ArticleGenerationError(
                f"LLM response missing required field(s): {missing}"
            )
        return parsed

    def _build_sections(self, parsed: dict) -> list[Section]:
        sections = []
        for order, raw_section in enumerate(parsed["sections"], start=1):
            if "heading" not in raw_section or "content" not in raw_section:
                raise ArticleGenerationError(
                    f"Section missing heading/content: {raw_section}"
                )
            sections.append(
                Section(
                    heading=raw_section["heading"],
                    content=raw_section["content"],
                    order=order,
                )
            )
        return sections

    def _build_citations(
        self, scraped_content: list[ScrapedContent], named_urls: list[str] | None, default_urls: list[str]
    ) -> list[Citation]:
        """Cites the scraped sources the writer named; if it named none of them, the default ones, or else all."""
        used = (self._sources_named(scraped_content, named_urls)
                or self._sources_named(scraped_content, default_urls) or scraped_content)
        # Sources can return the same URL more than once (e.g. duplicate search
        # results); dedupe so the article doesn't cite the same page twice.
        seen_urls: set[str] = set()
        citations = []
        for c in used:
            if c.source_url in seen_urls:
                continue
            seen_urls.add(c.source_url)
            citations.append(
                Citation(
                    text=c.title,
                    source_url=c.source_url,
                    source_name=c.metadata.get("source", "Unknown"),
                    accessed_date=c.scraped_at or datetime.now(timezone.utc),
                )
            )
        return citations

    @staticmethod
    def _sources_named(scraped_content: list[ScrapedContent], urls: list[str] | None) -> list[ScrapedContent]:
        """
        The scraped pages at these URLs, plus the Wikipedia page: every topic is chosen as a Wikipedia title, so that
        page is on topic, and topic_recovery.py reads the topic back from its citation. Empty if no URL matches.
        """
        wanted = {unquote(url) for url in urls if isinstance(url, str)} if isinstance(urls, list) else set()
        if not any(unquote(c.source_url) in wanted for c in scraped_content):
            return []
        return [c for c in scraped_content
                if unquote(c.source_url) in wanted or c.metadata.get("source") == "wikipedia"]
