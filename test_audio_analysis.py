import hashlib
import math
from pathlib import Path
import shutil
import struct
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch
import wave

from audio_analysis import Parameters, analyze, boundaries, identity, run_tool


class AnalysisTests(unittest.TestCase):
    def test_only_edges_and_all_silent_fallback(self):
        log = 'silence_start: 0\nsilence_end: 1\nsilence_start: 3\nsilence_end: 4\nsilence_start: 9\nsilence_end: 10'
        self.assertEqual(boundaries(log, 10), (1, 1))
        self.assertEqual(boundaries('silence_start: 3\nsilence_end: 4', 10), (0, 0))
        self.assertEqual(boundaries('silence_start: 0\nsilence_end: 10', 10), (0, 0))
        with self.assertRaises(ValueError): boundaries('silence_end: 1', 2)

    def test_missing_tools_and_invalid_parameters(self):
        with self.assertRaises(FileNotFoundError): analyze('unused', ffmpeg='nonexistent-kairix-tool')
        with self.assertRaises(ValueError): Parameters(threshold_db=float('nan'))

    def test_real_child_timeout_and_cancellation(self):
        command = [sys.executable, '-c', 'import time; time.sleep(30)']
        with self.assertRaises(TimeoutError): run_tool(command, threading.Event(), .2)
        cancel = threading.Event()
        cancel.set()
        with self.assertRaises(InterruptedError): run_tool(command, cancel, 5)

    def test_child_output_is_bounded_while_streaming(self):
        command = [sys.executable, '-c',
                   'import sys; sys.stdout.buffer.write(b"x"*8000000); sys.stdout.flush()']
        with self.assertRaisesRegex(ValueError, 'output too large'):
            run_tool(command, threading.Event(), 5)

    def test_malformed_probe_shapes_fail_cleanly(self):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root)/'sample.wav'
            path.write_bytes(b'placeholder')
            for document in ('[]', '{"streams":"bad"}',
                             '{"streams":["bad"]}',
                             '{"streams":[{}],"format":{"duration":{}}}'):
                with patch('audio_analysis.shutil.which', return_value='tool'), \
                     patch('audio_analysis.run_tool', return_value=(document, '')):
                    with self.assertRaises(ValueError): analyze(path)

    @unittest.skipUnless(shutil.which('ffmpeg') and shutil.which('ffprobe'), 'Optional FFmpeg unavailable')
    def test_measured_synthetic_audio_loudness_edges_and_unchanged_source(self):
        with tempfile.TemporaryDirectory() as directory:
            results = []
            for amplitude in (.05, .5):
                path = Path(directory)/f'tone-{amplitude}.wav'
                rate = 48000
                samples = [0 if i < rate or i >= rate*4 else int(amplitude*32767*math.sin(2*math.pi*1000*i/rate)) for i in range(rate*5)]
                with wave.open(str(path), 'wb') as audio:
                    audio.setnchannels(1); audio.setsampwidth(2); audio.setframerate(rate)
                    audio.writeframes(struct.pack('<'+'h'*len(samples), *samples))
                digest = hashlib.sha256(path.read_bytes()).digest()
                result = analyze(path)
                self.assertAlmostEqual(result['leading_silence'], 1, delta=.02)
                self.assertAlmostEqual(result['trailing_silence'], 1, delta=.02)
                self.assertAlmostEqual(result['duration'], 5, delta=.01)
                self.assertEqual(hashlib.sha256(path.read_bytes()).digest(), digest)
                self.assertNotEqual(identity(path, Parameters()), identity(path, Parameters(threshold_db=-60)))
                results.append(result)
            self.assertAlmostEqual(results[1]['lufs']-results[0]['lufs'], 20, delta=.3)
            self.assertAlmostEqual(results[1]['true_peak_dbtp'], -6.02, delta=.1)


if __name__ == '__main__': unittest.main()
