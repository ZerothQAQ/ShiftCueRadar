"""Causal features shared by research, replay and online inference. Times in game seconds."""
from collections import deque
import json
import numpy as np

ZONES = (11, 12, 13, 21, 22, 23, 31, 32, 33)
HISTORY = 7
COOLDOWN = 15
# Input per seat: xyz, hp, cap, ultimate learned, W/S/V tier sums, 4 skill levels
WIDTH = 13


def zones(x, y):
    return ((1 + (y < 3584).astype(int) + (y < -3584).astype(int)) * 10
            + 1 + (x >= -3584).astype(int) + (x >= 3584).astype(int))


def snapshot(frames):
    """Pool enemy pairs and living heroes. Never replace missing XYZ by spawn coordinates."""
    n = len(frames)
    pos = frames[:, :, :3]
    live = np.isfinite(pos).all(2) & (frames[:, :, 3] > 0)
    pos = np.where(live[:, :, None], pos, 0.)
    seat_zone = zones(*pos.transpose(2, 0, 1)[:2])
    local = (seat_zone[:, :, None] == ZONES) & live[:, :, None]
    a = pos[:, :6, None]
    b = pos[:, None, 6:]
    mid = ((a + b) * .5).reshape(n, 36, 3)
    delta = (a - b).reshape(n, 36, 3)
    both = (live[:, :6, None] & live[:, None, 6:]).reshape(n, 36)
    dz = abs(delta[:, :, 2])
    xy2 = np.square(delta[:, :, :2]).sum(2)
    dist = np.sqrt(xy2 + (1.65 * dz) ** 2)
    code = zones(mid[:, :, 0], mid[:, :, 1])
    # Hard zone for a fight's center. Counts include pairs straddling a cell boundary.
    where = (code[:, :, None] == ZONES) & both[:, :, None]
    pool = np.where(where, dist[:, :, None], 30000.)
    closest = pool.argmin(1)
    near = np.take_along_axis(pool, closest[:, None], 1)[:, 0]
    center = mid[np.arange(n)[:, None], closest]
    off = pos[:, :, None, :] - center[:, None]
    off[:, :, :, 2] *= 1.65
    distance = np.sqrt(np.square(off).sum(3))
    present = live[:, :, None] & (near[:, None] < 5500)
    close = (distance < 2400) & present
    wide = (distance < 4400) & present
    feats = []
    for mask in (local, close, wide):
        x, y = mask[:, :6].sum(1), mask[:, 6:].sum(1)
        feats += [np.minimum(x, y), x+y, abs(x-y)]
    feats += [np.minimum(near, 5500),
              np.where(near < 5500, np.take_along_axis(dz, closest, 1), 2000),
              (pool < 1100).sum(1), (pool < 2400).sum(1), (pool < 4000).sum(1),
              ((pool < 2400) & (dz[:, :, None] < 220)).sum(1)]
    hp, cap, ult = (frames[:, :, i] for i in (3,4,5))
    frac = np.clip(hp / np.maximum(1, cap), 0, 1)
    skills = frames[:, :, 9:13]
    values = [frac, frac < .45, frac > .80, hp / 1000, cap / 1000,
              ult == 1, np.isnan(ult), *frames[:, :, 6:9].transpose(2,0,1),
              np.nan_to_num(skills, nan=0.).sum(2), skills[:, :, 3] >= 2]
    for v in values:
        weighted = np.where(close, np.nan_to_num(v)[:, :, None], 0.)
        x, y = weighted[:, :6].sum(1), weighted[:, 6:].sum(1)
        feats += [x+y, abs(x-y)]
    return np.stack(feats, 2).astype('f')


def temporal(history, seconds):
    """Index t sees only samples at t-0.2 or older, with deltas at two time scales."""
    now = history[6:]
    phase = np.broadcast_to(np.asarray(seconds[6:])[:, None, None]/1800., now.shape[:2]+(1,))
    return np.concatenate((now, now-history[4:-2], now-history[:-6], phase), 2).astype('f')


def baseline(x):
    # Model-free ranking. Favor arriving reinforcements over a stationary crowd.
    close, total, nearby = x[...,3], x[...,4], x[...,6]
    entering = x[...,42]   # delta in the smaller team's nearby count over two seconds
    lost_distance = -x[...,48]
    hurt = x[...,17]
    strength = (.045*np.minimum(4,close) + .03*total + .035*np.minimum(4,nearby)
                + .08*np.clip(entering,0,2) + .04*np.clip(lost_distance/1000,0,2)
                + .015*np.minimum(x[...,14],6) - .03*hurt - .000065*x[...,9])
    return np.clip(strength, 0, 1)


class Ranker:
    def __init__(self, path=None):
        self.items, self.skills = {}, {}
        self.trees = None
        self.threshold = .74
        self.name = 'rules'
        if path is not None:
            with np.load(path, allow_pickle=False) as z:
                self.trees = z['nodes']
                self.bias = float(z['bias'])
                self.depth = int(z['depth'])
                self.threshold = float(z['threshold'])
                self.items = {int(i):(int(s),int(t)) for i,s,t in z['items']}
                self.skills = {(int(h),int(i)):int(s) for h,i,s in z['skills']}
                self.name = 'temporal-1'
                if z['version'].item() != self.name or self.depth not in range(1, 16):
                    raise ValueError('incompatible model')

    def predict(self, x):
        if self.trees is None:
            return baseline(x)
        # Flat numeric tree data, never unpickle objects.
        rows = np.arange(len(x))[:, None]
        trees = np.arange(len(self.trees))
        idx = np.zeros((len(x), len(trees)), dtype=int)
        for _ in range(self.depth):
            node = self.trees[trees, idx]
            left = x[rows, node[:, :, 0].astype(int)] <= node[:, :, 1]
            idx = np.where(left, node[:, :, 2], node[:, :, 3]).astype(int)
        return 1/(1+np.exp(-self.bias-self.trees[trees, idx, 4].sum(1)))

    def decode(self, rows):
        if len(rows) != 12:
            raise ValueError('incomplete roster')
        rows = sorted(rows, key=lambda r: int(r['slot']))
        heroes = tuple(int(r['hero_id']) for r in rows)
        if (len(set(heroes)) != 12 or min(heroes) <= 0 or
                [int(r['slot']) for r in rows] != list(range(1,13)) or
                [int(r['team']) for r in rows] != [2]*6+[3]*6 or
                len({(int(r['match_id']),float(r['t'])) for r in rows}) != 1):
            raise ValueError('inconsistent roster')
        f = np.full((12,WIDTH), np.nan, 'f')
        unknown = 0
        for j,r in enumerate(rows):
            if int(r['alive']) == 0:
                continue
            if int(r['alive']) != 1:
                raise ValueError('unknown life state')
            f[j,:5] = [float(r[k]) for k in ('x','y','z','hp','max_hp')]
            if (not np.isfinite(f[j,:5]).all() or min(f[j,3:5]) <= 0 or
                    np.max(np.abs(f[j,:3])) > 40000):
                raise ValueError('invalid seat')
            if str(r.get('ult_trained')).lower() in ('0','1','true','false'):
                f[j,5] = int(str(r['ult_trained']).lower() in ('1','true'))
            if self.trees is None:
                continue
            bag = r.get('items')
            if bag:
                tiers = [0,0,0]
                for i in json.loads(bag):
                    if i not in self.items:
                        unknown += 1
                        break
                    slot, tier = self.items[i]
                    tiers[slot] += tier
                else:
                    f[j,6:9] = tiers
            else:
                unknown += 1
            for i,_,level,_ in json.loads(r.get('skills') or '[]'):
                slot = self.skills.get((heroes[j],i))
                if slot and 0 <= level <= 3:
                    f[j,8+slot] = level
            unknown += int(not np.isfinite(f[j,9:]).all())
        return heroes, f, unknown


def suggest(f, heroes, z, old):
    x,y,h,hp,cap,ult = f.T[:6]
    ids = np.flatnonzero((zones(x,y) == z) & np.isfinite(x))
    counts = [int((ids < 6).sum()), int((ids >= 6).sum())]
    d = f[:6, None, :3] - f[None, 6:, :3]
    d[:,:,2] *= 1.65
    together = zones((x[:6,None]+x[None,6:])*.5,(y[:6,None]+y[None,6:])*.5)==z
    dist = np.where(together, np.linalg.norm(d,axis=2), np.nan)
    reasons,hero = [],None
    if np.isfinite(dist).any():
        i,j = np.unravel_index(np.nanargmin(dist),dist.shape)
        j += 6
        if dist[i,j-6] < 4500:
            hero = int(heroes[i if hp[i]/cap[i] <= hp[j]/cap[j] else j])
            reasons.append('敌距 %d · 高差 %d' % (np.hypot(x[i]-x[j],y[i]-y[j]),abs(h[i]-h[j])))
            before = old[i,:3] - old[j,:3]
            before[2] *= 1.65
            closing = np.linalg.norm(before) - dist[i,j-6]
            if closing > 500:
                reasons.append('两秒接近 %d'%closing)
    if len(ids):
        low = int((hp[ids]/cap[ids] < .45).sum())
        if low:
            reasons.append('%d 人低血量'%low)
        reasons.append('%d 人已学大招'%int((ult[ids]==1).sum()))
    return dict(zone=z, counts=counts, hero=hero, reasons=reasons)


class Director:
    def __init__(self, model):
        self.model = model
        self.total = 0
        self.last_alert = -100
        self.reset()

    def reset(self):
        self.features, self.frames = deque(maxlen=HISTORY), deque(maxlen=HISTORY)
        self.second, self.heroes = None, None

    def step(self, second, heroes, frame, issue=True):
        if self.heroes != heroes or self.second != second-1:
            self.reset()
        self.second, self.heroes = second, heroes
        self.features.append(snapshot(frame[None])[0])
        self.frames.append(frame)
        result = dict(second=second, model=self.model.name, threshold=self.model.threshold,
                      top=[], hero=None, alert=False, total=self.total, state='warming')
        if len(self.frames) < HISTORY or second < 300:
            result['remaining'] = max(HISTORY-len(self.frames), 300-second)
            return result
        x = temporal(np.stack(self.features), np.arange(second-6, second+1))[0]
        scores = self.model.predict(x)
        top = []
        for idx in np.argsort(-scores,kind='stable')[:3]:
            info = suggest(frame, heroes, ZONES[idx], self.frames[-3])
            top.append(dict(info,score=float(scores[idx])))
        alert = bool(issue and scores.max() >= self.model.threshold and second-self.last_alert >= COOLDOWN)
        if alert:
            self.last_alert = second
            self.total += 1
        result.update(top=top, hero=top[0]['hero'], state='ready', alert=alert, total=self.total)
        return result
