"""Test the actual window handle without displaying it or opening a game."""
import ctypes as C
from ctypes import wintypes as W
from pathlib import Path
import queue
import tempfile
import threading
import tkinter as tk
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import locale_ui
from personal.mapview import Window, Shortcuts
from personal import settings


class PreferencesTest(unittest.TestCase):
    def setUp(self):
        self.addCleanup(locale_ui.set_language, 'en' if locale_ui.english() else 'zh')
        locale_ui.set_language('zh')
        self.root = tk.Tk()
        self.root.withdraw()
        self.addCleanup(self.root.destroy)
        self.radar = Window(self.root, Shortcuts(), queue.Queue(), threading.Event())

    def click(self, x, y):
        radar = self.radar
        point = SimpleNamespace(x=x*radar.ratio, y=y*radar.ratio, x_root=0, y_root=0)
        radar.start(point)
        radar.release(point)

    def test_settings_hit_targets(self):
        for i in range(4):
            self.radar.zoom = i
            self.radar.resize()
            self.click(23,497)
            self.assertTrue(self.radar.settings_open)
            self.click(171,477)
            self.assertFalse(self.radar.settings_open)
        self.assertFalse(self.root.winfo_viewable())

    def test_toggle_on_real_hidden_hwnd(self):
        handle = self.radar.native.hwnd
        read = C.WinDLL('user32').GetWindowDisplayAffinity
        read.argtypes = [W.HWND, C.POINTER(W.DWORD)]
        read.restype = W.BOOL
        def affinity():
            value = W.DWORD()
            self.assertTrue(read(handle,C.byref(value)))
            return value.value
        self.assertTrue(self.radar.native.exclude())
        self.assertEqual(affinity(), 0x11)
        self.click(23,497)
        self.click(294,214)
        self.assertTrue(self.radar.allow_capture)
        self.assertEqual(affinity(), 0)
        self.click(40,24)
        self.assertFalse(self.radar.settings_open)
        self.click(23,497)
        self.click(294,214)
        self.assertFalse(self.radar.allow_capture)
        self.assertEqual(affinity(), 0x11)
        self.assertFalse(self.root.winfo_viewable())

    def test_failed_exclusion_keeps_warning(self):
        self.radar.allow_capture = True
        self.radar.capturable = True
        with patch.object(self.radar.native, 'set_exclusion', return_value=False):
            self.radar.action('settings')
            self.radar.action('capture')
            self.assertTrue(self.radar.capturable)
            self.assertTrue(self.radar.notice)

    def test_language_saves_within_each_package(self):
        with tempfile.TemporaryDirectory() as here, patch.dict('os.environ',{'LOCALAPPDATA':here}), \
                patch.object(locale_ui,'BASE',Path(here)), patch.object(settings,'HAS_ZH',True):
            self.click(23,497)
            self.click(240,117)
            self.assertTrue(locale_ui.english())
            self.assertIn('Spectator',self.root.title())
            locale_ui.set_language('zh')
            locale_ui.select_language()
            self.assertTrue(locale_ui.english())
            self.click(90,117)
            self.assertFalse(locale_ui.english())
            (Path(here)/'language.txt').write_text('en',encoding='utf-8')
            locale_ui.select_language()
            self.assertTrue(locale_ui.english())
            locale_ui.select_language('zh')
            self.assertFalse(locale_ui.english())
            self.assertFalse(self.radar.allow_capture)
