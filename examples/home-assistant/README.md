# Home Assistant examples

`viewer_automation.yaml` uses the default `christmas/radio/command` topic and a sample Frigate occupancy entity. Change these to match your installation, and disable any old automation that starts xSchedule directly.

`radio-card.yaml` is based on the working v2.1 dashboard card and uses Mushroom, custom:button-card and vertical-stack-in-card. Verify the MQTT entity IDs created by Home Assistant. Replace the illustrative `xlights_scheduler_xschedule_192_168_1_100_80` entity prefix with your actual xSchedule integration entity prefix. The card is intended for installations with xSchedule; optional-integration support is planned for v0.2.0.

The full installation-specific dashboard is not a public example. The source seed includes it in the Git-ignored `local-only/` folder for the original operator.
