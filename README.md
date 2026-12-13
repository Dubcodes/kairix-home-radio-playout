# Kairix Home Radio Playout

Small folder-based radio playout for Windows using LibVLC. Install, add audio,
start playback and leave it running. Home Assistant/MQTT and xSchedule are optional.
Radio volume affects this application's LibVLC player only, never Windows master
volume or xSchedule volume. No audio, VLC binaries or FFmpeg binaries are bundled.

**Development status:** `main` and tag `v0.1.2` preserve the working Christmas Radio
baseline. `develop/v0.2.0` contains the first tested configuration/library milestone;
it is not a finished v0.2.0 release. Keep the production installation separate.

## Quick start (development candidate)

1. Install 64-bit Python and VLC 3.x. Python 3.12.2 is verified locally for offline
   tests; CI covers other versions. Native playback still needs operator testing.
2. Extract into a writable permanent directory and run `setup.bat`. It installs
   pinned Python dependencies and copies `config.example.json` to `config.json`
   only when the private config is missing.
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
come from config on startup; live ratio controls are a subsequent milestone.

Specials and required playouts have **independent indexes only in this slice**.
They are never mixed into normal rotation. Their manual/scheduled playback,
deadline handling and completion tracking are still pending.

Supported extensions: MP3, WAV, FLAC, OGG, M4A, AAC, WMA and OPUS. Scans recurse
by default; set `recursive_scan: false` for immediate files only. Canonical paths
deduplicate overlapping roots, symlinks and Windows case aliases. Hard links are
not identified as the same path.

One daemon worker updates RAM snapshots. Each category has a default budget of
10,000 visited filesystem entries (including directories/non-audio files) and
five seconds per scan. Incomplete scans retain previously known files within the
entry cap; complete scans remove vanished files. The `status` JSON includes
library diagnostics. Adjust `library_max_entries`, `library_scan_seconds` and
`library_refresh_seconds` for larger libraries. Partial scans do not guarantee
coverage beyond the scan budget. OS filesystem calls cannot be forcibly interrupted:
a stuck drive can stall this one worker and later categories' refreshes, while
playback continues with cached entries. A cold start has no cache to fall back on.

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
`auto_shows ON`, `auto_shows OFF`, `status`, `quit`. Show requests are ignored when
xSchedule is disabled. Stop/quit does not abort an active xSchedule show.

## Tests and diagnostics

```text
python -m unittest discover -v
python -m compileall -q radio.py configuration.py library.py test_radio.py test_foundation.py test_launchers.py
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
through `start.bat` after five seconds and restores `radio-recovery.json` settings.
Ordinary startup still uses config defaults. General persistent operational
settings, bounded watchdog restart behavior, command queues, reduced MQTT writes,
LUFS analysis, silence trimming, history, required scheduling and `Settings.html`
are pending. No loudness/true-peak or legal compliance claims are made.

Read the authoritative [handover](docs/CODEX_HANDOVER.md),
[development record](docs/DEVELOPMENT.md) and [changelog](CHANGELOG.md).
Linux/Pi native playback is not yet supported or verified. Original-code license
and copyright holder await confirmation; see [dependency notes](DEPENDENCIES.md).
