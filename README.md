# Kairix Home Radio Playout

Small folder-based radio playout for Windows using LibVLC. Install, add audio,
start playback and leave it running. Home Assistant/MQTT and xSchedule are optional.
Radio volume affects this application's LibVLC player only, never Windows master
volume or xSchedule volume. No audio, VLC binaries or FFmpeg binaries are bundled.

**Development status:** `main` and tag `v0.1.2` preserve the working Christmas Radio
baseline. `develop/v0.2.0` contains the tested configuration/library and operational scheduling milestones;
it is not a finished v0.2.0 release. Keep the production installation separate.

## Quick start (development candidate)

1. Install 64-bit Python and VLC 3.x. Python 3.12.2 is verified locally for offline
   tests; CI covers other versions. Native playback still needs operator testing.
2. Extract into a writable permanent directory and run `setup.bat`. It installs
   pinned Python dependencies and copies `config.example.json` to `config.json`
   only when the private config is missing.
   Double-click `Settings.html` to edit that file offline. Save the result as
   `config.json` beside `radio.py` while playback is stopped.
3. Run `start.bat`. The folders `Music`, `Advertisements`, `Specials` and
   `Required Playouts` are created next to `config.json`. Add your audio to Music
   and optionally Advertisements. Type `start` and Enter to enable playback.
   Set `auto_start: true` to start automatically on future ordinary launches.
4. Type `stop` to stop radio or `quit` to exit. New files are picked up by the
   background scan, normally within 30 seconds plus scan time.

Fresh defaults disable xSchedule and MQTT. An existing v0.1.x configuration keeps
its original integration behavior. Read [migration instructions](docs/MIGRATION.md)
before using an existing configuration. Never commit `config.json` or its backups.

## Audio libraries and rotation

Canonical paths are arrays: `music_folders`, `advert_folders`, `special_folders`,
`required_folders`. Relative paths resolve against the config file's directory,
irrespective of the shell's working directory. Absolute, Unicode and comma-containing
paths are supported. Commas are never treated as separators. `[]` means no folders.
Blank paths are rejected. Environment variables and `~` are expanded at runtime.

```json
{
  "music_folders": ["Music", "D:/Radio/More Music"],
  "advert_folders": ["Advertisements"],
  "music_per_cycle": [2, 4],
  "advert_per_cycle": [1, 1]
}
```

Counts are `[minimum, maximum]`, integers from 0 to 100. `[0, 0]` disables a
category; both disabled causes an idle state with a five-second retry. `[0, n]`
can randomly skip a block. Music and adverts shuffle without immediate repeats
when alternatives exist. Missing/empty categories are skipped. Ratios currently
use installation defaults plus persistent live overrides; see [operational settings](docs/OPERATIONAL_SETTINGS.md).

Specials now support manual requests and periodic insertion. Required playouts
have a separate deadline schedule, manual/startup playback, completion records and
UTC due/overdue diagnostics. Both are disabled by default. Spoken clips and active
shows are protected; see [priority rules and limitations](docs/OPERATIONAL_SETTINGS.md).

Supported extensions: MP3, WAV, FLAC, OGG, M4A, AAC, WMA and OPUS. Scans recurse
by default; set `recursive_scan: false` for immediate files only. Canonical paths
deduplicate overlapping roots, symlinks and Windows case aliases. Hard links are
not identified as the same path.

One supervisor updates RAM snapshots using at most one disposable scan process.
Each category has a default budget of 10,000 visited filesystem entries and five
seconds of work, plus two seconds for child startup/IPC. Timed-out processes are
terminated and reaped before replacement. Incomplete scans retain cached entries;
complete scans remove vanished files. Diagnostics report errors and scan limits.
If termination cannot be confirmed, no replacement is spawned. Large directories
can exceed the budget; adjust the library settings for your collection.

Optional analysis uses FFmpeg off the playback thread. With both analysis and
normalization enabled, measured loud tracks can be attenuated before VLC master,
category volume and fades are composed. This backend does not apply positive
gain or automatic silence trimming. Optional music-only start/end fades default
to zero; spoken categories retain full starts and natural endings. Optional
history batches track outcomes to
`Data/history.sqlite` and can avoid recent repeats after restart. Export with
`python radio.py --export-history history.csv` while the player is stopped.
History and analysis metadata databases have configurable SQLite page ceilings;
failed writes retain bounded RAM queues for later retry. xSchedule request
acceptance and uncertainty are recorded when history is enabled.

`Settings.html` is self-contained and works from a local file. It preserves
unknown configuration fields and shows installation defaults. Existing live
overrides in `Data/settings.json` take precedence; use `reset_settings` in the
radio console to reset them to installation defaults. The editor embeds a
schema generated from Python with `python build_settings.py` after changing
configuration definitions.

Build a source-only development archive with `python package.py`. The archive
uses an explicit allowlist and excludes private configuration, `Data/`, logs,
audio and tests. Its extracted `radio.py --check` path is covered by an offline
test. This development archive is not a stable release or production upgrade.
## Optional integrations

To enable xSchedule, set `xschedule.enabled: true`, its local URL and the exact
playlist name. The existing API supports an unauthenticated trusted local endpoint.
It selects fresh playlist/step IDs, finishes an advert or fades music, and waits
for actual show completion. Two idle readings and the ambiguous-command hold are
preserved. An enabled but unreachable scheduler silences radio to prevent overlap.
Disabled xSchedule makes no API calls and publishes no show controls.

To enable MQTT, set `mqtt.enabled: true`, host and private credentials. MQTT failure
does not prevent local playback. Legacy device IDs and default topics remain:

| Topic | Payload |
|---|---|
| `christmas/radio/command` | `start`, `stop`, `skip`, `play_show`, `viewer_show` |
| `christmas/radio/set/enabled` | `ON` / `OFF` |
| `christmas/radio/set/auto_shows` | `ON` / `OFF` |
| `christmas/radio/set/volume` | `0`–`100` |
| `christmas/radio/state` | retained JSON state |
| `christmas/radio/availability` | `online` / `offline` |

Publish commands without retain. Old retained commands and stale transient
commands are rejected. When xSchedule is disabled, only its three owned discovery
entries are cleared; radio controls remain. See [HA examples](examples/home-assistant/README.md).
Use `viewer_show` for occupancy automation, never start xSchedule directly.

Console: `start`, `stop`, `skip`, `play_show`, `viewer_show`, `volume 70`,
`auto_shows ON`, `auto_shows OFF`, `play_advert`, `play_special`, `play_required`,
`settings <JSON profile>`, `reset_settings`, `status`, `quit`. Show requests are ignored when
xSchedule is disabled. Stop/quit does not abort an active xSchedule show.

## Tests and diagnostics

```text
python -m unittest discover -v
python -m compileall -q radio.py configuration.py operational.py persistence.py coordinator.py rotation.py playout.py library.py
python radio.py --config config.example.json --check
```

Unit tests need only Python's standard library. They use temporary files, fake
audio/schedulers/brokers and no production services. `--check` is read-only and
does not load VLC/MQTT; it contacts xSchedule only if explicitly enabled (including
legacy configs which imply enabled). For a safe offline check use the example.

`simulate.bat` plays **real audio** with a silent ten-second simulated show and no
MQTT/xSchedule network access. This is an operator test, not an automated test.
Stop other show playback and disconnect transmission hardware before listening.
Simulation does not migrate config or write recovery settings and uses separate
log names. Use `--config` pointing to a separate test directory for complete isolation.

Logs live beside config. Radio logs currently rotate at 2 MB with three backups;
watchdog logs remain unbounded until the reliability milestone. Exit 75 restarts
through `start.bat` after five seconds and restores operational settings.
Ordinary and watchdog startup now restore validated operational overrides from
`Data/settings.json`; legacy recovery values migrate once if this file is missing.
Changes debounce for five seconds and flush on clean exit. Required completion
records persist immediately in `Data/required.json`. Both stay private. State
publishes on changes and a 30-second heartbeat; progress is opt-in. See
[the settings schema, MQTT profiles and deadline policy](docs/OPERATIONAL_SETTINGS.md).

FFmpeg loudness/silence analysis, pre-start track durations, bounded history,
watchdog retention/backoff and `Settings.html` remain pending. Native playback
still needs operator validation. Software completion cannot confirm RF broadcast
or regulatory compliance.

Read the authoritative [handover](docs/CODEX_HANDOVER.md),
[development record](docs/DEVELOPMENT.md) and [changelog](CHANGELOG.md).
Optional background FFmpeg analysis can be enabled in `config.json`; it stores
metadata in the ignored `Data/analysis.sqlite` cache. Playback remains unchanged.
Linux/Pi native playback is not yet supported or verified. Original-code license
and copyright holder await confirmation; see [dependency notes](DEPENDENCIES.md).
