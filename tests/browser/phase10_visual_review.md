# Eventpl Phase 10 visual-review artifact

This is the deterministic review contract for the Phase 10 server-rendered visual layer. The browser gate in `test_phase10.py` emits full-page PNG review captures under `test-results/phase10/` when the test runner preserves artifacts. The assertions intentionally review structure and layout invariants instead of relying on machine-specific pixel rasterization.

| Surface | Viewport | Capture | Required landmarks |
| --- | ---: | --- | --- |
| Public request | 320×568 | `public-phone.png` | event hero, find-video flow, submit flow, touch-sized submit control |
| Public request | 768×1024 | `public-tablet.png` | same landmarks, no horizontal overflow |
| Public request | 1440×900 | `public-desktop.png` | same landmarks, two-column request flow |
| Admin workspace | 768×1024 | `admin-tablet.png` | workspace header, playback status, requests, queue, errors |
| Admin workspace | 1440×900 | `admin-desktop.png` | same landmarks, operational multi-column layout |
| Player | 1920×1080 | `player-large-display.png` | event title, start/stop controls, status, player stage |

The gate also switches the public/admin/player pages through `zh-TW` and `ja-JP`, checks the localized landmark/control text, and checks `scrollWidth <= clientWidth`. Screenshots are review artifacts only; queue, moderation, polling, CSRF, provider iframe, and player API behavior remain covered by the earlier phase gates.
