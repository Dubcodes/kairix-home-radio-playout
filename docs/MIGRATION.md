# Migration from v0.1.2 to the v0.2.0 development candidate

1. Leave the working installation untouched. Extract the candidate into a separate
   directory. Copy your configuration only into that private test directory.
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

The current slice does not migrate `radio-recovery.json` into `Data/settings.json`.
Recovery remains limited to enabled/auto-show/volume after `--recover`; ordinary
startup still uses `config.json`. Do not expect persistent live ratio settings yet.

For rollback, use a separate copy of tag `v0.1.2` plus the original private config
or its pre-migration `.bak.1`. Do not feed schema-2 arrays to the legacy engine.
Backups may contain credentials and must remain private, along with runtime data.

## Operator validation before any production change

- In an isolated directory, add your test audio and verify standalone music,
  adverts, zero-ratio idle, rescan, stop/start and file error recovery.
- With transmission disconnected, verify real LibVLC volume, complete tight spoken
  adverts, music fade and volume restoration using the simulated show.
- Only after review, test a non-production MQTT broker and xSchedule instance:
  existing entities, queued advert handover, unreachable/ambiguous status, duplicate
  requests and two-idle resumption. Confirm no system/xSchedule volume changes.
- Required announcements, normalization, trim and the HTML editor are not included
  yet. This candidate must not be relied on for deadline-based announcements.

No production configuration has been changed by this development work.
