"""In-memory broadcaster tests. No network, game client, fixtures, or credentials."""

from email.message import Message
from io import BytesIO
import json
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs

if __package__:
    from . import broadcast as b
else:
    import broadcast as b


def packed(number):
    return number.to_bytes(8, "little").hex()


def pair(slot, tick=1000):
    team = 2 if slot <= 6 else 3
    base = dict(tick=tick, delta_type="create", received_utc="now", team=team)
    ctrl = dict(base, kind=1, entity_index=slot, slot_hex=packed(slot), hero=slot + 20,
                xref=(27 << 14) + 80 + slot, chp=901, ccap=1420, net=3400, gold=421, lvl=9,
                items=[packed(100)], ult=True, end_cd=800, skill_ids=[packed(3344)],
                upgrades=[packed(7 << 16)])
    pawn = dict(base, kind=0, entity_index=80 + slot, xref=(630 << 14) + slot,
                hp=901, cap=755, life=0, cx=64, cy=62, cz=65, vx=100.5, vy=445.5, vz=11)
    return ctrl, pawn


def rules(tick=1000):
    return dict(tick=tick, kind=2, entity_index=60, paused_ticks=32, start_sec=5,
                paused=False, server_paused=False, delta_type="create")


def event_stream(rows):
    raw = b": keepalive\n\nevent: status\ndata: {}\n\n"
    raw += b"".join(b"data: " + json.dumps(r).encode() + b"\n\n" for r in rows)
    stream = BytesIO(raw + b"event: end\n\n")
    stream.headers = Message()
    stream.headers["Content-Type"] = "text/event-stream; charset=utf-8"
    return stream


class BroadcastTest(unittest.TestCase):
    def test_public_intersection(self):
        active = [dict(match_id=i, game_mode=1, match_mode=i, players=[{}] * 12)
                  for i in range(1, 8)]
        active[1]["game_mode"] = 2
        active[2]["players"].pop()
        listing = [dict(match_id=i, broadcast_url="http://example.invalid/stream")
                   for i in [4, 2, 3, 1, 1, 8]]
        listing += [dict(match_id=5, broadcast_url="file:///local"),
                    dict(match_id=6, broadcast_url="https://user:pass@example.invalid")]
        with patch.object(b, "_listing", side_effect=[listing, active]):
            self.assertEqual(b.list_matches(), [1, 4])

    def test_no_arbitrary_url_or_unlisted_game(self):
        with patch.object(b, "_public_streams", return_value={}), patch.object(b, "_request") as req:
            with self.assertRaises(ValueError):
                next(b.frames("https://example.invalid/"))
            with self.assertRaisesRegex(LookupError, "match_not_public"):
                next(b.frames(42))
            req.assert_not_called()

    def test_exact_reason_for_missing_stream(self):
        game = dict(match_id=42, players=[{}] * 12, game_mode=1)
        url = dict(match_id=42, broadcast_url="https://example.invalid/abc")
        for games, urls, reason in [
            ([], [], "missing"), ([], [url], "url_only"), ([game], [], "no_url"),
            ([dict(game, game_mode=2)], [url], "wrong_mode"),
            ([dict(game, players=[{}] * 11)], [url], "incomplete"),
            ([game], [dict(url, broadcast_url="file:///local")], "invalid_url"),
            ([game], [dict(url, match_id=99)], "no_url"),
        ]:
            with self.subTest(reason=reason), patch.object(b, "_listing", side_effect=[urls, games]), \
                    patch.object(b, "_request") as req:
                with self.assertRaises(b.NotListed) as err:
                    next(b.frames(42))
                self.assertEqual(err.exception.reason, reason)
                req.assert_not_called()

    def test_keepalive_only_stream_expires(self):
        with patch.object(b.time, 'monotonic', side_effect=[0, 46]):
            with self.assertRaisesRegex(TimeoutError, 'stream_idle'):
                next(b._sse(BytesIO(b": keepalive\n\n")))

    def test_end_to_end(self):
        rows = [rules()] + [r for slot in range(12, 0, -1) for r in pair(slot)]
        rows += list(pair(1, 1192))
        stream = event_stream(rows)
        addr = "https://example.invalid/stream?abc=3&query=malformed"
        with patch.object(b, "_public_streams", return_value={77: addr}), \
                patch.object(b, "_request", return_value=stream) as request:
            source = b.frames(77)
            group = next(source)
            self.assertEqual([r["slot"] for r in group], list(range(1, 13)))
            self.assertTrue(all(len(r) == 27 and r["match_id"] == 77 for r in group))
            row = group[0]
            self.assertEqual((row["t"], row["x"], row["y"], row["z"]), (10.125, 100.5, -578.5, 523))
            self.assertEqual((row["hp"], row["max_hp"], row["alive"]), (901, 1420, 1))
            self.assertEqual(json.loads(row["skills"]), [[3344, 1, 2, 458752]])
            self.assertEqual(json.loads(row["items"]), [100])
            path, accept = request.call_args.args
            self.assertEqual(accept, "text/event-stream")
            self.assertTrue(path.startswith("demo/live/query?"))
            self.assertEqual(parse_qs(path.split("?", 1)[1]), {"broadcast_url": [addr], "query": [b._query()]})
            self.assertNotIn("Steam", b._query())
            self.assertNotIn("PlayerName", b._query())
            self.assertIn("m_hHeroPawn", b._query())
            with self.assertRaisesRegex(RuntimeError, "stream_ended"):
                next(source)
        self.assertTrue(stream.closed)

    def test_freshness_death_and_binding(self):
        c, p = pair(1)
        def snapshot(ctrl, pawn, tick=1000):
            return b._sample(77, tick, 10, {1: ctrl}, {81: pawn})
        self.assertFalse(snapshot(c, dict(p, team=3)))
        self.assertFalse(snapshot(c, dict(p, xref=2)))
        self.assertFalse(snapshot(c, p, 1100))
        self.assertIsNone(snapshot(c, dict(p, cz=128))[0]["x"])
        self.assertIsNone(snapshot(c, dict(p, vy=float("nan")))[0]["x"])
        dead = dict(p, hp=0, xref=0xffffff, life=2)
        self.assertFalse(snapshot(c, dead))
        row = snapshot(dict(c, chp=0), dead)[0]
        self.assertEqual((row["binding"], row["alive"], row["x"]), ("dead_only", 0, None))

    def test_clock_pause_delta_and_late_rows(self):
        c, p = pair(1)
        rows = [c, p, rules(), *pair(1, 1192), dict(p, hp=5),
                dict(tick=1013, kind=0, entity_index=81, hp=400, delta_type="update"),
                dict(rules(1026), paused=True), rules(1039),
                dict(tick=1052, kind=0, entity_index=81, delta_type="leave"),
                *pair(1, 1244)]
        frames = list(b._decode(77, rows))
        self.assertEqual([group[0]["hp"] if group else None for group in frames],
                         [901, 400, None, 400, None])
        self.assertEqual(frames[1][0]["x"], 100.5)
        self.assertIsNone(b._game_time(dict(rules(), server_paused=True), 1000))
        self.assertIsNone(b._game_time(dict(rules(), start_sec=0), 1000))

    def test_invalid_sse(self):
        for raw, message in [(b"", "stream_closed"), (b"x" * 300001, "oversized_row"),
                             (b"event: error\n", "stream_error"),
                             (b"data: {}\n", "invalid_stream_row")]:
            with self.assertRaisesRegex(RuntimeError, message):
                next(b._sse(BytesIO(raw)))


if __name__ == "__main__":
    unittest.main()
