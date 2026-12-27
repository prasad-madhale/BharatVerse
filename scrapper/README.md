# Content pipeline

Writes and publishes the daily article: an LLM proposes a topic, the pipeline scrapes sources on it, an LLM writes the
article from that material, automated checks and an LLM editor accept or reject it, and it goes to Supabase.

## Setup

Python 3.12. From the repo root, in a virtualenv:

```bash
pip install -r backend/requirements.txt -r scrapper/requirements.txt   # publishing reuses the backend's article service
playwright install chromium                                             # Crawl4AI drives a headless browser
```

Put these in the `.env` at the repo root (template: [`.env.example`](../.env.example)):

| Variable | Meaning |
|---|---|
| `SUPABASE_URL`, `SUPABASE_ANON_KEY`, `SUPABASE_SERVICE_ROLE_KEY` | the project to publish to (the service-role key writes) |
| `LLM_PROVIDER` | `gemini` (default; has a free tier), `anthropic`, `openai`, `groq`, `openrouter` or `ollama` (a local, self-hosted model -- no API key) |
| `GEMINI_API_KEY`, `ANTHROPIC_API_KEY`, `OPENAI_API_KEY`, `GROQ_API_KEY`, `OPENROUTER_API_KEY` | the key for the chosen provider |
| `OLLAMA_BASE_URL` | default `http://localhost:11434`; only used by the `ollama` provider |
| `LLM_MODEL` | optional; defaults per provider are listed in `.env.example` |
| `LLM_FALLBACK_MODEL`, `CRITIC_LLM_FALLBACK_MODEL`, `IMAGE_COHESION_LLM_FALLBACK_MODEL` | optional, `gemini` only: the model that answers when that role's own keeps failing |
| `CRITIC_ENABLED` | default `true`; `false` skips the editorial critic pass, for a cheap local run |
| `CRITIC_LLM_PROVIDER`, `CRITIC_LLM_MODEL` | unset = the generation provider and model; set both to review with another model |
| `IMAGE_SOURCING_ENABLED` | default `true`; `false` skips attaching images, for a cheap local run |
| `IMAGE_COHESION_CHECK_ENABLED` | default `true`; `false` skips the critic's per-image cohesion pass |
| `IMAGE_COHESION_LLM_PROVIDER`, `IMAGE_COHESION_LLM_MODEL` | default `ollama` and its own default model -- a local, free model, since this check runs once per image, per critic round |
| `GENERATION_MAX_TOKENS`, `CRITIC_MAX_TOKENS` | default `16000` each; OpenRouter reserves credit for the whole ceiling before each call, so lower them if a low balance fails |
| `LOG_LEVEL` | default `INFO` |

## Run

```bash
python scrapper/scrapper_main.py --count 1                 # from the repo root: one article for today (India)
python scrapper/scrapper_main.py --publish-on 2026-10-20   # live that day, not before
python scrapper/scrapper_main.py --backlog 7               # one on each of the next 7 days with no article
```

Each run calls the LLM at least three times per article (topic, writing, one editorial review), once more to
check the books and Portal page it found, and more if the critic asks for a revision, so on a paid provider it costs money -- set
`CRITIC_ENABLED=false` to save the reviews. It exits 0 only if every requested article was published, so a scheduled
run that published nothing shows as failed. Logs are JSON lines on stdout.

[`daily-pipeline.yml`](../.github/workflows/daily-pipeline.yml) runs the same command on demand in GitHub Actions
(`workflow_dispatch`, whose `backlog` and `publish_on` inputs pass those options) with the secrets `GEMINI_API_KEY`,
`SUPABASE_URL`, `SUPABASE_ANON_KEY` and `SUPABASE_SERVICE_ROLE_KEY`, on Google AI Studio's free tier: Gemma 4 writes,
Gemini 4 Hydrogen reviews the text, and Flash-Lite checks the images. Each has a fallback model, and a busy model is
retried after 10, 20, 40, 80 and 160 s (an image check only the first three) before its fallback answers, which then
goes first for 30 minutes. The `gemini` provider calls Google's REST API directly and drops a thinking model's reasoning
parts. A failed run opens an issue labelled `pipeline-failure`, or comments on the open one
(`scripts/report_pipeline_failure.sh`). Its daily schedule is commented out until the output quality is trusted.

## How a run works

1. **Topics** (`topic_generator.py`): asks the LLM for `--count` topics that match Wikipedia titles, excluding the 200
   most recent published titles.
2. **Scrape** (`web_scraper.py`, `sources/`): for each topic, one page from each of Wikipedia, New World Encyclopedia
   and the Indian Culture Portal, as Markdown through Crawl4AI (or, for the Portal, a real browser session directly
   -- see `sources/indian_culture.py`), and excerpts from up to 5 library books on Archive.org
   (`sources/archive_org.py` searches inside its scanned books and reads their text). Requests are paced (0.5 a
   second). One that fails is logged and skipped. The books and the Portal page come from a keyword search, so one
   LLM call (`source_checker.py`, on the writer's model) drops those that are off-topic or unfit to cite, such as
   fiction or propaganda, and keeps only the best book; if the check fails, all of them are dropped. A topic with no
   content left is skipped.
3. **Write** (`article_generator.py`): the LLM produces the title, summary, sections, tags and era (one of
   `common/eras.py`'s) from up to 15,000 characters of source text. It also names the sources it used, and the citations
   are those and the Wikipedia page (if it names none that was scraped: all of them, or in a revision, the draft's); the
   reading time comes from the word count.
4. **Check** (`content_validator.py`): a title and summary, 1,300 to 2,200 words, at least 3 sections and 1 citation,
   an era from the list -- cheap and structural; it cannot check facts. A draft that fails goes back to the writer once.
5. **Images** (`image_sourcing.py`, skipped if `IMAGE_SOURCING_ENABLED=false`): sources up to 3 images (1 featured,
   2 inline) from the topic's own Wikipedia page, which is already curated for relevance since every topic is chosen
   to match a real Wikipedia title, before the critic reviews the draft -- so the critic can actually judge them (see
   step 6). A Wikimedia Commons keyword search fills in when that page has too few usable images; because that path
   is a keyword match rather than a curated choice, its candidates also get an LLM vision relevance check the
   Wikipedia-sourced ones skip. Every candidate must be Public Domain/CC0/CC-BY/CC-BY-SA licensed and at least 500px
   wide; images are downloaded and re-hosted in the `articles` Storage bucket, never hotlinked. A sourcing failure
   publishes the article with no images rather than losing an otherwise-good article over it.
6. **Review** (`article_critic.py`, skipped if `CRITIC_ENABLED=false`): an LLM edits the way a history-encyclopedia
   editor would -- is every claim grounded in the scraped source text (not just differently worded, actually
   invented), do the citations support what's near them, is the framing neutral, is a debated claim hedged, does it
   have a real structure, and (skipped if `IMAGE_COHESION_CHECK_ENABLED=false`) does every image, not only the
   featured one, genuinely fit the piece -- checked with a local model (`IMAGE_COHESION_LLM_PROVIDER`) since it runs
   once per image, per round. `article_generator.py`'s `revise_article` addresses a text issue and a full image
   re-source (excluding whatever was just rejected) addresses a cohesion one, both in the same round if needed, up
   to `CRITIC_MAX_ROUNDS` (4, i.e. up to 3 revisions) times in `scheduler.py`; a revision that fails the structural
   check ends the round early. Images still rejected in the last round are dropped, so an approved text is published
   with fewer images or none. There is no human review of an approved article; one it never approves is kept as a
   draft (below).
7. **Publish** (`backend/services/article_service.py`): the content JSON (and `images`) goes to the `articles`
   Storage bucket and the metadata to the `articles` table, keyed by id, so publishing again replaces both. Each
   version of the content is a new file named by its hash; the row moves to it, then the old file is deleted, so a
   save that fails part way leaves the article as it was.

`backfill_images.py` attaches images to already-published articles that predate `image_sourcing.py`: `python
scrapper/backfill_images.py` (imageless articles only) or `--all` to re-source every article. `--resize` instead
re-hosts each article's own images at Wikimedia's 1600px version (`HOSTED_IMAGE_WIDTH`): the same pictures, a fraction
of the size, no LLM call. `reprocess_articles.py` re-runs every already-published article through the current critic and
generator (grounding and image cohesion both), for ones published before a critic or prompt fix landed: `python
scrapper/reprocess_articles.py`, or `--ids ID ...` for only some. It only overwrites when the critic ends up approving,
so a rejected reprocess, or one that would leave the article without its images, just leaves it as it was. `--eras-only`
instead gives each article without a listed era one, picked from its title and summary in one short LLM call, with no
re-scrape or review.

Up to 3 attempts per topic: an error while writing or reviewing waits 5 s, then 10 s; a draft that still fails the
structural check after its rewrite, or a critic that never approves, retries with a fresh generation at once. Every
attempt logs its word, section and citation counts, and (once past the structural check) the critic's round count and
verdict. One topic failing never stops the rest of the batch.

When every attempt fails, the best draft that passed the structural check is kept for you (`drafts.py`), and the run still
counts as failed. It goes to a private Storage bucket, `article-drafts`, created on first use, and never to the `articles`
table, so no date can make it public; nothing is kept if the public key could read that bucket. To use one:

1. **Read** `<name>.md` in Supabase under Storage > article-drafts: the text, then why it was not published, its
   sources and its pictures.
2. **Fix** it, if needed: download the file, change anything above the marker line, delete the lines of any sources or
   pictures to leave out, and upload it under the same name, choosing to replace the old file.
3. **Publish** it: run the "Publish a draft" workflow with the file name and, to schedule it, a day; or `python
   scrapper/publish_draft.py NAME [--publish-on YYYY-MM-DD]`. It goes out as you left it, with no further review, and
   the draft is deleted. To discard a draft, delete its `.md` and `.json` files.

## Adding a source

Subclass `ContentSource` in `scrapper/sources/`, implement `search_topic`, register it in `sources/__init__.py`, and add
its `name` to `SOURCES` in `scheduler.py`; the scheduler only uses the sources listed there. If a site needs a real
browser for search too, not just for rendering a result page (`indian_culture.py`'s docstring has why), override
`extract` as well rather than relying on the base class's `search_topic`-then-Crawl4AI default.

Every page a source fetches must be one robots.txt allows: the default `extract` checks each result URL, and an
override calls `ensure_allowed` (from `sources/base.py`) for each page it loads. Any HTTP client it uses sends
`USER_AGENT` from `user_agent.py`.

## Tests

```bash
cd scrapper && pytest -m "not integration"     # what CI runs; an 85% coverage gate is built in
```

The unit tests use stub LLM providers and sources, so they need no network or keys. `pytest -m integration` scrapes
real sites, so it needs network access and can fail when a site changes; CI skips it. The Indian Culture Portal's
own live-network tests are marked `integration` too, for a different reason than most: confirmed in a real CI run
that the site's bot-detection can refuse the connection outright depending on which of GitHub Actions' rotating IPs
the job lands on (a re-run from a fresh IP passed). The filtering and markdown-conversion logic that matters for
correctness is covered separately, against a canned payload, so that stays in the default suite.
