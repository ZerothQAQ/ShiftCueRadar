"""Small deterministic spectator observations plus optional real replay checks."""
from pathlib import Path
import json
import math
import unittest
from engagement import Tracker,zone


def seat(slot,x,y=0,z=0,hp=1000):
    return dict(slot=slot,team=2 if slot<=6 else 3,hero_id=20+slot,
                hp=hp,cap=1000,xyz=None if x is None else [x,y,z])


def dmg(t=6.,x=2300,y=500,**fields):
    row=dict(kind='damage',t=t,x=x,y=y,z=None,victim=1,attacker=7,amount=50,hero=21,match=1000)
    row.update(fields)
    return row


class Combat(unittest.TestCase):
    def test_first_direct_hit_before_warmup(self):
        rows=[seat(1,2300),seat(7,1800)]
        a=Tracker().update(6,rows,[dmg()])
        self.assertEqual((a[0]['kind'],a[0]['x'],a[0]['y'],a[0]['hero']),('fight',2300,500,21))
        self.assertTrue(a[0]['confirmed'])
        self.assertTrue(json.dumps(a,allow_nan=False))

    def test_two_zones(self):
        rows=[seat(1,-6200),seat(7,-5700),seat(2,7400),seat(8,7700)]
        src=[dmg(x=-6200),dmg(x=7400,victim=2,attacker=8,hero=22)]
        a=Tracker().update(6,rows,src)
        self.assertEqual({m['zone'] for m in a},{21,23})
        self.assertTrue(all(m['kind']=='fight' for m in a))

    def test_heartbeat_hold_and_fade(self):
        tr=Tracker()
        tr.update(6,[],[dmg()])
        self.assertEqual(tr.update(6.4,[])[0]['kind'],'fight')
        self.assertFalse(tr.update(8.,[]))

    def test_invalid_hits(self):
        rows=[seat(1,2300),seat(2,-1700)]
        for ev in [dmg(6.01),dmg(2),dmg(amount=0),dmg(attacker=2),dmg(victim=7),dmg(attacker=1)]:
            self.assertFalse(Tracker().update(6,rows,[ev]))

    def test_kill_and_inferred_death(self):
        tr=Tracker()
        tr.update(4,[seat(1,500,30,80)])
        dead=[seat(1,None,hp=None)]
        a=tr.update(5,dead)
        self.assertEqual((a[0]['kind'],a[0]['x'],a[0]['y']),('kill',500,30))
        self.assertFalse(a[0]['confirmed'])
        b=tr.update(5.2,dead,[dmg(t=5.1,x=None,y=None,kind='kill',amount=0)])
        self.assertEqual((b[0]['kind'],b[0]['x']),('kill',500))
        self.assertTrue(b[0]['confirmed'])
        self.assertFalse(tr.update(8.3,dead))

    def test_no_future_or_cross_match(self):
        for t,hero in [(1,21),(20,21),(6.1,96)]:
            tr=Tracker()
            tr.update(6,[seat(1,800)],[dmg()])
            dead=seat(1,None,hp=None)
            dead['hero_id']=hero
            self.assertFalse(tr.update(t,[dead]))

    def test_immediate_hp_loss(self):
        tr=Tracker()
        tr.update(75,[seat(1,3000),seat(7,4100)])
        m=tr.update(75.2,[seat(1,3000,hp=875),seat(7,4100)])
        self.assertEqual(m[0]['kind'],'hurt')
        self.assertEqual(m[0]['counts'],[1,1])
        self.assertFalse(m[0]['confirmed'])
        self.assertEqual(m[0]['zone'],22)

    def test_height_neutral_and_cap_loss(self):
        for z,d,cap in [(2200,400,1000),(0,5000,1000),(0,1650,900)]:
            tr=Tracker()
            tr.update(2,[seat(1,0),seat(7,d,z=z)])
            hurt=seat(1,0,hp=900)
            hurt['cap']=cap
            self.assertFalse(tr.update(3,[hurt,seat(7,d,z=z)]))

    def test_approach(self):
        tr=Tracker()
        tr.update(4,[seat(1,-1500),seat(7,1500)])
        a=tr.update(5,[seat(1,-960),seat(7,960)])
        self.assertEqual(a[0]['kind'],'approach')
        b=tr.update(6,[seat(1,-390),seat(7,390)])
        self.assertEqual(b[0]['kind'],'contact')
        self.assertFalse(b[0]['confirmed'])

    def test_invalid_missing(self):
        tr=Tracker()
        tr.update(4,[seat(1,300)])
        self.assertFalse(tr.update(4.2,[]))
        self.assertFalse(tr.update(4.3,[seat(1,None,hp=None)]))

    def test_zone_edges(self):
        self.assertEqual([zone(x,y)for x,y in [(-5000,5000),(-3584,3584),(5000,-5000)]],
                         [11,12,33])

    def test_real_clip(self):
        clip=Path(__file__).parent/'testing/replay.npz'
        if not clip.exists():
            self.skipTest('private clip not available')
        import numpy as np
        tr=Tracker()
        statuses=[]
        with np.load(clip,allow_pickle=False) as z:
            for tick,frame in zip(z['time'],z['frames']):
                rows=[]
                for i,f in enumerate(frame):
                    p=f[:3].tolist() if math.isfinite(f[0]) else None
                    rows.append(dict(slot=i+1,hero_id=int(z['heroes'][i]),team=2+i//6,xyz=p,
                                     hp=int(f[3])if p else None,cap=int(f[4])if p else None))
                markers=tr.update(tick.item(),rows)
                json.dumps(markers,allow_nan=False)
                statuses.extend((tick.item(),m['kind'],m['zone'])for m in markers)
        self.assertTrue(any(t<=2154 and k=='hurt' and z==22 for t,k,z in statuses))


if __name__=='__main__':unittest.main()
