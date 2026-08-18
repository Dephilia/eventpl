# Eventpl

Eventpl is a minimal FastAPI/Jinja2 moderated YouTube request flow for a live event. It accepts and canonicalizes supported YouTube URLs locally; it never fetches submitted URLs or provider metadata.

## Setup

Python 3.11+ is recommended:

Install and run all Python commands through uv:

```sh
uv sync --extra test
```

## Browser phase gates

Install the browser-test dependencies and Chromium separately from the normal unit-test environment:

```sh
uv sync --extra browser
uv run playwright install chromium
```

Run the gates sequentially, one phase at a time; a failure stops advancement to the next phase:

```sh
uv run pytest -q tests/browser -m phase0
uv run pytest -q tests/browser -m phase1
uv run pytest -q tests/browser -m phase2
uv run pytest -q tests/browser -m phase3
uv run pytest -q tests/browser -m phase4
uv run pytest -q tests/browser -m phase5
uv run pytest -q tests/browser -m phase6
uv run pytest -q tests/browser -m phase7
uv run pytest -q tests/browser -m phase8
uv run pytest -q tests/browser -m phase9
uv run pytest -q tests/browser -m phase10
```

Phase 0 is currently a precise skipped gate because no hardware playback feasibility route or hardware test harness is implemented. Phase 10 checks deterministic visual-oriented landmarks, responsive phone/tablet/desktop/player layouts, locale layout validity, and no-overflow invariants; it does not claim pixel-perfect hardware rendering. Phase 3 checks the server/player UI, official YouTube IFrame API URL, and event-bound player URL only; it does not claim real provider or hardware playback. Phase 4 adds short-polling admin fragments and player queue recovery; it does not claim real provider or hardware playback. Phase 8 checks deterministic responsive layout, touch target sizing, focus/status semantics, and no-overflow invariants at representative smartphone, tablet, and desktop viewports; it does not claim visual hardware or TV behavior.

Safe local defaults are provided. The local admin login is `admin` / `local-admin-password`. For a deployment, set `DATABASE_URL`, `SECRET_KEY` (at least 32 characters), `ADMIN_USERNAME`, `ADMIN_PASSWORD_HASH`, `ENVIRONMENT=production`, `PUBLIC_BASE_URL` (an `https://` URL), and `SESSION_HTTPS_ONLY=true`. Generate a password hash with:

```sh
uv run python -c 'from app.security import password_hash; print(password_hash("choose-a-password"))'
```

Production startup fails clearly if secure bootstrap settings are absent. SQLite tables are created automatically. This Phase 3 schema adds `queue_items`, `playback_devices`, and playback fields; back up and recreate an existing local SQLite database when upgrading from earlier phases (there are no migrations).

## Run

```sh
uv run uvicorn app.main:app --reload
```

Log in at `/admin`, create an event, and share the displayed `/e/<public-token>` URL or QR image. The admin dashboard stores a selected event in the signed admin session; the event selector is visible on every event-scoped admin page and switching does not require logging in again. Each event has an explicit `EventAdminAccess` record for the configured admin identity; creating an event grants that access. The newest-event first-login fallback only considers authorized events. In development, a legacy database with no access rows may temporarily fall back to all events; production requires explicit access records and never exposes every event. The selected event is enforced in both authorization and database predicates: pending submissions, queue, moderation, QR, playback, devices, and audit output cannot read or mutate another event. Every customer request is pending until explicitly approved, rejected, or deleted. Approving a request atomically appends it to the event queue, subject to `max_queue_length`; a full queue leaves it pending. The admin dashboard displays active queued items in position order and provides CSRF-protected up/down/top, remove, and skip controls. Only active events accept submissions and moderation/queue mutations; paused and archived events retain readable history but reject those changes with a conflict. Remove/skip retain queue history and keep the submission approved. The audit log is available at `/admin/audit`.

SQLite foreign keys are enforced for every application connection, and active queue positions are uniquely constrained and normalized transactionally. SQLite remains a single-writer database: concurrent admin requests can receive a controlled conflict and should be retried. SQLite schema changes are not migrated automatically; back up and recreate existing Phase 1 databases when upgrading because this project still uses `create_all` rather than Alembic migrations.

## Test

```sh
uv run python -m compileall -q app tests
uv run pytest -q
uv run ruff check .
```

The browser fixture starts each scenario's uvicorn server with a temporary SQLite database and test-only settings, never the developer `eventpl.db`. Phase 5 adds event-scoped `event_history`, `active_queue`, and `allow_all` duplicate policies plus manual/automatic approval. Existing Phase 4 SQLite databases are upgraded at startup: the legacy `allow_duplicates` value maps to `event_history` or `allow_all`; new events use `event_history` and manual approval by default.

Queue management and server-authoritative YouTube TV playback are implemented. The admin dashboard polls the selected event's pending submissions, queue, and playback fragments every three seconds, and asynchronously submits moderation and queue forms while retaining normal form navigation as a fallback. Create a device in the admin dashboard; its one-time URL contains the only raw player token and is event-bound as `/e/<event-id>/player/<device-token>`. The event ID is checked during token authentication, so a valid token cannot be used against another event's page or status/actions. The old `/player/<device-token>` URL redirects only after token lookup and does not weaken event binding. The player uses only the official YouTube IFrame API (`https://www.youtube.com/iframe_api`), never downloads or proxies media, and starts only after the operator clicks Start. Claims have a short lease and are audited; a stale claim expires and can be reclaimed. Admin Stop / blank is a command observed by player polling, and does not fake queue completion. Device token authentication is separate from admin sessions.

Phase 7 adds an optional YouTube search suggestion flow. Search is disabled by default and requires both `YOUTUBE_SEARCH_ENABLED=true` and an official YouTube Data API key (`YOUTUBE_SEARCH_API_KEY`, or the deliberately shared `YOUTUBE_DATA_API_KEY` fallback). The server sends only a bounded query to the official search endpoint, applies a process-local per-event/IP rate limit, returns normalized video results, and never persists or plays a result until the customer selects its canonical URL and submits through the existing CSRF-protected flow. The API endpoint is fixed to Google's official YouTube Data API; tests mock the provider client rather than redirecting it. Niconico remains explicitly disabled because no supported official external embed/playback mechanism is available in this environment; it is not scraped, downloaded, proxied, or presented as playable. Search tests mock provider API responses and do not claim real provider playback or hardware behavior.
