# v0.2.0 development record

## Verified baseline

The seed had no Git repository. All 10 original tests passed with Python 3.12.2
on Windows (`python -m unittest -v test_radio`). The v0.1.2 tag preserves the
original engine, tests and start launcher. Public occupancy examples were
sanitized before the initial commit. Private configuration and local-only files
are excluded. No live audio, MQTT, transmitter or xSchedule tests were run.

## Architecture inventory

- The main thread owns Controller, Rotation and the LibVLC player. CLI and MQTT
  threads enqueue commands. The independent watchdog checks the main heartbeat.
- States include stopped, radio_idle, music, advert, show_queued, fading, show
  and waiting_for_xschedule. Show requests finish adverts or fade music; an
  ambiguous start holds radio, and two idle readings permit resumption.
- Audio owns/release media and reconciles asynchronous VLC volume initialization,
  preserving the requested fade level. Progress stalls cause a skip after 20s.
- Baseline scans and xSchedule HTTP requests are synchronous. Recovery settings
  are written on changes and restored only with --recover. MQTT discovery IDs
  and default christmas/radio topics form the compatibility contract.
- Baseline limitations: mandatory scheduler, nonzero ratios, unbounded command
  queue/watchdog log, per-second MQTT position, no completion/error distinction,
  analysis, persistent ordinary-start settings or required-playout scheduler.

## Incremental implementation and risk checklist

1. Configuration/library foundation: versioned migration and backup, relative
   path rule, independent multiple roots, background bounded index, optional
   integrations and zero ratios. Validate legacy defaults, no network when
   disabled, scan errors/stale fallback, no repeats, existing handovers and
   volume reconciliation. Preserve single playback owner.
2. Operational settings/MQTT: atomic debounced settings, recovery migration,
   validated ratio profiles, retained/stale command handling and health discovery.
3. Required playout: explicit completion results, injected clocks, restart/deadline
   tests and show deferral without overlap or truncated speech.
4. Analysis/transitions: optional bounded FFmpeg jobs, synthetic audio fixtures,
   conservative gain and trim; actual isolated audio validation before claims.
5. Bounded persistence/watchdog, offline editor round trips and release packaging.

Each slice needs passing offline tests and focused commits. Do not describe the
development branch as a finished v0.2.0 release. Python 3.11/3.14 and real LibVLC
remain unverified locally. License and copyright holder require operator input;
no license grant is applied yet.

## Completed foundation milestone

Configuration and folder scanning are now small standard-library modules. The
production entry point supplies an asynchronous LibraryIndex; direct Rotation and
Controller callers retain synchronous scanning for compatibility and deterministic
unit tests. Four categories are indexed independently; only music/adverts play in
this slice. No deadlines, analysis or ordinary-start settings persistence are claimed.

Validation on Windows / Python 3.12.2:

- Original `python -m unittest -v test_radio`: 10 passed before changes.
- `python -m unittest discover -v`: 33 tests, 32 passed, 1 symlink privilege skip.
- `python -m compileall -q radio.py configuration.py library.py test_radio.py test_foundation.py test_launchers.py`: passed.
- `python radio.py --config config.example.json --check`: passed, no network/audio;
  reports absent default directories without creating them.
- Public example JSON validated against normalization; all four YAML files parsed
  with the host's existing PyYAML (not a runtime or test dependency).
- Isolated Windows batch tests cover existing config preservation, Python fallback,
  check/simulation argument forwarding and exit-75 recovery. They use a stub engine
  and local fake pip module, never native audio or package downloads.

The original test_radio.py and start.bat remain unchanged from v0.1.2. No live
native audio, lights, transmitter, production broker or scheduler were exercised.
The source seed's ignored config.json remains untouched.

Outstanding next slice: debounced persistent operational settings and live MQTT
ratio profiles; then explicit playback outcomes and deadline scheduling. The
handover's remaining analysis, bounded storage/watchdog and offline editor work
is still pending. A blocking OS directory call can stop the sole scan worker and
later categories' refreshes; cached playback remains responsive, but cold-start
network-only libraries cannot be guaranteed. Scan caps can omit later entries in
large directories; diagnostics report incomplete scans. Native playback needs
operator validation in an isolated installation as described in MIGRATION.md.
