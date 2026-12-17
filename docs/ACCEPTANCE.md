# Isolated beta acceptance

Use a clean writable extraction on a test PC disconnected from transmission
equipment. Use generated audio only. Leave production configuration, brokers,
displays and Windows volume alone. Record the build, VLC version, endpoint,
backend and results for each check. Stop if the output destination is uncertain.

Run setup.bat. With FFmpeg on PATH run
`.venv\Scripts\python.exe output_check.py --generate Fixtures` in Command Prompt.
Use an unused folder name. Keep Fixtures outside the configured libraries.
Copy steady.wav to Music, tight.wav to Advertisements and edges.wav to
Required Playouts and Specials. Leave integrations disabled until step 3.
Use a fresh config per scenario because live overrides survive restarts.

1. [ ] Run check.bat and then start.bat. Enter `start` and `status`. Confirm the
   music title, counts, elapsed position, audible start and Stop.
2. [ ] Set both rotation ranges to 1–1. Verify alternating tracks and adverts.
   Set adverts to 0–0 and verify uninterrupted music rotation.
3. [ ] On a disposable broker and HA instance, verify discovery, the dashboard
   IDs, Skip, volume, enabled OFF and reconnection. Check zero ratios and
   atomic profiles. Confirm a retained Start is ignored on resubscription.
4. [ ] Run simulate.bat in the isolated copy. It plays **real audio**.
   Enter `start`, then `play_show` during a music start fade. Listen for
   a smooth decrease, a ten-second simulated show and a clean return.
5. [ ] With finish_advert enabled, request a show during an advert. Verify
   the final sound survives before the show. Use a longer fixture if needed.
6. [ ] Set `volume 50`, repeat step 4 and compare pre/post levels. Verify
   the radio volume returns without changing any other player or system level.
7. [ ] Enable required playouts with a 90 s target, 120 s maximum, 10 s reserve
   and 5 s margin. Check startup, priority over a queued show, unsuccessful
   mute/skip, overdue status and durable completion after restart.
8. [ ] Enable analysis and music attenuation. Wait for analysis and replay
   steady.wav at a target of −30 LUFS. Compare with attenuation disabled.
   Check category levels separately. Boost stays off.
9. [ ] Repeat tight, quiet, bursts and edges in each generated format.
   Check first and last sounds and internal pauses. Disable fades for boundary
   tests. Measure the gap between consecutive tight clips.
10. [ ] Change volume, wait six seconds, quit, relaunch and check status.
    Repeat with `.venv\Scripts\python.exe radio.py --recover`. Check logs,
    preferences and required timestamps. Simulate a missing library and restore it.

## Measuring output

Use a dedicated isolated endpoint with a recorder set to that endpoint's
WASAPI loopback. Verify the recorder captures the radio alone. Disable recorder
processing and keep its gain fixed. Record the VLC version with
`.venv\Scripts\python.exe -c "import vlc; print(vlc.libvlc_get_version())"`.
Note the actual output backend and recorder settings. Record steady.wav with
music volume 100, attenuation and fades off. Hold radio volume at 100, 70,
50, 25 and 0 for five seconds each. Log command times and player status.
Export the unprocessed recording as 16-bit PCM WAV and run

```text
.venv\Scripts\python.exe output_check.py --measure capture.wav --window-ms 10 > levels.csv
```

Compare RMS dBFS over the middle three seconds of each plateau against 100.
Check mute against the captured noise floor. Compare the first 500 ms against
the settled level for unexpected peaks. Repeat for category volume, attenuation,
handover and fades. Use 1 ms windows for onset, ending and inter-track gaps.
Compare with the original WAV using the same tool. Sample peaks do not establish
true peak. VLC callbacks and requested volume alone cannot verify output.
Automatic seeks and trimming remain disabled pending boundary validation.

## Longer offline exercise

`python soak.py` advances a simulated day. `python soak.py --realtime --seconds 86401`
paces it at one simulated second per wall second. The harness uses temporary
SQLite and logs, simulated playback and scheduler faults, and pauses incoming
settings to model connection loss. It does not exercise native audio or network
connections. Record missed deadlines, failure counts, tick times and storage.
Software completion cannot establish transmission or compliance.
