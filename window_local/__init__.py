"""Local-only Deadlock HUD adapter. No desktop fallback, extrapolation or upload.

Use radar() for native frame feedback plus HUD clock and legacy score samples.
stream() and clocks() remain available for callers that only need one signal.
A frame never identifies a match or proves spectator status; the operator must
verify both before interpreting a broadcast. Close the iterator when stopping.
"""
from collections import deque
from contextlib import closing
import time
from locale_ui import tr

from . import grab
from .match_time import read_clock
from .vision import Engine, vm
from .proximity import Proximity


_REASONS = {
    'absent': ('等待 Deadlock 窗口', 'Waiting for the Deadlock window'),
    'minimized': ('请恢复游戏窗口', 'Restore the game window'),
    'size': ('不支持当前窗口尺寸', 'Unsupported window size'),
    'missing': ('请将 ffmpeg.exe 放在程序旁', 'Place ffmpeg.exe next to the app'),
    'lost': ('游戏窗口采集中断，正在重试', 'Window capture lost · retrying'),
    'starting': ('正在连接游戏窗口', 'Connecting to the game window'),
    'stale': ('画面延迟，暂停提示', 'Video delayed · alerts paused'),
    'paused': ('画面或赛时停滞', 'Video or game clock paused'),
    'sync': ('等待连续赛时，请保持正常播放速度', 'Waiting for steady 1× playback'),
    'nomap': ('未识别默认小地图', 'Default minimap not detected'),
}


def _reason(code):
    return tr(*_REASONS.get(code, ('暂停提示', 'Alerts paused')))


class _Clock:
    """Only emit observed second boundaries moving at approximately 1x."""

    def __init__(self):
        self.edges = deque(maxlen=8)
        self.first = None
        self.last = None

    def observe(self, tick, stamp):
        if tick is None:
            self.__init__()
            return 'sync'
        if self.last is None:
            self.last = tick
            self.first = stamp
            return 'sync'
        dt = stamp - self.first
        if tick == self.last:
            if dt <= 1.45:
                return 'hold'
            self.edges.clear()
            return 'paused'
        step = tick - self.last
        self.first, self.last = stamp, tick
        if step != 1 or not 0 < dt <= 1.45:
            self.edges.clear()
            return 'sync'
        # Startup can occur halfway through a second. The next edge anchors
        # a full interval. Reject both single jumps and accumulated speed drift.
        if self.edges:
            delta = stamp - self.edges[0][1] - (tick - self.edges[0][0])
            if dt < .55 or abs(delta) > .6:
                self.edges.clear()
        self.edges.append((tick, stamp))
        return 'ok' if len(self.edges) >= 2 else 'sync'


def _observations():
    """Poll the most recent WGC frame at 5 Hz; publish on second transitions."""
    capture = grab.Capture()
    clock = _Clock()
    last_stamp = previous = serial = None
    last_status = None
    changed = due = heartbeat = 0.
    try:
        while True:
            time.sleep(max(0., due - time.monotonic()))
            now = time.monotonic()
            due = max(due + .2, now + .12)
            try:
                code, frame = capture.poll()
            except OSError:
                capture.stop()
                capture.retry = now + 3.
                code, frame = 'lost', None
            if frame is None or capture.serial != serial:
                clock = _Clock()
                serial = capture.serial
                last_stamp = previous = None
            if frame is not None:
                stamp, minimap, tile = frame
                if stamp == last_stamp:
                    continue
                last_stamp = stamp
                if previous is None or not (minimap == previous).all():
                    changed = stamp
                previous = minimap.copy()
                if stamp - changed > 2.6:
                    clock = _Clock()
                    code = 'paused'
                elif not vm.visible(vm.prep(minimap)):
                    clock = _Clock()
                    code = 'nomap'
                else:
                    tick = read_clock(tile)
                    code = clock.observe(tick, stamp)
                    if code == 'hold':
                        continue
                    if code == 'ok':
                        last_status = code
                        yield code, stamp, tick, minimap
                        continue
            # Report loss immediately, then one heartbeat per second at most.
            if code != last_status or now >= heartbeat:
                last_status, heartbeat = code, now + 1.
                yield code, now, None, None
    finally:
        capture.stop()


def clocks():
    """Yield trusted, advancing visible game seconds, or None while unsynced."""
    with closing(_observations()) as observations:
        for _, _, tick, _ in observations:
            yield tick


def stream():
    """Yield JSON-compatible V7.5 scores in zone order 11,12,13,…,33."""
    engine = Engine()
    with closing(_observations()) as observations:
        for code, stamp, tick, minimap in observations:
            if tick is None:
                engine.reset()
                yield dict(state=code, second=None, scores=[], alert=False,
                           threshold=engine.threshold, counts=[0, 0],
                           reason=_reason(code))
                continue
            result = engine.step(minimap, tick, stamp)
            yield dict(state=result['state'], second=int(tick),
                       scores=result['scores'] if result['state'] == 'ready' else [],
                       alert=bool(result['alert']), threshold=engine.threshold,
                       counts=result['counts'], reason=result['reason'])


class Radar:
    """One independent state per source. Run proximity before any clock/model gates."""

    def __init__(self):
        self.engine = Engine()
        self.proximity = Proximity()
        self.reset()

    def reset(self):
        self.proximity.reset()
        self.previous = self.last_stamp = self.changed = None
        self.clock = _Clock()
        self._reset_score()

    def _reset_score(self):
        self.engine.reset()
        self.verified = None
        self.latest = None

    def unavailable(self, code, image=None):
        return dict(image=image, points=[], contacts=[], second=None, clock=None,
                    sample=False, state=code, reason=_reason(code),
                    scores=[], counts=[0, 0], threshold=self.engine.threshold, alert=False)

    def step(self, stamp, minimap, tile):
        if self.last_stamp is not None and not 0 < stamp - self.last_stamp <= .60:
            self.reset()
        tick = read_clock(tile)
        points = self.engine.detect(minimap, occlusion=self.previous is not None and tick is not None)
        if points is None:
            self.reset()
            return self.unavailable('nomap')
        if self.previous is None or not (minimap == self.previous).all():
            self.changed = stamp
        self.last_stamp = stamp
        self.previous = minimap.copy()
        seek = (self.clock.last is not None and tick is not None and
                tick - self.clock.last not in (0, 1))
        status = self.clock.observe(tick, stamp)
        if status == 'paused' or stamp - self.changed > 1.45:
            self.proximity.reset()
            self._reset_score()
            return self.unavailable('paused', minimap)
        if seek:
            self.proximity.reset()
        contacts = self.proximity.update(points, stamp)
        sample = status == 'ok'
        if sample:
            self.verified = int(tick)
            self.latest = self.engine.step_points(points, self.verified, stamp)
        elif status != 'hold':
            self._reset_score()
        result = self.latest or {}
        state = result.get('state', 'sync')
        reason = result.get('reason', _reason('sync'))
        counts = [sum(side == s for side, _, _ in points) for s in (0, 1)]
        scores = result['scores'] if state == 'ready' else []
        # No held score if either team disappears between two samples.
        if not min(counts) or sum(counts) < 4:
            state, reason, scores = 'unknown', tr('可见标记较少，仅显示地图线索','Few visible markers · minimap only'), []
        return dict(image=minimap, points=points, contacts=contacts, sample=sample,
                    clock=self.verified, second=self.verified, state=state, reason=reason,
                    scores=scores, counts=counts, threshold=self.engine.threshold,
                    alert=bool(sample and scores and result['alert']))


def recorded(samples, realtime=False):
    """Replay a sequence of (relative seconds, BGR map, optional BGR clock) crops."""
    model = Radar()
    start = first = None
    for stamp, minimap, tile in samples:
        if realtime:
            if first is None:
                first, start = stamp, time.monotonic()
            time.sleep(max(0., start + (stamp - first) - time.monotonic()))
        yield model.step(stamp, minimap, tile)


def radar():
    """Only the selected Deadlock window. Raw image must stay out of logs and UDP."""
    capture = grab.Capture()
    model = Radar()
    last_stamp = last_status = serial = None
    due = heartbeat = 0.
    try:
        while True:
            time.sleep(max(0., due - time.monotonic()))
            now = time.monotonic()
            # Poll slightly faster than the 5 Hz producer to avoid missing a boundary.
            due = max(due + .085, now + .055)
            try:
                code, frame = capture.poll()
            except OSError:
                capture.stop()
                capture.retry = now + 3.
                code, frame = 'lost', None
            if frame is None or capture.serial != serial:
                serial = capture.serial
                model.reset()
                last_stamp = None
            if frame is None:
                if code != last_status or now >= heartbeat:
                    last_status, heartbeat = code, now + .8
                    yield model.unavailable(code)
                continue
            stamp, minimap, tile = frame
            if stamp == last_stamp:
                continue
            last_stamp, last_status = stamp, 'ok'
            yield model.step(stamp, minimap, tile)
    finally:
        capture.stop()
