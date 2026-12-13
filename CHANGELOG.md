# Changelog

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
