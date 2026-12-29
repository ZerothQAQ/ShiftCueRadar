"""No desktop capture, visible widgets or global shortcut registration."""
import queue
import sys
import threading
import unittest
from personal import overlay


SAMPLE = {
    'source': 'broadcast', 'match': 156376917, 'second': 1234,
    'alert': True, 'state': 'ready', 'hero': 101, 'total': 203, 'threshold': .0758,
    'top': [
        {'score': .882, 'zone': 11, 'counts': [6, 5],
         'reasons': ['敌距 1274 · 高差 112', '两秒接近 1000', '2 人低血量', '6 人已学大招']},
        {'score': .6201, 'zone': 23}, {'score': .443, 'zone': 32}
    ]
}


class Rendering(unittest.TestCase):
    def test_ready(self):
        content = overlay.present(SAMPLE, 0)
        self.assertEqual(content['title'], '预警 · 左上')
        self.assertIn('未校时', content['source'])
        self.assertIn('20:34', content['clock'])
        self.assertIn('区域人数', content['counts'])
        self.assertIn('英雄 #101', content['counts'])
        self.assertIn('高差 112', content['reason'])
        self.assertNotIn('%', content['risk'])
        self.assertIn('右侧', content['rank2'])
        self.assertIn('下方', content['rank3'])
        visual = overlay.present(dict(SAMPLE, source='window', alert=False), 0)
        self.assertIn('全图标记', visual['counts'])
        self.assertEqual(visual['title'], '关注 · 左上')

    def test_interrupted(self):
        self.assertEqual(overlay.present(SAMPLE, 4)['title'], '暂停预警')
        for state, age in [('ready', 4), ('error', 10), ('ended', 6), ('warming', 0)]:
            data = overlay.present(dict(SAMPLE, state=state), age)
            for key in ('rank2', 'rank3', 'counts', 'risk'):
                self.assertFalse(data[key])
            if state in ('error', 'ended'):
                self.assertEqual(data['title'], overlay.STATES[state])
        data = overlay.present(dict(SAMPLE, state='warming', remaining=5), 0)
        self.assertIn('5 秒', data['risk'])

    def test_wrap(self):
        self.assertEqual(overlay.fit('甲乙丙丁戊己庚', len, 3, 2), '甲乙丙\n丁戊…')

    @unittest.skipUnless(sys.platform == 'win32', 'Windows only')
    def test_withdrawn_layout(self):
        for scale in (.9, 1., 1.25, 1.5, 2.):
            root = overlay.tk.Tk()
            root.withdraw()
            try:
                panel = overlay.Panel(root, scale)
                data = overlay.present(SAMPLE, 0)
                panel.show(dict(data, keys='Ctrl+Shift+F7 穿透    Ctrl+Shift+F8 隐藏'))
                root.update_idletasks()
                self.assertFalse(root.winfo_viewable())
                widths = {}
                for field, _ in panel.fields.values():
                    row = field.master
                    widths[row] = widths.get(row, 0) + field.winfo_reqwidth() + 2 * int(field.pack_info()['padx'])
                    self.assertLessEqual(field.winfo_reqheight(), int(row['height']))
                self.assertLessEqual(max(widths.values()), panel.width - 2)
            finally:
                root.destroy()

    @unittest.skipUnless(sys.platform == 'win32', 'Windows only')
    def test_hidden_clickthrough_and_eof(self):
        root = overlay.tk.Tk()
        root.withdraw()
        try:
            keys = overlay.Shortcuts()
            q, stop = queue.Queue(), threading.Event()
            win = overlay.Window(root, keys, q, stop)
            self.assertTrue(win.native.lock(True))
            self.assertFalse(win.native.lock(False))
            q.put(SAMPLE)
            q.put(None)
            win.pump()
            self.assertTrue(stop.is_set())
            self.assertFalse(root.winfo_viewable())
        finally:
            root.destroy()


if __name__ == '__main__':
    unittest.main()
