# Roadmap

Status and sequencing. [`design.md`](design.md) is the architectural reference and [`requirements.md`](requirements.md)
the requirements; this file records what is built, where it differs from the design, and what is left.
[`launch-plan.md`](launch-plan.md) orders the work left before launch. Status as of 2026-10-03.

## Phases

| Phase | Scope | Status |
|---|---|---|
| 0 | Vertical slice: scrape, generate, store, serve, display | Done, verified live |
| 1 | Auth: Supabase email and password, password reset | Done, verified live; OAuth not started |
| 2 | Search: full-text, then autocomplete, then semantic | Full-text and autocomplete done and live; semantic undecided |
| 3 | Likes and offline reading | Done |
| 4 | Validator, editorial critic, scheduler and daily automation | Done, verified live; the cron is off on purpose |
| 5 | Remaining mobile screens and polish | Done: the Milestone 1 redesign, with a Settings sheet instead of a profile screen |
| 6 | Deployment | Backend Dockerfile done; a debug-signed APK on every app change; store work in the launch plan |

"Verified live" means run against the real project and a real browser. The later features were verified against a local
Postgres and PostgREST running `schema.sql`; since then the hosted project has taken the era, saves and search
migrations, and the redesigned app has run against it on an Android phone.

## What is built

- **Pipeline** (`scrapper/`): an LLM proposes topics that are not yet published; Wikipedia, Archive.org, New World
  Encyclopedia and the Indian Culture Portal are scraped (the Portal's search sits behind bot-detection that blocks
  plain HTTP requests, so it goes through a real browser session, retried with backoff since that interaction is
  measurably flaky; most of its catalog is archival-record metadata with no body text, so only results with real
  content are kept). Every request carries one descriptive User-Agent (`scrapper/user_agent.py`), and a page is fetched
  only if its site's robots.txt allows that agent (requirement 1.5); a robots.txt that answers with a server error or
  not at all allows nothing for that run, as RFC 9309 says. From Archive.org it takes books in library collections,
  never an item's landing page (all it read before, which is site menus) or an anonymous upload (an open search once
  matched an antisemitic pamphlet to the Battle of Plassey): its full-text search finds English books that mention the
  topic, and the stretch of each that says most about it is offered. That search is often down for a minute, so it is
  retried with backoff, then replaced by a search of titles. The books and the Portal page, found by keyword, are kept
  only if an LLM finds them on topic and fit to cite, and only the best book is used (`source_checker.py`). Then an LLM
  writes the article; `ContentValidator`'s structural checks (length, sections, citations) gate it,
  `image_sourcing.py` attaches up to 3 images (1 featured, 2 inline) from the topic's own Wikipedia page (already
  curated for relevance, since topics are chosen to match real Wikipedia titles), falling back to a Wikimedia Commons
  keyword search -- vision-checked for relevance, unlike the Wikipedia-sourced images -- when that page has too few,
  then `ArticleCritic` reviews the draft and its images as an editor would -- grounding in the source material (the
  check specific to an AI-from-scraped-sources pipeline), citation relevance, neutrality, contested claims stated as
  settled fact, structure, and whether every image (not only the featured one) genuinely fits the piece, checked by its
  own vision model (`IMAGE_COHESION_LLM_PROVIDER`) since it runs once per image, per round -- and
  `ArticleGenerator.revise_article` addresses a text issue while a full image re-source (excluding whatever was just
  rejected) addresses a cohesion one, both in the same round if needed, up to `CRITIC_MAX_ROUNDS` (4, i.e. up to 3
  revisions) review/revise cycles before falling back to a fresh generation. An approved text is kept when its images
  are still rejected in the last round: those images are dropped. The writer names the sources it used and only those,
  plus the Wikipedia page, are cited, so a revision can drop an irrelevant one. Closes requirements 2.5, 5.5 and 10.3,
  which `ContentValidator` alone could not (it "cannot verify factual accuracy", by its own docstring). Only Public
  Domain/CC0/CC-BY/CC-BY-SA images at least 500px wide are used, downloaded and re-hosted in Storage, never hotlinked,
  as Wikimedia's own version at most 1600px wide (a tenth or less of an original photo's size) under a file name made
  from its content, so a replaced image never has a stale CDN copy served in its place; a sourcing failure publishes
  with no images rather than losing an otherwise-good article. Set `CRITIC_ENABLED=false` or
  `IMAGE_SOURCING_ENABLED=false` to skip either for a cheap local run. `backfill_images.py` attaches images to
  already-published articles that predate `image_sourcing.py`; `reprocess_articles.py` re-runs an already-published
  article through the current critic and generator (grounding and image cohesion both), for ones published before a
  critic or prompt fix landed -- it only overwrites when the critic ends up approving, so a rejected reprocess,
  or one that would leave the article without its images, just leaves it as it was. The service-role client publishes
  the result: the content to a new file named by its hash, then the row, then the old file is deleted, so a save that
  fails part way leaves the article as it was and no CDN serves a stale copy. An error while writing or reviewing
  retries with backoff, and one bad topic never stops the batch. A topic whose every draft fails review leaves its
  best one in the private `article-drafts` bucket, never in `articles`, for the owner to read, edit and publish with
  the "Publish a draft" workflow (see the scrapper README). The daily GitHub Actions workflow runs on demand only: its
  schedule stays commented out until the output is trusted over more unattended runs, so do not enable it without
  deciding that first. The daily workflow runs on Google
  AI Studio's free tier with the owner's own key (Gemma 4 writes; Gemini 4 Hydrogen, a different model, reviews the
  text; Flash-Lite checks every image, since one call per image ran into Flash's free rate limit; each has a free
  fallback model for when its own stays busy; OpenRouter's paid models are the last resort), and a failed run opens or
  comments on a `pipeline-failure` issue; a local run uses the provider `.env` names, Gemini if it names none.
  `GENERATION_MAX_TOKENS`/`CRITIC_MAX_TOKENS` (16000 each by default) cap a call's output, since OpenRouter
  reserves credit for the whole ceiling up front. Groq's free tier, and two local Ollama models tried for generation and
  review (`qwen3.5:9b`, `qwen2.5:7b-instruct`), were rejected for weak word-count adherence -- Groq and
  `qwen2.5:7b-instruct` undershot, `qwen3.5:9b` overshot by as much as 65% in a real run; local inference stays scoped
  to the free, per-image cohesion check (`IMAGE_COHESION_LLM_PROVIDER`), not generation or the text critic. An
  `openrouter` provider (any model it routes to; `common/llm_provider.py` reuses the `openai` SDK against OpenRouter's
  OpenAI-compatible API, including its OpenAI-style vision message format) was added and wired to
  `google/gemma-4-31b-it` for generation. It has since rewritten three published articles that passed the validator and
  the critic (see "Needs a person"), but left `era` empty on two of them, which the controlled era list (launch plan
  L13) fixes. `LLMProvider` also gained a `model` constructor override (alongside the existing `provider` one), and
  `ArticleCritic` gained matching `CRITIC_LLM_PROVIDER`/`CRITIC_LLM_MODEL` settings (mirroring
  `IMAGE_COHESION_LLM_PROVIDER`, which also gained an `_LLM_MODEL` pair) -- both the critic's text review and the
  image-cohesion check are wired to OpenRouter's `qwen/qwen2.5-vl-72b-instruct` -- a different, larger vision model than
  generation's Gemma, chosen for those two review roles specifically -- each confirmed with a real call (a text
  round-trip, and a vision call that correctly named a test shape's color), then used for those three articles. One
  OpenRouter API key authenticates the account and covers every model it routes to, not just one. Claude Sonnet 5 runs
  adaptive thinking by default, which shares `max_tokens` with the response and had caused the critic and revision calls
  to occasionally return empty text on long prompts; both now pass `effort="medium"` to cap thinking depth, and their
  prompts use XML-tag structuring with source material placed first, per Anthropic's current prompt-engineering
  guidance.
- **API** (`backend/`): articles (`daily`, by id, paged list), full-text search and autocomplete, sign-up, login and
  logout, likes and saves, rate limiting and JSON request logs.
- **App** (`bharatverse_app/`): home with recent articles, article, archive, search with highlighted terms (matched by
  stem with `porter_2_stemmer`, the same algorithm Postgres's search uses, so "empires" marks "Empire" too), likes
  (queued in `PendingLikes` and sent once the server can be reached, so a tap while offline is not lost), sign-in and
  password reset, account deletion (Settings > Delete account, confirmed in a dialog, calls `delete_my_account()`, which
  removes the user with their likes and saves), "Report a problem" at the end of every article (a reason and an optional
  note into `article_reports`, which anyone may write to and only the owner reads), offline reading (after Home loads,
  `ApiClient.saveRecentForOffline` saves every article from the last 7 days, and at least the 7 most recent, refreshing
  them on each load; Settings' "Download for offline" also saves their pictures; opened articles stay too, up to 50). It
  reads Supabase directly, so it works on a real phone without a local server. The palette (parchment, saffron and India
  green) and the fonts (Newsreader and Work Sans, bundled in `assets/google_fonts/` so a first launch offline still
  shows them and no font request goes to Google; `bundleFonts()` turns off google_fonts' runtime fetching and lists
  their OFL licences) are in `lib/theme/`, the shared widgets in `lib/widgets/`; the redesign below replaced the earlier
  "Vintage Broadsheet" styling. The Android, iOS and web launcher icons are the same saffron "B" mark
  (`bharatverse_app/assets/icon/`, `flutter_launcher_icons`; see its README). Every app change merged to `main` builds a
  release APK and publishes it as a GitHub Release (`.github/workflows/android-release.yml`). It is still debug-signed,
  so a CI build and a locally built one cannot update each other: uninstall to switch. A pull request that changes the
  app runs the same build without publishing it, so a broken build shows before the merge.
- **App redesign, done** ("Milestone 1", an Apple Podcasts-inspired reimagine from a Claude Design handoff): all
  four phases (theme + navigation, onboarding + auth, Home/Article/Library/Search, Settings sheet) are done.
  `lib/theme/app_colors.dart`/
  `app_typography.dart` are now a `ThemeExtension<AppColorTokens>` with full Light and Dark ("Night Edition")
  palettes, resolved via the `context.colors` shorthand; `ThemeModeState` (Provider + `SharedPreferences`, same
  `.open()` factory convention as `ArticleCache`/`PendingLikes`) holds the reader's Light/Dark/System choice,
  exposed via the Settings sheet's Appearance rows -- it defaults to System. `AppShell` replaces the old push-only
  root with an `IndexedStack` of Today/Library tabs under a floating glass-blur tab bar and a separate Search
  button (`GlassSurface`, `lib/widgets/glass_surface.dart`). `OnboardingScreen` (splash + 3 feature slides, shown
  once per install via `OnboardingState`) uses its own bundled photos (hand-picked from Wikimedia Commons after a
  live-fetch-from-articles attempt, and the mockup's own stock art, both looked underwhelming) -- see "Deviations"
  below. `AuthScreen` is a bespoke rebuild (rounded pill fields and buttons, a "Continue with Apple" entry point, a
  guest "Not now -- just browse" path when reached from onboarding) rather than the shared `AuthFormPage`, which
  `ForgotPasswordScreen`/`ResetPasswordScreen` still use, lightly restyled (sentence-case titles, pill
  fields/buttons). `era` (one label from the controlled list in `common/eras.py`, launch plan D4: "Indus Valley"
  to "Independent India", 13 in all, no dates or dashes) is a real field now: the generation/revision prompts pick
  it from that list, `ContentValidator` rejects an empty or unlisted one (so the retry and revision paths fix it), `common.models.Article`/`ArticleRecord`/the Flutter `Article` model all
  carry it (defaulting to `""`, so it needs no backfill to keep old rows and test fixtures working), and
  `schema.sql`/`2026-09-era-field.sql` add the column. It is also woven into full-text search now: `search_vector`
  weights era the same as tags (`'B'`), so searching an era's exact label (e.g. from the "Browse by era" grid
  below) ranks like any other tag match -- `2026-09-search-and-autocomplete.sql` carries this too (the hosted project
  ran a version from before era was added; see "Needs a person").
  Save/bookmark is a full second vertical slice paralleling Likes exactly, not a
  reuse of it: `saved_articles` table, `SaveService`, `/articles/{id}/save` + `/users/me/saves` routes on the
  backend; `SavesClient`/`SaveState`/`PendingSaves` in the app, registered in `main.dart` right after the
  equivalent Likes classes. `HomeScreen` ("Today") is rebuilt: a masthead (date, an avatar button -- see the
  Settings sheet, below), category chips that filter the loaded articles by tag
  or era, a rounded-artwork featured card, and an "Earlier this week" list -- both card sizes moved into
  `ArticleCard`, which now also carries the save-toggle bookmark button used everywhere it appears (Home, Archive,
  Search, Library). The old `AppHeader` (and the icon-only `LikeButton` it and the article screen used) are
  deleted, superseded by the masthead and by the article screen's own labelled Save/Like pills. `ArticleDetailScreen`
  is rebuilt around those two pills, a floating glass back button, and a plain (not overlaid) date/read-time/era
  byline; it has no share button yet (no share package, and no defined per-article URL to share), which
  "Not built" below tracks. `LikedArticlesScreen` (a standalone "your likes" list, opened from a header icon) is
  deleted along with that icon: the redesign has no such screen, only the per-article Like toggle. In its place,
  the Library tab is a real `LibraryScreen` -- a "Saved" section (`SaveState`/`SavesClient`, mirroring how Likes
  load) and a "Recently read" section backed by a new `ReadingHistory` (`SharedPreferences`-backed like
  `ArticleCache`, but device-local rather than per-user, since it is reading history, not an account record);
  `openArticle()` records into it for every screen that opens an article. The mockup's per-row "remove from saved"
  button reuses `SaveButton`; recently-read rows have no action, matching the mockup. `ReadingHistory` is now a
  `ChangeNotifier` (unusual for this app's local-only services, see its own doc comment) specifically so `AppShell`'s
  continue-reading bar -- a floating glass pill above the tab bar, reopening the most recently read article --
  updates the moment any screen opens a new one, without every one of them (Home, Library, Search, era cards) having
  to signal `AppShell` itself. It shows the article's own reading time rather than the design's fabricated
  "N min left": there is no reading-progress tracking to make a real *remaining* estimate. `SearchScreen` is
  restyled to match (a borderless rounded search field with a leading icon and a clear button, replacing the old
  bordered `AppInput`; the submit action is still a real, separate `AppButton` -- small and pill-shaped now -- since
  the app's debounced-autocomplete-then-submit search is real and asynchronous, unlike the mockup's instant
  client-side filter) and gains a "Browse by era" grid (`ApiClient.getEras`, a lightweight metadata-only fetch of
  the distinct eras among recent articles, each with a representative real article image -- not the mockup's
  bundled stock photos) shown whenever nothing has been searched for yet; tapping an era searches its exact label.
  Tapping the masthead's `AccountAvatar`
  while signed in opens `SettingsSheet` (a modal bottom sheet, not a pushed screen) instead of signing out directly;
  signed out, it still opens `AuthScreen`. The sheet shows the real signed-in email under a generic "Your account"
  label rather than the mockup's fake "Reader" display name, since the app has no real name concept. Its Appearance
  rows read/write the existing `ThemeModeState`, so the Light/Dark/System choice from Phase 1 is now reachable from
  the UI. A new `SettingsState` (`ChangeNotifier`, `SharedPreferences`-backed, same `.open()` factory convention)
  holds the rest: a `TextSize` enum (small/medium/large, 16/18/21pt) that `ArticleDetailScreen`'s body text actually
  resizes to (read defensively -- `TextSize.medium` when nothing registered a `SettingsState`, so tests that don't
  care about text size don't need to wire one up, the same tradeoff as `ReadingHistory` above); three notification
  toggles (daily story, weekly digest, product news); and an offline-download toggle. Both are documented in "Not
  built" below, since neither does anything beyond persisting a preference.
- **Crash reports**: `sentry_flutter`, on only in a build given `--dart-define=SENTRY_DSN=...`, which the release
  workflow passes from the `SENTRY_DSN` secret (see the app README for what a report holds). Session tracking is off:
  D6 chose crash reports only, and Play Console's Android vitals already give a crash rate.
- **Accessibility**: `test/accessibility_test.dart` holds Today, an article, Search, sign-up and Settings, in both
  themes and at double the system text size, to Flutter's guidelines: 48dp tap targets, a label on everything tappable,
  readable text contrast, and no overflow. Settings' switches merge with their label (a screen reader hears "Daily
  story, switch, on"), the text-size buttons say "Small/Medium/Large text", the tab bar caps its own text scaling at
  1.4x so its labels still fit, era cards keep a dark gradient under their label (readable on a bright photo or before
  it loads), and an article keeps a page-coloured strip under the status bar so the story never scrolls beneath the
  clock. TalkBack-level output was checked on an Android 15 emulator through its accessibility tree.
- **End-to-end tests**: `scripts/e2e.sh` runs every `integration_test/` on the Android emulator against
  `tools/local-stack`, each build in a memory-capped scope. `smoke_test.dart` walks the reader's journey: sign up,
  read and save today's story, find it in Library and in Search, sign out and back in, delete the account. It found
  that Library, kept built behind Today, never saw a save or a read made elsewhere; it now rebuilds from `SaveState`
  and `ReadingHistory` as they change, showing a just-saved story before the server lists it.
- **Search**: `search_articles` in `schema.sql` ranks a weighted `search_vector` over title, tags, era and summary (not
  article bodies, which live in Storage), so a tag- or era-only match is found too. PostgREST's `text_search` takes a
  column name, not an expression, which is why the vector is a stored column with a GIN index. Tags are stored as
  lowercase, hyphenated slugs whatever the model writes (`common.models.Article` normalises them on every load and save,
  so one topic is one tag and one suggestion). A tag like `covid-19` is indexed as typed and with the hyphen read as a
  space, so both `covid-19` and `covid 19` find it.
- **Scheduled publishing and takedown**: the public sees an article from its `date` in India on, unless its `status`
  is `withdrawn` (the read policy on `articles`, with `ist_today()`; search and suggestions follow it). The pipeline
  writes with the service role, which sees everything: `scrapper_main.py --publish-on YYYY-MM-DD` schedules a day,
  `--backlog N` fills the next N days after today that have no article, and a day's articles are numbered after the ones
  it has, so a second run never overwrites the first. The workflow takes both as inputs when run by hand. Reprocessing
  and image backfill reach scheduled articles too, and the saves and likes lists leave out what the public cannot
  read. A scheduled article's Storage files stay public, but each is named by its content's hash, so it cannot be
  guessed before its day.
- **Autocomplete**: `search_suggestions` holds every phrase a reader may type (the parts of each title split at a colon
  or dash, as they are and without a leading "the", "a" or "an", and the tags with hyphens read as spaces) with the
  number of articles that carry it. A phrase is kept only if searching for it finds the article it came from, so every
  suggestion leads to a result, and it is at most 200 characters. A trigger rebuilds the table after every change to
  `articles` (about 0.4 s at 2,000 articles, which suits one article a day) and a failed rebuild only warns, so it never
  stops a write. It is built from live articles only, and pg_cron rebuilds it at midnight IST, when a scheduled one
  goes live. `autocomplete_suggestions` returns the ones that start with what was typed, the phrases more articles
  carry first, then tags before titles, then shorter ones, at most 20; a lookup takes about 3 ms through PostgREST at
  2,000 articles (about a millisecond in the database), against the design's 50 ms. The app asks 200 ms after typing
  pauses and shows the suggestions in place of the results, which stay mounted underneath.

## Next

1. **Launch**: [`launch-plan.md`](launch-plan.md) orders the work left before a Google Play release: the store's
   requirements (a permanent app id, signing, legal pages, account deletion), content and the daily pipeline's
   production config, and operations.
2. **Semantic search**: the placeholder `article_embeddings` table was removed. It needs pgvector and an embeddings
   provider, and is deferred past launch.
3. **Backend hosting**: `backend/Dockerfile` is done (built from the repo root, since it copies `common/` too; not
   tried on a real Docker daemon here), but nothing needs the backend hosted yet: the app reads Supabase directly, and
   the daily pipeline runs in GitHub Actions.

## Needs a person

The launch plan's [person checklist](launch-plan.md#person-checklist) lists what launch needs from the owner. This
section records the state of the hosted project and of the content runs.

- **Sentry.** Crash reporting is built but sends nothing until a Sentry project (platform Flutter) exists, its DSN is
  added as the `SENTRY_DSN` Actions secret, and the next release build runs. Turn on "Prevent Storing of IP Addresses"
  in the project's Security & Privacy settings.

- **Hosted Supabase project.** Apply schema changes by hand, as a file in `backend/database/migrations/`. Every file
  there has been run on it, as of 2026-10-04: the `era` column, `saved_articles`, search with autocomplete (era included
  in `search_vector`), account deletion and `article_reports`. So has `2026-10-scheduled-publishing.sql`, on
  2026-12-23: withdraw an article by setting its `status` to `withdrawn` in the table editor. And
  `2026-12-private-article-files.sql`, on 2026-12-25: the app's public key can no longer list the article files. Read
  reports in the table editor (`article_reports`),
  newest first. An era label with a dash, like Nalanda's "427 CE - 1400 CE", still finds nothing from "Browse by era":
  search reads " - 1400" as "not 1400". `python scrapper/reprocess_articles.py --eras-only` gives every article an
  era from the controlled list (launch plan L16 runs it on the hosted project). Supabase permanently
  deactivates free projects paused for over 90 days, which is how the first project was lost: restore a paused one
  promptly. Add the app's URL under Authentication > URL Configuration > Redirect URLs for password reset, and keep
  email confirmation off, or sign-up returns no session.
- **OAuth.** Google and Facebook app registration has days of review lead time and has not been started.
- **Apple Sign-In.** The app redesign's "Continue with Apple" button calls `AuthState.signInWithApple`, which is
  wired to Supabase's real `signInWithOAuth(OAuthProvider.apple)` call path, but it cannot complete until the Apple
  provider is configured on the Supabase project (an Apple Developer account, a Services ID, and the matching
  entitlements) -- also days of lead time, and not started.
- **Article images.** Mohenjo-daro lost its images when a save during its reprocess failed partway through (fixed: saves
  are crash-safe now, launch plan L06); `backfill_images.py` gave it three again on 2026-10-04. Articles published
  before images were scaled carry the full-size originals (up to about 14 MB an article): `python
  scrapper/backfill_images.py --resize` re-hosts the same pictures at 1600px.
- **Reprocess the rest of the hosted articles.** Mohenjo-daro, Nalanda and Chauri Chaura have been rewritten and
  approved by the OpenRouter pipeline. Iron Pillar (`art_20260709_001`), Haldighati (`art_20260705_002`) and Rani of
  Jhansi (`art_20260705_001`) are left: the OpenRouter credits ran out ("can only afford" errors), so top them up
  first. `reprocess_articles.py` redoes every published article, so wait for its `--ids` option (launch plan L13)
  unless paying for all six again is fine. Expect genuine rejections, not just approvals: an earlier run correctly
  rejected Mohenjo-daro for citing facts attributed to a source not present in the scraped material.

## Deviations from the design

- Auth routes are `POST /auth/signup`, `/login` and `/logout`; the design's `/auth/register`, `/auth/refresh` and OAuth
  routes do not exist. The app signs in through `supabase_flutter`, not these endpoints.
- The app reads articles straight from Supabase's REST and Storage APIs instead of proxying through the backend, which
  is what lets a physical phone work without the dev machine.
- Articles do not carry `is_liked`. The article screen's Like pill reads `LikeState` and `AuthState` itself, and
  `LikeState` loads a user's likes on sign-in, so neither has the design's `fetchUserLikes` or `likedArticleIds`.
- Suggestions come from a pre-computed `search_suggestions` table filled by a trigger, as the design says, but it holds
  titles and tags only: no person, event or period entities, which would need named-entity extraction (requirement 7.6's
  names that appear only in an article's text are found by search, not suggested). Its `frequency` column became
  `article_count`, and `SearchService.autocomplete` looks it up through the `autocomplete_suggestions` function.
- Suggestions replace the results while they show, rather than dropping down over them, and there is no arrow-key
  navigation: the rows are focusable and take Enter, so Tab reaches them.
- Offline storage is `shared_preferences` rather than sqflite, which has no web support, and eviction is by capacity, so
  there is no `clearOldCache`.
- `ContentValidator.validate` returns `(valid, issues)`, not a `ValidationResult`.
- The `users` table has no `password_hash` or OAuth columns: Supabase Auth owns them.
- The redesign's onboarding feature slides use their own bundled photos (`bharatverse_app/assets/onboarding/`, one
  per slide, sourced from Wikimedia Commons under CC BY-SA 4.0 / GODL-India) rather than the design handoff's own
  stock art or a live fetch from published articles (tried first, then replaced: onboarding runs before the reader
  has any articles to draw a photo from, and the design's own placeholder photos were judged not exciting enough).

## Not built

- Alerting on critical errors (requirement 11.5) beyond a GitHub issue for a failed pipeline run (no email or chat
  integration of its own), and a rate limit shared across backend workers (it would need something like Redis).
- Native deep links for password reset: a phone app has to register a link scheme first. On the web, the link must be
  opened in the browser that asked for it (PKCE keeps the verifier there), and reloading while the new-password form is
  up leaves the reader signed in without one.
- `SearchFilters`; search while offline (nothing to search but the 50 cached articles' titles, tags and summaries --
  an offline `search_articles` would need its own copy of that logic).
- A share button on the article screen: the redesign's mockup has one, but there is no share package dependency yet
  and no defined per-article URL to share (the app has no deep-linkable article routes).
- The Settings sheet's notification toggles (`SettingsState.notifDaily`/`notifWeekly`/`notifAnnounce`) are UI +
  `SharedPreferences` only: no FCM/APNs integration, no backend table, and no code path that ever sends a
  notification. Toggling one can never mean a notification actually arrives -- push is out of scope for the
  product (`docs/requirements.md`), and neither design file for this redesign mentions it.

## Decisions

1. Build the vertical slice before broadening any layer.
2. Authentication is Supabase Auth, with no custom JWT code.
3. A physical iPhone was verified from a Mac with Xcode's free Personal Team signing. A debug build only launches from
   Xcode, because iOS grants the JIT permission it needs to a process with a debugger attached; use `--release` for an
   app that keeps working from the home screen. From Linux there is no native route (Xcode is Mac-only), so
   `scripts/run-device.sh` serves the web app to the phone's browser, where it installs from Safari's Add to Home
   Screen; that path has not been tried on an iPhone yet.
