"""Offline public-feed checks. No actual lobby joins or network access."""
import io
import queue
import threading
import time
import tkinter as tk
import unittest
from types import SimpleNamespace
from unittest.mock import Mock,patch
from urllib.parse import urlsplit, parse_qs
from urllib.error import HTTPError

import broadcast as b
import feed2
from relay import failure
from test_broadcast import event_stream
from test_damage import state, stop_at, hit
from personal.mapview import Window,Shortcuts

MID=77
GAME=dict(match_id=MID,game_mode=1,players=[{}]*12,open_spectator_slots=2)
URL=dict(match_id=MID,broadcast_url='https://example.invalid/demo')


class DirectFeed(unittest.TestCase):
    def test_unknown_full_unlisted_different_and_invalid_never_spectated(self):
        for games, urls in [([GAME],[]),([],[]),([dict(GAME,match_id=23)],[]),
                            ([dict(GAME,game_mode=4)],[]),([dict(GAME,players=[{}]*11)],[]),
                            ([dict(GAME,open_spectator_slots=0)],[]),
                            ([dict(GAME,open_spectator_slots=None)],[]),
                            ([GAME],[dict(URL,broadcast_url='file:///invalid')])]:
            permit=Mock(return_value=False)
            with patch.object(b,'_listing',side_effect=[urls,games]), patch.object(b,'_request') as req:
                with self.assertRaises(b.NotListed):
                    next(b.frames(MID,authorize=permit))
                req.assert_not_called()
                if games==[GAME] and not urls:permit.assert_called_once_with(MID)
                else:permit.assert_not_called()

    def test_missing_url_is_passive_by_default(self):
        with patch.object(b,'_listing',side_effect=[[],[GAME]]),patch.object(b,'_request') as req:
            with self.assertRaises(b.NotListed) as ctx:next(b.frames(MID))
            self.assertTrue(ctx.exception.can_request)
            req.assert_not_called()

    def test_recheck_preserves_url_priority_and_matches_combat(self):
        for urls in ([],[URL]):
            permit=Mock(return_value=True)
            events=[]
            stream=event_stream([hit(1000)]+state()+stop_at(1000))
            with patch.object(b,'_listing',side_effect=[urls,[GAME]]),patch.object(b,'_request',return_value=stream) as req:
                src=b.frames(MID,events.append,authorize=permit)
                seats=next(src)
                src.close()
                self.assertEqual(len(seats),12)
                self.assertEqual(events[0]['match'],MID)
                self.assertEqual(events[0]['kind'],'damage')
                params=parse_qs(urlsplit(req.call_args.args[0]).query)
                self.assertIn('HeroKilledEvent',params.pop('query')[0])
                if urls:
                    self.assertEqual(params,{'broadcast_url':[URL['broadcast_url']]})
                    permit.assert_not_called()
                else:
                    self.assertEqual(params,{'match_id':[str(MID)]})
                    permit.assert_called_once_with(MID)
                req.assert_called_once()

    def test_sse_status_and_rate_limit(self):
        raw=b'event: status\ndata: {"message":"warming up"}\n\nevent: error\ndata: {"status":429,"error":"hidden"}\n'
        with self.assertRaises(HTTPError) as ctx:
            next(b._sse(io.BytesIO(raw)))
        self.assertEqual(failure(ctx.exception).code,'rate_limit')
        self.assertGreaterEqual(feed2._retry_delay(ctx.exception,10),60)
        ctx.exception.close()

    def test_click_wakes_receiver_once(self):
        stop=threading.Event()
        control=feed2.FeedRequest(MID)
        q=queue.Queue()
        results=[]
        def answer(mid,on_combat,authorize=None):
            if authorize is None:raise b.NotListed('no_url',1)
            results.extend([authorize(mid+1),authorize(mid),authorize(mid)])
            return iter(())
        with patch.object(b,'frames',side_effect=answer) as frames:
            t=threading.Thread(target=feed2._receive,args=(MID,stop,q,control),daemon=True)
            t.start()
            try:
                self.assertEqual(q.get(timeout=3)[1].code,'no_url')
                for _ in range(60):
                    if control.available(MID):break
                    time.sleep(.01)
                self.assertFalse(control.click(88))
                self.assertTrue(control.click(MID))
                self.assertFalse(control.click(MID))
                t.join(2)
                self.assertFalse(t.is_alive())
                self.assertEqual(results,[False,True,False])
                self.assertEqual(frames.call_count,2)
                self.assertFalse(control.available(MID))
                self.assertEqual(q.get(timeout=1)[1].code,'requesting')
            finally:
                stop.set()
                t.join(1)

    def test_button_for_same_match_only(self):
        root=tk.Tk()
        root.withdraw()
        self.addCleanup(root.destroy)
        control=Mock()
        control.available.side_effect=lambda mid:mid==MID
        win=Window(root,Shortcuts(),queue.Queue(),threading.Event(),request=control)
        win.raw=dict(state='waiting',match=MID,source='broadcast')
        win.arrival=time.monotonic()
        win.paint()
        point=SimpleNamespace(x=180*win.ratio,y=498*win.ratio)
        self.assertEqual(win.button(point),'request')
        win.start(point)
        win.release(point)
        control.click.assert_called_once_with(MID)
        self.assertFalse(win.offer_visible)
        self.assertFalse(root.winfo_viewable())
