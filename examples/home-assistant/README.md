# Home Assistant examples

`radio-dashboard.yaml` is a generic built-in-card starting point with now
playing, a context-aware Start/Stop Radio button, Skip, optional Play Show and
a small settings card. Match its sample entity IDs to those assigned by your
Home Assistant instance. The Stop Show button belongs to your xSchedule
integration and is deliberately not invented by the radio controller.

Set `mqtt.publish_progress: true` in `config.json` only if you need position,
duration and remaining-time sensors. They can change every second. For a
minimal Home Assistant Recorder configuration, exclude those three entities:

```yaml
recorder:
  exclude:
    entities:
      - sensor.christmas_radio_track_position_ms
      - sensor.christmas_radio_track_duration_ms
      - sensor.christmas_radio_track_remaining_ms
```

Use your actual entity IDs. Progress is off by default; the main MQTT state
otherwise publishes on change or every 30 seconds for loop health. Uptime is
rounded to 30-second steps before publication.

`viewer_automation.yaml` uses the default `christmas/radio/command` topic and a sample Frigate occupancy entity. Change these to match your installation, and disable any old automation that starts xSchedule directly.

`radio-card.yaml` is based on the working v2.1 dashboard card and uses Mushroom, custom:button-card and vertical-stack-in-card. Verify the MQTT entity IDs created by Home Assistant. Replace the illustrative `xlights_scheduler_xschedule_192_168_1_100_80` entity prefix with your actual xSchedule integration entity prefix. This card is intended for installations with xSchedule enabled.

The full installation-specific dashboard is not a public example. The source seed includes it in the Git-ignored `local-only/` folder for the original operator.

On the v0.2.0 development branch, xSchedule is optional. This full card requires it
enabled; for standalone radio use the discovered Radio switch, Radio volume number
and Skip radio track button in a standard Home Assistant entities card. Show
controls are removed when the integration is disabled. `operational-profiles.yaml`
contains atomic daytime/showtime ratio profiles. See `docs/OPERATIONAL_SETTINGS.md`
for scalar controls, persistence, category priority and announcement deadlines.
The master volume's label now explicitly identifies the radio-only VLC player;
its unique ID remains unchanged. Consider excluding the loop-health entity and
optional progress entities from HA recorder history.
