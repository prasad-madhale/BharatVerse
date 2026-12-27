"""Unit tests for the Archive.org source (scrapper.sources.archive_org), with a mocked site."""

from unittest.mock import AsyncMock, MagicMock, patch

import pytest
import requests

from scrapper.sources import archive_org
from scrapper.sources.archive_org import ArchiveOrgSource, _best_excerpt
from scrapper.sources.base import RobotsDisallowed
from scrapper.user_agent import USER_AGENT

PLASSEY = "Clive met the Nawab at the battle of Plassey in June. "
FILLER = "The province grew rice and jute, and its weavers were known everywhere. "


def _item(identifier, title=None, **fields):
    return {"identifier": identifier, "title": title or identifier, **fields}


def _search(hits, items):
    """search_items as the site answers it: `hits` to each full-text search in turn, `items` to the item search."""
    answers = iter(hits)

    def search_items(query, full_text_search=False, **kwargs):
        if not full_text_search:
            return items
        answer = next(answers)
        if isinstance(answer, Exception):
            raise answer
        return [{"fields": {"identifier": [identifier]}} for identifier in answer]
    return patch.object(archive_org, "search_items", side_effect=search_items)


def _response(text="", files=()):
    return MagicMock(text=text, json=lambda: {"result": list(files)})


@pytest.fixture(autouse=True)
def sleep():
    with patch.object(archive_org.time, "sleep") as sleep, patch.object(archive_org, "SECONDS_BETWEEN_REQUESTS", 0):
        yield sleep


def test_search_keeps_the_best_match_first_and_one_scan_of_each_book():
    items = [_item("c", "Lord Clive", creator="Malleson", year="1893"), _item("b", "Annals of Bengal!"),
             _item("a", "Annals Of Bengal")]
    with _search([["a", "a", "b", "loan-only", "c"]], items):
        books = ArchiveOrgSource().search_topic("Battle of Plassey")

    assert [book["identifier"] for book in books] == ["a", "c"]
    assert books[1] == {"title": "Lord Clive", "url": "https://archive.org/details/c", "summary": "Lord Clive",
                        "identifier": "c", "creator": "Malleson", "year": "1893"}


def test_search_asks_only_for_library_books_that_anyone_can_read():
    with _search([["a"]], [_item("a")]) as search_items:
        ArchiveOrgSource().search_topic("Battle of Plassey", max_results=1)

    inside, details = (call.args[0] for call in search_items.call_args_list)
    assert '"Battle of Plassey"' in inside and "digitallibraryindia" in inside
    assert all(call.kwargs["config"] == {"general": {"user_agent_suffix": USER_AGENT}} for call in search_items.call_args_list)
    assert 'identifier:("a")' in details and "mediatype:texts" in details and "NOT access-restricted-item:true" in details


def test_search_waits_longer_each_time_the_site_is_unavailable(sleep):
    with _search([ValueError("unavailable"), requests.ConnectionError(), ["a"]], [_item("a")]):
        books = ArchiveOrgSource().search_topic("Battle of Plassey")

    assert [book["identifier"] for book in books] == ["a"]
    assert [call.args[0] for call in sleep.call_args_list] == [10, 20]


@pytest.mark.parametrize("answers", [[[]], [ValueError("unavailable")] * archive_org.SEARCH_ATTEMPTS], ids=["none", "down"])
def test_search_goes_by_title_when_the_full_text_search_gives_nothing(answers):
    with _search(answers, [_item("a")]) as search_items:
        books = ArchiveOrgSource().search_topic("Battle of Plassey")

    assert [book["identifier"] for book in books] == ["a"]
    query = search_items.call_args.args[0]
    assert 'title:(battle AND plassey)' in query and 'collection:("digitallibraryindia"' in query


def test_excerpt_is_the_stretch_about_the_topic():
    on_topic, excerpt = _best_excerpt(FILLER * 100 + PLASSEY * 60 + FILLER * 100, ["battle", "plassey"])

    assert on_topic >= 2
    assert excerpt.count("Plassey") > 30


@pytest.mark.parametrize("text", ["Iranian ships carried the ranis' silk. " * 100, ""], ids=["one word only", "empty"])
def test_a_book_without_the_topic_has_no_passages_about_it(text):
    assert _best_excerpt(text, ["rani", "vav"])[0] == 0


def test_excerpt_is_not_the_title_page():
    title_page = "THE BATTLE OF PLASSEY. A history of the battle of Plassey. " * 20
    _, excerpt = _best_excerpt(title_page + FILLER * 200 + PLASSEY * 100 + FILLER * 700, ["battle", "plassey"])

    assert "Clive met the Nawab" in excerpt


def test_excerpt_starts_with_the_only_passage_about_the_topic():
    _, excerpt = _best_excerpt(FILLER * 100 + PLASSEY + FILLER * 100, ["battle", "plassey"])

    assert excerpt.index("Plassey") < archive_org.PASSAGE_CHARS


def test_topic_words_match_whole_words_whatever_the_accents():
    text = "The palaces of the Mughals. " * 100 + "Śāntarakṣita served the Pāla kings. " * 100

    assert _best_excerpt(text, archive_org._topic_words("Pala"))[1].count("Pāla") > 30
    assert _best_excerpt(text, archive_org._topic_words("Śāntarakṣita"))[0] > 0


@pytest.mark.parametrize("topic, words", [
    ("Rani ki Vav", ["rani", "vav"]), ("Kalinga (historical region)", ["kalinga"]),
    ("Siege of the Lucknow Residency", ["siege", "lucknow", "residency"]),
])
def test_topic_words_are_the_telling_ones(topic, words):
    assert archive_org._topic_words(topic) == words


def test_search_leaves_out_what_wikipedia_adds_to_a_title():
    with _search([["a"]], [_item("a")]) as search_items:
        ArchiveOrgSource().search_topic("Kalinga (historical region)")

    assert search_items.call_args_list[0].args[0].startswith('"Kalinga" AND')


def test_excerpt_is_not_the_index():
    index = "Battle of Plassey, 101, 145, 233, 278. "
    on_topic, excerpt = _best_excerpt(index * 200 + FILLER * 100 + PLASSEY * 5 + FILLER * 100, ["battle", "plassey"])

    assert on_topic <= 2
    assert "Clive met the Nawab" in excerpt and "101" not in excerpt


def test_a_text_without_sentences_is_still_cut():
    assert len(_best_excerpt("plassey " * 5000, ["plassey"])[1]) <= 2 * archive_org.PASSAGE_CHARS


async def _extract(texts, allowed=None, **kwargs):
    """extract() for books with these texts, by identifier; an exception in place of a text is raised."""
    source = ArchiveOrgSource()
    source._read = AsyncMock(side_effect=list(texts.values()))
    with _search([list(texts)], [_item(identifier, creator=["A. Author", "B. Author"], year="1914") for identifier in texts]):
        return await source.extract("Battle of Plassey", allowed=allowed, **kwargs)


async def test_extract_puts_the_book_with_most_about_the_topic_first():
    contents = await _extract({"passing": PLASSEY + FILLER * 200, "off": FILLER * 200, "broken": OSError("gone"),
                               "main": PLASSEY * 200})

    assert [content.source_url.rsplit("/", 1)[1] for content in contents] == ["main", "passing"]
    assert contents[0].raw_text.startswith("Excerpt from the book 'main' by A. Author, B. Author (1914), scanned")


async def test_extract_fails_when_no_book_is_about_the_topic():
    with pytest.raises(ValueError, match="No readable Archive.org book"):
        await _extract({"off": FILLER * 200})


async def test_reads_the_text_and_not_the_menus():
    responses = [_response(files=[{"name": "a.pdf", "format": "PDF"}, {"name": "a & b_djvu.txt", "format": "DjVuTXT"}]),
                 _response("<nav>Menu</nav><pre>Clive &amp; Mir Jafar</pre><footer>Help</footer>")]
    with patch.object(archive_org.requests, "get", side_effect=responses) as get:
        text = await ArchiveOrgSource()._read("a", None)

    assert text == "Clive & Mir Jafar"
    assert get.call_args.args[0] == "https://archive.org/stream/a/a%20%26%20b_djvu.txt"


async def test_reads_nothing_that_robots_txt_disallows():
    with patch.object(archive_org.requests, "get") as get, pytest.raises(RobotsDisallowed):
        await ArchiveOrgSource()._read("a", AsyncMock(return_value=False))

    get.assert_not_called()
