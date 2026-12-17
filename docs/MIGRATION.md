# Migration from v0.1.2 to the v0.2.0 development candidate

1. Leave the working installation untouched. Extract the candidate into a separate
   directory. Copy your configuration only into that private test directory.
   The source-only ZIP is built with `python package.py` and includes the offline
   `Settings.html` editor. Open that file locally while playback is stopped,
   import your config, review migration, and save a copy if desired.
2. Review paths and explicitly disable MQTT/xSchedule for offline testing. An old
   configuration containing `xschedule` without `enabled` preserves enabled behavior.
   A fresh schema-2 config has both integrations disabled.
3. `python radio.py --config <test-config-path> --check` validates without changing
   configuration or creating directories. It queries an enabled scheduler, so use
   `xschedule.enabled: false` when checking offline.
4. Normal startup validates configuration before migration. It writes canonical
   schema 2 JSON atomically and backs up the original bytes as `config.json.bak.1`.
   Backups rotate through `.bak.3`. A failed backup/replacement aborts startup;
   invalid configuration is never silently replaced with defaults.

`music_folder` becomes `music_folders: [old_value]`; likewise for adverts.
Canonical array keys take precedence if both are present. Existing ratios,
credentials, endpoints, volume/timing settings and unknown fields are preserved.
Missing settings receive documented defaults. Filesystem paths remain relative
strings in saved JSON and resolve against the config directory only at runtime.
Future unsupported schema versions are rejected. Simulation and `--check` do not
rewrite the configuration. Default category folders are created on playback startup,
even when your configured libraries use other paths; no audio is moved or modified.

Milestone 2 adds `Data/settings.json`: persisted operational overrides now win over
installation defaults on ordinary startup as well as watchdog recovery. If the
settings file is absent, valid legacy `radio-recovery.json` values migrate once,
without changing the original file. Existing enabled state can therefore resume
radio on ordinary restart. Use `stop` before quitting if it should remain stopped.
Settings writes debounce for five seconds and flush on clean exit; unchanged
values do not write. Unknown fields survive, corrupt settings fall back to one
validated backup or installation defaults. Stop the application before editing
settings files. See [full precedence and reset semantics](OPERATIONAL_SETTINGS.md).

Required scheduling is opt-in. Its separate completion record is immediately
persisted as `Data/required.json`. Never copy production settings or completion
records into an automated simulation: `--simulate` uses memory-only operational
state. Real audio still plays in simulation and must be isolated by the operator.

For rollback, use a separate copy of tag `v0.1.2` plus the original private config
or its pre-migration `.bak.1`. Do not feed schema-2 arrays to the legacy engine.
Backups may contain credentials and must remain private, along with runtime data.

## Beta 1

Extract into a separate directory and run setup.bat there. Setup creates the
four default library folders. Preserve your private configuration, Data folder
and backups separately. The beta does not require a new schema. The saved
enabled preference can resume playback on an ordinary or watchdog restart.
Use [the acceptance checklist](ACCEPTANCE.md) with synthetic audio first.

## Operator validation before any production change

- In an isolated directory, add your test audio and verify standalone music,
  adverts, zero-ratio idle, rescan, stop/start and file error recovery.
- With transmission disconnected, verify real LibVLC volume, complete tight spoken
  adverts, music fade and volume restoration using the simulated show.
- Only after review, test a non-production MQTT broker and xSchedule instance:
  existing entities, queued advert handover, unreachable/ambiguous status, duplicate
  requests and two-idle resumption. Confirm no system/xSchedule volume changes.
- Test required announcements with short test intervals, muted/failed clips,
  restarts and competing shows in isolation. Verify complete speech and overdue
  reporting. Software completion is not proof of transmitter output or compliance.
  Conservative attenuation and the offline HTML editor are available for
  isolated evaluation. Positive gain and automatic trim remain unavailable.

No production configuration has been changed by this development work.
