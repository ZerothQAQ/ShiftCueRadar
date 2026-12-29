"""Public Deadlock broadcasts with optional operator-requested spectating.

The clock is the broadcast's game time. Arrival timestamps can come in bursts
and must not be interpreted as the clock of the observer's rendered game.
"""

from collections import Counter, defaultdict
from datetime import datetime, timezone
import json
import math
import re
import time
from urllib.parse import urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener


BASE = "https://api.deadlock-api.com/v1/matches/"
HZ = 64
SAMPLE_HZ = 5
REORDER_TICKS = 192
# Peak cross-table disorder in two archived 6v6 captures was 47 and 66 ticks.
# Hold both high-rate tables back by 80 ticks (1.25 s) for the combat stream.
# A delayed row never revises a previously released tick.
COMBAT_REORDER_TICKS = 80


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _request(path, accept):
    req = Request(BASE + path, headers={"Accept": accept, "User-Agent": "ShiftCue/1.0"})
    return build_opener(_NoRedirect).open(req, timeout=30 if accept == "text/event-stream" else 15)


def _listing(path, limit):
    with _request(path, "application/json") as resp:
        raw = resp.read(limit + 1)
    if len(raw) > limit:
        raise RuntimeError("oversized_listing")
    rows = json.loads(raw)
    if not isinstance(rows, list) or any(not isinstance(r, dict) for r in rows):
        raise RuntimeError("invalid_listing")
    return rows


def _code(row):
    value = row.get("match_id")
    if re.fullmatch(r"[1-9][0-9]{0,18}", str(value)):
        return int(value)
    return None


class NotListed(LookupError):
    """A specific listing result, distinct from decoder KeyError/IndexError."""
    def __init__(self, reason, open_slots=None):
        self.reason = reason
        self.open_slots = open_slots
        super().__init__("match_not_public", reason)

    @property
    def can_request(self):
        return self.reason == "no_url" and type(self.open_slots) is int and self.open_slots > 0


def _public_streams(match_id=None):
    entries = _listing("live/urls", 4_000_000)
    # Public tournament lobbies may not have the Ranked match_mode value.
    games = _listing("active", 16_000_000)
    active = {_code(row) for row in games
              if row.get("game_mode") == 1 and isinstance(row.get("players"), list)
              and len(row["players"]) == 12}
    streams = {}
    for row in entries:
        mid, address = _code(row), row.get("broadcast_url")
        if not mid or mid not in active or not isinstance(address, str) or len(address) > 2048:
            continue
        try:
            parsed = urlsplit(address)
            if (parsed.scheme in ("https", "http") and parsed.hostname
                    and parsed.username is None and parsed.password is None):
                streams[mid] = address
        except ValueError:
            continue
    if match_id is not None and match_id not in streams:
        matches = [r for r in games if _code(r) == match_id]
        advertised = any(_code(r) == match_id and r.get("broadcast_url") for r in entries)
        if not matches:
            raise NotListed("url_only" if advertised else "missing")
        if match_id not in active:
            if all(type(r.get("game_mode")) is int and r["game_mode"] != 1 for r in matches):
                raise NotListed("wrong_mode")
            raise NotListed("incomplete")
        if advertised:
            raise NotListed("invalid_url")
        slots = matches[0].get("open_spectator_slots") if len(matches) == 1 else None
        raise NotListed("full" if slots == 0 else "no_url", slots)
    return streams


def list_matches() -> list[int]:
    """Active public 6v6 codes with a corresponding spectator stream."""
    return sorted(_public_streams())


def _query(combat=False):
    player = "m_PlayerDataGlobal__"
    rules = "m_pGameRules__"
    body = "CBodyComponent__m_"
    projections = [
        ("CCitadelPlayerPawn", dict(
            xref="m_hController", team="m_iTeamNum", hp="m_iHealth", cap="m_iMaxHealth",
            life="m_lifeState", cx=body+"cellX", cy=body+"cellY", cz=body+"cellZ",
            vx=body+"vecX", vy=body+"vecY", vz=body+"vecZ")),
        ("CCitadelPlayerController", dict(
            xref="m_hHeroPawn", team="m_iTeamNum", hero=player+"m_nHeroID",
            slot_hex="m_unLobbyPlayerSlot", net=player+"m_iGoldNetWorth", gold=player+"m_iGold",
            lvl=player+"m_iLevel", chp=player+"m_iHealth", ccap=player+"m_iHealthMax",
            ult=player+"m_bUltimateTrained", end_cd=player+"m_flUltimateCooldownEnd",
            items=player+"m_vecUpgrades", skill_ids=player+"m_vecAbilityUpgradeState__m_ItemID",
            upgrades=player+"m_vecAbilityUpgradeState__m_nUpgradeInfo")),
        ("CCitadelGameRulesProxy", dict(
            start_sec=rules+"m_flGameStartTime", paused_ticks=rules+"m_nTotalPausedTicks",
            paused=rules+"m_bGamePaused", server_paused=rules+"m_bServerPaused")),
    ]
    if combat:
        projections.extend([
            ("DamageEvent", dict(victim="entindex_victim", attacker="entindex_attacker",
                                 amount="damage", origin="origin")),
            ("HeroKilledEvent", dict(victim="entindex_victim", attacker="entindex_attacker",
                                     scorer="entindex_scorer")),
        ])
    # One SSE stream keeps event and entity rows on the same server tick timeline.
    fields = dict.fromkeys(key for _, group in projections for key in group)
    parts = []
    for kind, (table, group) in enumerate(projections):
        cols = ["tick", "entity_index" if kind < 3 else "NULL",
                "delta_type" if kind < 3 else "NULL", f"{kind} AS kind"]
        for key in fields:
            value = f'"{group[key]}"' if key in group else "NULL"
            cols.append(value if kind else f"{value} AS {key}")
        parts.append("SELECT " + ",".join(cols) + " FROM " + table)
    return " UNION ALL ".join(parts)


def _sse(stream):
    event = "message"
    last_data = time.monotonic()
    while True:
        raw = stream.readline(300_001)
        if not raw:
            raise RuntimeError("stream_error" if event == "error" else "stream_closed")
        if len(raw) > 300_000:
            raise RuntimeError("oversized_row")
        line = raw.decode("utf8").strip()
        if event == "error" and (not line or line.startswith("data:")):
            # Only expose a numeric status. The server error text may contain a URL.
            try:
                payload = json.loads(line[5:])
            except ValueError:
                payload = None
            status = payload.get("status") if isinstance(payload, dict) else None
            if status in (401, 403, 409, 429):
                from urllib.error import HTTPError
                raise HTTPError(BASE, status, "SSE status", {}, None)
            raise RuntimeError("stream_error")
        if not line:
            event = "message"
        elif line.startswith("event:"):
            event = line[6:].strip()
            if event == "end":
                raise RuntimeError("stream_ended")
        elif line.startswith("data:") and event == "message":
            row = json.loads(line[5:])
            if (not isinstance(row, dict) or type(row.get("tick")) is not int or row["tick"] < 0
                    or type(row.get("kind")) is not int or row["kind"] not in (0, 1, 2, 3, 4)
                    or (row["kind"] < 3 and type(row.get("entity_index")) is not int)):
                raise RuntimeError("invalid_stream_row")
            row["received_utc"] = datetime.now(timezone.utc).isoformat(timespec="milliseconds")
            last_data = time.monotonic()
            yield row
            continue
        # Heartbeats can keep the HTTP connection alive without any samples.
        if time.monotonic() - last_data > 45:
            raise TimeoutError("stream_idle")


def _ordered(rows, wait=REORDER_TICKS):
    """Commit only ticks behind both high-frequency tables, never late corrections."""
    pending = defaultdict(list)
    peaks = [-1, -1]
    committed = -1
    for row in rows:
        kind, tick = row["kind"], row["tick"]
        if tick <= committed:
            continue
        pending[tick].append(row)
        if len(pending) > HZ * 50 or len(pending[tick]) > 500:
            raise RuntimeError("stream_imbalance")
        if kind >= 2 or tick <= peaks[kind]:
            continue
        peaks[kind] = tick
        stop = min(peaks) - wait
        if stop > committed:
            committed = stop
            for ready in sorted(t for t in pending if t <= stop):
                yield ready, pending.pop(ready)


def _unhex(value):
    if isinstance(value, str) and re.fullmatch("[0-9a-fA-F]{16}", value):
        return int.from_bytes(bytes.fromhex(value), "little")
    return None


def _handle(value):
    # Source 2 packs a 14-bit entity index and a serial number.
    return value & 16383 if type(value) is int and 0 < value < 0xffffff else None


def _xyz(pawn):
    result = []
    for axis in "xyz":
        cell, offset = pawn.get("c" + axis), pawn.get("v" + axis)
        if (type(cell) is not int or not 0 <= cell < 128
                or type(offset) not in (int, float) or not 0 <= offset <= 1024):
            return None
        result.append(cell * 512 + offset - 32768)
    return result if all(-32768 <= x <= 32768 for x in result) else None


def _packed(ctrl, key):
    raw = ctrl.get(key)
    if not isinstance(raw, list):
        return None
    values = [_unhex(item) for item in raw]
    if None not in values:
        return values
    return None


def _skills(ctrl):
    ids, flags = _packed(ctrl, "skill_ids"), _packed(ctrl, "upgrades")
    if ids is None or flags is None or len(ids) != len(flags):
        return None
    return [[skill, (bits >> 16) & 1, ((bits >> 17) & 15).bit_count(), bits]
            for skill, bits in zip(ids, flags)]


def _compact(value):
    return None if value is None else json.dumps(value, separators=(",", ":"))


def _game_time(rules, tick):
    start, pause = rules.get("start_sec"), rules.get("paused_ticks")
    if (type(start) not in (int, float) or not math.isfinite(start) or start <= 0
            or type(pause) is not int or not 0 <= pause <= tick
            or rules.get("paused") is not False or rules.get("server_paused") is not False):
        return None
    return round((tick - pause) / HZ - start, 6)


def _sample(mid, tick, t, controllers, pawns):
    """Validate both directions of each controller-to-hero binding."""
    seats = {}
    for idx, ctrl in controllers.items():
        slot = _unhex(ctrl.get("slot_hex"))
        if (slot not in range(1, 13) or not ctrl.get("hero") or ctrl["hero"] <= 0
                or ctrl.get("team") not in (2, 3)):
            continue
        if slot in seats:
            return []
        seats[slot] = (idx, ctrl)
    if any(n > 6 for n in Counter(c["team"] for _, c in seats.values()).values()):
        return []
    count = Counter(_handle(c.get("xref")) for _, c in seats.values())
    result = []
    for slot, (idx, ctrl) in sorted(seats.items()):
        entity = _handle(ctrl.get("xref"))
        pawn = pawns.get(entity)
        if (not pawn or count[entity] != 1 or pawn.get("team") != ctrl["team"]
                or tick - ctrl["tick"] > HZ or pawn.get("life") not in range(5)):
            continue
        alive = int(pawn["life"] == 0)
        if alive and tick - pawn["tick"] > HZ:
            continue
        back = _handle(pawn.get("xref"))
        if back == idx:
            binding = "bidirectional"
        elif not alive and back is None and pawn.get("hp") == ctrl.get("chp") == 0:
            binding = "dead_only"
        else:
            continue
        x, y, z = (_xyz(pawn) if alive else None) or (None, None, None)
        cap = ctrl.get("ccap")  # The pawn's max often excludes equipment.
        result.append(dict(
            match_id=mid, tick=tick, t=t, slot=slot, hero_id=ctrl["hero"], team=ctrl["team"],
            x=x, y=y, z=z, hp=pawn.get("hp"), max_hp=cap if cap and cap > 0 else None,
            alive=alive, net_worth=ctrl.get("net"), gold=ctrl.get("gold"), level=ctrl.get("lvl"),
            ult_trained=ctrl.get("ult"), ult_end_raw=ctrl.get("end_cd"), pawn_index=entity,
            ctrl_index=idx, binding=binding, age_ticks=tick-pawn["tick"],
            ctrl_age_ticks=tick-ctrl["tick"], pawn_hp=pawn.get("hp"), pawn_cap=pawn.get("cap"),
            items=_compact(_packed(ctrl, "items")), skills=_compact(_skills(ctrl)),
            received_utc=max(ctrl["received_utc"], pawn["received_utc"])))
    return result


def _impact(origin):
    """Only accept finite world-space impact points; reject the null vector."""
    if not isinstance(origin, dict):
        return None
    pos = [origin.get(k) for k in 'xyz']
    if any(type(v) not in (int, float) or not -32768 <= v <= 32768 for v in pos):
        return None
    return pos if any(pos) else None


def _combat(mid, tick, t, events, sample, positions, emit):
    """Map events at this tick against verified controller/pawn pairs only.

    A dead pawn has no map marker. Resolve a kill against its last impact or
    last known living position for up to half a second, never its spawn point.
    """
    owners = {row['pawn_index']: row for row in sample}
    for row in sample:
        if row['alive'] and row['x'] is not None:
            stamp = tick - row['age_ticks']
            if stamp >= positions.get(row['slot'], (-1,))[0]:
                positions[row['slot']] = (stamp, row['pawn_index'], row['hero_id'],
                                          [row['x'], row['y'], row['z']])
    # A tick can contain multiple damaging blows and its death row can arrive first.
    for event in sorted(events, key=lambda e: e['kind']):
        kill = event['kind'] == 4
        victim = owners.get(event.get('victim')) if type(event.get('victim')) is int else None
        source = event.get('scorer') if kill else None
        if type(source) is not int or source not in owners:
            source = event.get('attacker')
        attacker = owners.get(source) if type(source) is int else None
        if not victim or not attacker or victim['team'] == attacker['team']:
            continue
        amount = 0 if kill else event.get('amount')
        if not kill and (type(amount) not in (int, float) or not 1 <= amount <= 2**31-1):
            continue
        spot = None if kill else _impact(event.get('origin'))
        slot = victim['slot']
        latest = positions.get(slot)
        if spot:
            positions[slot] = (tick, victim['pawn_index'], victim['hero_id'], spot)
        elif (latest and 0 <= tick - latest[0] <= HZ//2
              and latest[1:3] == (victim['pawn_index'], victim['hero_id'])):
            spot = latest[3]
        if spot is None:
            continue
        emit(dict(kind='kill' if kill else 'damage', t=t, match=mid,
                  x=spot[0], y=spot[1], z=spot[2], amount=int(amount),
                  attacker=attacker['slot'], victim=slot, hero=victim['hero_id']))


def _decode(mid, rows, on_combat=None):
    pawns, controllers, rules = {}, {}, {}
    positions = {}
    next_at = last_t = None
    wait = COMBAT_REORDER_TICKS if on_combat is not None else REORDER_TICKS
    for tick, block in _ordered(rows, wait):
        events = []
        for row in block:
            kind = row["kind"]
            if kind >= 3:
                events.append(row)
                continue
            idx = row["entity_index"]
            delete = row.get("delta_type") in ("delete", "leave", "destroy")
            create = row.get("delta_type") == "create"
            if kind == 2:
                if create or delete:
                    rules.clear()
                    positions.clear()
                if not delete:
                    rules.update(row)
            else:
                table = pawns if kind == 0 else controllers
                if (delete or create) and kind == 0 and positions:
                    positions = {s: v for s, v in positions.items() if v[1] != idx}
                if delete:
                    table.pop(idx, None)
                elif create:
                    table[idx] = row
                else:
                    table.setdefault(idx, {}).update(row)
        t = _game_time(rules, tick)
        if t is None:
            positions.clear()
            if last_t is not None:
                yield []  # invalidate the last frame on pause or clock loss
                next_at = last_t = None
            continue
        if last_t is not None and t < last_t:
            raise RuntimeError("clock_reversed")
        last_t = t
        due = next_at is None or t >= next_at
        if not due and not (events and on_combat is not None):
            continue
        sample = _sample(mid, tick, t, controllers, pawns)
        if on_combat is not None:
            _combat(mid, tick, t, events, sample, positions, on_combat)
        if due:
            next_at = (math.floor(t * SAMPLE_HZ) + 1) / SAMPLE_HZ
            yield sample


def frames(match_id: int, on_combat=None, *, authorize=None):
    """Yield 5 Hz seat lists. Incomplete lists indicate a gap, never fill forward.

    Only match codes are accepted. The URL returned by the public listing is
    passed back to the same API as query data. The client never visits it.
    Without a URL, only an explicit one-shot operator approval for this public
    6v6 game with an available seat can request spectating by match ID.
    Supply on_combat to get ordered contact callbacks before the corresponding
    5 Hz frame. Omit it to use the original three-table query. Never assume that
    callback arrival is aligned with the observer's rendered clock.
    """
    if type(match_id) is not int or match_id <= 0:
        raise ValueError("invalid_match_id")
    if on_combat is not None and not callable(on_combat):
        raise TypeError("invalid_combat_handler")
    try:
        address = _public_streams(match_id).get(match_id)
        if address is None:
            raise NotListed("missing")
        target = {"broadcast_url": address}
    except NotListed as exc:
        if not exc.can_request or authorize is None or not authorize(match_id):
            raise
        target = {"match_id": match_id}
    params = urlencode({"query": _query(on_combat is not None), **target})
    with _request("demo/live/query?" + params, "text/event-stream") as resp:
        if resp.headers.get_content_type() != "text/event-stream":
            raise RuntimeError("missing_sse")
        yield from _decode(match_id, _sse(resp), on_combat=on_combat)
