# Mixtape Bug Hunt — Submission

## AI Usage

I used AI (Cursor) throughout this project as a navigation and verification partner, not as a blind bug-finder.

**Codebase orientation:** After reading `README.md` and `models.py` myself, I asked the AI to summarize each service file's responsibilities and trace call chains (e.g., rating a song from route → service → notification). This helped me confirm my mental model quickly, but I verified every claim by reading the actual source.

**Debugging:** Once I had a hypothesis from reading the code, I used AI to explain edge cases — for example, the difference between Python's `datetime.weekday()` (Monday=0, Sunday=6) and why a `weekday() != 6` guard on the streak increment branch would incorrectly reset streaks on Sundays. I also asked about SQLAlchemy join behavior when a query outer-joins a many-to-many tag table.

**Where AI was wrong or incomplete:** The AI initially suggested the search duplicate bug would always show up in API responses, but when I ran the code I found SQLAlchemy 2.x deduplicates `Song` ORM instances by primary key even when the SQL join produces multiple rows. I still fixed the unnecessary `outerjoin` because it is the root cause pattern described in the issue, even if ORM deduplication masked it in some environments. For the feed bug, I had to reproduce it myself by seeding a listening event from calendar yesterday (within the 24-hour rolling window) — the AI's generic "use calendar day cutoff" suggestion was right, but only became convincing after I confirmed Simone appeared in the feed with a July 4 timestamp while today was July 5.

**What I did myself:** All reproduction steps, test runs, fix implementation, commit messages, and root cause write-ups were driven by reading the code and running `pytest` and Python REPL checks against seeded data.

---

## Codebase Map

### Main Files

| File | Responsibility |
|------|----------------|
| `app.py` | Flask application factory (`create_app`). Configures SQLite DB, initializes SQLAlchemy, registers four blueprints (`/songs`, `/playlists`, `/users`, `/feed`), and calls `db.create_all()`. |
| `models.py` | SQLAlchemy models and association tables. Defines `User`, `Song`, `Tag`, `ListeningEvent`, `Rating`, `Playlist`, `Notification`, plus join tables `friendships`, `song_tags`, and `playlist_entries` (which stores an explicit `position` column for playlist ordering). |
| `routes/songs.py` | HTTP layer for song search, detail, rating (`POST /songs/<id>/rate`), and listening events (`POST /songs/<id>/listen`). Parses query/body params and delegates to services. |
| `routes/playlists.py` | Playlist CRUD-ish routes: create, get metadata, list songs, add song to playlist. |
| `routes/users.py` | User profile, streak lookup, notifications list, mark-as-read. |
| `routes/feed.py` | Friends Listening Now and general activity feed endpoints. |
| `services/streak_service.py` | Records listening events and updates consecutive-day streak logic on `User.listening_streak`. |
| `services/feed_service.py` | Builds "Friends Listening Now" (recent, deduplicated per friend) and activity feed (recent N events). |
| `services/search_service.py` | Case-insensitive title/artist search returning song dicts with tags. |
| `services/notification_service.py` | Creates notifications for playlist-add and rating interactions; retrieves/marks notifications. |
| `services/playlist_service.py` | Creates playlists and retrieves ordered song lists via `playlist_entries.position`. |
| `seed_data.py` | Drops/recreates DB with 5 users, friendships, 13 songs (0/1/3+ tags), playlists, listening events, and sample notifications. |

### Data Flow — Friend Rates a Shared Song

1. Client sends `POST /songs/<song_id>/rate` with `{user_id, score}`.
2. `routes/songs.py` → `rate()` validates input and calls `notification_service.rate_song()`.
3. `rate_song()` loads the `Song` and `User`, upserts a `Rating` row, commits.
4. If the rater is not the original sharer, `create_notification()` inserts a `Notification` with type `song_rated` for `song.shared_by`.
5. Client can fetch notifications via `GET /users/<user_id>/notifications`.

### Data Flow — User Listens to a Song (Streak Update)

1. Client sends `POST /songs/<song_id>/listen` with `{user_id}`.
2. `routes/songs.py` → `listen()` calls `streak_service.record_listening_event()`.
3. Service creates a `ListeningEvent`, calls `update_listening_streak()` comparing today's date to `user.last_listened_at`, then commits.

### Patterns Noticed

- **Thin routes, fat services:** Every route does input parsing/JSON formatting only; business logic lives entirely in `services/`.
- **Notifications mirror social actions:** Playlist-add already notified the sharer; rating was intended to follow the same pattern but was missing the notification step.
- **Ordering via join table:** Playlist song order is explicit via `playlist_entries.position`, not insertion order on a simple many-to-many.
- **Bugs cluster around boundary conditions:** Sunday streak reset, rolling 24h vs calendar day for "now", off-by-one slice on playlist results, unnecessary SQL join causing duplicate rows.

### Bug Plan

I fixed all five issues. Issues #1, #3, and #5 have dedicated pytest coverage. Issues #2 and #4 were reproduced manually against seeded data.

---

## Root Cause Analyses

### Issue #1 — My listening streak keeps resetting

**How you reproduced it:** Ran `pytest tests/test_streaks.py::test_streak_increments_on_sunday -v`. The test simulates listening on Saturday 2024-06-15 then Sunday 2024-06-16. Before the fix, streak stayed at 1 instead of incrementing to 2. This only triggers on Sundays when the prior listen was exactly one calendar day ago.

**How you found the root cause:** Read `services/streak_service.py` → `update_listening_streak()`. The increment branch on line 73 had an extra guard `today.weekday() != 6`. Traced what happens when `days_since_last == 1` on a Sunday: the guard fails, execution falls through to the `else` branch that resets streak to 1.

**The root cause:** Python's `datetime.weekday()` returns 6 for Sunday. The code treated Sunday as a special case where consecutive-day listening should *not* increment the streak (`days_since_last == 1 and today.weekday() != 6`). So listening Saturday then Sunday matched `days_since_last == 1` but failed the weekday check, causing a reset to 1 instead of an increment.

**Your fix and side-effect check:** Removed the `today.weekday() != 6` guard so any consecutive calendar day increments the streak. Ran full `tests/test_streaks.py` — all five tests pass, including same-day no-double-count and skipped-day reset.

---

### Issue #2 — Friends Listening Now shows people from yesterday

**How you reproduced it:** Seeded DB, deleted Simone's recent listening events, inserted one event at `now - 22 hours` (timestamp on calendar yesterday, July 4, while today is July 5). Called `get_friends_listening_now(nova.id)` — Simone appeared in the feed with yesterday's date. Before fix: 3 friends shown including stale yesterday activity within the rolling window.

**How you found the root cause:** Read `services/feed_service.py`. Noticed `RECENT_THRESHOLD = timedelta(hours=24)` and cutoff computed as `now - 24 hours`. This is a rolling window, not a "today" boundary — any event from the last 24 hours qualifies, even if it happened on the previous calendar day.

**The root cause:** "Listening Now" used a rolling 24-hour cutoff. A friend who listened late last night (calendar yesterday) but less than 24 hours ago still appeared as "listening now" the next morning.

**Your fix and side-effect check:** Replaced rolling 24-hour cutoff with start-of-today UTC (`now.replace(hour=0, minute=0, second=0, microsecond=0)`). Re-ran reproduction script — Simone no longer appears. Recent events from today still appear for Darius, Kenji, etc.

---

### Issue #3 — The same song keeps showing up twice in search

**How you reproduced it:** Ran `pytest tests/test_search.py` — the multi-tag test documents that "Crown Heights Anthem" (3 tags) should appear once but the join can produce duplicates. Also inspected `search_songs()` and confirmed an `outerjoin` on `song_tags` multiplies SQL rows for multi-tag songs. (SQLAlchemy 2.x ORM deduplication masked this in some runs, but the join is structurally wrong.)

**How you found the root cause:** Read `services/search_service.py` → `search_songs()`. The query outer-joins `song_tags` even though tags are not used in the WHERE clause — tags are loaded later via the `Song.tags` relationship in `to_dict()`. The join serves no filtering purpose and produces one SQL row per tag.

**The root cause:** An unnecessary `outerjoin` on the `song_tags` association table caused the SQL query to return one row per tag attached to a matching song. Depending on ORM/session behavior, this could surface as duplicate songs in search results.

**Your fix and side-effect check:** Removed the outerjoin and added `.distinct()` as a safeguard. Tags still load correctly through the ORM relationship. All five search tests pass.

---

### Issue #4 — Notified on playlist add but not on rating

**How you reproduced it:** Seeded DB. Called `rate_song(nova.id, simone_song.id, 4)` where Nova rates a song Simone shared. Checked `get_notifications(simone.id)` — count stayed at 0, no `song_rated` notification. By contrast, seed data includes a working `song_added_to_playlist` notification demonstrating the expected pattern.

**How you found the root cause:** Compared `notification_service.add_to_playlist()` (which calls `create_notification()` when `song.shared_by != added_by_user_id`) with `rate_song()` (which only upserts the `Rating` and returns). The route `POST /songs/<id>/rate` correctly calls `rate_song()`, but the service never notifies the sharer.

**The root cause:** `rate_song()` saved the rating but had no notification step. The playlist-add path already demonstrated the intended pattern: notify the original sharer when someone else interacts with their song.

**Your fix and side-effect check:** After committing the rating, if `song.shared_by != user_id`, call `create_notification()` with type `song_rated`. Re-ran reproduction — Simone receives one notification. Self-rating (sharer rates own song) correctly skips notification, matching playlist-add behavior.

---

### Issue #5 — The last song in a playlist never shows up

**How you reproduced it:** Ran `pytest tests/test_playlists.py::test_playlist_returns_all_songs -v`. Playlist with 5 songs returned 4 — "Track 5" missing. `test_playlist_returns_songs_in_order` also failed.

**How you found the root cause:** Read `services/playlist_service.py` → `get_playlist_songs()`. The return statement was `[song.to_dict() for song in songs[:-1]]` — Python slice `[:-1]` excludes the last element.

**The root cause:** An off-by-one error in the list comprehension slice discarded the final song in every non-empty playlist.

**Your fix and side-effect check:** Changed return to `[song.to_dict() for song in songs]` (no slice). All three playlist tests pass, including empty playlist edge case.
