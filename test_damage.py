"""Synthetic tests for the optional combat stream. No server access."""
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs

if __package__:
    from . import broadcast as b
    from .test_broadcast import pair, rules, event_stream
else:
    import broadcast as b
    from test_broadcast import pair, rules, event_stream


def hit(tick, **kwargs):
    event = dict(kind=3, tick=tick, attacker=81, victim=87, amount=104,
                 origin=dict(x=-201.75, y=396.25, z=275.5))
    return dict(event, **kwargs)


def death(tick, **kwargs):
    return dict(dict(kind=4, tick=tick, attacker=81, scorer=81, victim=87), **kwargs)


def state():
    return [rules()] + [r for i in range(1,13) for r in pair(i)]


def stop_at(tick):
    return list(pair(1, tick + b.COMBAT_REORDER_TICKS))


def decode(*messages, end=1048):
    log = []
    rows = state() + list(messages) + stop_at(end)
    frames = list(b._decode(77, rows, log.append))
    return log, frames


def dead_at(tick):
    return [dict(kind=0, entity_index=87, tick=tick, life=2, xref=0xffffff,
                 hp=0, vx=1000, delta_type='update'),
            dict(kind=1, entity_index=7, tick=tick, chp=0, delta_type='update')]


class CombatTests(unittest.TestCase):
    def test_callback_before_frame_and_single_public_stream(self):
        rows = [hit(1000)] + state() + stop_at(1000)
        log = []
        with patch.object(b, '_public_streams', return_value={77: 'https://example.invalid/'}), \
                patch.object(b, '_request', return_value=event_stream(rows)) as req:
            src = b.frames(77, on_combat=log.append)
            seats = next(src)
            self.assertEqual(len(seats), 12)
            self.assertEqual(log, [dict(t=seats[0]['t'], kind='damage', match=77, attacker=1,
                                        victim=7, hero=27, amount=104, x=-201.75, y=396.25, z=275.5)])
            req.assert_called_once()
            query = parse_qs(req.call_args.args[0].split('?', 1)[1])['query'][0]
            self.assertIn('FROM DamageEvent', query)
            self.assertIn('FROM HeroKilledEvent', query)
            self.assertNotIn('DamageEvent', b._query())
            src.close()

    def test_fast_commit_in_between_samples(self):
        self.assertLess(b.COMBAT_REORDER_TICKS, b.REORDER_TICKS)
        log, seats = decode(hit(1003), hit(1001), hit(1002), end=1003)
        self.assertEqual(len(seats), 1)
        self.assertEqual([r['t'] for r in log], [10.125+i/64 for i in (1,2,3)])

    def test_no_neutrals_friendly_fire_or_zero_damage(self):
        log, _ = decode(hit(1001, attacker=200), hit(1002, victim=200),
                        hit(1003, attacker=88), hit(1003, attacker=87),
                        hit(1004, amount=0), hit(1004, amount=None), hit(1004, amount=-1),
                        hit(1004, amount=float('nan')), hit(1004, attacker=True),
                        death(1005, scorer=88), death(1006, scorer=1234, attacker=1235))
        self.assertEqual(log, [])

    def test_same_tick_impact_precedes_kill_and_credited_scorer(self):
        log, seats = decode(death(1013, attacker=900, scorer=83),
                            *dead_at(1013), hit(1013))
        self.assertEqual([r['kind'] for r in log], ['damage','kill'])
        self.assertEqual(log[1]['attacker'], 3)
        self.assertEqual(log[1]['victim'], 7)
        self.assertEqual(log[1]['x'], -201.75)
        self.assertIsNone(seats[-1][6]['x'])
        self.assertEqual(log[1]['t'], seats[-1][6]['t'])

    def test_recent_position_only_never_spawn_position(self):
        log, _ = decode(*dead_at(1005), death(1005))
        self.assertEqual(len(log), 1)
        self.assertEqual((log[0]['x'],log[0]['y'],log[0]['z']), (100.5,-578.5,523))
        log, _ = decode(*dead_at(1005), death(1040))
        self.assertEqual(log, [])

    def test_event_while_paused_or_if_binding_invalid(self):
        log, _ = decode(dict(rules(1001),paused=True), hit(1007), death(1008),
                        rules(1013), dict(tick=1013, kind=0, entity_index=87,
                                          xref=2, delta_type='update'), hit(1014))
        self.assertEqual(log, [])

    def test_invalid_impact_uses_fresh_living_point(self):
        log, _ = decode(hit(1001, origin='invalid'), hit(1002, origin={'x':0,'y':0,'z':0}),
                        hit(1003, origin={'x':float('nan'),'y':0,'z':1}))
        self.assertEqual([v['x'] for v in log], [100.5]*3)

    def test_out_of_order_late_rows_ignored(self):
        log, _ = decode(*stop_at(1005), hit(1001))
        self.assertEqual(log, [])

    def test_invalid_callback_fails_before_listing(self):
        with patch.object(b, '_public_streams') as req:
            with self.assertRaises(TypeError):
                next(b.frames(77, on_combat=42))
            req.assert_not_called()


if __name__ == '__main__':
    unittest.main()
