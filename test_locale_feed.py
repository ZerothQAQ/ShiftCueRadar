"""Offline language tests. No live client, capture helper or network required."""
import json
from pathlib import Path
import threading
import unittest
from unittest.mock import patch

import broadcast
import feed2
from locale_ui import english, set_language
import relay
import window_local
from window_local import grab


class FeedLanguageTests(unittest.TestCase):
    def setUp(self):
        self.addCleanup(set_language, 'en' if english() else 'zh')
        set_language('en')

    def test_error_is_still_a_string_when_serialized(self):
        detail = relay.failure(RuntimeError('stream_ended'))
        self.assertEqual(detail.code, 'stream_ended')
        self.assertEqual(json.loads(json.dumps(detail)), 'Broadcast ended')
        set_language('zh')
        self.assertEqual(detail.resolve(), '广播已结束')

    def test_missing_capture_tool_explains_placement_and_keeps_polling(self):
        self.assertEqual(grab._ffmpeg(), Path(__file__).resolve().parent / 'ffmpeg.exe')
        with patch.object(grab, 'game_window', return_value=(object(), 'ok')), \
             patch.object(grab, 'FF') as path, patch.object(grab, 'Reader') as reader:
            path.is_file.return_value = False
            capture = grab.Capture()
            for _ in range(2):
                self.assertEqual(capture.poll(), ('missing', None))
            reader.assert_not_called()
        radar = window_local.Radar()
        self.assertIn('next to the app', radar.unavailable('missing')['reason'])
        set_language('zh')
        self.assertIn('程序旁', radar.unavailable('missing')['reason'])

    def test_english_playback_preserves_model_scores(self):
        def records():
            return list(feed2.playback(False, threading.Event(), 0))
        en = records()
        set_language('zh')
        zh = records()
        self.assertNotRegex(json.dumps(en, ensure_ascii=False), r'[\u4e00-\u9fff]')
        self.assertRegex(json.dumps(zh, ensure_ascii=False), r'[\u4e00-\u9fff]')
        for a,b in zip(en, zh, strict=True):
            self.assertEqual(a['alert'], b['alert'])
            self.assertEqual(a['contacts'], b['contacts'])
            self.assertEqual([(r['zone'], r['score']) for r in a['top']],
                             [(r['zone'], r['score']) for r in b['top']])

    def test_retry_switches_language_between_frames(self):
        stop = threading.Event()
        def receive(mid, cancel, network):
            network.put((feed2.time.monotonic()+30, relay.failure(broadcast.NotListed('no_url'))))
        def screen():
            while not stop.wait(.01):
                yield dict(image=True, clock=10, second=10, alert=False, threshold=.5, contacts=[])
        with patch.object(feed2, '_receive', receive):
            events = feed2.live(42, stop, screen)
            timer = threading.Timer(3, stop.set)
            timer.start()
            try:
                first = next(v for v in events if 'retry in' in v.get('fallback',''))
                self.assertIn('6v6 found', first['fallback'])
                set_language('zh')
                second = next(v for v in events if '秒后重试' in v.get('fallback',''))
                self.assertIn('等待广播', second['fallback'])
                self.assertEqual(first['match'], second['match'])
            finally:
                stop.set()
                timer.cancel()
                events.close()
