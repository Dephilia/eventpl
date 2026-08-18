# Eventpl Proposal

## 1. Product summary

Eventpl is a moderated event jukebox: customers submit song/video requests through a QR code, while an administrator reviews the requests and operates a playlist that plays on a venue TV and speaker.

The product should not be treated as a media-hosting service. Eventpl should embed content from supported providers and never download, proxy, transcode, or re-host third-party videos.

The first release should optimize for reliable operation during a real event rather than a large feature set.

> **Recommended MVP:** customer YouTube URL submission, manual moderation, a server-authoritative queue, and a dedicated TV player page.

---

## 2. MVP assumptions

The initial system is designed around these assumptions:

1. One server can host multiple isolated events.
2. Each event has one venue and one main playback screen in the MVP.
3. Customers do not need accounts.
4. Customers access the submission page through an event-specific public URL or QR code.
5. Customers submit a YouTube URL. Niconico is a later provider extension.
6. Every request starts as `pending` and requires administrator approval.
7. Only approved requests can enter the playback queue.
8. Playback is sequential: one item plays at a time.
9. The administrator can select an event and then approve, reject, reorder, skip, pause, stop, remove, and delete items for that event.
10. The TV operator must click **Start playback** once. Audible autoplay cannot be guaranteed after a browser restart.
11. A failed, unavailable, blocked, or timed-out item is skipped and recorded.
12. The product does not promise gapless playback, ad-free playback, uninterrupted playback, or that every submitted URL will remain playable.
13. Live streams and playlists are excluded from the first version.

These assumptions should remain visible in the product documentation and become configurable policies only when real usage requires it.

---

## 3. Core user flows

### 3.1 Admin creates an event

The admin enters:

- Event name
- Topic or description
- Optional event date
- Maximum video duration
- Maximum queue length
- Allowed providers
- Duplicate-song policy: block duplicates for the whole event, block duplicates only while active in the queue, or allow duplicates in the queue
- Whether requests require approval (manual approval or auto-approval)

The system generates an event-specific public URL:

```text
https://eventpl.example/e/<public-token>
```

The admin displays this URL as a QR code.

The system also provides a separate TV/player URL:

```text
https://eventpl.example/e/<event-id>/player/<device-token>
```

The player URL must not expose administrator controls. The event ID and device token bind the player to exactly one event; a player for one event must never receive another event's queue or playback commands.

### 3.2 Customer submits a request

The customer opens the QR URL and sees:

- Event title and topic
- URL input
- Optional display name
- Optional message
- Submission rules
- Submission button

Example:

```text
Paste a YouTube URL
[ https://www.youtube.com/watch?v=... ]

Display name, optional
[ Dephilia ]

[ Submit request ]
```

After submission, display:

> Your request was sent to the organizer for approval.

Do not promise that the request will play.

#### Submission validation

The first release should accept only known provider domains and canonical video IDs:

- `youtube.com`
- `youtu.be`
- `m.youtube.com`
- Later: approved Niconico domains

Reject:

- Arbitrary URLs
- URL shorteners
- Playlists
- Live streams
- Unsupported providers
- Malformed URLs
- Excessively long values

The backend must not fetch arbitrary user-provided URLs. Parse and validate the URL locally to avoid SSRF and abuse-proxy problems.

### 3.3 Admin moderates requests

The admin dashboard should have three major sections.

#### Pending requests

Each request card shows:

- Thumbnail
- Provider
- Title
- Channel/uploader
- Duration, if available
- Requester name
- Request message
- Submitted time
- Original URL
- Preview button

Actions:

```text
[ Approve ] [ Reject ] [ Delete ]
```

#### Approved queue

Show the playback order clearly:

```text
1. Song A       [Move up] [Move down] [Skip] [Remove]
2. Song B       [Move up] [Move down] [Skip] [Remove]
3. Song C       [Move up] [Move down] [Skip] [Remove]
```

Actions:

- Drag and drop reorder
- Move to top
- Remove from queue
- Play next
- Pause queue
- Stop queue
- Emergency blank/stop

#### Playback status

Show:

- Current item
- Player online/offline status
- Last heartbeat
- Current playback time
- Last error
- Queue length
- Number of skipped items

#### Event selection

The admin dashboard must provide an event selector that is visible and easy to reach from every event-scoped admin page. The admin can:

- See the events they are authorized to manage.
- Switch the active event without logging in again.
- See the selected event name and status in the dashboard header.
- Create a new event and automatically switch to it.
- Avoid accidentally applying moderation, queue, or playback actions to another event.

Changing the selected event changes the dashboard context only. It must not affect another event's queue, player, public submission page, settings, or audit history. Destructive actions should identify the selected event in the confirmation dialog when appropriate.

### 3.4 TV playback

The TV opens a dedicated player page.

Initial state:

```text
Eventpl
Ready to start playback

[ Start playback ]
```

After the operator clicks **Start playback**:

1. The TV requests the next approved item.
2. The server atomically assigns that item to the player.
3. The TV loads the provider player.
4. The TV reports playback state to the server.
5. When the item ends, the TV requests the next item.
6. The server records the result of the previous item.

The server, not the browser, is authoritative about queue order.

---

## 4. Playback state machine

A request and its playback history should have explicit states:

```text
pending
  ↓
approved
  ↓
claimed
  ↓
playing
  ├── completed
  ├── skipped
  ├── failed
  └── expired
```

A queue item must never silently disappear. Every state transition should be recorded with a timestamp and reason.

Example failure reasons:

- `provider_error`
- `embed_disabled`
- `video_unavailable`
- `autoplay_blocked`
- `network_timeout`
- `operator_skipped`
- `admin_removed`
- `player_disconnected`

A lease or timeout is required so that a broken player cannot block the queue forever.

---

## 5. Recommended technical architecture

### 5.1 Recommended MVP stack

Because the primary development experience is Rust/Python with limited JavaScript/HTML experience, the MVP should avoid a separate frontend framework.

#### Backend

- Python
- FastAPI
- SQLAlchemy or SQLModel
- Alembic migrations
- Pydantic
- Uvicorn

#### Database

- SQLite for local development and a small single-event deployment
- PostgreSQL when supporting multiple simultaneous events or stronger concurrent writes

#### Frontend

- Jinja2 server-rendered templates
- HTMX for simple admin/customer interactions
- Small amounts of vanilla JavaScript
- Simple custom CSS or Pico CSS

The TV page necessarily uses JavaScript because the YouTube IFrame Player API is JavaScript-based.

#### Deployment

```text
Docker Compose
├── Eventpl application
├── PostgreSQL, optional for MVP
└── Caddy or Nginx for HTTPS
```

The TV should use a dedicated Chromium/Chrome browser profile.

### 5.2 Multi-event operation

One application deployment may serve multiple events concurrently. Events are isolated tenants within the application, while an event remains the unit of public access, moderation, queue management, playback, and audit history.

The admin dashboard uses an event-scoped route or server-side selected-event context. Every event-scoped read and write must enforce the selected event at the authorization and database-query layers; filtering only in the template is not sufficient.

At minimum:

- Admins can manage one or more authorized events through an event selector.
- Public event tokens identify only one event and cannot be used to access another event.
- Player device tokens are bound to one event.
- Submissions, queues, playback leases, devices, settings, and audit events cannot cross event boundaries.
- Event-specific settings such as duration limits, queue limits, providers, and approval policy are applied from the selected event.
- A slow or busy event must not change the queue order or playback state of another event.
- The dashboard should expose per-event health and queue metrics before introducing global capacity limits.

The MVP may run multiple events on SQLite for development or very small deployments, but PostgreSQL is preferred for concurrent multi-event operation. Database constraints and indexes should include `event_id` where relevant, especially for queue positions, public tokens, device tokens, and provider identities.

### 5.3 Rust alternative

A future Rust implementation could use:

- Axum
- SQLx
- PostgreSQL
- Askama or Tera
- HTMX
- Tokio
- `tracing`

However, product risk is not backend performance. FastAPI will probably enable faster validation of the event workflow. Keep the HTTP/API boundary clean so the backend can be migrated later if Rust becomes desirable.

### 5.4 Realtime communication

Start with short polling:

- Admin dashboard polls every 2–5 seconds.
- TV polls for commands/status every 1–2 seconds.
- Customer submission uses normal HTTP.

If needed, add Server-Sent Events later:

- HTTP POST for commands
- SSE for admin/player notifications
- Polling fallback when SSE disconnects

Avoid WebSockets until bidirectional low-latency communication is actually needed.

---

## 6. Data model

### `events`

```text
id
public_token
name
topic
status                  active / paused / archived
max_video_duration
max_queue_length
allow_youtube
allow_niconico
duplicate_policy         event_history / active_queue / allow_all
require_approval         manual approval when true; auto-approve when false
created_at
updated_at
```

The public token should be random and unguessable. Administrator credentials must never be stored in plain text.

### `submissions`

```text
id
event_id
provider                youtube / niconico
external_id             provider video ID
canonical_url
title
thumbnail_url
channel_name
duration_seconds
is_live
requester_name
requester_message
status                  pending / approved / rejected / completed / failed
submitted_at
moderated_at
moderated_by
```

Store the provider and canonical external ID. Do not use the raw URL as the only identity because the same video can have many URL formats.

### `queue_items`

This can initially be combined with `submissions`, but a separate table gives cleaner playback history and future flexibility.

```text
id
event_id
submission_id
position
state                   queued / claimed / playing / completed / skipped / failed
claimed_by
lease_expires_at
started_at
ended_at
failure_reason
```

### `playback_devices`

```text
id
event_id
name
device_token_hash
last_seen_at
current_queue_item_id
status
```

Example device name:

```text
Main TV
```

### `audit_events`

```text
id
event_id
actor_type              admin / customer / player / system
actor_id
action                  approve / reject / skip / reorder / play / fail
target_id
payload_json
created_at
```

The audit log answers questions such as:

- Who approved this video?
- Why was this item skipped?
- Which admin reordered the queue?
- What happened when the player disconnected?

---

## 7. Provider integration

Use a provider adapter boundary so provider-specific code does not spread throughout the application.

```python
class ProviderAdapter(Protocol):
    def parse_url(self, url) -> ParsedMedia:
        ...

    def get_metadata(self, media_id) -> MediaMetadata:
        ...

    def create_player_config(self, media_id) -> PlayerConfig:
        ...
```

Implementations:

```text
YouTubeAdapter
NiconicoAdapter
```

### 7.1 YouTube

Implement YouTube first using the official YouTube IFrame Player API.

The player page should:

- Create one official YouTube player
- Use the official player controls
- Set a valid `origin`
- Permit autoplay where supported
- Listen for player state events
- Handle player errors
- Report state to Eventpl
- Never download or proxy media

Possible reasons a video cannot play include:

- Browser autoplay policy
- Embed disabled by the owner
- Age restriction
- Region restriction
- Removed/private video
- Copyright restriction
- Network failure
- Login or consent requirement

The player should display an operator-facing error state:

```text
Unable to play this item.

[ Skip item ] [ Retry ] [ Stop playback ]
```

### 7.2 Search

Do not include YouTube search in the first implementation. URL submission is enough to validate the main workflow.

Search introduces:

- API key management
- API quota usage
- Search abuse
- Caching rules
- Additional policy requirements
- Provider-result differences

Add search later as a server-side, rate-limited feature. Prefer direct URL submission until the request flow is proven.

### 7.3 Niconico

Treat Niconico as a separate provider and implement it only after a feasibility test.

Confirm before implementation:

1. The currently supported official embed mechanism.
2. Whether external embedding is allowed for the intended use.
3. Whether playback events are available.
4. Whether autoplay works on the actual TV browser.
5. Commercial and public-event restrictions.
6. Age, region, and account requirements.

If reliable end/error callbacks are unavailable, Niconico cannot safely control a continuous queue. It should initially be preview-only or manually advanced by the operator.

Do not build the Niconico integration around scraping, downloading, or undocumented player behavior.

---

## 8. Moderation policy

The default policy should be:

```text
Every customer request → pending → explicit admin approval
```

Useful configurable policies:

- Maximum video duration, for example 10 or 15 minutes
- Reject live streams
- Reject playlists
- Duplicate policy: block duplicates for the whole event, block only while active in the queue, or allow all duplicates
- Optional blocked keywords
- Optional blocked channels
- Maximum queue length
- Customer submission cooldown
- Hide requester messages from the TV
- Hide the queue from customers
- Two-person approval for higher-risk events

The admin must have immediate controls:

```text
[ Emergency stop ]
[ Blank screen ]
[ Skip current item ]
```

URL metadata, titles, channel names, thumbnails, and requester messages are untrusted input. Escape all rendered content.

---

## 9. Security and abuse controls

Implement:

- Random, unguessable event tokens
- Rate limiting per IP and event
- Submission quotas
- Maximum URL/message lengths
- Strict provider allowlist
- CSRF protection for browser forms
- Admin session authentication
- Hashed player device tokens
- Secure cookies
- HTTPS
- Content Security Policy
- Carefully configured iframe permissions
- Audit logs
- Emergency stop controls

Do not fetch arbitrary user-provided URLs from the backend. Parse supported URLs and extract canonical provider IDs instead.

Collect as little personal information as possible. Display names should be optional and retained only as long as operationally necessary.

---

## 10. Operational requirements

The player browser is an operational device, not just another web client. It may:

- Sleep
- Update
- Lose network connectivity
- Lose audio output
- Exit fullscreen
- Hang
- Lose autoplay permission
- Reload after power loss

A real venue deployment should have:

- Dedicated browser profile
- Disabled sleep and screen saver
- Wired network where possible
- Stable audio output configuration
- Spare playback device
- Spare HDMI/audio path
- Visible player health status
- Manual operator runbook
- Backup or fallback display

The admin dashboard should show when the player is offline or has not sent a heartbeat recently.

---

## 11. Development roadmap

### Phase 0: playback feasibility spike

Before building the complete UI:

- Create a static YouTube player test page.
- Test start, pause, end, and error callbacks.
- Test the exact TV/browser hardware.
- Test browser restart and network interruption.
- Test one Niconico embed separately.

This prevents building a queue system around an unreliable playback assumption.

### Phase 1: event and submission MVP

Build:

- Event creation
- Public event URL
- QR code generation
- URL parsing
- Customer submission
- Admin login
- Admin event list and event selector
- Pending request list scoped to the selected event
- Approve/reject actions
- SQLite database
- Basic audit events

Acceptance criterion:

> A customer can submit a YouTube URL, an admin can select the relevant event, and the admin can approve or reject the request without exposing or changing another event's data.

### Phase 2: approved queue

Build:

- Approved queue
- Queue ordering
- Duplicate-policy enforcement
- Duration rules
- Queue limits
- Skip/remove actions
- Explicit queue state machine
- Admin playback status

Acceptance criterion:

> An admin can maintain a predictable approved queue without editing the database manually.

### Phase 3: YouTube TV player

Build:

- Dedicated player route
- Operator Start button
- YouTube IFrame API integration
- Sequential playback
- End/error handling
- Player heartbeat
- Playback lease expiry
- Manual skip
- Emergency stop/blank screen

Acceptance criterion:

> A sequence of approved YouTube items plays on the TV, and a broken item does not permanently block the queue.

### Phase 4: operational hardening and live admin updates

Build:

- Rate limiting
- Stronger authentication
- HTTPS deployment
- Structured logs
- Player health dashboard
- Reconnect behavior
- Database backup
- Admin audit trail
- Browser-level tests
- Event rehearsal checklist

#### Live admin dashboard updates

The admin interface must update without requiring a full-page browser refresh so that an organizer can moderate incoming requests and operate the queue continuously during an event.

Implement this incrementally using the existing server-rendered architecture:

- Poll the selected event's admin state every 2–5 seconds, using the short-polling approach described in the realtime communication section.
- Refresh pending submissions, approved queue items, queue positions, and playback status without losing the current event selection or in-progress form values.
- Intercept approve, reject, delete, reorder, skip, and remove actions with asynchronous requests where practical, then update the affected UI sections immediately.
- Keep normal HTTP form submission as a progressive-enhancement fallback when JavaScript is unavailable or an asynchronous request fails.
- Show a non-blocking update/error status so an admin knows whether the dashboard is current.
- Preserve CSRF protection, selected-event authorization, audit logging, and event isolation for every polling and mutation request.
- Avoid overwriting an admin's active input or moderation decision when a background refresh completes.
- Add Playwright scenarios proving that a new submission appears automatically and that moderation and queue actions update without a full-page navigation.

Acceptance criterion:

> While an event is active, a new customer request appears in the selected event's pending list within the polling interval, and an admin can approve, reject, reorder, skip, or remove items without manually refreshing the page or losing the selected event context.

Test intentionally:

- TV browser reload
- Network disconnect
- Invalid video
- Deleted video
- Embed-disabled video
- Admin reorder during playback
- Two tabs controlling one player
- Power loss
- Queue flooding

### Phase 5: submission policy and auto-approval

Make submission duplication and moderation policy explicit, configurable per event, and safe for continuous event operation.

Build:

- Add an event-level `duplicate_policy` with exactly three choices:
  - `event_history`: reject a video if it has ever been submitted in this event, including completed, skipped, removed, failed, or expired history.
  - `active_queue`: reject a video only while another submission for it is active in the queue or being played; allow a new request after the prior item reaches a terminal playback state.
  - `allow_all`: allow repeated submissions and repeated queue entries for the same video.
- Add an event-level auto-approval switch backed by `require_approval`.
- Expose both policies in event creation and any appropriate event settings UI, with `event_history` and manual approval as safe defaults.
- When auto-approval is enabled, validate the request and atomically approve and enqueue it without requiring an admin Approve click.
- Apply provider, duration, duplicate-policy, event-status, and queue-limit rules equally to manual and automatic approval.
- Handle queue-full and concurrent duplicate submissions without creating duplicate queue items or misleading success messages.
- Record automatic approval and enqueue actions in the audit log with an explicit system/customer actor distinction.
- Make the admin dashboard clearly identify manual-approval/auto-approval mode and the selected duplicate policy.
- In auto-approval mode, let the admin review incoming requests and remove or skip anything that should not play.
- Keep the existing manual pending/approve/reject flow unchanged when auto-approval is disabled.

#### Acceptance criteria

> With manual approval enabled, a valid request remains pending until an admin approves or rejects it. With auto-approval enabled, a valid request is approved and added to the selected event's queue without an admin Approve click, while the admin can still remove or skip it. `event_history` rejects any video previously submitted in the event; `active_queue` allows it again after the previous queue item reaches a terminal state; and `allow_all` permits repeated queue entries. All three policies are event-scoped and remain isolated from other events.

Add service, endpoint, and Playwright coverage for all duplicate policies, both approval modes, queue limits, audit records, event isolation, and concurrent-safe behavior.

### Phase 6: media metadata and playback compatibility

Improve the operational information shown to admins and make embedded-player failures understandable and actionable.

Build:

- Add optional provider metadata fields to submissions, initially YouTube title and channel/uploader name, with thumbnail metadata where it is safe and useful.
- Obtain metadata through an explicit provider adapter/API boundary; never fetch arbitrary user URLs, download media, proxy playback, or rely on scraping as an undocumented contract.
- Show the song/video title in pending submissions, the approved queue, playback status, audit context, and relevant player/admin error views.
- Keep canonical URL and provider video ID visible as fallback when metadata is unavailable.
- When YouTube reports an embed restriction or unavailable-video error, distinguish it from generic playback/network failure where the provider error code permits.
- Show an operator-facing message explaining that a video may play directly on YouTube but be unavailable in the embedded player.
- Provide safe actions such as Open on YouTube, Retry, Skip item, and Stop playback without blocking the rest of the queue.
- Record provider error codes and normalized failure reasons in playback history and audit events.
- Preserve server-authoritative queue progression and ensure an unavailable embedded video cannot permanently block the queue.
- Add service, endpoint, and Playwright coverage for title display, metadata fallback, embed-unavailable handling, queue continuation, event isolation, escaped metadata, and clearing dashboard-visible playback errors without deleting history.

#### Acceptance criteria

> The admin pending list and queue show a song/video title when provider metadata is available and retain a usable URL/ID fallback when it is not. If a video can play directly on YouTube but cannot be embedded, the player shows an understandable operator error with Open on YouTube, Retry, Skip, and Stop actions; the failed item is recorded and the queue remains operable. An event-scoped Clear playback errors action hides acknowledged errors from that selected event's dashboard without changing queue-item state or deleting queue/audit history.

### Phase 7: search and Niconico

Only after the YouTube URL-based flow works reliably:

- YouTube search
- Search result selection
- Niconico adapter
- Provider-specific error handling
- Provider feature flags
- Provider-specific moderation rules

### Phase 8: responsive interface improvement

Improve the interface for both smartphone and PC browser users using Tocas UI.

Build on the existing server-rendered frontend approach:

- Jinja2 templates
- HTMX interactions
- Small amounts of vanilla JavaScript
- Tocas UI for layout, components, forms, buttons, notifications, dialogs, tables, and responsive styling

#### Smartphone experience

Optimize the public customer page for QR-code users on small screens:

- Mobile-first responsive layout
- Large, touch-friendly form controls
- Clear URL validation and submission feedback
- Readable event information and submission rules
- Safe spacing for one-handed use
- No horizontal scrolling
- Accessible loading, error, and success states

Optimize the admin interface for occasional mobile operation:

- Responsive pending-request cards
- Touch-friendly approve, reject, delete, skip, and remove actions
- Queue controls that remain usable without drag and drop
- Compact playback status and player-health information
- Confirmation dialogs for destructive actions
- Sticky or easily reachable emergency controls

#### PC browser experience

Optimize the admin dashboard for desktop operation:

- Responsive multi-column dashboard layout
- Separate views or panels for pending requests, approved queue, and playback status
- Clear queue ordering and drag-and-drop reordering where supported
- Efficient moderation actions for multiple requests
- Visible current item, player status, heartbeat, errors, and queue metrics
- Keyboard-accessible controls and focus states

The dedicated TV/player page should remain visually simple and operator-focused:

- Large playback area
- Clear Start, Pause, Skip, Retry, Stop, and Blank controls where applicable
- Readable error and disconnected-player states
- Layout suitable for both a PC browser and a TV-connected browser

#### Design and accessibility requirements

- Use Tocas UI consistently instead of introducing a second component library.
- Define a small Eventpl visual layer for branding and event-specific states.
- Support narrow smartphone widths, tablet widths, and large PC screens.
- Maintain sufficient color contrast and visible focus indicators.
- Do not rely on color alone to communicate request or playback state.
- Ensure buttons and interactive elements have usable touch targets.
- Preserve escaped rendering of all user-provided content.
- Keep provider controls and playback behavior unchanged.

#### Acceptance criteria

> A customer can submit a request comfortably from a smartphone, an admin can moderate and operate the queue from either a smartphone or PC browser, and the TV/player page remains clear and reliable on a large display without horizontal scrolling.

---

### Phase 9: language switching

Add a user-selectable language switcher for the server-rendered interface. The first supported locales are:

- `en-US` — English (United States)
- `zh-TW` — Traditional Chinese (Taiwan)
- `ja-JP` — Japanese

Build on the existing Jinja2 and Tocas UI frontend approach:

- Add a language selector that is available from the public customer page, admin dashboard, and player/operator page where appropriate.
- Detect the browser's preferred language only as the initial default; allow the user to override it explicitly.
- Persist the selected language using a secure, non-sensitive cookie for anonymous customers and players, and the authenticated admin session or user preference where applicable.
- Use a stable locale fallback: unsupported locales fall back to `en-US`.
- Keep translations in dedicated message/catalog files rather than scattering text conditions throughout templates or Python code.
- Translate navigation, form labels, validation errors, moderation actions, queue states, player controls, notifications, and empty/error states.
- Localize dates, times, durations, and number formatting while preserving canonical provider data such as video titles and channel names unless translated metadata is explicitly available.
- Ensure language changes do not lose an in-progress form, moderation decision, queue state, or playback state.
- Keep provider embeds and third-party player behavior unchanged; the language switch applies to Eventpl UI and messages.
- Add accessible labels and keyboard support for the language selector, and identify the current language clearly.

#### Translation and content requirements

- Define a translation key naming convention and fail clearly when a required key is missing.
- Keep product, safety, moderation, and playback terminology consistent across all three locales.
- Review Japanese and Traditional Chinese translations natively before release; do not rely only on machine translation for user-facing operational or safety text.
- Avoid embedding locale-specific text in validation or state-machine logic.
- Keep user-generated content escaped and untranslated.

#### Acceptance criteria

> A customer, admin, or player operator can switch between `en-US`, `zh-TW`, and `ja-JP`; the selected language persists on subsequent visits, all Eventpl UI states remain understandable in the chosen language, unsupported browser languages fall back to `en-US`, and queue/playback behavior is unchanged.

---

### Phase 10: visual frontend redesign

Redesign the Eventpl frontend after the functional and localization phases are stable. This phase is about visual quality, information architecture, and product feel; it must not change queue, moderation, playback, provider, security, or localization behavior.

#### Design direction

- Establish a coherent Eventpl visual system with documented typography, spacing, color, surface, border, radius, elevation, status, and button tokens.
- Design the public customer page as a clear event request entrance rather than a generic form.
- Design the admin interface as an operational workspace with obvious priority: pending requests, active queue, playback health, errors, audit, and settings.
- Design the player as a focused TV/operator screen with a dark theater-style layout, large current-item information, and clear Start, Retry, Skip, Stop, and provider-error actions.
- Keep `en-US`, `zh-TW`, and `ja-JP` layouts valid; do not assume English text lengths.
- Review and improve Traditional Chinese wording during the redesign. Native-quality `zh-TW` terminology is part of the acceptance bar, not a cosmetic afterthought.

#### Admin interface

- Use a clear top bar for Eventpl identity, selected event, language, and admin context.
- Organize the dashboard into readable panels or navigation sections for Requests, Queue, Playback, Errors, Audit, and Settings.
- Give pending request cards a clear title, metadata, requester context, and primary moderation action.
- Make queue position, song title, thumbnail, provider, and queue controls visually scannable.
- Separate normal actions from destructive actions and make emergency controls prominent without making them easy to trigger accidentally.
- Preserve live polling, async actions, form fallbacks, event switching, and selected-event isolation.
- Use responsive multi-column layouts on desktop and a deliberate single-column/stacked workflow on small screens.

#### Public customer interface

- Create a clear event hero containing event name, topic, rules, and request status.
- Make search and URL submission understandable as one request flow, with compact result cards and an obvious selected-result state.
- Improve success, duplicate, unavailable, and validation states with consistent visual hierarchy.
- Keep the customer flow mobile-first, touch-friendly, and usable with one hand.

#### Player interface

- Use a distraction-free large-display layout with readable current title, channel, status, and error information.
- Give primary and recovery actions consistent size and hierarchy.
- Keep the provider iframe behavior and operator Start requirement unchanged.
- Do not add custom controls that replace or conceal official provider controls.

#### Accessibility and visual verification

- Preserve semantic HTML, keyboard navigation, visible focus, sufficient contrast, accessible names, reduced-motion behavior, and touch targets.
- Add responsive Playwright coverage for representative phone, tablet, desktop, and player viewports.
- Add screenshot snapshots or an equivalent deterministic visual-review artifact for public, admin, and player pages. Visual changes must be reviewed rather than accepted solely because text assertions pass.
- Verify no horizontal overflow and no layout breakage for all supported locales, especially Traditional Chinese and Japanese.
- Keep user-generated/provider content escaped and untranslated.

#### Acceptance criteria

> A first-time customer can understand and submit a request quickly, an admin can identify and operate the next important task without visual clutter, and a player operator can read and control playback from a large display. Public, admin, and player pages have a coherent visual system, remain usable at supported viewport sizes and locales, and pass functional regression, accessibility-oriented, and deterministic visual checks without changing application behavior.

## 12. Project structure

A practical initial FastAPI layout:

```text
eventpl/
├── pyproject.toml
├── README.md
├── proposal.md
├── Dockerfile
├── compose.yml
├── migrations/
├── app/
│   ├── main.py
│   ├── config.py
│   ├── db.py
│   ├── models/
│   │   ├── event.py
│   │   ├── submission.py
│   │   ├── queue.py
│   │   └── audit.py
│   ├── schemas/
│   ├── services/
│   │   ├── moderation.py
│   │   ├── queue.py
│   │   ├── playback.py
│   │   └── providers/
│   │       ├── base.py
│   │       ├── youtube.py
│   │       └── niconico.py
│   ├── routers/
│   │   ├── public.py
│   │   ├── admin.py
│   │   └── player.py
│   ├── templates/
│   │   ├── public/
│   │   ├── admin/
│   │   └── player/
│   └── static/
│       ├── css/
│       └── js/
└── tests/
    ├── test_queue_state.py
    ├── test_submissions.py
    ├── test_moderation.py
    └── test_player_api.py
```

Keep provider-specific behavior inside provider adapters.

---

## 13. Explicit non-goals for version one

Do not build these initially:

- React or another SPA frontend
- Mobile applications
- Customer accounts
- Payment
- Multiple venues
- Playlist import
- Live streams
- Arbitrary URL support
- Video downloading
- Media transcoding
- Ad removal
- Custom controls that hide provider UI
- AI moderation as the only moderation layer
- Redis, Kafka, or Kubernetes
- Perfect gapless playback
- Guaranteed unattended restart after power failure

The first product question is not whether Eventpl can become a sophisticated playlist platform. It is whether an organizer can safely operate a moderated request queue during a real event.

---

## 14. Major risks and mitigations

### Third-party playback is not fully controllable

Videos can disappear, become unembeddable, require login, show advertisements, or fail because of regional restrictions.

**Mitigation:** make skipping failed items normal, record the reason, and keep a manually vetted standby queue.

### Autoplay is unreliable

Browsers may block audible playback, especially after a reload or device restart.

**Mitigation:** require an explicit Start button and test the actual production TV/browser setup.

### Copyright and public performance

A customer URL does not prove that the venue has permission to play the content publicly. Eventpl should provide clear event-owner responsibility and a takedown mechanism, but the organizer may still need appropriate music/video licenses.

**Mitigation:** obtain legal advice for the countries and event types where the service will operate. Do not download or re-host third-party content.

### Niconico compatibility is uncertain

Embedding, autoplay, playback events, account requirements, regional availability, and public-display permissions may differ from YouTube.

**Mitigation:** keep Niconico behind a provider feature flag and implement it only using currently supported official mechanisms.

### The player device can fail

The TV browser, operating system, network, HDMI connection, or audio output can fail during an event.

**Mitigation:** use a dedicated device, monitor heartbeats, prepare a spare, and rehearse manual recovery.

### Moderation is imperfect

A URL alone cannot guarantee that content is suitable for the audience. The content may change after approval, and thumbnails/metadata may be misleading.

**Mitigation:** require manual approval, allow immediate skip/blank/stop, and re-check content shortly before playback when practical.

---

## 15. Launch gates

Do not use the system at a public event until these gates are satisfied.

### Rights gate

The event organizer has confirmed responsibility for music, video, and public-display permissions and has a takedown contact.

### Content gate

Every item is admin-approved, and emergency stop/blank controls have been tested.

### Platform gate

The exact TV/browser/device combination has been tested with the selected provider. Audible playback requires a known operator action.

### Resilience gate

The team has rehearsed network loss, reboot, player stall, invalid/deleted content, queue flooding, admin conflicts, and provider failure.

### Privacy/security gate

The system has a privacy notice, short retention policy, access control, input escaping, HTTPS, CSP, provider URL allowlisting, and no arbitrary server-side URL fetching.

---

## 16. Recommended first milestone

Implement this complete vertical slice for one selected event, while preserving the event boundary so a second event can run on the same server:

```text
Create event
→ Display QR code
→ Customer submits YouTube URL
→ Admin approves it
→ Approved queue is reordered
→ TV operator clicks Start
→ Videos play sequentially
→ Failed videos are skipped
→ Admin can stop or skip at any time
```

After this works during a small real event, add YouTube search and Niconico as separate provider-specific extensions.

---

## References

- [YouTube Data API documentation](https://developers.google.com/youtube/v3/getting-started)
- [YouTube IFrame Player API reference](https://developers.google.com/youtube/iframe_api_reference)
- [YouTube API Services Required Minimum Functionality](https://developers.google.com/youtube/terms/required-minimum-functionality)
- [YouTube API Services Developer Policies](https://developers.google.com/youtube/terms/developer-policies)
- [YouTube API Services Terms of Service](https://developers.google.com/youtube/terms/api-services-terms-of-service)
- [MDN autoplay guide](https://developer.mozilla.org/en-US/docs/Web/Media/Guides/Autoplay)
- [Niconico terms](https://site.nicovideo.jp/term/)

This document is an engineering/product proposal, not legal advice.
