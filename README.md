# Kairix Home Radio Playout — v0.1.2 baseline

Small Windows radio controller for VLC, xSchedule and Home Assistant. This is the working Christmas Radio v0.1.2 engine, repackaged for continued development under the Kairix Home Radio Playout name. No GUI or separate server required. The radio and show use the same Windows audio output; the controller never changes system-wide volume.

## 1. Install and configure

1. Install 64-bit Python 3.11 or 3.12 (https://www.python.org/downloads/windows/) and 64-bit VLC 3.x (https://www.videolan.org/vlc/). The Python VLC package needs the actual VLC desktop installation, even though its GUI is not used.
2. Extract this ZIP into a permanent folder. Double-click `setup.bat` to create a local virtual environment and install Python dependencies. Do not run the program from inside the ZIP.
3. Copy `config.example.json` to `config.json` if it does not already exist. Open `config.json` in Notepad. Set `music_folder` and `advert_folder` to your existing folders. Forward slashes in Windows paths are easiest (e.g. `F:/Christmas/Music`). Subfolders are included. Keep your show audio out of these two folders if it should not play on radio.
4. Set `xschedule.playlist` to the exact name of the existing show playlist. Each sequence must have its own playlist step. Do not set the show playlist to run automatically or loop; this controller starts one step on demand. Keep xSchedule running with its web API enabled. Default URL is `http://127.0.0.1:80`; change the port if needed. This version supports an unauthenticated local API only. Do not expose this API publicly or disable a password on an untrusted network.
5. Make sure xSchedule and VLC use the same desired Windows playback device (FM transmitter). The radio uses the default Windows audio device unless an optional LibVLC `audio_device_id` is configured. Leave the device ID blank for the first test. Check audio levels with the transmitter before enabling public playback.

## 2. Test in this order

- Run `simulate.bat`: this plays actual radio audio but uses a simulated ten-second show, without MQTT or real light output. Type `start` and Enter. Try `play_show` during a song and during an advert. Check the fade, the advert completing and radio resuming. Type `quit` to close. The simulated show is silent. Stop any real xSchedule playback before this test so it cannot overlap.
- Run `check.bat`: read-only folder counts, xSchedule status, playlist names and eligible show steps. If it fails, verify the port, password and playlist name. You can also visit `http://127.0.0.1/xScheduleQuery?Query=GetPlayingStatus` in a browser on the player PC. If the show steps are empty, correct the playlist name or its contents.
- Run `start.bat`: real xSchedule, real audio. Type `start` (the safe default is stopped). While music is playing, type `play_show`. Confirm the radio fades, the light show plays exactly once, and a fresh radio track begins. Repeat during an advert. The script doesn't toggle xSchedule light output for you. Check output-to-lights manually.
- If anything fails, send `radio.log` and the output of `check.bat` (remove private values). Logs rotate at 2 MB with three backups.

Console commands (type then press Enter):

| Command | Action |
|---|---|
| start | Enable radio/show requests |
| stop | Stop radio and cancel pending requests; allow any running xSchedule show to finish |
| skip | Skip current radio file |
| play_show | Request one random show, bypassing automatic cooldown |
| viewer_show | Request a show subject to automatic enable and cooldown |
| volume 70 | Set VLC radio volume to 70% (not system or xSchedule volume) |
| auto_shows OFF / ON | Disable/enable viewer-triggered shows |
| status | Print current state |
| quit | Exit controller; does not stop xSchedule |

## 3. Connect Home Assistant (only after local tests)

Edit `config.json`, set `mqtt.enabled` to `true`, and supply your existing Mosquitto broker's LAN IP, port, username and password. Keep this file private; the password is plain text. `tls: true` enables standard certificate verification (the broker must present a trusted certificate). Use broker authentication and LAN restrictions. Restart the controller. Home Assistant's MQTT integration must already be connected to the same broker with discovery enabled. A device called Christmas Radio should appear under Settings > Devices & services > MQTT. No HASS.Agent required.

The device exposes playback mode, current file, track category, library counts, last error, xSchedule connection, Radio and Automatic shows switches, radio volume slider, Play random show and Skip buttons. It does not implement a native media_player entity yet. The retained state JSON also exposes position/duration in milliseconds. Settings changed via MQTT persist in `radio-recovery.json` for watchdog recovery only; an ordinary startup uses config.json defaults.

`viewer_automation.yaml` is a ready-to-paste automation with a placeholder `binary_sensor.example_viewer_occupancy` sensor. Verify that it reflects the actual viewer area and not through traffic. It requests one show when occupancy becomes ON for five seconds. It does not retrigger continuously while occupancy remains ON. Adjust this later if needed. The default cooldown is 120 seconds following a show, for viewer requests only. Manual requests bypass cooldown but still require the radio enabled, no active show, and a reachable idle xSchedule. Start and stop the radio through Home Assistant automations at your preferred operating hours. Stop does not abort a show already underway. Disable old automations that directly start xSchedule, so all handovers go through this coordinator.

MQTT default command topic: `christmas/radio/command`; payloads: `start`, `stop`, `skip`, `play_show`, `viewer_show` (not retained). Settings: `christmas/radio/set/enabled` (ON/OFF), `.../set/auto_shows` (ON/OFF), `.../set/volume` (0–100). State: `christmas/radio/state`; availability: `christmas/radio/availability`.

## 4. Automatic operation

Use Windows Task Scheduler after successful tests. Create a task with an At log on trigger for your Windows user. Select Run only when user is logged on (audio session). Program: full path to `start.bat` (or use cmd.exe with /c and the quoted launcher path). The launcher handles exit code 75 and starts the controller again in recovery mode. Start in: extracted project folder. Enable restart on failure and choose Do not start a new instance if already running. Keep `auto_start: false` if HA will start the radio, or set it true to play on launch. HA schedules must account for controller availability; after a restart with auto_start false, the radio needs another start command. Do not run multiple copies concurrently.

## Behavior and limitations

- Folders are rescanned at each track selection, with a shuffle pool per category and no immediate repeat when alternatives exist. Removed files drop out and new files enter automatically. File extensions: MP3, WAV, FLAC, OGG, M4A, AAC, WMA, OPUS. Invalid/failed playback is skipped. An empty category is skipped. No audio is included.
- One or two random music tracks alternate with one or two random adverts. A show request fades music (default 1.5 seconds), or waits for the currently playing advert to end. Only one show can be pending. The interrupted music counts as one rotation track; playback resumes with a new selection, not the old song position. No crossfade with the show.
- Show choices are read fresh from the named xSchedule playlist; the controller avoids the previous choice if possible. It doesn't automatically import new FSEQ files into xSchedule; add those as playlist steps there. Step IDs are fetched each time. Special first/last/every-step items are excluded.
- Actual status polling, not a song-duration timer, controls radio resumption. Two idle readings are required after an active show. On an ambiguous start request, it waits at least eight seconds and confirms idle before resuming. If xSchedule is unreachable, radio stays silent until status returns, deliberately prioritizing no audio overlap over continuous radio. A manual show started directly in xSchedule may overlap briefly until the next poll; use the radio controller for normal handovers.
- This is a first local prototype, not a Windows installer. Unit tests use fake audio and scheduler; real LibVLC, actual xSchedule, MQTT discovery and hardware output were not exercised in this packaging environment. Earlier Windows testing by the original operator confirmed live radio/show handover and MQTT discovery; v0.1.2 was subsequently reported to be working well. No automatic device selection, password login, loudness normalization, general persistent UI settings or automatic recovery of a missed HA operating-hours command yet. v0.1.2 adds QuickEdit protection, stalled-track recovery after 20 seconds, a 60-second main-loop watchdog, stale transient MQTT command rejection and recovery of enabled/auto-show/volume settings after an exit-75 restart via start.bat. The watchdog log is not yet bounded.

## Source and tests

`radio.py` contains the controller, folder rotation, API client, audio adapter and MQTT discovery. Run `.venv\Scripts\python.exe -m unittest -v test_radio` to repeat the ten mocked tests. `--check` needs no VLC or MQTT dependency; `--simulate` needs VLC but makes no xSchedule or MQTT requests.

API reference: https://github.com/xLightsSequencer/xSchedule/blob/main/xSchedule/ScheduleManager.cpp (GetPlayingStatus, GetPlayListSteps, Play specified playlist step once only, DecodeStep / DecodePlayList).

## Development handover

Read `docs/CODEX_HANDOVER.md` before editing the engine. v0.2.0 is a planned milestone, not implemented in this package. The existing runtime still requires a reachable xSchedule instance outside simulation mode. `examples/home-assistant/` contains adaptable examples; the card uses illustrative xSchedule entity IDs that must be replaced. If included in the local seed archive, `local-only/` contains the original installation-specific dashboard files and is intentionally ignored by Git. Do not publish local configuration, recovery files, logs, audio or private Home Assistant details.
