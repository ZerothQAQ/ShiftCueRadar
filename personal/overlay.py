"""Private spectator window adapted from 观战助手. No game or capture APIs."""
import ctypes as C
from ctypes import wintypes as W
import math
import queue
import sys
import threading
import time
import tkinter as tk
from tkinter import font


INK, MUTED, MINT, WARN, DARK = '#eef5ee', '#a5bbbd', '#83f0cb', '#ffcc77', '#102127'
ZONES = dict(zip((11, 12, 13, 21, 22, 23, 31, 32, 33),
                 ('左上', '上方', '右上', '左侧', '中央', '右侧', '左下', '下方', '右下')))
SOURCES = {'broadcast': '延迟广播 · 未校时', 'synced': '广播 · 赛时同步',
           'window': '观战窗口 · 小地图', 'replay': '回放 · 非实时', 'demo': '演示 · 非实时'}
STATES = {'waiting': '等待数据', 'warming': '预热中', 'stale': '暂停预警',
          'error': '连接异常', 'ended': '本场结束', 'ready': '等待区域'}
MAX_SILENCE = 4.


def score(value):
    if isinstance(value, (int, float)) and math.isfinite(value) and 0 <= value <= 1:
        return f'{value:.3f}'
    return '—'


def clock(value):
    if isinstance(value, (int, float)) and math.isfinite(value) and value >= 0:
        mm, ss = divmod(int(value), 60)
        return f'{mm:02d}:{ss:02d}'
    return '--:--'


def present(message, age):
    """Pure formatting, deliberately discarding old rankings on interrupted feeds."""
    source = message.get('source')
    state = message.get('state', 'waiting')
    detail = message.get('detail') or message.get('reason') or ''
    if age >= MAX_SILENCE and state not in ('error', 'ended'):
        state, detail = 'stale', '已超过 4 秒没有新数据'
    data = dict(source=SOURCES.get(source, '观战助手'),
                match='局码  ' + str(message.get('match') or '—'),
                clock='赛时  ' + clock(message.get('second')),
                total=f"预警  {message.get('total', 0)} 次",
                title=STATES.get(state, '等待数据'), risk='', counts='',
                reason=detail or '等待有效观测', rank2='', rank3='',
                accent=WARN if state in ('error', 'stale') else MUTED)
    if state == 'warming' and message.get('remaining') is not None:
        data['risk'] = f"还需 {message['remaining']} 秒"
    top = (message.get('top') or [])[:3]
    if state != 'ready' or not top:
        return data
    primary = top[0]
    alert = bool(message.get('alert'))
    zone = ZONES.get(primary.get('zone'), '未知区域')
    data.update(title=('预警 · ' if alert else '关注 · ') + zone,
                accent=WARN if alert else MINT,
                risk='风险分  ' + score(primary.get('score')),
                reason='依据  ' + (' · '.join(map(str, primary.get('reasons') or []))
                                 or detail or '暂无补充信息'))
    parts = []
    counts = primary.get('counts') or []
    if len(counts) == 2:
        where = '全图标记' if source == 'window' else '区域人数'
        parts.append(f'{where}  橙 {counts[0]}  蓝 {counts[1]}')
    if message.get('hero_name'):
        parts.append('看 ' + message['hero_name'])
    elif message.get('hero') is not None:
        parts.append(f"英雄 #{message['hero']}")
    if message.get('threshold') is not None:
        parts.append('阈值 ' + score(message['threshold']))
    data['counts'] = '    '.join(parts)
    for rank, item in enumerate(top[1:], 2):
        name = ZONES.get(item.get('zone'), '—')
        data[f'rank{rank}'] = f"{rank}    {name}    {score(item.get('score'))}"
    return data


def _bind(name, result, *args):
    method = getattr(C.WinDLL('user32', use_last_error=True), name)
    method.argtypes, method.restype = args, result
    return method


def fit(text, measure, limit, lines=1):
    """Break long CJK or mixed-script strings without relying on space wrapping."""
    text = ' '.join(str(text).splitlines()).strip()
    rows = []
    while text and lines:
        if measure(text) <= limit:
            rows.append(text)
            break
        tail = '…' if lines == 1 else ''
        lo, hi = 0, len(text)
        while lo < hi:
            mid = (lo + hi + 1) // 2
            if measure(text[:mid] + tail) <= limit:
                lo = mid
            else:
                hi = mid - 1
        rows.append(text[:lo].rstrip() + tail)
        text = text[lo:].lstrip()
        lines -= 1
    return '\n'.join(rows)


class Shortcuts(threading.Thread):
    """Thread-local hotkeys. No game hooks. Disable actions if recovery keys conflict."""
    def __init__(self, screenshot=False):
        super().__init__(daemon=True, name='Operator keys')
        self.screenshot = screenshot
        self.keys = {}
        self.events = queue.SimpleQueue()
        self.ready = threading.Event()
        self.done = threading.Event()

    def run(self):
        user = C.WinDLL('user32')
        actions = {}
        msg = W.MSG()
        try:
            bindings = [(71, 'lock', 'L', 7), (72, 'hide', 'H', 8)]
            if self.screenshot:
                bindings.append((73, 'shot', 'S', 9))
            for key_id, action, letter, fn in bindings:
                choices = ((3, ord(letter), 'Ctrl+Alt+' + letter),
                           (6, 111 + fn, f'Ctrl+Shift+F{fn}'),
                           (3, 111 + fn, f'Ctrl+Alt+F{fn}'))
                for mods, key, label in choices:
                    if user.RegisterHotKey(None, key_id, 0x4000 | mods, key):
                        actions[key_id] = action
                        self.keys[action] = label
                        break
            self.ready.set()
            while not self.done.wait(.04):
                while user.PeekMessageW(C.byref(msg), None, 0x312, 0x312, 1):
                    if msg.wParam in actions:
                        self.events.put(actions[msg.wParam])
        finally:
            for key_id in actions:
                user.UnregisterHotKey(None, key_id)
            self.ready.set()


class MonitorInfo(C.Structure):
    _fields_ = [('size', W.DWORD), ('monitor', W.RECT), ('work', W.RECT), ('flags', W.DWORD)]


class Native:
    """Operate solely on the Tk wrapper window, including on secondary monitors."""
    def __init__(self, root):
        self.hwnd = _bind('GetAncestor', W.HWND, W.HWND, W.UINT)(root.winfo_id(), 2)
        self.get = _bind('GetWindowLongW', W.LONG, W.HWND, C.c_int)
        self.set = _bind('SetWindowLongW', W.LONG, W.HWND, C.c_int, W.LONG)
        self.place = _bind('SetWindowPos', W.BOOL, W.HWND, W.HWND, C.c_int, C.c_int,
                           C.c_int, C.c_int, W.UINT)
        self.monitor = _bind('MonitorFromPoint', W.HANDLE, W.POINT, W.DWORD)
        self.info = _bind('GetMonitorInfoW', W.BOOL, W.HANDLE, C.POINTER(MonitorInfo))
        self.lock(False)

    def exclude(self):
        return self.set_exclusion(True)

    def set_exclusion(self, exclude):
        if exclude and sys.getwindowsversion().build < 19041:
            return False
        affinity = _bind('SetWindowDisplayAffinity', W.BOOL, W.HWND, W.DWORD)
        read = _bind('GetWindowDisplayAffinity', W.BOOL, W.HWND, C.POINTER(W.DWORD))
        expected = 0x11 if exclude else 0
        current = W.DWORD()
        return bool(affinity(self.hwnd, expected) and read(self.hwnd, C.byref(current))
                    and current.value == expected)

    def lock(self, enable):
        # TOOLWINDOW and NOACTIVATE remain set while unlocked for moving the HUD.
        style = self.get(self.hwnd, -20) | 0x80 | 0x08000000 | 0x80000
        style = style | 0x20 if enable else style & ~0x20
        C.set_last_error(0)
        if not self.set(self.hwnd, -20, style) and C.get_last_error():
            raise C.WinError(C.get_last_error())
        self.place(self.hwnd, -1, 0, 0, 0, 0, 0x33)
        return bool(self.get(self.hwnd, -20) & 0x20)

    def move(self, x, y, w, h):
        target = self.monitor(W.POINT(x + w // 2, y + h // 2), 2)
        info = MonitorInfo()
        info.size = C.sizeof(info)
        if self.info(target, C.byref(info)):
            box = info.work
            x = max(box.left, min(box.right - w, x))
            y = max(box.top, min(box.bottom - h, y))
        if not self.place(self.hwnd, -1, x, y, w, h, 0x10):
            raise C.WinError(C.get_last_error())
        return x, y


class Panel:
    """Stable row geometry prevents jumping as a feed warms up or goes stale."""
    def __init__(self, root, scale):
        self.fields = {}
        self.buttons = {}
        self.edge = tk.Frame(root, bg='#3a535a', padx=1, pady=1)
        self.edge.pack(fill='both', expand=True)
        body = tk.Frame(self.edge, bg=DARK)
        body.pack(fill='both', expand=True)
        px = lambda n: round(scale * n)
        self.width, self.height = px(358) + 2, px(242) + 2
        root.geometry(f'{self.width}x{self.height}+{px(22)}+{px(150)}')

        def row(height, bg=DARK):
            line = tk.Frame(body, bg=bg, height=px(height))
            line.pack(fill='x')
            line.pack_propagate(False)
            return line

        def label(frame, key, size, color, bold=False, side='left', inset=12):
            face = font.Font(root, family='Microsoft YaHei UI', size=-px(size),
                             weight='bold' if bold else 'normal')
            field = tk.Label(frame, font=face, bd=0, fg=color, bg=frame['bg'],
                             anchor='w', padx=0, pady=0)
            field.pack(side=side, padx=px(inset))
            self.fields[key] = field, face
            return field

        self.header = row(35, '#1c343d')
        self.handle = label(self.header, 'source', 13, INK, True)
        self.handle.configure(cursor='fleur')
        for key, title in (('close', '退出'), ('hide', '隐藏'), ('lock', '穿透')):
            btn = label(self.header, key, 12, INK, False, 'right', 5)
            btn.configure(text=title, cursor='hand2', padx=px(3), pady=px(4))
            btn.bind('<Enter>', lambda event: event.widget.configure(bg='#345860'))
            btn.bind('<Leave>', lambda event: event.widget.configure(bg='#1c343d'))
            self.buttons[key] = btn
        meta = row(30)
        label(meta, 'match', 12, MUTED)
        label(meta, 'total', 12, MUTED, side='right')
        label(meta, 'clock', 13, INK, True, inset=4)
        focus = row(36)
        label(focus, 'title', 22, MINT, True)
        label(focus, 'risk', 15, INK, True, 'right')
        label(row(25), 'counts', 13, MUTED)
        reason = label(row(51), 'reason', 14, INK)
        reason.configure(justify='left')
        ranking = row(32, '#192f37')
        label(ranking, 'rank2', 13, INK)
        label(ranking, 'rank3', 13, INK, side='right')
        label(row(33), 'keys', 12, MUTED)
        self.limit = px(330)

    def show(self, data):
        color = data['accent']
        self.edge.configure(bg=WARN if color == WARN else '#3a535a')
        self.fields['title'][0].configure(fg=color)
        for key, text in data.items():
            if key not in self.fields:
                continue
            field, face = self.fields[key]
            field.configure(text=fit(text, face.measure, self.limit, 2 if key == 'reason' else 1))


class Window:
    def __init__(self, root, keys, messages, stop):
        self.root, self.keys, self.messages, self.stop = root, keys, messages, stop
        root.withdraw()
        root.title('观战助手 · 本机试用')
        root.overrideredirect(True)
        root.attributes('-topmost', True)
        root.attributes('-alpha', .99)
        self.hidden = self.locked = False
        self.drag = None
        self.last = {}
        self.arrival = time.monotonic()
        self.displayed = None
        scale = min(max(.9, root.winfo_fpixels('1i') / 96), 2.2,
                    (root.winfo_screenheight() - 80) / 244, root.winfo_screenwidth() / 362)
        self.panel = Panel(root, scale)
        self.xy = round(22 * scale), round(150 * scale)
        for widget in (self.panel.header, self.panel.handle):
            widget.bind('<ButtonPress-1>', self.start_drag)
            widget.bind('<B1-Motion>', self.move)
        for key, button in self.panel.buttons.items():
            button.bind('<Button-1>', lambda event, name=key: self.action(name))
        root.protocol('WM_DELETE_WINDOW', self.stop.set)
        root.update_idletasks()
        self.native = Native(root)
        self.paint()

    def start_drag(self, event):
        self.drag = event.x_root - self.xy[0], event.y_root - self.xy[1]

    def move(self, event):
        if self.drag and not self.locked:
            self.xy = self.native.move(event.x_root - self.drag[0], event.y_root - self.drag[1],
                                       self.panel.width, self.panel.height)

    def restore(self):
        self.root.state('normal')
        self.root.update_idletasks()
        self.native = Native(self.root)
        self.xy = self.native.move(*self.xy, self.panel.width, self.panel.height)
        self.native.exclude()
        self.hidden = self.locked = False

    def action(self, name):
        if name == 'close':
            self.stop.set()
        elif name in self.keys.keys:
            if self.hidden:
                self.restore()
            elif name == 'hide':
                self.root.withdraw()
                self.hidden = True
            elif name == 'lock':
                self.locked = self.native.lock(not self.locked)
        self.paint()

    def paint(self):
        data = present(self.last, time.monotonic() - self.arrival)
        shortcuts = self.keys.keys
        if self.locked:
            data['keys'] = f"鼠标已穿透    {shortcuts['lock']} 解锁"
        else:
            data['keys'] = '    '.join([shortcuts.get('lock', '快捷键冲突') + ' 穿透',
                                        shortcuts.get('hide', '快捷键冲突') + ' 隐藏'])
        if data != self.displayed:
            for action in ('lock', 'hide'):
                self.panel.buttons[action].configure(fg=INK if action in shortcuts else '#677b82')
            self.panel.show(data)
            self.displayed = data

    def pump(self):
        if self.stop.is_set():
            self.root.quit()
            return
        if self.keys.keys and not self.keys.is_alive():
            self.keys.keys.clear()
            self.restore()
        while True:
            try:
                self.action(self.keys.events.get_nowait())
            except queue.Empty:
                break
        for _ in range(1024):
            try:
                value = self.messages.get_nowait()
            except queue.Empty:
                break
            if value is None:
                self.stop.set()
                self.root.quit()
                return
            self.last, self.arrival = value, time.monotonic()
        if not self.hidden:
            self.paint()
        self.root.after(70, self.pump)


def run(messages, stop):
    """Run in the main thread. A None record or stop.set() ends the session."""
    try:
        C.WinDLL('user32').SetProcessDpiAwarenessContext(C.c_void_p(-4))
    except AttributeError:
        C.WinDLL('user32').SetProcessDPIAware()
    root = tk.Tk()
    keys = Shortcuts()
    try:
        keys.start()
        keys.ready.wait(1.)
        window = Window(root, keys, messages, stop)
        if not stop.is_set():
            window.restore()
            root.after(0, window.pump)
            root.mainloop()
    finally:
        stop.set()
        keys.done.set()
        keys.join(timeout=.5)
        root.destroy()
