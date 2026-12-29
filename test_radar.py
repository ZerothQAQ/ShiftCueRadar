import json, threading, unittest
from unittest.mock import patch
import numpy as np
import feed2
from personal.mapview import render,point,frame_xy,box_for_zone,stale_view
import app2


class RadarTest(unittest.TestCase):
    def test_lookup_errors_do_not_imply_no_broadcast(self):
        from broadcast import NotListed
        self.assertIn('等待广播',feed2.failure(NotListed('no_url')))
        self.assertIn('待确认对局',feed2.failure(NotListed('url_only')))
        for exc in (KeyError('private'),IndexError(2)):
            self.assertEqual(feed2.failure(exc),'数据字段异常')

    def test_short_lived_marker_remains_distinguishable(self):
        m=feed2.VisualMemory()
        r=dict(image=True,clock=27,contacts=[dict(u=180,v=111,r=20,kind='contact')])
        self.assertFalse(m.displayed(r,1.)[0].get('recent'))
        r.update(contacts=[])
        self.assertTrue(m.displayed(r,1.2)[0]['recent'])
        self.assertTrue(m.displayed(r,1.6)[0]['recent'])
        self.assertFalse(m.displayed(r,2.))
        m.displayed(dict(r,contacts=[dict(u=111,v=100,r=15)]),2.2)
        self.assertFalse(m.displayed(dict(r,image=None),2.4))
    def test_short_exchange_does_not_wait_for_prediction(self):
        rows=list(feed2.playback(True,threading.Event(),0))
        self.assertFalse(any(r['alert']for r in rows))
        hits=[r for r in rows if r['contacts'] and r['contacts'][0]['kind']=='fight']
        deaths=[r for r in rows if r['contacts']and r['contacts'][0]['kind']=='kill']
        self.assertTrue(0<=hits[0]['t']-1211.25<=.21)
        self.assertEqual(hits[0]['contacts'][0]['zone'],21)
        self.assertEqual(deaths[0]['contacts'][0]['zone'],21)
        self.assertGreater(deaths[0]['t']-hits[0]['t'],2.5)
        self.assertTrue(hits[0]['contacts'][0]['confirmed'])

    def test_trained_model_and_spatial_contact(self):
        rows=list(feed2.playback(False,threading.Event(),0))
        self.assertEqual([r['second']for r in rows if r['alert']],[2145])
        self.assertEqual([r['forecast']['zone']for r in rows if r['alert']],[22])
        self.assertTrue(any(not r['alert']and r['contacts'] for r in rows if r['second']>2145))
        for row in rows:json.dumps(app2.public(app2.annotate(row)),allow_nan=False)

    def test_data_gap(self):
        p=feed2.Structured(156376917)
        with patch.object(p.ranker,'decode',side_effect=ValueError('unknown item')):
            result=[]
            for r in feed2.csv_frames(feed2.DATA/'short.csv'):
                rec=p.rows(r)
                result.extend(s['kind'] for s in rec['contacts'])
                self.assertFalse(rec['top'])
        self.assertIn('hurt',result);self.assertIn('kill',result)

    def test_native_image_private(self):
        blank=np.zeros((292,282,3),np.uint8)
        m=feed2.from_screen(dict(scores=[],alert=False,threshold=.4,reason='waiting',image=blank,contacts=[]))
        self.assertNotIn('image',app2.public(m))
        json.dumps(app2.public(m))
        self.assertTrue('image' not in stale_view(m,1.7))
        self.assertTrue(stale_view(m,1.5)['image'] is blank)

    def test_live_alignment(self):
        g=feed2.SyncBuffer()
        for i in range(61):g.push(dict(t=306+i*.2,contacts=[]),i*.2)
        self.assertIsNone(g.take(12,None)[0])
        row,_=g.take(12,312)
        self.assertEqual(row['t'],312)
        self.assertIsNone(g.take(12.1,312)[0])
        self.assertIsNone(g.take(12.1,330)[0])
        self.assertIsNone(g.take(12.1,311)[0])
        self.assertIsNone(g.take(18.,318)[0])
        g.push(None,18.)
        self.assertIsNone(g.take(18.,312)[0])

    def test_hold_hit_inside_three_second_burst(self):
        g=feed2.SyncBuffer()
        for i in range(51):g.push(dict(t=500+i*.2,contacts=[]),i*.2)
        self.assertEqual(g.take(10.18,synchronized=False)[0]['t'],510.)
        hit=dict(t=510.35,x=8,y=6,radius=1500,strength=.94,confirmed=True,kind='fight')
        for i in range(1,16):
            g.push(dict(t=510+i*.2,contacts=[hit]if i==2 else []),12.9)
        a,_=g.take(13.1,synchronized=False)
        self.assertEqual(a['t'],513.)
        self.assertTrue(a['contacts'][0]['recent'])

    def test_projection(self):
        for i,y in enumerate([6900,0,-6900],1):
            for j,x in enumerate([-6800,0,6800],1):
                a,b,c,d=box_for_zone(i*10+j);u,v=frame_xy(x,y)
                self.assertTrue(a<u<c and b<v<d)
        self.assertLess(point(100,100)[0],point(200,200)[0])

    def test_layout(self):
        for val in [.78,1,1.3,1.6]:
            image=render(dict(state='waiting',detail='默认小地图'),val,0)
            self.assertEqual(image.size,(round(342*val),round(518*val)))
