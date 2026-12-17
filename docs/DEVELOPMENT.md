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

## Milestone 2 — operational settings and scheduling

Starting point: clean `develop/v0.2.0` at e65808b. Before edits, the original
33-test suite passed on Python 3.12.2 (32 passed, one symlink privilege skip).

Implemented:

- [x] `operational.py` shared schema and validated atomic profiles; `persistence.py`
  atomic records; five-second settings debounce, flush, fallback and legacy migration.
- [x] `rotation.py` independent four-category shuffle; boundary-applied rotation.
- [x] `coordinator.py` single playback owner, category volumes/fades, manual and
  periodic specials, protected speech and required-before-show priority.
- [x] `playout.py` injected monotonic/wall clocks, deadline reserve, restart records,
  error/overdue diagnostics and successful-completion-only immediate persistence.
- [x] MQTT controls, unchanged legacy IDs, atomic profiles, bounded input and queue,
  stale/retained rejection, reconnection, health and reduced progress traffic.
- [x] Single disposable scanner child with bounded termination/recovery. A real
  sleeping child is killed in tests; failed termination blocks replacement spawning.
- [x] Operator schema/migration/priority docs and HA profiles; CI compilation list
  extended to every new module. Stable main/v0.1.2 untouched.

Remaining limitations: no pre-start audio analysis/metadata; unknown or overlong
spoken clips/external shows can overrun deadlines and remain protected. Duration
budgets are conservative scheduling inputs, not broadcast guarantees. Extremely
short required clips without observed audible playback are failures. Forced
external kills/abnormal OS child termination need operator investigation. Existing
watchdog report retention and restart backoff are still future work. Settings-file
manual edits require stopping the application. License/copyright remain pending.

Next milestone interfaces: `Audio.outcome()` returns complete/failed/active;
`RequiredSchedule.fits()` accepts duration budgets; `operational.SCHEMA` owns live
field metadata; LibraryIndex exposes immutable path snapshots; all playback changes
remain on the coordinator thread. FFmpeg metadata/cache, content-aware transitions,
bounded history and Settings.html can extend these without a live web service.

Milestone 2 local validation: 72 unittest cases (71 passed, one Windows symlink
privilege skip), including the original ten playback regressions and the isolated
Windows launcher tests. All runtime modules compiled; example config validated
against the schema and all five YAML examples/workflows parsed. All tests used
temporary files and fake audio/schedulers/brokers; scanner subprocess tests used
synthetic empty media files and a deliberately sleeping child. No production
broker, light display, transmitter or native playback was used.

## Milestone 3 — analysis adapter checkpoint (incomplete)

Starting baseline c627d7e: 72 tests, 71 passed and one symlink privilege skip.
Added a read-only FFprobe/FFmpeg adapter in audio_analysis.py. FFprobe gathers
duration/tags; one FFmpeg decode chains silencedetect and loudnorm, retaining only
input measurements. Identity includes canonical path, size, mtime, schema and
silence parameters. Changed files, failed tools and non-finite measurements are
rejected. No gain, trimming or playback integration is enabled by this checkpoint.

Four focused tests pass locally, including actual FFmpeg analysis of generated
48 kHz tones: 20 dB relative loudness difference, approximately -6.02 dBTP at
half-scale amplitude, and one-second leading/trailing silence. Source SHA256 hashes
remain unchanged. Real child timeout/cancellation and missing-tool fallback are
also tested. Native LibVLC playback was not exercised.

Remaining milestone work: bounded background queue and RAM/SQLite persistence;
streaming output limits (the adapter currently checks output size after capture);
LibVLC gain capability investigation; conservative gain composition; optional
boundary trimming and content-aware fades; operational/MQTT controls; full edge
fixture coverage and native playback validation. Do not claim milestone 3 complete.

## Milestone 3B — background analysis cache

`AnalysisService` uses a bounded priority queue and one worker by default.
Library refresh discovers files; track start offers the current file urgently.
Queue deduplication and file identity checks avoid repeat work. The coordinator
only offers paths and reads a RAM status snapshot; it never awaits FFmpeg.
Analysis stays disabled unless `analysis_enabled` is set in private config.

SQLite persists result JSON keyed by canonical path. Startup loads at most the
configured entry limit; files changed by size/mtime or changed analysis parameters
are reanalysed. Ordinary writes batch about once per minute and flush on shutdown.
Age and entry limits prune old rows, while offline drives retain cached results
until retention expires. Corrupt/unavailable databases leave RAM analysis working
without replacing the damaged file. Failed files back off for a configurable hour.

The cache is metadata only; no decoded audio or transformed media is stored. FFmpeg
results now support optional conservative track attenuation in the coordinator.
LibVLC software volume stays at or below nominal 100; positive gain remains
unapplied until native output can be calibrated. Only entries validated by a
background scan during this process affect playback. Trimming remains disabled
because precise cross-format seek/end boundaries have not been verified.
Additional milestone 3C work and native LibVLC validation remain outstanding.

History checkpoint: `history_enabled` creates `Data/history.sqlite` and records
track outcomes in RAM before sixty-second SQLite batches. Clean shutdown flushes
pending events. `repeat_avoidance` is a live operational switch and excludes
recently completed music/advert paths when another candidate exists. Export is
available with `python radio.py --export-history history.csv` while playback is
stopped. Abrupt termination can lose up to one write batch. Crash recovery
for an active event remains outstanding.

Storage follow-up: history and analysis SQLite connections now set maximum page
counts from their configured byte ceilings, use DELETE journals and reclaim free
pages incrementally after prunes. Over-limit inserts retain a bounded RAM batch
and report an error. Journal files can temporarily add space during a batch;
abrupt termination can still lose up to sixty seconds of ordinary history.
History records show requests and whether xSchedule accepted a command or its
result was uncertain; it does not assert RF broadcast completion.

Reliability checkpoint: application and watchdog logs now rotate with configurable
five-MB files and five backups; `start.bat` backs off restart delays from five
to sixty seconds. Status includes process uptime, last successful track and
last completed library scan. Persistent restart counters and sleep/resume
validation remain outstanding.

Editor checkpoint: `Settings.html` is a standalone local-file editor. Its embedded
defaults, operational bounds and installation numeric ranges are generated from
Python by `build_settings.py`. The local Chrome headless test covers v0.1 import,
unknown-field preservation, validation and download round trip. It never reads
`Data/settings.json`; that file's live overrides remain separate and can be reset
using the console `reset_settings` command. Test a second browser and small-window
layout before operator use.

MQTT checkpoint: the existing device and entity unique IDs remain. New title,
artist and diagnostic sensors use the same retained state topic. Progress
entities appear only when `mqtt.publish_progress` is true. Uptime is rounded to
30-second increments before publish, avoiding otherwise constant state changes.
No production broker was contacted. The generic dashboard example uses standard
Home Assistant cards; operator entity IDs and xSchedule Stop Show controls need
local adaptation.

Packaging checkpoint: `python package.py` creates a source-only ZIP under ignored
`dist/`. The allowlist excludes private config, settings, runtime data, media,
logs and tests. `test_package.py` extracts it to a temporary directory and runs
the extracted `radio.py --check` against copied public defaults without MQTT,
xSchedule or native audio output. It also migrates a synthetic schema-1 config
inside the extracted archive, verifies the original-byte backup, preserved
unknown fields and created default folders.

Continuation before any v0.2.0 release candidate claim: verify native LibVLC
gain and clip boundaries on isolated output hardware; implement only safe
positive gain/leading or trailing trim after that evidence; verify optional
music fades and show completion on native audio; cover active-event crash
recovery; validate the dashboard against an isolated HA broker and
entity registry; test setup and migration from the extracted archive. Keep
main and tag v0.1.2 untouched. No production system has been accessed.

Music fade checkpoint: `music_fade_in_seconds` and `music_fade_out_seconds` are
optional live controls, both zero by default. They use VLC's playback clock and
known media length, with the existing 50-ms controller cadence and one volume
calculation. They never affect advertisements, specials or required playouts.
Native onset and end-boundary sound capture remains outstanding.

## Engineering hardening — playback paths

The library scan worker canonicalizes file identities. Analysis RAM lookups,
urgent offers and `Audio.play` now use those canonical paths without resolving
them on the coordinator thread. Noncanonical external lookup paths simply miss
the cache. A failed urgent identity/analysis clears the ready flag so a stale
record cannot drive gain. LibVLC's own media open, playback, position and volume
calls remain native backend operations; their blocking behaviour still needs
native measurement.

## Engineering hardening — bounded metadata

History export now opens an existing SQLite file in read-only mode and escapes
spreadsheet formulas in untrusted tags. History and analysis caches prune before
insertion, evict oldest records under page pressure and retry individual records
after a full bulk write. Oversized records and saturated RAM queues report drop
counts. Analysis failure backoff entries expire and obey a count cap. FFmpeg and
FFprobe output is drained with a four-MB aggregate memory ceiling; malformed
probe/cache shapes fail safely. Focused tests fill each database normally and
then verify a newer record persists.

## Engineering hardening — persistence and scheduler

One daemon persistence worker now handles ordinary settings, analysis and history
flushes; it never owns audio or scheduling decisions and does not spawn a
replacement if blocked. Settings take a short in-memory lock to snapshot the
document, then release it before disk I/O. A normal shutdown joins the writer
and force-flushes stores. If the writer is still blocked after two seconds,
shutdown avoids concurrently closing its SQLite connections; pending ordinary
writes may be lost. Required completion retains its immediate write attempt on
the coordinator and reports `required_record_pending` if not durable.

xSchedule HTTP responses now have a one-MiB cap and a monotonic overall deadline
in addition to the socket timeout. Calls remain synchronous; an individual
native socket read can still delay one coordinator iteration by its timeout.
Ambiguous handovers remain fail-closed.
# Current hardening validation

The isolated `native_audio_probe.py` uses generated WAV, FLAC and MP3, local
LibVLC with callback audio output, and no physical audio device. Run it with a
Python environment containing the pinned `python-vlc` binding plus FFmpeg and
LibVLC. The callback samples did not vary with VLC volume at 100, 50 and 25;
they are decoder samples, not a final-output measurement. Therefore positive
gain, output true peak, audible fades and exact seek/trim boundaries still need
an isolated post-volume capture before they can be claimed or enabled. The
working attenuation-only and untrimmed playback paths remain in place.


## Beta 1 validation record

Run `python -m unittest discover -v` with FFmpeg and FFprobe on PATH for
synthetic analysis. Optional Playwright tests use installed Chrome. Set
KAIRIX_BROWSER to msedge to repeat in Edge. Both browsers passed at 360 px.
To reproduce protocol testing in a disposable Python 3.12 environment,
install paho-mqtt==2.1.0 and amqtt==0.12.2 and run `python broker_probe.py`
from the repository. The broker is bound to a temporary loopback port and
restarted once. This covers discovery, retained Start rejection, availability,
progress, invalid and zero-ratio profiles, viewer handover to a fake scheduler,
and enabled OFF. Validate actual HA entity IDs and cards separately.

An accelerated 86,400-second run initially missed two deadlines after failures.
With retries adjusted for remaining slack, `python soak.py` observed zero
misses, 576 completed required clips, 1,271 simulated shows and 89 injected
start failures. The maximum tick was 135.88 ms. The run exercised controller
reconstruction 143 times, excluding native processes and physical devices.
Peak traced Python allocation was 1,501,958 bytes. Pending history peaked at
14 events. These figures are scenario measurements, not guarantees.

FFmpeg measured 500 ms edges in WAV/FLAC and about 498 ms in MP3. The quiet
fixture's 200 ms audible edges also fell below the silence threshold. Short
bursts and silence produced unusable loudness and therefore no adjustment.
Do not use threshold results alone to trim. Follow [acceptance](ACCEPTANCE.md)
for the dedicated output recording procedure. No isolated post-volume endpoint
was established. No positive gain, seeking or trimming is enabled.
