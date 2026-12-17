# Operational settings and scheduling — milestone 2

The `operational.SCHEMA` mapping is the authoritative scalar schema shared by
installation defaults, live controls and the offline editor. It defines
types, bounds, defaults and labels. `config.json` retains paths, credentials,
integration endpoints, audio device and scan options. No web server is used.

## Precedence and files

1. Built-in defaults.
2. Legacy installation defaults (`auto_start`, `volume`, `music_per_cycle`,
   `advert_per_cycle`, `fade_seconds`, `finish_advert`, `show_cooldown_seconds`).
3. The optional `operational_defaults` object in private `config.json`.
4. Explicit known overrides in `Data/settings.json`, beside the config file.

Installation files remain backward compatible. `load_config` validates operational
defaults before migration; legacy fields are retained. The persisted format is:

```json
{
  "schema_version": 1,
  "overrides": {"volume": 75, "music_min": 3, "music_max": 5}
}
```

Ordinary startup and `--recover` now use the same precedence. If the settings file
is absent, valid enabled/auto-show/volume values from `radio-recovery.json` migrate
once; the old recovery file is left untouched. No new recovery-file writes occur.
Radio enabled state is an operational preference: a previously enabled station can
resume on an ordinary restart. Use `stop` before exiting if it should remain stopped.

Updates are validated as a whole, applied in RAM, and written atomically five
seconds after the last actual change. Clean shutdown flushes pending settings.
Idle/playback ticks and unchanged commands do not write. An abrupt crash may lose
the last five seconds of noncritical changes. Disk failures retry at five-second
intervals and appear in `settings_error`.

One previous settings snapshot is retained as `settings.json.bak`. A corrupt or
invalid primary falls back to a validated backup, then installation defaults.
It is not overwritten simply because startup occurred. On the next user change,
the bad primary is saved as one bounded `settings.json.corrupt` before replacement.
Unknown fields in a valid disk document are preserved, but unknown live command
keys are rejected. Stop the application before manually editing/importing files:
there is no live file watcher or concurrent editor merge protocol in this milestone.

`reset_settings` clears known overrides and reapplies installation defaults;
unknown future fields remain. It can change the enabled state according to those
defaults. Simulation neither imports nor persists operational/completion files.
All these files may be private and are Git-ignored under `Data/`.

## Live controls

Existing MQTT unique IDs and topics are retained. The existing volume entity now
reads **VLC master volume — radio player only**; its unique ID remains unchanged.
No system mixer or xSchedule volume API is used. Category percentages multiply
master volume, optional analysis attenuation and the current fade envelope,
with no gain above 100%. LibVLC documents 100% as nominal 0 dB; this backend
does not attempt positive gain or claim calibrated target LUFS. See
https://videolan.videolan.me/vlc/master/group__libvlc__audio.html.

| Setting keys | Values / defaults |
|---|---|
| `enabled`, `auto_shows` | booleans; installation auto_start / true |
| `volume` | integer 0–100; legacy default 80 |
| `music_min`, `music_max`, `advert_min`, `advert_max` | integers 0–100; 1 / 2 |
| `music_enabled`, `advert_enabled` | booleans; true |
| `special_enabled`, `required_enabled` | booleans; false |
| `music_volume`, `advert_volume`, `special_volume`, `required_volume` | integers 0–100; 100 |
| `normalization_enabled`, `normalization_music`, `normalization_advert`, `normalization_special`, `normalization_required` | booleans; false / true / false / false / false |
| `normalization_target_lufs`, `normalization_peak_dbtp` | -30 to -8 / -12 to 0; -16 / -1 |
| `normalization_max_boost_db`, `normalization_max_cut_db` | 0–24 / 0–30; 6 / 18. Positive boost is not applied by this backend. |
| `fade_seconds`, `return_fade_seconds` | 0–60; 1.5 / 0 |
| `music_fade_in_seconds`, `music_fade_out_seconds` | 0–60; 0 / 0. These affect music only. |
| `finish_advert` | boolean; true |
| `show_cooldown_seconds` | 0–86400; 120 |
| `special_periodic` | boolean; false |
| `special_interval_seconds` | 1–86400; 1800 |
| `required_on_start` | boolean; true |
| `required_target_seconds`, `required_max_seconds` | 1–86400; 3000 / 3600 |
| `required_reserve_seconds`, `required_margin_seconds` | 1–3600 / 0–600; 60 / 30 |
| `unknown_show_seconds` | 1–86400; 600 |

Min must not exceed max; required target must not exceed maximum. Required reserve
plus margin and interruption fade must be smaller than maximum. Zero ratios independently disable normal
rotation; category enable switches also gate manual/periodic category requests.

Send scalar commands to `christmas/radio/set/<key>`, with `ON`/`OFF` for booleans
and numbers for numeric values. Do not retain commands. To change related values
atomically, publish JSON to `christmas/radio/set/settings`:

```json
{"music_min":4,"music_max":6,"advert_min":1,"advert_max":1,"auto_shows":false}
```

Profiles use JSON booleans, not strings. Invalid profiles change nothing. Accepted
values are returned in state. Discovery provides configuration controls, manual
advert/special/required buttons and deadline/error diagnostics. Show-only controls
are removed when xSchedule is disabled. Use a unique `mqtt.device_id` and topic
for independent instances; optional `mqtt.station_name` changes the device label.

All incoming messages have an 8192-byte limit; commands use a bounded 256-entry
queue and 20/second rate limit (burst 40). Retained commands are ignored and queued
ordinary commands older than 15 seconds are discarded, including settings.
Stop and enabled OFF bypass throttling and go to the front of the queue. Reconnection
resubscribes/rediscovers and waits for the main loop before publishing online.
The health entity expires after 60 seconds. The watchdog remains the process-level
hang safeguard. MQTT remains optional; failure does not stop standalone playback.

Progress publishing is now opt-in via `mqtt.publish_progress: true`. Otherwise,
only changed state and a 30-second health refresh are published. HA recorder
exclusions are recommended for health/progress entities if enabled.

## Priority, timing and audio integrity

1. An active or uncertain xSchedule show owns the output. Radio remains silent;
   never interrupt an active sequence to meet an announcement deadline.
2. Required playouts take priority over starting a new show. Music can fade out;
   adverts, specials and required speech finish intact. Manual required requests
   interrupt music promptly, subject to the bounded interruption fade.
3. A queued show follows required playback. Existing finish-advert behavior is
   respected; specials/required speech are always protected.
4. Manual adverts, then manual/periodic specials, then music/advert rotation.

Manual requests coalesce to one per category; requests for the currently playing
category do not queue a second copy. Empty/failed optional categories retry after
30 seconds; empty rotation retries after five seconds. Category/ratio changes take
effect at a track boundary without interrupting existing audio. A changed ratio
profile starts a fresh block for the current rotation category at that boundary.
Master/category volume adjustments apply immediately. Only music receives a return
fade; spoken categories start at full intended volume.

Periodic specials are due after their configured interval and insert at a track
boundary. Their interval restarts after the clip ends or is interrupted. Specials
never reset the required-announcement deadline. Each category maintains its own
shuffle exclusions and avoids immediate repeats when alternatives exist.

Required scheduling uses the last successfully completed announcement, with a
50-minute target and 60-minute maximum by default. It optionally plays on station
start. With on-start disabled and no prior record, the first station start is
recorded as the initial schedule anchor; a restart does not reset that timer.
Corrupt/future-dated records require a prompt playout. Forward wall-clock changes
and sleep can make an announcement overdue; backward changes cannot postpone the
current process's deadline because monotonic elapsed time is also tracked.

`Data/required.json` records UTC epoch timestamps for `last_success_utc` and the
initial `started_utc`, plus `last_result`. Completion is written immediately with
atomic replacement, independently of settings debounce. Failed writes are visible
and retried; a restart before a successful write may repeat the announcement.
State exposes ISO UTC last-success, next-due, deadline, due/overdue, error and
pending-record flags. Skip, failure, stall, interruption or observed mute never
count as successful completion. Very short clips whose audible playback is never
observed are conservatively treated as failures. Completion means software/LibVLC
playback only; it is not confirmation of RF transmission or regulatory compliance.

The coordinator uses VLC position and duration, falling back to verified
analysis when available. It budgets the longest measured required clip or
configured reserve, whichever is greater, plus the margin. It checks adverts
and specials before selection and budgets the configured reserve for unknown
speech. Set the reserve for the longest expected clip. Oversized required
media raises a planning warning. A failed announcement retries after 5–30
seconds according to available time. Active speech and external shows can
still overrun deadlines.

xSchedule planning prefers lengthms, then duration_seconds, then M:SS or
H:MM:SS with optional fractional seconds. Nonpositive durations and durations
over 24 hours use the next source or unknown_show_seconds. A deferred request
keeps its sequence and refreshes the ID and duration before handover.
An impossible show is declined. The default finish_advert protects speech.
Turning it off permits a show to interrupt the advert.

Music start, end and return fades use media position. The interruption fade
uses elapsed time from the current level and takes its duration when it starts.
Attenuation settings and music fades take effect next track. Master and category
volume changes are live. The maximum boost field is reserved for compatibility.
Stop and enabled OFF supersede queued activation and settings profiles.

## Scanner recovery and remaining work

Production scanning uses one supervisor thread and at most one short-lived Python
scanner process. Each category scan has its work budget plus two seconds for process
startup/IPC. A timed-out child is killed/reaped; stale entries remain and other
categories continue. Failed termination prevents replacement workers until exit is
confirmed. Clean shutdown cancels work; watchdog exit makes a best-effort child
termination without index/logging locks. Forced external process kills or abnormal
OS termination still need operator investigation. No media is changed or copied.
