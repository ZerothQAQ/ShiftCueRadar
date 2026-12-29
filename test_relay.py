import copy
import itertools
import json
import socket
import threading
import unittest
import numpy as np
from forecast import Director, Ranker, baseline, snapshot, temporal, zones, ZONES
from relay import Timing, Writer, playback, sample_second, scripted_frames, ticks


def simulated():
    return list(ticks(scripted_frames(),Ranker()))


class Protocol(unittest.TestCase):
    def test_grid(self):
        np.testing.assert_equal(zones(np.array([-3585,-3584,3584]),np.array([3584,-3583,-3585])),
                                 [11,22,33])

    def test_time_cutoff(self):
        self.assertEqual(sample_second(314.6001),315)
        self.assertEqual(sample_second(314.79999),315)
        self.assertIsNone(sample_second(314.8))
        self.assertIsNone(sample_second(315.0))

    def test_identity_and_staleness(self):
        values=list(itertools.islice(scripted_frames(),5))
        first=values[3]
        self.assertIsNone(next(ticks([first[:8]],Ranker())))
        for field,replacement in [('hero_id',2), ('team',3),('x',float('inf')),('max_hp',0),('slot',3)]:
            damaged=copy.deepcopy(first)
            damaged[0][field]=replacement
            self.assertIsNone(next(ticks([damaged],Ranker())))
        with self.assertRaises(ValueError):
            list(ticks(values,Ranker(),123))
        first[0].update(alive=0,hp=0)
        self.assertTrue(np.isnan(next(ticks([first],Ranker()))[3][0,:3]).all())

    def test_prefix_equivalence(self):
        samples=simulated()
        history=np.stack([r[3] for r in samples])
        matrix=temporal(snapshot(history),np.asarray([r[1] for r in samples]))
        records=list(playback(samples,Ranker(),'demo',threading.Event()))
        self.assertEqual([r['state']for r in records[:6]],['warming']*6)
        for x,r in zip(matrix,records[6:],strict=True):
            top=r['top']
            self.assertEqual(len(top),3)
            np.testing.assert_allclose([p['score']for p in top], sorted(baseline(x),reverse=True)[:3],atol=1e-6)
        stamps=[r['second']for r in records if r['alert']]
        self.assertGreater(len(stamps),0)
        self.assertTrue(all(t>=15 for t in np.diff(stamps)))
        before=list(playback(samples[:20],Ranker(),'demo',threading.Event()))
        self.assertEqual(before,records[:20])

    def test_interrupt(self):
        samples=simulated()
        out=list(playback(samples[:10]+[None]+samples[11:13],Ranker(),'replay',threading.Event()))
        self.assertEqual(out[10]['state'],'stale')
        self.assertFalse(out[-1]['alert'])
        self.assertEqual(out[-1]['state'],'warming')
        self.assertFalse(out[-1]['top'])

    def test_synced_no_future_no_repeats(self):
        g=Timing(True)
        data=simulated()
        for value in data[:15]:
            g.push(value,1)
        self.assertIsNone(g.take(1)[0])
        g.clock(data[6][1],1.1)
        self.assertEqual(g.take(1.2)[0][1],data[6][1])
        self.assertIsNone(g.take(1.3)[0])
        g.clock(data[3][1],1.4)
        self.assertIsNone(g.take(1.4)[0])
        g.clock(data[16][1],1.5)
        self.assertEqual(g.take(1.5)[1],'delay')
        g.clock(None,1.6)
        self.assertEqual(g.take(1.6)[1],'clock')
        g.clock(data[8][1],1.8)
        self.assertIsNone(g.take(3.5)[0])
        self.assertIsNone(g.take(10)[0])

    def test_startup_burst(self):
        g=Timing(False)
        data=simulated()
        for i,x in enumerate(data[:25]):
            g.push(x,i/20.)
        self.assertIsNone(g.take(2)[0])
        g.push(data[25],7)
        self.assertEqual(g.take(7.3)[1],'buffer')
        for i,x in enumerate(data[26:42]):
            g.push(x,8+i)
        self.assertEqual(g.take(23.4)[0][1],data[41][1])
        self.assertIsNone(g.take(23.6)[0])

    def test_loopback(self):
        import contextlib,io
        with socket.socket(socket.AF_INET,socket.SOCK_DGRAM)as listener:
            listener.bind(('127.0.0.1',0))
            listener.settimeout(2)
            writer=Writer(listener.getsockname()[1])
            try:
                with contextlib.redirect_stdout(io.StringIO()):
                    writer.emit({'alert':True,'zone':22})
                payload,addr=listener.recvfrom(2048)
                self.assertEqual(addr[0],'127.0.0.1')
                self.assertEqual(json.loads(payload),dict(alert=True,zone=22))
            finally:
                writer.close()


if __name__=='__main__':
    unittest.main()
