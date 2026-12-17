# Changelog

## v0.2.0-beta.1 — isolated Windows operator testing

- Plan deferred shows and protected speech using xSchedule and verified audio durations.
- Preserve playback fade levels and prioritize Stop during command floods.
- Clean up incomplete startup and limit repeated watchdog restarts.
- Simplify offline integration settings and add a dashboard and operator checks.
- Keep automatic trimming and positive gain disabled pending output measurements.

## v0.2.0-dev — editor and operation hardening (unreleased)
- The offline editor now uses explicit integer-field metadata, preserves
  fractional operational settings, checks nulls, and imports JSON without
  prototype-setting merges. Browser validation covers these cases. Python and
  the editor now both require a valid integer MQTT port and strict TLS boolean.
- Zero retained log backups now truncates the active log at its byte limit.
- Successful track completion starts the next item without a fixed 200 ms
  retry delay; failures retain backoff.
- MQTT Stop bypasses ordinary command rate limits and displaces an older
  queued command when the bounded queue is full.
- Local LibVLC callback testing with generated WAV/FLAC/MP3 established that
  callback samples precede VLC's output volume stage. Final output gain and
  clip boundaries remain unverified.

## v0.2.0-dev — ordinary persistence worker (unreleased)
- A single bounded worker handles debounced settings and batched metadata writes
  without delaying the playback loop. Required completion stays synchronous.
- xSchedule responses have a deadline and one-MiB body limit.

## v0.2.0-dev — bounded metadata recovery (unreleased)
- Read-only, formula-safe history export; old-row eviction allows new SQLite
  records after page limits are reached. Oversized records are reported/dropped.
- Bounded FFmpeg output capture and analysis failure index; malformed metadata
  no longer risks terminating an analysis worker.

## v0.2.0-dev — playback path hardening (unreleased)
- Removed synchronous path resolution from playback analysis lookups and VLC
  media creation; failed urgent checks invalidate ready analysis metadata.

## v0.2.0-dev — SQLite storage ceilings (unreleased)
- Configurable history database byte ceiling and bounded analysis cache pages.
  Show request/accepted/uncertain outcomes enter the batched history queue.

## v0.2.0-dev — music boundary fades (unreleased)
- Optional music-only start/end fades default to zero. Intentional fade mute is
  distinguished from failed or muted required playback.

## v0.2.0-dev — source-only candidate packaging (unreleased)
- Allowlisted ZIP builder and extracted-archive check test; private settings,
  runtime data, tests, media and third-party binaries are excluded.

## v0.2.0-dev — Home Assistant status (unreleased)
- Track title/artist and diagnostic sensors; optional progress discovery and
  state publishing. Uptime bucketing avoids one MQTT publish per playback tick.
- Added a generic built-in-card dashboard example.

## v0.2.0-dev — offline settings editor (unreleased)
- Self-contained `Settings.html` with grouped controls, local JSON import/export,
  legacy migration, unknown-field preservation and Python-generated schema.

## v0.2.0-dev — conservative loudness attenuation (unreleased)
- Optional per-category, analysis-based attenuation combines with master,
  category and fade volume. No positive gain or automatic trim is applied.

## v0.2.0-dev — bounded playback history (unreleased)
- Optional SQLite event history with RAM buffering, sixty-second write batches,
  age and count pruning, CSV export and restart-aware recent-track avoidance.

## v0.2.0-dev — recovery and diagnostics (unreleased)
- Configurable rotating application/watchdog logs; Windows launcher increases
  restart delay to sixty seconds. Status includes uptime, last successful track
  and last library scan time.

## v0.2.0-dev — milestone 3B (unreleased)
- Optional background analysis discovery with a bounded queue and one worker by
  default; current tracks receive priority when queue capacity permits.
- RAM lookup plus batched SQLite result cache, file/parameter invalidation,
  restart reuse, failure backoff and status diagnostics. No audible processing.

## v0.2.0-dev — milestone 3 analysis checkpoint (incomplete)
- Added a read-only FFmpeg/FFprobe measurement adapter and synthetic integration
  tests. The adapter is not yet connected to playback; normalisation, trimming,
  cache persistence and live controls remain outstanding.

## v0.2.0-dev — milestone 2 (unreleased)
- Central typed operational schema, explicit config/default/override precedence,
  five-second atomic debounced persistence, shutdown flush and corruption fallback.
- One-time legacy recovery migration; ordinary restarts now restore live preferences.
- Expanded MQTT discovery with existing unique IDs, radio-only VLC master and
  category volumes, atomic profiles, validated input, bounded queues/rate limits,
  reconnect discovery, main-loop health and optional progress publishing.
- Manual/periodic specials and manual adverts; independent required announcement
  scheduling with target/deadline, startup option and immediate completion records.
- Explicit audio outcomes prevent errors/stalls/skips/muted clips from satisfying
  required deadlines. Required-before-show priority, protected speech/active shows,
  conservative clock handling and music-only resumption fades.
- Disposable scan processes recover from blocked filesystem work without spawning
  replacement workers until termination is confirmed. Watchdog cleanup added.
- Deterministic settings/scheduling/MQTT tests and real isolated scanner timeout test.

No stable release or license change. FFmpeg analysis, silence processing, bounded
history/watchdog policy and the offline editor remain future milestones.

## v0.1.2 — working baseline
- Added VLC progress monitoring and stalled-track recovery.
- Added main-loop watchdog, Windows QuickEdit protection and exit-75 recovery launcher.
- Restore radio enabled state, volume and automatic-show setting on watchdog restart.
- Drop stale transient MQTT commands.

## v0.1.1
- Reconcile VLC volume and mute state after asynchronous audio initialization.
- Restore the configured/user-selected radio volume after a show.

## v0.1.0
- Folder-based music and advert rotation, CLI, simulation and connectivity check.
- xSchedule single-step show playback with fade/advert completion and idle detection.
- MQTT discovery and Home Assistant control.

## v0.2.0-dev — configuration/library milestone (unreleased)
- Preserved the original engine as tag v0.1.2; developed on a separate branch.
- Versioned config migration with atomic replacement, three private backups,
  strict validation and preserved unknown fields/legacy integration choices.
- Multiple directory arrays, automatic default folders and independent category
  indexes; recursive scan option, canonical dedupe and bounded background refresh.
- Optional xSchedule/MQTT, no scheduler API calls when disabled, scoped removal
  of obsolete show discovery entries, and local playback on MQTT startup failure.
- Zero-count rotation, explicit idle, read-only checks and safe setup config copy.
- Offline regression/launcher tests, CI and migration/dependency documentation.

Specials/required playback, deadline scheduling, persistent operational settings,
expanded MQTT controls, LUFS/silence analysis, bounded history/watchdog and the
offline editor remain planned. See `docs/CODEX_HANDOVER.md` and `docs/DEVELOPMENT.md`.
