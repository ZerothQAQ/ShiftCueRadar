"""Synthetic timing checks. No screen capture or network calls."""
from contextlib import closing
import json
import unittest
from unittest.mock import patch

import numpy as np

from . import Proximity, Radar, recorded, radar, vm, grab
from .proximity import zone
from .test_adapter import FakeCapture, _tile


def markers(distance=12., center=(134.,142.)):
    x,y = center
    return [[0,x-distance/2,y],[1,x+distance/2,y]]


def frame(i):
    m = np.zeros((292,282,3),np.uint8)
    m[15:42,120:172,0]=255
    m[220:250,110:132]=(0,128,255)
    m[77,111,1]=i
    return m


class SignalTests(unittest.TestCase):
    def test_grid(self):
        for row,y in enumerate([6000,0,-6000]):
            for col,x in enumerate([-6000,0,6000]):
                self.assertEqual(zone(*vm.project(x,y)),11+10*row+col)

    def test_immediate_on_second_observation_and_simultaneous(self):
        points = markers(11,(95,61))+markers(12,(182,155))
        s = Proximity()
        self.assertEqual(s.update(points,0),[])
        hot = s.update(points,.2)
        self.assertEqual(len(hot),2)
        self.assertEqual({p['zone'] for p in hot},{12,23})
        self.assertTrue(all(p['kind']=='contact' and p['counts']==[1,1] for p in hot))
        self.assertEqual(s.update([], .4),[])
        self.assertEqual(s.update(points,1.6),[])

    def test_motion_vs_standing(self):
        p=Proximity()
        for i in range(12):
            self.assertEqual(p.update(markers(28),.2*i),[])
        p.reset()
        for i in range(5):
            hints=p.update(markers(36-i*3),.2*i)
        self.assertEqual(hints[0]['kind'],'approach')
        p.reset()
        for i in range(6):
            self.assertFalse(p.update(markers(18+i*3),.2*i))

    def test_base_and_single_team(self):
        p=Proximity()
        for i in range(4):
            self.assertEqual(p.update([[0,48,55],[0,51,60]],.2*i),[])
        points=[[1,118,229],[1,132,220]]
        self.assertEqual(p.update(points,1),[])
        cue=p.update(points,1.2)[0]
        self.assertTrue(cue['base'])
        self.assertEqual((cue['kind'],cue['counts'],cue['zone']),('approach',[0,2],32))

    def test_live_map_before_ocr_or_predictor(self):
        model=Radar()
        with patch.object(model.engine,'detect',return_value=markers()):
            m=frame(0)
            a=model.step(0,m,None)
            self.assertIs(a['image'],m)
            b=model.step(.2,frame(1),None)
            self.assertIsNone(b['clock'])
            self.assertFalse(b['sample'])
            self.assertFalse(b['scores'])
            self.assertEqual(b['contacts'][0]['kind'],'contact')
            b.pop('image')
            json.dumps(b,allow_nan=False)
            with patch.object(model.engine,'detect',return_value=None):
                c=model.step(.4,None,None)
                self.assertIsNone(c['image'])
                self.assertFalse(c['contacts'])
            self.assertFalse(model.step(.6,frame(2),None)['contacts'])

    def test_pause_jump_and_lost_clock(self):
        model=Radar()
        with patch.object(model.engine,'detect',return_value=markers()):
            seq=[model.step(i/5,frame(i),_tile(180+i//5)) for i in range(16)]
            self.assertTrue(seq[2]['contacts'])
            self.assertIsNone(seq[2]['clock'])
            self.assertTrue(seq[10]['sample'])
            self.assertEqual(seq[13]['clock'],182)
            self.assertFalse(seq[13]['sample'])
            jump=model.step(3.2,frame(17),_tile(466))
            self.assertFalse(jump['contacts'])
            self.assertIsNone(jump['clock'])
            for k in range(1,10):
                a=model.step(3.2+k/5,frame(17+k),_tile(466))
            self.assertEqual(a['state'],'paused')
            self.assertFalse(a['contacts'])
            self.assertIsNone(a['clock'])
            self.assertFalse(model.step(5.2,frame(32),None)['contacts'])
            for k in range(1,10):
                b=model.step(5.2+k/5,frame(32),None)
            self.assertEqual(b['state'],'paused')
            self.assertFalse(b['contacts'])

    def test_close_and_stream_parity(self):
        cap=FakeCapture()
        with patch.object(grab,'Capture',return_value=cap), patch('time.sleep'):
            with closing(radar()) as feed:
                states=[next(feed)for _ in range(4)]
            self.assertTrue(cap.stopped)
            self.assertIsNone(states[-1]['image'])
            self.assertEqual(states[-1]['state'],'absent')
            self.assertTrue(all(x['image'] is not None for x in states[:3]))
        self.assertEqual(len(list(recorded([(0.,None,None)]))),1)

    def test_base_occlusion_requires_prior_clock_and_shape(self):
        m=np.zeros((292,282,3),np.uint8)
        m[17:42,133:162,0]=255
        for x,y in ((72,83),(150,101),(210,82)):
            m[y-5:y+5,x-5:x+5,0]=255
        m[223:230,110:120]=(0,128,255)
        self.assertFalse(vm.visible(vm.prep(m)))
        self.assertTrue(vm.base_occluded(m))
        model=Radar()
        self.assertIsNone(model.step(0,m,_tile(345))['image'])
        self.assertIsNotNone(model.step(.2,frame(0),_tile(345))['image'])
        self.assertIsNotNone(model.step(.4,m,_tile(345))['image'])
        self.assertIsNone(model.step(.6,m,None)['image'])
        m[70:96,60:99,0]=255
        self.assertFalse(vm.base_occluded(m))
