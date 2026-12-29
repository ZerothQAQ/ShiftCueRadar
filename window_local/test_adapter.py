"""Run from ShiftCue with python -m unittest window_local.test_adapter."""
from contextlib import closing
import json
import unittest
from unittest.mock import patch

import numpy as np

from . import _Clock, clocks, grab, stream
from .match_time import _GLYPHS


def _tile(second):
    label = f'{second // 60}:{second % 60:02d}'
    digits = np.concatenate([_GLYPHS[10 if c == ':' else int(c)] for c in label], 1)
    x = 35 - (digits.shape[1] + 1) // 2
    image = np.full((24, 69, 3), 30, np.uint8)
    image[8:15, x:x + digits.shape[1]] = 30 + 150 * digits[..., None]
    return image


class FakeCapture:
    def __init__(self):
        self.serial = 1
        self.stopped = False
        self.i = -1

    def poll(self):
        self.i += 1
        if self.i > 2:
            return 'absent', None
        m = np.zeros((292, 282, 3), np.uint8)
        m[15:42, 120:172, 0] = 255
        m[220:250, 110:132] = (0, 128, 255)
        return 'ok', (float(self.i), m, _tile(540 + self.i))

    def stop(self):
        self.stopped = True


class AdapterTests(unittest.TestCase):
    def test_only_advancing_observations(self):
        c = _Clock()
        data = [(10, 0), (11, 1), (11, 1.2), (12, 2), (12, 3.5),
                (12, 4), (13, 5), (14, 6), (15, 7), (20, 8),
                (19, 9), (None, 10), (21, 11), (22, 12), (23, 13)]
        self.assertEqual([t for t, s in data if c.observe(t, s) == 'ok'],
                         [12, 15, 23])

    def test_speed_changes(self):
        for scale in (.5, 2.):
            c = _Clock()
            for i in range(15):
                self.assertNotEqual(c.observe(i, i * scale), 'ok')

    def test_clock_and_shutdown(self):
        cap = FakeCapture()
        with patch.object(grab, 'Capture', return_value=cap), patch('time.sleep'):
            with closing(clocks()) as clock:
                self.assertEqual([next(clock) for _ in range(3)], [None, 542, None])
            self.assertTrue(cap.stopped)

    def test_sparse_data_never_alerts(self):
        cap = FakeCapture()
        with patch.object(grab, 'Capture', return_value=cap), patch('time.sleep'):
            with closing(stream()) as it:
                rows = [next(it) for _ in range(3)]
            json.dumps(rows, allow_nan=False)
            self.assertEqual([r['second'] for r in rows], [None, 542, None])
            self.assertFalse(any(r['scores'] or r['alert'] for r in rows))
            self.assertTrue(cap.stopped)

    def test_no_monitor_fallback(self):
        with self.assertRaises(ValueError):
            grab.command(0, 1920, 1080)
        cmd = ' '.join(grab.command(8120, 1920, 1080))
        self.assertIn('gfxcapture=hwnd=8120:', cmd)
        self.assertNotIn('monitor_idx', cmd)
        self.assertNotIn('gdigrab', cmd)
