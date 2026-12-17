"""Generate calibration media and measure an operator's isolated loopback recording.

This tool never opens a playback device. Use a fresh directory for fixtures.
"""
import argparse
from array import array
import math
from pathlib import Path
import subprocess
import sys
import wave

RATE = 48000


def write_tone(path, sections):
    samples = array('h')
    for duration, amplitude in sections:
        for i in range(round(duration * RATE)):
            samples.append(round(32767 * amplitude * math.cos(2*math.pi*1000*i/RATE)))
    if sys.byteorder != 'little':
        samples.byteswap()
    with wave.open(str(path), 'wb') as f:
        f.setparams((1, 2, RATE, 0, 'NONE', ''))
        f.writeframes(samples.tobytes())


def generate(directory):
    directory.mkdir(parents=True, exist_ok=False)
    fixtures = {
        'steady': [(120, .1)],
        'tight': [(.4, .1)],
        'quiet': [(.2, .001), (.4, .1), (.2, .001)],
        'bursts': [(.07, .02), (.2, 0), (.08, .02)],
        'edges': [(.5, 0), (1, .1), (.5, 0)],
        'silent': [(1, 0)],
    }
    for name, sections in fixtures.items():
        path = directory/(name+'.wav')
        write_tone(path, sections)
        if name in ('steady', 'silent'):
            continue
        for ext in ('.mp3', '.flac'):
            subprocess.run(['ffmpeg', '-nostdin', '-loglevel', 'error', '-i', str(path),
                            str(path.with_suffix(ext))], check=True, timeout=20)


def measure(path, window_ms):
    with wave.open(str(path), 'rb') as f:
        if f.getsampwidth() != 2 or f.getcomptype() != 'NONE':
            raise ValueError('Export as 16-bit PCM WAV')
        count = max(1, round(f.getframerate()*window_ms/1000))
        print('start_ms,rms_dbfs,sample_peak_dbfs')
        while True:
            start = f.tell()*1000/f.getframerate()
            samples = array('h', f.readframes(count))
            if not samples: break
            if sys.byteorder != 'little': samples.byteswap()
            rms = math.sqrt(sum(v*v for v in samples)/len(samples))
            peak = max(map(abs, samples))
            def db(v): return round(20*math.log10(v/32768), 3) if v else '-inf'
            print(f'{start:.3f},{db(rms)},{db(peak)}')


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--generate', type=Path)
    mode.add_argument('--measure', type=Path)
    parser.add_argument('--window-ms', type=int, choices=(1, 5, 10, 20, 100), default=10)
    args = parser.parse_args()
    if args.generate: generate(args.generate)
    else: measure(args.measure, args.window_ms)
