"""Isolated LibVLC callback probe; generated audio, no physical output device.

Run with a project Python that has python-vlc and a local LibVLC installation.
Callback samples may precede the audio output volume stage: results must not be
presented as final hardware amplitude without verifying the callback placement.
"""
from array import array
import ctypes
import math
from pathlib import Path
import struct
import subprocess
import threading
import tempfile
import time
import wave


def synthetic_wav(path, *, rate=48000, amplitude=.25):
    frames = [0 if i < rate // 10 or i >= rate * 6 // 10 else
              int(32767 * amplitude * math.sin(2 * math.pi * 1000 * i / rate))
              for i in range(rate * 7 // 10)]
    with wave.open(str(path), 'wb') as stream:
        stream.setnchannels(1)
        stream.setsampwidth(2)
        stream.setframerate(rate)
        stream.writeframes(struct.pack('<' + 'h' * len(frames), *frames))
    return frames


def capture(path, volume):
    import vlc  # optional, local project environment only

    instance = vlc.Instance('--no-video', '--quiet', '--aout=dummy')
    if instance is None: raise RuntimeError('LibVLC instance unavailable')
    player = instance.media_player_new()
    samples = array('h')
    first = [None]
    drained = threading.Event()
    started = time.monotonic()

    @vlc.CallbackDecorators.AudioPlayCb
    def on_play(opaque, data, count, pts):
        block = array('h')
        block.frombytes(ctypes.string_at(data, count * 2))
        if first[0] is None and any(block): first[0] = time.monotonic()
        samples.extend(block)

    @vlc.CallbackDecorators.AudioDrainCb
    def on_drain(opaque):
        drained.set()

    media = instance.media_new_path(str(path))
    player.set_media(media)
    player.audio_set_callbacks(on_play, None, None, None, on_drain, None)
    player.audio_set_format('S16N', 48000, 1)
    player.audio_set_volume(volume)
    try:
        started = time.monotonic()
        if player.play() == -1: raise RuntimeError('LibVLC play failed')
        player.audio_set_volume(volume)
        deadline = started + 5
        while time.monotonic() < deadline:
            if player.get_state() in (vlc.State.Ended, vlc.State.Error): break
            time.sleep(.01)
        else:
            raise TimeoutError('Native callback playback timed out')
        if player.get_state() == vlc.State.Error or not samples:
            raise RuntimeError('Native callback playback failed')
        drained.wait(.2)
        peak = max(abs(value) for value in samples) / 32768
        rms = math.sqrt(sum(value * value for value in samples) / len(samples)) / 32768
        return {'volume': volume, 'peak': peak, 'rms': rms,
                'startup_ms': round((first[0] - started) * 1000) if first[0] else None,
                'samples': len(samples)}
    finally:
        player.stop()
        player.set_media(None)
        media.release()
        player.release()
        instance.release()


def main():
    import vlc
    print('LibVLC:', vlc.libvlc_get_version().decode(errors='replace'))
    print('Callback capture is upstream of the final output volume stage.')
    with tempfile.TemporaryDirectory(prefix='kairix-native-probe-') as root:
        source = Path(root)/'synthetic.wav'
        synthetic_wav(source)
        paths = [source]
        for suffix, codec in (('.flac', 'flac'), ('.mp3', 'libmp3lame')):
            output = source.with_suffix(suffix)
            subprocess.run(['ffmpeg', '-hide_banner', '-loglevel', 'error',
                            '-nostdin', '-y', '-i', str(source), '-c:a', codec,
                            str(output)], check=True, timeout=15)
            paths.append(output)
        for path in paths:
            for volume in (100, 50, 25):
                print(path.suffix, capture(path, volume))


if __name__ == '__main__': main()
