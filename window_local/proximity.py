"""Causal, image-space movement cues. A proximity ring never proves hero damage."""
from collections import deque
import math

from .vision_math import project


# Native map pixels; projection is the same one used by the validated point detector.
LEFT, BOTTOM = project(-3584, -3584)
RIGHT, TOP = project(3584, 3584)
# Opposing team's exit gates on the default observer HUD. Separate from PvP contacts.
GATES = [(0, 150., 42.), (1, 121., 232.)]


def zone(x, y):
    return 11 + int(x >= LEFT) + int(x >= RIGHT) + 10*int(y > TOP) + 10*int(y > BOTTOM)


def _pairs(points):
    for a, x, y in points:
        if a:
            continue
        for b, u, v in points:
            if not b:
                continue
            dist = math.hypot(u - x, v - y)
            if dist <= 58:
                yield (x, y, u, v, dist)


def _near(points, x, y, radius):
    counts = [0, 0]
    for side, u, v in points:
        if math.hypot(u-x, v-y) <= radius:
            counts[side] += 1
    return counts


def _tracked(pair, previous, limit):
    """Match both endpoints independently within a past pair. Identities are unknown."""
    x,y,u,v,_ = pair
    candidate = None
    best = math.inf
    for a,b,c,d,gap in previous:
        d1 = (a-x)**2 + (b-y)**2
        d2 = (c-u)**2 + (d-v)**2
        if max(d1, d2) <= limit**2 and d1+d2 < best:
            best = d1+d2
            candidate = gap
    return candidate


class Proximity:
    def __init__(self):
        self.history = deque(maxlen=9)

    def reset(self):
        self.history.clear()

    def update(self, points, stamp):
        """Only current markers may initiate or maintain a ring. History confirms motion."""
        if self.history and not 0 < stamp-self.history[-1][0] <= .60:
            self.reset()
        pairs = list(_pairs(points))
        candidates = []
        for pair in pairs:
            x,y,u,v,gap = pair
            if gap > 34:
                continue
            recent, closing = False, False
            for t,old,_ in reversed(self.history):
                dt = stamp - t
                if dt > 1.55:
                    break
                prior = _tracked(pair, old, min(23., 5. + 14.*dt))
                if prior is None:
                    continue
                if dt <= .44 and prior <= gap + 9:
                    recent = True
                if dt >= .55 and prior - gap >= max(5., 5.*dt):
                    closing = True
            if not recent:
                continue
            cx,cy = (x+u)*.5, (y+v)*.5
            counts = _near(points, cx, cy, 24.)
            size = sum(counts)
            # Two consecutive observations suffice to show a possible close engagement.
            # A more distant pair must also demonstrate sustained convergence.
            if gap <= 15 or (gap <= 19 and min(counts)>=2):
                kind='contact'
            elif closing:
                kind='approach'
            else:
                continue
            strength = min(.99, .1+.09*min(6,size)+.05*min(counts)+.22*(1.-gap/34)+.06*closing)
            radius = max(16., min(29., 10+gap*.5+min(6,size)))
            candidates.append(dict(kind=kind, u=round(cx,2), v=round(cy,2), r=round(radius,2),
                                   counts=counts, zone=zone(cx,cy), strength=round(strength,3)))
        for side, gx, gy in GATES:
            intruders=[(u,v) for s,u,v in points if s==side and math.hypot(u-gx,v-gy)<=30]
            if len(intruders)<2 or not self.history:
                continue
            last,_,old=self.history[-1]
            if stamp-last>.44 or _near(old,gx,gy,32)[side]<2:
                continue
            x=sum(a for a,_ in intruders)/len(intruders)
            y=sum(b for _,b in intruders)/len(intruders)
            candidates.append(dict(kind='approach',base=True,u=round(x,2),v=round(y,2),r=24.,
                                   counts=_near(points,x,y,30.),zone=zone(x,y),
                                   strength=min(.8,.36+.07*len(intruders))))
        self.history.append((stamp,pairs,points))
        # Keep visually separate fights. Collapse overlapping markers for the same fight.
        out=[]
        candidates.sort(key=lambda a:(a['kind']=='contact',a['strength']),reverse=True)
        for cue in candidates:
            if all(math.hypot(cue['u']-p['u'],cue['v']-p['v'])>max(32.,p['r']+cue['r']-5.)
                   for p in out):
                out.append(cue)
                if len(out)==3:
                    break
        return out
