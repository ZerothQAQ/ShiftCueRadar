"""Offline exercise of the synthetic minimap and proximity pipeline."""
import json
import unittest
from unittest.mock import patch

import numpy as np

from sample_map import example


class MapExerciseTest(unittest.TestCase):
    def test_portable_clip(self):
        zones = set()
        simultaneous = set()
        kinds = set()
        frames = 0
        with patch('sample_map.time.sleep', side_effect=AssertionError("unexpected delay")):
            for row in example(False):
                self.assertEqual(row['source'], 'screen_demo')
                self.assertIsNone(row['match'])
                self.assertFalse(row['alert'])
                self.assertEqual(row['second'], frames//5)
                self.assertEqual(row['image'].shape, (292, 282, 3))
                self.assertEqual(row['image'].dtype, np.uint8)
                json.dumps({k: v for k, v in row.items() if k != 'image'}, allow_nan=False)
                active = {s['zone'] for s in row['contacts'] if not s.get('recent')}
                if len(active) > 1:
                    simultaneous.update(active)
                for site in row['contacts']:
                    kinds.add(site['kind'])
                    if site['kind'] == 'contact':
                        zones.add(site['zone'])
                frames += 1
        self.assertEqual(frames, 120)
        self.assertEqual(kinds, {'contact', 'approach'})
        self.assertEqual(zones, {21, 22, 23})
        self.assertEqual(simultaneous, zones)

    def test_no_invented_contacts(self):
        with patch('sample_map.Proximity.update', return_value=[]) as detect:
            self.assertFalse(any(row['contacts'] for row in example(False)))
            self.assertEqual(detect.call_count, 120)
