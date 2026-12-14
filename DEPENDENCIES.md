# Dependencies and distribution status

Runtime Python packages are pinned in `requirements.txt`: python-vlc 3.0.21203 and
paho-mqtt 2.1.0. Unit tests use only the Python standard library. The MQTT import is
optional at runtime. LibVLC is loaded only for actual audio playback.

Install VLC separately from <https://www.videolan.org/vlc/>. Python bindings are
maintained at <https://github.com/oaubert/python-vlc>; MQTT client source is at
<https://github.com/eclipse-paho/paho.mqtt.python>. Consult each project's license
and notices before redistributing dependencies. These development archives contain
source/configuration examples only, without third-party binaries or audio.

FFmpeg/FFprobe analysis is optional and implemented, but not bundled. Without
those executables, ordinary playback continues. No additional service or web
framework is required. An MIT license is proposed for original code, pending
confirmation of rights, copyright holder and license choice. No original-code
license grant has been applied. Keep the GitHub repository private until reviewed.
