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

## Planned v0.2.0
See `docs/CODEX_HANDOVER.md`. No new v0.2.0 runtime features are included in this seed.
