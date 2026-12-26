"""
LLM-powered topic selection for the BharatVerse content pipeline.

Asks an LLM (via common.llm_provider) to propose fresh, well-documented
Indian history topics, explicitly avoiding anything already covered, so
the daily scheduler doesn't need a hand-curated topic list.
"""

import logging

import json_repair

from common.config import get_llm_settings
from common.llm_provider import LLMProvider, get_llm_provider
from scrapper.topic_recovery import is_covered

logger = logging.getLogger(__name__)

MAX_REQUESTS = 3  # a request is repeated only for the topics still missing after repeats are dropped

PROMPT_TEMPLATE = """# Role
You are a topic curator for BharatVerse, an app that publishes one Indian history article per day
for a curious, time-poor general audience.

# Task
Propose {count} distinct topic(s) for upcoming articles. Each topic should be a specific person,
dynasty, event, monument, or movement in Indian history that is well-documented on Wikipedia (i.e.
has enough verifiable material for a grounded ~1500-2000 word article -- avoid obscure topics with
only a few sentences of coverage anywhere).

# Rules
- Do not propose any topic that duplicates or substantially overlaps with anything in this list of
  topics that already have an article, even under another name: {covered}
- Vary era and theme across the {count} topic(s) if more than one is requested (do not propose
  several topics from the same dynasty/decade back to back).
- Each topic must be specific enough to scope a single article (e.g. "Battle of Plassey", not
  "British colonialism in India").
- CRITICAL: each topic must be a short, plain phrase that exactly matches (or is very close to) the
  likely title of its own Wikipedia article -- since it's used verbatim as a search query. Use the
  canonical name only: "Ashoka" not "Ashoka the Great: From Conqueror to Dharma King"; "Battle of
  Plassey" not "The Battle That Changed India Forever: Plassey 1757". Never include a colon, a
  subtitle, or narrative framing in the topic string itself -- save the storytelling for the article
  the topic will later be turned into, not the topic string.

# Output format
Respond with ONLY a JSON array of strings (no markdown code fences, no extra commentary), e.g.:
["Topic One", "Topic Two"]"""


class TopicGenerationError(Exception):
    """Raised when the LLM response can't be parsed into a valid topic list."""


class TopicGenerator:
    """Proposes fresh article topics using an LLM, avoiding already-covered ones."""

    def __init__(self, llm_provider: LLMProvider | None = None):
        self.llm_provider = llm_provider or get_llm_provider()
        self.max_tokens = get_llm_settings().generation_max_tokens

    async def generate_topics(self, count: int, covered_topics: list[str]) -> list[str]:
        """
        Propose up to `count` fresh topics, none of them in `covered_topics` or proposed twice.

        The LLM is told what is covered but can still repeat it, so repeats are dropped and replacements asked for.
        Fewer than `count` come back if those run out: a repeat never costs the fresh topics.

        Args:
            count: Number of topics to propose.
            covered_topics: Topics of the articles already written.

        Returns:
            A list of 1 to `count` topic strings.

        Raises:
            TopicGenerationError: If there is no fresh topic, or no usable LLM
                response before one is found.
        """
        topics: list[str] = []
        for _ in range(MAX_REQUESTS):
            try:
                proposed = await self._request_topics(count - len(topics), covered_topics + topics)
            except Exception:
                if not topics:
                    raise
                logger.warning("Asking for replacement topics failed", exc_info=True)
                break
            for topic in proposed:
                if is_covered(topic, covered_topics + topics):
                    logger.warning(f"Dropping proposed topic '{topic}': already covered")
                else:
                    topics.append(topic)
            if len(topics) >= count:
                return topics[:count]

        if not topics:
            raise TopicGenerationError(f"Requested {count} topic(s) but the LLM proposed no fresh one")
        logger.warning(f"Requested {count} topic(s) but only {len(topics)} fresh: {topics}")
        return topics

    async def _request_topics(self, count: int, covered_topics: list[str]) -> list[str]:
        prompt = PROMPT_TEMPLATE.format(count=count, covered=", ".join(covered_topics) or "(none yet)")
        # The answer is a short JSON list, but a thinking model (Gemma 4 on Google AI Studio) spends its output budget on
        # reasoning first: a fixed 1000 left it nothing to answer with, so this shares the writing ceiling.
        return self._parse_llm_response(await self.llm_provider.generate_text(prompt, max_tokens=self.max_tokens))

    def _parse_llm_response(self, raw_response: str) -> list[str]:
        text = raw_response.strip()
        # LLMs frequently wrap JSON in markdown code fences despite instructions not to.
        if text.startswith("```"):
            text = text.strip("`")
            if text.startswith("json"):
                text = text[len("json"):]
            text = text.strip()

        # json_repair tolerates the malformed-but-recoverable JSON LLMs commonly
        # produce (unescaped quotes/newlines inside string values, trailing
        # commas, etc.) instead of failing outright on the first minor escaping
        # mistake. On genuinely non-JSON input it returns '' rather than
        # raising, which the isinstance check in the caller below handles.
        parsed = json_repair.loads(text)

        if not isinstance(parsed, list) or not all(isinstance(t, str) and t.strip() for t in parsed):
            raise TopicGenerationError(
                f"LLM response was not a JSON array of non-empty strings: {parsed}"
            )
        return parsed
