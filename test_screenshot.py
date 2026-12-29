"""Offline panel export. No game, live keyboard registration, or desktop capture."""
from pathlib import Path
import queue
from tempfile import TemporaryDirectory
import threading
import tkinter as tk
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from PIL import Image

from personal.mapview import Window


class ScreenshotTest(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.folder = Path(directory.name) / 'screenshots'
        self.root = tk.Tk()
        self.root.withdraw()
        self.addCleanup(self.root.destroy)
        keys = SimpleNamespace(keys={'shot': 'Ctrl+Alt+S', 'lock': 'Ctrl+Alt+L',
                                     'hide': 'Ctrl+Alt+H'})
        self.win = Window(self.root, keys, queue.Queue(), threading.Event(),
                          screenshot_dir=self.folder)

    def tearDown(self):
        self.assertFalse(self.root.winfo_viewable())
        self.assertFalse(self.win.stop.is_set())

    def files(self):
        return set(self.folder.glob('*.png'))

    def assert_same_frame(self, path, frame):
        with Image.open(path) as saved:
            self.assertEqual(saved.format, 'PNG')
            self.assertEqual((saved.size, saved.mode), (frame.size, frame.mode))
            self.assertEqual(saved.tobytes(), frame.tobytes())

    def test_export_visible_frame_before_confirmation(self):
        before = self.win.picture.copy()
        self.assertFalse(self.files())
        self.win.action('shot')
        path, = self.files()
        self.assert_same_frame(path, before)

    def test_rapid_shots_preserve_both_frames(self):
        first = self.win.picture.copy()
        with patch('personal.mapview.time.strftime', return_value='ShiftCue_same_time_'):
            self.win.action('shot')
            path, = self.files()
            second = self.win.picture.copy()
            self.win.action('shot')
        other, = self.files() - {path}
        self.assert_same_frame(path, first)
        self.assert_same_frame(other, second)

    def test_hidden_panel_does_not_export(self):
        self.win.action('hide')
        self.assertTrue(self.win.hidden)
        self.win.action('shot')
        self.assertFalse(self.files())

    def test_capture_choice_survives_restore(self):
        for enabled, platform_result in [(False, True), (True, True), (False, False)]:
            with self.subTest(enabled=enabled, platform_result=platform_result), \
                    patch.object(self.root, 'state'), \
                    patch('personal.mapview.Native.exclude', return_value=platform_result) as exclude:
                self.win.allow_capture = enabled
                self.win.restore()
                self.assertEqual(self.win.capturable, enabled or not platform_result)
                self.assertEqual(exclude.called, not enabled)

    def test_system_capture_only_by_explicit_option(self):
        import app2
        for flags in [[], ['--allow-capture']]:
            with patch('sys.argv', ['ShiftCueRadar.exe', '--sync', *flags]), \
                    patch.object(app2, 'ask', return_value=12345) as ask, \
                    patch.object(app2, 'run') as run, patch.object(app2, 'runner'):
                self.assertEqual(app2.main(), 0)
                ask.assert_called_once_with(True, bool(flags))
                self.assertEqual(run.call_args.kwargs['allow_capture'], bool(flags))

    def test_click_through_still_allows_shot(self):
        self.win.action('lock')
        self.assertTrue(self.win.locked)
        self.win.paint()
        before = self.win.picture.copy()
        self.win.action('shot')
        self.assertTrue(self.win.locked)
        path, = self.files()
        self.assert_same_frame(path, before)

    def test_write_error_cleans_up_and_allows_retry(self):
        with patch.object(self.win.picture, 'save', side_effect=OSError('disk full')):
            self.win.action('shot')
        self.assertIn('失败', self.win.notice)
        self.assertFalse(self.files())
        self.win.action('shot')
        self.assertEqual(len(self.files()), 1)

    def test_toolbar_hit_targets_at_every_zoom(self):
        for zoom in range(4):
            self.win.zoom = zoom
            self.win.resize()
            def hit(x, y=17):
                return self.win.button(SimpleNamespace(x=round(x*self.win.ratio),
                                                       y=round(y*self.win.ratio)))
            for x, key in ((149, 'shot'), (191, 'size'), (233, 'lock'),
                           (276, 'hide'), (319, 'exit')):
                with self.subTest(zoom=zoom, key=key):
                    self.assertEqual(hit(x), key)
                    self.assertIsNone(hit(x, 45))
            self.assertIsNone(hit(65))
