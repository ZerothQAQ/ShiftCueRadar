"""Exercise the spectator receiver without network access or real retry delays."""
import queue
import threading
import unittest
from unittest.mock import Mock, patch
from urllib.error import HTTPError

import broadcast
import feed2


MID = 123456789


def http_error(code, hint=''):
    return HTTPError('https://example.invalid/', code, '', {'Retry-After': hint}, None)


class ReconnectTest(unittest.TestCase):
    def receive(self, attempts, cancel=False):
        stop = Mock()
        stop.is_set.return_value = False
        stop.wait.return_value = cancel
        network = queue.Queue()
        with patch.object(broadcast, 'frames', side_effect=attempts) as frames, \
             patch.object(feed2, 'Structured') as processor:
            processor.return_value.rows.side_effect = lambda sample: sample[0]
            feed2._receive(MID, stop, network)
        self.assertEqual([c.args[0] for c in frames.call_args_list], [MID] * len(attempts))
        self.assertTrue(all(c.kwargs.get('on_combat') is processor.return_value.event
                            for c in frames.call_args_list))
        return [c.args[0] for c in stop.wait.call_args_list], list(network.queue)

    def test_retry_same_code_until_listed(self):
        row = dict(t=483, contacts=[])
        delays, events = self.receive([
            broadcast.NotListed('no_url'), TimeoutError(), RuntimeError('stream_closed'),
            ConnectionResetError(), broadcast.NotListed('no_url'), [[row]]
        ])
        self.assertEqual(delays, [10, 20, 40, 60, 60])
        self.assertEqual(len([t for t, v in events if t > 0 and isinstance(v, str)]), 5)
        self.assertEqual([v for _, v in events if isinstance(v, dict)], [row])
        self.assertEqual(events[-1][0], -1)

    def test_healthy_frame_resets_backoff(self):
        def interrupted():
            yield [dict(t=483, contacts=[])]
            raise RuntimeError('stream_closed')
        delays, _ = self.receive([TimeoutError(), interrupted(), RuntimeError('stream_ended')])
        self.assertEqual(delays, [10, 10])

    def test_cancellation_during_backoff(self):
        delays, events = self.receive([broadcast.NotListed('no_url')], cancel=True)
        self.assertEqual(delays, [10])
        self.assertGreater(events[-1][0], 0)

    def test_rate_limit(self):
        for hint, expected in [('120', 120), ('5', 60), ('', 60), ('invalid', 60)]:
            with self.subTest(hint=hint):
                delays, _ = self.receive([http_error(429, hint)], cancel=True)
                self.assertEqual(delays, [expected])

    def test_terminal_failures(self):
        for error in (http_error(401), http_error(403), broadcast.NotListed('wrong_mode'),
                      RuntimeError('stream_ended'), KeyError('field')):
            with self.subTest(error=error):
                delays, events = self.receive([error])
                self.assertEqual(delays, [])
                self.assertEqual(events[-1][0], -1)

    def test_window_survives_loss_then_accepts_aligned_frame(self):
        stop = threading.Event()
        received = threading.Event()
        resume = threading.Event()
        def receiver(mid, cancel, network):
            network.put((feed2.time.monotonic() + 10, 'offline'))
            received.set()
            if resume.wait(2):
                network.put((feed2.time.monotonic(), dict(t=483, second=483, match=mid,
                             top=[], contacts=[dict(kind='fight', confirmed=True)])))
        def screen():
            received.wait(2)
            while not stop.wait(.01):
                yield dict(image=True, clock=483, second=483, alert=False, threshold=.5,
                           contacts=[dict(kind='contact', u=100, v=150, r=10)])
        with patch.object(feed2, '_receive', receiver):
            stream = feed2.live(MID, stop, screen)
            deadline = threading.Timer(3, stop.set)
            deadline.start()
            try:
                local = next(v for v in stream if 'offline' in v.get('fallback', ''))
                self.assertEqual(local['source'], 'window')
                self.assertFalse(local['clock_verified'])
                self.assertEqual(local['contacts'][0]['kind'], 'contact')
                resume.set()
                synced = next(v for v in stream if v.get('clock_verified'))
                self.assertEqual(synced['source'], 'synced')
                self.assertNotIn('fallback', synced)
                self.assertTrue(synced['contacts'][0]['confirmed'])
            finally:
                stop.set()
                resume.set()
                deadline.cancel()
                stream.close()
