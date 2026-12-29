"""Live spectator evidence in game time and world units.

No dependency on model scores, match phase, cooldowns or screen geometry.
Only a direct damage/kill message sets confirmed. Health loss and motion are
localized clues; they do not establish the damage source or future outcome.
"""
from math import hypot, isfinite


def zone(x, y):
    return 10 * (1 + (y < 3584) + (y < -3584)) + 1 + (x >= -3584) + (x >= 3584)


def _num(v):
    return isinstance(v, (float, int)) and isfinite(v)


def _xyz(row):
    p = row.get('xyz')
    if p is None or len(p) != 3 or not all(_num(x) and abs(x) < 40000 for x in p):
        return None
    return tuple(map(float, p))


def _dist(a, b):
    return hypot(a[0]-b[0], a[1]-b[1], 1.6*(a[2]-b[2]))


def _mid(a, b):
    return tuple((u+v)*.5 for u,v in zip(a,b))


def _counts(p, live, radius):
    n = [0, 0]
    for row, xyz in live.values():
        if _dist(p,xyz) <= radius:
            n[int(row['team'])-2] += 1
    return n


# Retain very short hits long enough to notice at a 5 Hz refresh. Explicit
# events and health changes hold longer than motion-only advisory rings.
_HOLD = dict(kill=3.0, fight=1.8, hurt=1.25, contact=.5, approach=.35)
_ORDER = dict(kill=5, fight=4, hurt=3, contact=2, approach=1)


def _mark(kind, p, stamp, counts, level, hero, reason, confirmed=False):
    return dict(kind=kind, x=float(p[0]), y=float(p[1]), zone=zone(*p[:2]),
                radius=min(2400, 1050+155*sum(counts)), counts=counts,
                strength=float(min(1.,level)), hero=int(hero) if hero else None,
                cause=reason, confirmed=confirmed, t=float(stamp))


class Tracker:
    """State belongs to one match. Feed all 12 seat records at 1 or 5 Hz."""
    def __init__(self):
        self.reset()

    def reset(self):
        self.last = None
        self.ids = {}
        self.live = {}
        self.motion = []
        self.sites = []
        self.recent = {}
        self.dead = set()

    def _events(self, now, seen, live, events):
        for e in events:
            key = e.get('kind')
            if key not in ('damage','kill'):
                continue
            kind = 'kill' if key == 'kill' else 'fight'
            t = e.get('t')
            if not _num(t) or not 0 <= now-t < _HOLD[kind]:
                continue
            a,b = e.get('attacker'),e.get('victim')
            if b not in range(1,13) or a == b:
                continue
            if a in seen and b in seen and seen[a]['team'] == seen[b]['team']:
                continue
            if key == 'damage' and (not _num(e.get('amount')) or e['amount'] <= 0):
                continue
            anchor = live.get(b) or self.live.get(b)
            if not anchor and b in self.recent:
                anchor = self.recent[b][1]
            x,y,z = (e.get(k) for k in ('x','y','z'))
            if not (_num(x) and _num(y) and abs(x)<40000 and abs(y)<40000):
                if not anchor:
                    continue
                x,y,z = anchor[1]
            if not _num(z):
                z = anchor[1][2] if anchor else 0.
            p = (x,y,z)
            hero = e.get('hero') or seen.get(b,{}).get('hero_id')
            counts = _counts(p,live,2350)
            strength = 1. if key == 'kill' else .89+.014*sum(counts)
            yield _mark(kind,p,t,counts,strength,hero,'pvp_'+key,True)

    def _evidence(self, now, seen, live):
        # Infer a death only for a present slot that transitioned from live,
        # never for an omitted seat or an isolated missing coordinate.
        for slot,r in seen.items():
            last = self.live.get(slot)
            if slot in live or not last or slot in self.dead:
                continue
            hp = r.get('hp')
            if r.get('alive') == 0 or hp == 0 or (hp is None and r.get('xyz') is None):
                self.dead.add(slot)
                p = last[1]
                yield _mark('kill',p,now,_counts(p,live,2350),.94,
                            r.get('hero_id'),'lost_alive_seat')
        # Do not bridge health drops over disconnects or long blind periods.
        if self.last is not None and now-self.last <= 1.35:
            for slot,(row,p) in live.items():
                prior = self.live.get(slot)
                if not prior:
                    continue
                old,oldp = prior
                hp,cap = row.get('hp'),row.get('cap')
                if not (_num(hp) and _num(cap) and cap>0 and _num(old.get('hp'))):
                    continue
                drop = old['hp'] - hp
                # A cap reduction or an item sale can lower absolute health.
                if _num(old.get('cap')):
                    drop -= max(0,old['cap']-cap)
                if drop < max(8,.012*cap):
                    continue
                enemies = [q for r,q in live.values() if r['team'] != row['team']]
                d = min((_dist(p,q) for q in enemies),default=50000)
                if d>2500 or (d>1850 and drop<.045*cap):
                    continue
                yield _mark('hurt',p,now,_counts(p,live,2300),
                         .66+min(.18,drop/cap)+(.04 if hp/cap<.40 else 0.),
                         row.get('hero_id'),'hp_drop_near_enemy')

    def _nearby(self, now, live):
        # The 0.4–1.2s motion baseline works both at 1 and 5 samples per second.
        base = next(((stamp,old) for stamp,old in self.motion if .38<=now-stamp<=1.2),None)
        sides = [[(i,r,p) for i,(r,p) in live.items() if r['team']==team] for team in (2,3)]
        for i,ra,a in sides[0]:
            for j,rb,b in sides[1]:
                gap = _dist(a,b)
                if gap > 3200 or abs(a[2]-b[2])>950:
                    continue
                p = _mid(a,b)
                counts = _counts(p,live,2200)
                duo = min(counts)>=2
                close = gap <= (1480 if duo else 850)
                hero = ra if (ra.get('hp') or 0)/(ra.get('cap') or 1) <= (rb.get('hp') or 0)/(rb.get('cap') or 1) else rb
                if close:
                    score = .38 + .025*min(8,sum(counts))+.06*(1-gap/1480)
                    yield _mark('contact',p,now,counts,score,hero.get('hero_id'),'close_enemies')
                elif base and i in base[1] and j in base[1]:
                    stamp,old = base
                    past = _dist(old[i],old[j])
                    speed = (past-gap)/(now-stamp)
                    if speed<330 or speed>1700 or (gap-800)>speed*3.2:
                        continue
                    if not duo and gap>2100:
                        continue
                    # Project the midpoint by less than a second; fast hooks
                    # and vertical transitions must not shift it across lanes.
                    earlier = _mid(old[i],old[j])
                    rate = min(.75/(now-stamp), 510/max(1.,_dist(p,earlier)))
                    aim = tuple(v+(v-u)*rate for u,v in zip(earlier,p))
                    score = .22+.012*min(8,sum(counts))+.04*min(1.,speed/1000)
                    yield _mark('approach',aim,now,counts,score,hero.get('hero_id'),'closing_pair')

    def update(self, second, seats, events=()):
        now = float(second)
        if not isfinite(now):
            self.reset()
            return []
        seen = {int(r['slot']):r for r in seats if r.get('slot') in range(1,13)
                and r.get('team') in (2,3)}
        ids = {i:(r.get('hero_id'),r.get('team')) for i,r in seen.items()}
        if (self.last is not None and (now < self.last or now-self.last>4)) or any(
                i in self.ids and pair != self.ids[i] for i,pair in ids.items()):
            self.reset()
        self.ids.update(ids)
        live = {}
        for i,r in seen.items():
            p = _xyz(r)
            if p is not None and r.get('alive') != 0 and (r.get('hp') is None or r['hp']>0):
                live[i] = (r,p)
                self.dead.discard(i)
        self.recent = {i:v for i,v in self.recent.items() if now-v[0]<=2.5}
        self.motion = [v for v in self.motion if now-v[0]<=1.2]
        marks = [m for m in self.sites if now-m['t']<_HOLD[m['kind']]]
        marks.extend(self._events(now,seen,live,events))
        marks.extend(self._evidence(now,seen,live))
        marks.extend(self._nearby(now,live))
        # Keep distinct simultaneous fights, without covering a cluster with
        # one ring per damage tick. New observations supersede stale ones.
        marks.sort(key=lambda m:(_ORDER[m['kind']],m['confirmed'],m['t'],m['strength']),reverse=True)
        self.sites=[]
        for m in marks:
            if any(hypot(m['x']-q['x'],m['y']-q['y'])<max(m['radius'],q['radius'])
                   for q in self.sites):
                continue
            self.sites.append(m)
            if len(self.sites)==4:
                break
        self.live=live
        for i,v in live.items():
            self.recent[i]=(now,v)
        if self.last != now:
            self.motion.append((now,{i:r[1] for i,r in live.items()}))
        self.last=now
        return [dict(m,counts=list(m['counts'])) for m in self.sites]
