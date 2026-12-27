"""
Archive.org content source: passages from scanned books.

A book's details page holds the site's menus and none of its text, so this source reads the text itself, in three steps:
1. The full-text search finds books that mention the topic, in library collections only. Anyone can upload to
   Archive.org, and an open search returned exam crammers, a magazine and, for the Battle of Plassey, an antisemitic
   pamphlet.
2. The item search says which of them are in English and can be read without borrowing. When the full-text search
   finds nothing or is down, which is often, it finds books by title instead.
3. Each one's text is fetched. The writer sees a few thousand characters of a source, so it gets the stretch of the book
   that is most about the topic, not the start.
"""

import asyncio
import html
import logging
import re
import time
import unicodedata
from datetime import datetime, timezone
from itertools import islice
from operator import mul
from typing import Dict, Iterable, List, Optional
from urllib.parse import quote

import requests
from internetarchive import search_items

from .base import ContentSource, UrlCheck, ensure_allowed
from scrapper.models.article import ScrapedContent
from scrapper.user_agent import USER_AGENT

logger = logging.getLogger(__name__)

ARCHIVE_URL = "https://archive.org"
# Digital Library of India, Indian government institutions (such as the Archaeological Survey) and American libraries.
# Not ServantsOfKnowledge: mostly school textbooks and lesson notes.
LIBRARY_COLLECTIONS = ("digitallibraryindia", "IndiaCulture", "americana")
CANDIDATE_BOOKS = 40  # many turn out to be on loan only, not in English, or another scan of the same book
BOOKS_TO_READ = 15
CANDIDATES_PER_PAGE = 5  # how many books to offer SourceChecker for each one wanted: some are novels or mislabelled
TIMEOUT_SECONDS = 60
SECONDS_BETWEEN_REQUESTS = 2  # the pace design.md sets, between the pages of the books
SEARCH_ATTEMPTS = 5
SEARCH_BACKOFF_SECONDS = 10  # doubles after each failed attempt: 10, 20, 40, then 80 s
PASSAGE_CHARS = 1500
FRONT_MATTER_SHARE = 0.05  # title page, preface and list of plates: the topic's name without anything about it
PASSAGE_WEIGHTS = (3, 2, 1)  # an excerpt is this many neighbours, so that it reads as one text
MAX_MENTIONS = 5  # more than this in one passage is a list of titles or headings as often as it is prose
MAX_DIGIT_SHARE = 0.03  # above this a passage is an index, a table or a list of references
MIN_WORD_LENGTH = 3  # shorter words ("of", "ki") say nothing about the topic
SAME_TITLE_CHARS = 25  # libraries scanned many books more than once, and spelled the end of the title differently
COMMON_WORDS = {"and", "for", "from", "the", "with"}
CLIENT_OPTIONS = {
    "config": {"general": {"user_agent_suffix": USER_AGENT}},  # it always sends its own agent; this appends ours
    "request_kwargs": {"timeout": TIMEOUT_SECONDS},
}


def _any_of(values: Iterable[str]) -> str:
    return " OR ".join(f'"{value}"' for value in values)


def _without_accents(text: str) -> str:
    """Books and Wikipedia do not agree on them: "Nālandā" is mostly "Nalanda" in print."""
    return "".join(char for char in unicodedata.normalize("NFKD", text) if not unicodedata.combining(char))


def _name(topic: str) -> str:
    """The topic without what Wikipedia adds to tell two titles apart, as in "Kalinga (historical region)"."""
    return re.sub(r"\s*\(.*?\)|\"", "", topic).strip()


def _topic_words(topic: str) -> List[str]:
    words = re.findall(r"\w+", _without_accents(_name(topic)).lower())
    return [word for word in words if len(word) >= MIN_WORD_LENGTH and word not in COMMON_WORDS] or words


def _passages(text: str) -> List[str]:
    """The text cut at sentence ends into passages of about PASSAGE_CHARS, without the scan's stray spaces and breaks."""
    passages, current = [], ""
    for sentence in re.split(r"(?<=[.?!])\s+", " ".join(text.split())):
        current = f"{current} {sentence}".strip()
        if len(current) >= PASSAGE_CHARS:
            passages.append(current[:2 * PASSAGE_CHARS])  # a scan can lack full stops for pages
            current = ""
    return passages + [current] if current else passages


def _mentions(passage: str, words: List[str]) -> tuple[int, int]:
    """How many of the topic's words a passage has, and how often it has any; (0, 0) if it is not prose."""
    if sum(char.isdigit() for char in passage) > MAX_DIGIT_SHARE * len(passage):
        return 0, 0
    plain = _without_accents(passage)
    counts = [len(re.findall(rf"\b{re.escape(word)}\b", plain, re.IGNORECASE)) for word in words]
    return sum(count > 0 for count in counts), min(sum(counts), MAX_MENTIONS)


def _best_excerpt(text: str, words: List[str]) -> tuple[int, str]:
    """How many passages of the text have all of the topic's words, and the stretch that says most about it."""
    passages = _passages(text)
    passages = passages[int(len(passages) * FRONT_MATTER_SHARE):]
    mentions = [_mentions(passage, words) for passage in passages]
    scores = [present * often for present, often in mentions]
    # Later passages count for less: the writer may see only the first part of the excerpt
    start = max(range(len(passages)), key=lambda i: sum(map(mul, scores[i:], PASSAGE_WEIGHTS)), default=0)
    on_topic = sum(present == len(words) for present, _ in mentions)
    return on_topic, " ".join(passages[start:start + len(PASSAGE_WEIGHTS)])


class ArchiveOrgSource(ContentSource):
    """Passages about a topic from the library books scanned on Archive.org."""

    name = "archive_org"

    def search_topic(self, topic: str, max_results: int = 5) -> List[Dict[str, str]]:
        """
        Library books in English that mention the topic and are free to read, best match first.

        Returns:
            List of dicts with 'title', 'url', 'summary', 'identifier', 'creator', 'year'
        """
        try:
            identifiers = self._search_inside(topic)
        except (ValueError, requests.RequestException) as e:
            logger.warning(f"Archive.org's full-text search is down: {e}")
            identifiers = []
        ranks = {identifier: rank for rank, identifier in enumerate(identifiers)}
        if identifiers:
            wanted = f"identifier:({_any_of(identifiers)})"
        else:
            logger.warning(f"Looking for '{topic}' in the titles of Archive.org's books only")
            wanted = f"title:({' AND '.join(_topic_words(topic))}) AND collection:({_any_of(LIBRARY_COLLECTIONS)})"

        items = search_items(
            f"{wanted} AND mediatype:texts AND format:DjVuTXT AND language:(eng OR English)"
            " AND NOT access-restricted-item:true",
            fields=["identifier", "title", "creator", "year"],
            params={"rows": CANDIDATE_BOOKS},
            **CLIENT_OPTIONS,
        )
        found = {item["identifier"]: item for item in items}

        books = {}
        for item in sorted(found.values(), key=lambda item: ranks.get(item["identifier"], 0)):
            title = str(item.get("title") or item["identifier"])
            books.setdefault(re.sub(r"\W+", "", title.lower())[:SAME_TITLE_CHARS], {
                "title": title,
                "url": f"{ARCHIVE_URL}/details/{item['identifier']}",
                "summary": title,
                "identifier": item["identifier"],
                "creator": item.get("creator") or "",
                "year": item.get("year") or "",
            })
        return list(islice(books.values(), max_results))

    @staticmethod
    def _search_inside(topic: str) -> List[str]:
        """Identifiers of the library books whose text has the topic. This search is often briefly unavailable."""
        for attempt in range(1, SEARCH_ATTEMPTS + 1):
            try:
                hits = search_items(
                    f'"{_name(topic)}" AND meta_collection:({_any_of(LIBRARY_COLLECTIONS)})',
                    full_text_search=True,
                    params={"size": CANDIDATE_BOOKS},
                    **CLIENT_OPTIONS,
                )
                return list(dict.fromkeys(hit["fields"]["identifier"][0] for hit in hits))
            except (ValueError, requests.RequestException) as e:
                if attempt == SEARCH_ATTEMPTS:
                    raise
                logger.warning(f"Archive.org search attempt {attempt} of {SEARCH_ATTEMPTS} failed for '{topic}': {e}")
                time.sleep(SEARCH_BACKOFF_SECONDS * 2 ** (attempt - 1))

    async def extract(
        self, topic: str, max_pages: int = 1, allowed: Optional[UrlCheck] = None
    ) -> List[ScrapedContent]:
        """
        Excerpts from the books that say most about the topic, best first: up to CANDIDATES_PER_PAGE for each of the
        `max_pages` wanted. SourceChecker keeps the best fit one.
        """
        books = await asyncio.to_thread(self.search_topic, topic, BOOKS_TO_READ)
        words = _topic_words(topic)
        excerpts = []
        for book in books:
            try:
                excerpts.append((*_best_excerpt(await self._read(book["identifier"], allowed), words), book))
            except Exception as e:
                logger.warning(f"Could not read {book['url']}: {e}")
        excerpts = [entry for entry in excerpts if entry[0]]
        if not excerpts:
            raise ValueError(f"No readable Archive.org book about: {topic}")

        excerpts.sort(key=lambda entry: entry[0], reverse=True)
        return [self._content(book, excerpt) for _, excerpt, book in excerpts[:max_pages * CANDIDATES_PER_PAGE]]

    async def _read(self, identifier: str, allowed: Optional[UrlCheck]) -> str:
        """A book's whole text, as the scanner recognised it."""
        metadata_url = f"{ARCHIVE_URL}/metadata/{identifier}/files"
        await ensure_allowed(metadata_url, allowed)
        files = (await self._get(metadata_url)).json()["result"]
        name = next(file["name"] for file in files if file.get("format") == "DjVuTXT")

        text_url = f"{ARCHIVE_URL}/stream/{identifier}/{quote(name)}"
        await ensure_allowed(text_url, allowed)
        page = (await self._get(text_url)).text
        return html.unescape(page.partition("<pre>")[2].partition("</pre>")[0])

    @staticmethod
    async def _get(url: str) -> requests.Response:
        await asyncio.sleep(SECONDS_BETWEEN_REQUESTS)
        response = await asyncio.to_thread(
            requests.get, url, headers={"User-Agent": USER_AGENT}, timeout=TIMEOUT_SECONDS)
        response.raise_for_status()
        return response

    def _content(self, book: Dict[str, str], excerpt: str) -> ScrapedContent:
        creator = book["creator"]
        author = ", ".join(creator) if isinstance(creator, list) else creator
        by = f" by {author}" if author else ""
        year = f" ({book['year']})" if book["year"] else ""
        header = f"Excerpt from the book '{book['title']}'{by}{year}, scanned, so letters and digits can be wrong:"
        return ScrapedContent(
            source_url=book["url"],
            title=book["title"],
            raw_text=f"{header}\n\n{excerpt}",
            images=[],
            metadata={"source": self.name, **book},
            scraped_at=datetime.now(timezone.utc),
        )
