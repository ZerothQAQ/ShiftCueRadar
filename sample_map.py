"""Portable 24-second minimap exercise. All terrain and trajectories are synthetic."""
import math
import time

import numpy as np
from PIL import Image, ImageDraw

from feed2 import VisualMemory, from_screen
from window_local.proximity import Proximity


_SIZE = (282, 292)
_SCALE = 3
_TEAMS = ('#ffa458', '#81adff')
_LANES = (54, 135, 216)


def _xy(*coords):
    return tuple(round(c * _SCALE) for c in coords)


def _terrain():
    tile = Image.new('RGB', _xy(*_SIZE), '#0b141e')
    draw = ImageDraw.Draw(tile)
    for i in range(10, 270, 15):
        draw.line(_xy(i, 0, i, 264), '#14222e')
        draw.line(_xy(3, i, 267, i), '#14222e')

    # The jungle paths and bases are mirrored about the lane axis.
    for s in (-1, 1):
        for t in (-1, 1):
            def pos(x, y):
                return _xy(135+s*x, 132+t*y)

            draw.polygon([pos(x, y) for x, y in
                          [(13, 7), (35, 7), (41, 22), (68, 28), (67, 61),
                           (47, 72), (23, 65), (12, 39)]], '#193336', '#2a4545')
            for x, y in ((25, 22), (54, 45), (37, 57), (101, 23)):
                for dx, dy in ((-4, 3), (4, 3), (0, -4)):
                    px, py = pos(x+dx, y+dy)
                    r = 4*_SCALE
                    draw.ellipse((px-r, py-r, px+r, py+r), '#24504b', '#38615b')
            for road in ([(0, 22), (34, 42), (81, 4)], [(0, 64), (25, 46), (81, 52)]):
                draw.line([pos(*p) for p in road], '#30454c', 4*_SCALE)

    for x in _LANES:
        road = [_xy(135, 26), _xy(x, 63), _xy(x, 201), _xy(135, 238)]
        for width, ink in ((17, '#0a1520'), (14, '#455966'), (12, '#283946')):
            draw.line(road, ink, width*_SCALE, joint='curve')
        for y in range(71, 199, 12):
            draw.line(_xy(x, y, x, y+4), '#536974', _SCALE)
        for y, ink in zip((205, 59), _TEAMS):
            draw.rectangle(_xy(x-4, y-4, x+4, y+4), '#141f2b', ink, _SCALE)
    for y, ink in zip((238, 26), _TEAMS):
        draw.ellipse(_xy(121, y-14, 149, y+14), '#0e1a25', ink, _SCALE)
        draw.polygon([_xy(135+dx, y+dy) for dx, dy in
                      ((0, -8), (8, 0), (0, 8), (-8, 0))], ink)
    return tile


def _points(seconds):
    # Each lane closes at a different time, with overlapping exchanges.
    points = []
    for x, start in zip(_LANES, (11, 6, 1)):
        phase = min(1., max(0., (seconds-start)/4.), max(0., (start+12-seconds)/4.))
        gap = 56 - 49*phase
        center = 132 + 6*math.sin(.5*seconds + start)
        for team in (0, 1):
            for wing in (-1, 1):
                u = x + wing*7.5 + 2*math.sin(seconds + team)
                v = center + (1-2*team)*(gap+wing)
                points.append((team, u, v))
    return points


def _frame(tile, points):
    image = tile.copy()
    draw = ImageDraw.Draw(image)
    for team, x, y in points:
        draw.ellipse(_xy(x-6, y-6, x+6, y+6), '#07121a', _TEAMS[team], 2*_SCALE)
        sign = 1-2*team
        draw.polygon([_xy(x-3, y+2*sign), _xy(x, y-3*sign), _xy(x+3, y+2*sign)],
                     _TEAMS[team])
    rgb = image.resize(_SIZE, Image.Resampling.LANCZOS)
    return np.asarray(rgb)[:, :, ::-1].copy()


def example(realtime=True):
    """Run the live proximity detector on scripted positions at 5 Hz."""
    detector, memory = Proximity(), VisualMemory()
    tile = _terrain()
    start = time.monotonic()
    for index in range(120):
        stamp = index/5
        points = _points(stamp)
        sample = dict(image=_frame(tile, points), second=int(stamp), clock=int(stamp),
                      contacts=detector.update(points, stamp), alert=False, threshold=None)
        message = from_screen(sample, memory, stamp)
        message.update(source='screen_demo', model='synthetic-proximity', match=None)
        if realtime:
            time.sleep(max(0., start+stamp-time.monotonic()))
        yield message
