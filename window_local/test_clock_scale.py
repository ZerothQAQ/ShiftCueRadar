"""Clock tests use only synthetic glyphs, without any capture or network input."""
import unittest
from unittest.mock import patch

import cv2
import numpy as np

from . import _Clock, match_time as clock
from .test_adapter import _tile


def larger(tile, dx=0.):
    # Resample a synthetic native clock as though the HUD got larger and lower.
    x, y = np.meshgrid((np.arange(69, dtype='f') - 34 - dx) / 1.12 + 34,
                       (np.arange(24, dtype='f') - 12.5) / 1.12 + 11)
    return cv2.remap(tile, x, y, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)


class HudScaleTests(unittest.TestCase):
    def test_native_and_blank_tiles_skip_resampling(self):
        with patch.object(clock.cv2, 'remap', side_effect=AssertionError('unexpected retry')):
            self.assertEqual(clock.read_clock(_tile(0)), 0)
            self.assertEqual(clock.read_clock(_tile(902)), 902)
            self.assertIsNone(clock.read_clock(np.zeros((24, 69, 3), np.uint8)))

    def test_scaled_clock_with_subpixel_offsets(self):
        for second in (0, 59, 60, 901, 902, 903, 3599, 6000):
            for dx in (-.35, 0., .35):
                with self.subTest(second=second, dx=dx):
                    tile = larger(_tile(second), dx)
                    self.assertIsNone(clock._read_native(tile))
                    self.assertEqual(clock.read_clock(tile), second)

    def test_gate_still_requires_two_advancing_edges(self):
        gate = _Clock()
        ticks = [clock.read_clock(larger(_tile(t))) for t in [901, 901, 902, 903]]
        result = [gate.observe(tick, stamp) for tick, stamp in zip(ticks, [0., .2, 1., 2.])]
        self.assertEqual(result, ['sync', 'hold', 'sync', 'ok'])

    def test_single_or_conflicting_resampled_readings_are_rejected(self):
        tile = larger(_tile(902))
        for votes in ([902], [902, 902, 903]):
            results = [None] + votes + [None] * (len(clock._SCALED_GRIDS) - len(votes))
            with patch.object(clock, '_read_native', side_effect=results):
                self.assertIsNone(clock.read_clock(tile))

    def test_rejects_countdown_noise_and_incomplete_input(self):
        negative = _tile(902)
        negative[10:13, 16:21] = 190
        noise = np.random.default_rng(0).integers(0, 256, (24, 69, 3), dtype=np.uint8)
        for image in (negative, larger(negative), noise, noise[:20], noise.astype(float), None):
            self.assertIsNone(clock.read_clock(image))
