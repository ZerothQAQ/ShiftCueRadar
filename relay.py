"""Machine-readable local director feed. Python 3.10+ and numpy.

python relay.py --list
python relay.py --match 123456789 --udp 17841
python relay.py --stdin --model temporal.npz
python relay.py --simulate
Each stdin line is a 12-seat JSON array using broadcast._sample's schema at 5 Hz.
Output is one JSON object per line or UDP datagram. Match IDs, never spectator URLs.
An unaligned stream reports the broadcast's time, never a promise of on-screen lead.
"""
import os
for _key in ('OMP_NUM_THREADS','OPENBLAS_NUM_THREADS','MKL_NUM_THREADS'):
    os.environ[_key]='1'
import argparse
import collections
import csv
import hashlib
import itertools
import json
import math
from pathlib import Path
import queue
import socket
import sys
import threading
import time
from urllib.error import HTTPError
import numpy as np
import broadcast
from forecast import Director, Ranker, WIDTH, ZONES
from locale_ui import tr, english


def packet(source, mid, state, detail='', **values):
    result = dict(schema=1, source=source, match=mid, second=None, state=state,
                  detail=detail, alert=False, top=[], total=0, hero=None)
    result.update(values)
    return result


def csv_frames(path):
    with open(path, encoding='utf-8-sig',newline='') as file:
        data = csv.DictReader(file)
        for _,frame in itertools.groupby(data, key=lambda r:(r['match_id'],r['tick'])):
            yield list(frame)


def scripted_frames():
    # Deterministic geometry for testing the ranking protocol, no player data.
    for tick in range(1800,2050):
        t=tick/5+.01
        spread=max(410,8000-450*(t-360))
        yield [dict(match_id=0,t=t,slot=j+1,hero_id=j+1,team=2+j//6,alive=1,
                    x=(spread+180*(j%3))*(1 if j<6 else -1),y=500*(j%6-2),z=60*(j%2),
                    hp=1200,max_hp=1400,ult_trained=True) for j in range(12)]


def sample_second(t):
    # The training matrix uses index t*5-1 whose 200 ms bucket ends at t-.2.
    bucket=math.floor(float(t)*5)+1
    return (bucket+1)//5 if bucket%5==4 else None


def ticks(samples, model, mid=None):
    for rows in samples:
        if not isinstance(rows,list) or len(rows)!=12:
            yield None
            continue
        code=int(rows[0]['match_id'])
        if mid is None:
            mid=code
        if code!=mid:
            raise ValueError('match changed')
        second=sample_second(rows[0]['t'])
        if second is None:
            continue
        try:
            heroes,frame,unknown=model.decode(rows)
        except (ValueError,TypeError,OverflowError,KeyError):
            yield None
            continue
        if unknown:
            yield None
            continue
        yield code,second,heroes,frame


def process(director, source, sample, allowed=True):
    code,second,heroes,frame=sample
    decision=director.step(second,heroes,frame,issue=allowed)
    result=packet(source,code,decision.pop('state'),**decision)
    result['top']=localized_top(result['top'])
    result['seats']=[dict(slot=j+1, hero_id=int(h), team=2+j//6,
         xyz=[round(float(v),1) for v in f[:3]] if np.isfinite(f[0]) else None,
         hp=int(f[3]) if np.isfinite(f[3]) else None, cap=int(f[4]) if np.isfinite(f[4]) else None)
         for j,(h,f) in enumerate(zip(heroes,frame))]
    return result


def localized_top(sites):
    """Translate the verified scorer's display text without changing cached data."""
    if not english():
        return sites
    def translate(reason):
        return (reason.replace('敌距 ', 'Enemy distance ').replace('高差 ', 'Height difference ')
                .replace('两秒接近 ', 'Distance closed in 2s · ')
                .replace(' 人低血量', ' low on HP').replace(' 人已学大招', ' with ultimate unlocked'))
    return [dict(site,reasons=[translate(reason) for reason in site['reasons']])
            if 'reasons' in site else site for site in sites]


def playback(samples,model,source,stop,rate=0):
    director=Director(model)
    previous=None
    for sample in samples:
        if stop.is_set():
            return
        if sample is None:
            director.reset()
            if previous is not None:
                yield packet(source,None,'stale',tr('席位或装备不完整','Missing player or item data'),total=director.total)
            previous=None
            continue
        if rate and previous is not None and stop.wait(1/rate):
            return
        previous=sample[1]
        yield process(director,source,sample)


class Timing:
    """Only dispatch the current game second. Keep future broadcast rows in RAM."""
    def __init__(self, synced):
        self.synced=synced
        self.history=collections.deque()
        self.cache={}
        self.last=-1
        self.hud=None
        self.hud_stamp=-100.
        self.arrival=-100.

    def push(self,sample,now):
        second=sample[1]
        if self.cache and second!=next(reversed(self.cache))+1:
            self.history.clear()
            self.cache.clear()
        self.cache[second]=sample
        if len(self.cache)>185:
            del self.cache[next(iter(self.cache))]
        self.arrival=now
        self.history.append((second,now))
        while self.history and now-self.history[0][1]>12:
            self.history.popleft()

    def clock(self,second,now):
        self.hud=second
        self.hud_stamp=now

    def take(self,now):
        if not self.cache or now-self.arrival>5:
            return None,'stale'
        end=next(reversed(self.cache))
        if self.synced:
            if self.hud is None or now-self.hud_stamp>1.6:
                return None,'clock'
            target=self.hud
            if target not in self.cache:
                return None,'delay'
        else:
            # Reject startup backlog. Coalesce burst transfers into the newest sample.
            _,first=self.history[0]
            elapsed=now-first
            span=end-self.history[0][0]
            if now-self.arrival<.22:
                return None,'hold'
            if elapsed<6 or abs(span-elapsed)>3.3:
                return None,'buffer'
            target=end
        if target<=self.last:
            return None,'hold'
        self.last=target
        return self.cache[target],'ok'


_MESSAGES={
    'rate_limit': ('广播查询限流','Rate limited'),
    'denied': ('广播访问被拒绝','Broadcast access denied'),
    'missing': ('活动列表暂未找到本局','Match not listed yet'),
    'url_only': ('已有广播，待确认对局','Checking match'),
    'no_url': ('已找到12人局，等待广播','6v6 found, no feed yet'),
    'full': ('观战席已满，等公开广播','No free spectator slots'),
    'requesting': ('正在请求本局广播','Requesting this match'),
    'requested': ('已请求，等待公开广播','Requested, awaiting feed'),
    'displaced': ('连接被替换，请检查其他雷达','Stream replaced. Check other instances'),
    'incomplete': ('等待12人名单','Waiting for 12 players'),
    'wrong_mode': ('此模式不支持，请核对局码','Unsupported mode · check ID'),
    'invalid_url': ('本局广播地址无效','Invalid feed address'),
    'unlisted': ('等待公开广播','Waiting for public feed'),
    'fields': ('数据字段异常','Invalid data fields'),
    'timeout': ('连接超时','Connection timed out'),
    'connection': ('连接或读写失败','Connection or I/O error'),
    'stream_ended': ('广播已结束','Broadcast ended'),
    'stream_closed': ('广播连接中断','Broadcast disconnected'),
    'stream_error': ('广播服务异常','Broadcast error'),
    'stream_imbalance': ('广播数据不同步','Feed out of sync'),
    'clock_reversed': ('广播时钟回退','Clock moved back'),
    'missing_sse': ('广播暂不可用','Broadcast unavailable'),
    'invalid_stream_row': ('广播数据格式异常','Invalid broadcast data'),
    'oversized_row': ('广播数据行超长','Broadcast row too large'),
    'oversized_listing': ('对局列表过大','Match list too large'),
    'invalid_listing': ('对局列表异常','Invalid match list'),
    'reconnecting': ('正在重新查询本局','Rechecking match'),
}


class StatusText(str):
    """Retain a language-neutral key across retries. JSON still receives a string."""
    def __new__(cls,code):
        value=super().__new__(cls,tr(*_MESSAGES[code]))
        value.code=code
        return value

    def resolve(self):
        return tr(*_MESSAGES[self.code])

    def __getnewargs__(self):
        return (self.code,)


def failure(exc):
    if isinstance(exc,HTTPError):
        if exc.code==409:return StatusText('displaced')
        if exc.code==429:return StatusText('rate_limit')
        if exc.code in (401,403):return StatusText('denied')
        return 'HTTP '+str(exc.code)
    if isinstance(exc,broadcast.NotListed):
        return StatusText(exc.reason if exc.reason in _MESSAGES else 'unlisted')
    if isinstance(exc,(KeyError,IndexError)):return StatusText('fields')
    if isinstance(exc,TimeoutError):return StatusText('timeout')
    if isinstance(exc,OSError):return StatusText('connection')
    if isinstance(exc,RuntimeError) and str(exc).isidentifier():
        return StatusText(str(exc)) if str(exc) in _MESSAGES else str(exc)[:50]
    return type(exc).__name__


def live(mid,model,stop,clock_source=None):
    """One public subscription. No match substitution or silent fallback on error."""
    source='synced' if clock_source else 'broadcast'
    events=queue.Queue(maxsize=512)
    director=Director(model)
    gate=Timing(bool(clock_source))

    def produce(name, iterator):
        try:
            for value in iterator:
                if stop.is_set():
                    break
                events.put((name,value,time.monotonic()),timeout=2)
            events.put(('ended',None,0))
        except Exception as exc:
            events.put(('error',failure(exc),0))

    def start(name,iterator):
        threading.Thread(target=produce,args=(name,iterator),daemon=True).start()

    start('frame',ticks(broadcast.frames(mid),model,mid))
    if clock_source:
        start('clock',clock_source())
    messages=dict(stale=('等待完整的 12 席广播数据','Waiting for 12 players'),
                  delay=('广播与画面赛时不一致','Broadcast and game clocks differ'),
                  clock=('等待原生观战窗口及连续赛时','Waiting for the spectator clock'),
                  buffer=('广播缓冲中，跳过积压帧','Buffering · skipping old frames'))
    last_event=time.monotonic()
    announced=0.
    last_state=''
    yield packet(source,mid,'waiting',tr('正在连接公开观战广播','Connecting to public broadcast'))
    while not stop.is_set():
        try:
            kind,value,stamp=events.get(timeout=.09)
        except queue.Empty:
            kind='idle'
        if kind in ('error','ended'):
            yield packet(source,mid,kind,value or '',total=director.total)
            return
        if kind=='frame':
            if value is None:
                gate=Timing(bool(clock_source))
                director.reset()
            else:
                last_event=stamp
                gate.push(value,stamp)
        if kind=='clock':
            gate.clock(value,stamp)
        if not events.empty():
            continue
        now=time.monotonic()
        if now-last_event>45:
            yield packet(source,mid,'error',tr('45 秒无完整数据，检查局码、网络或装备版本',
                        'No complete data for 45s. Check match ID, network and item version.'),total=director.total)
            return
        current,status=gate.take(now)
        if not current:
            if status!='hold' and (status!=last_state or now-announced>1):
                detail=tr(*messages[status])
                if status=='delay' and gate.hud is not None and gate.cache:
                    detail+=tr(' (%+d 秒)',' (%+ds)')%(next(reversed(gate.cache))-gate.hud)
                yield packet(source,mid,'stale' if status in ('stale','delay','clock') else 'waiting',
                             detail,total=director.total)
                announced=now
                last_state=status
            continue
        # If a transfer was bursty, warm up silently from past seconds only.
        second=current[1]
        if director.second!=second-1:
            director.reset()
            for t in range(second-6,second):
                if t in gate.cache:
                    _,_,heroes,frame=gate.cache[t]
                    director.step(t,heroes,frame,issue=False)
        result=process(director,source,current)
        result['clock_verified']=bool(clock_source)
        last_state='ok'
        yield result


class Writer:
    def __init__(self,port=None):
        self.port=port
        if port is not None and not 1024<=port<=65535:
            raise ValueError('UDP port')
        self.sock=socket.socket(socket.AF_INET,socket.SOCK_DGRAM) if port else None

    def emit(self,record):
        line=json.dumps(record,ensure_ascii=False,separators=(',',':'),allow_nan=False)
        if sys.stdout:
            print(line, flush=True)
        if self.sock:
            self.sock.sendto(line.encode('utf8'),('127.0.0.1',self.port))

    def close(self):
        if self.sock:
            self.sock.close()


def bundled_model():
    root=Path(sys.executable).resolve().parent if getattr(sys,'frozen',False) else Path(__file__).resolve().parent
    path=root/'temporal.npz'
    if not path.is_file():
        return None
    if path.stat().st_size>500000 or hashlib.sha256(path.read_bytes()).hexdigest() != (
            'e5cc0d5784e23f4eba0ea2f634f7d8b6ca014de7b06b48844db407645e04d999'):
        raise RuntimeError('unverified_adjacent_model')
    return path


def main():
    cli=argparse.ArgumentParser()
    inputs=cli.add_mutually_exclusive_group(required=True)
    inputs.add_argument('--list',action='store_true')
    inputs.add_argument('--match',type=int)
    inputs.add_argument('--csv',type=Path)
    inputs.add_argument('--stdin',action='store_true')
    inputs.add_argument('--simulate',action='store_true')
    cli.add_argument('--udp',type=int)
    cli.add_argument('--model',type=Path)
    cli.add_argument('--rate',default=0.,type=float)
    cli.add_argument('--limit',default=0,type=int)
    args=cli.parse_args()
    if sys.stdout and hasattr(sys.stdout,'reconfigure'):
        sys.stdout.reconfigure(encoding='utf8')
    writer=Writer(args.udp)
    stop=threading.Event()
    try:
        if args.list:
            writer.emit(dict(matches=broadcast.list_matches()))
            return 0
        model=Ranker(args.model or (None if args.simulate else bundled_model()))
        if args.match is not None:
            feed=live(args.match,model,stop)
        else:
            rows=scripted_frames() if args.simulate else (csv_frames(args.csv) if args.csv
                     else (json.loads(line) for line in sys.stdin if line.strip()))
            feed=playback(ticks(rows,model),model,'demo' if args.simulate else 'replay',stop,args.rate)
        produced=0
        for message in feed:
            writer.emit(message)
            if message['state']=='error':
                return 1
            produced+=int(message['state']=='ready')
            if args.limit and produced>=args.limit:
                break
        if not produced:
            writer.emit(dict(state='error',detail='no_complete_interval',alert=False))
            return 1
        return 0
    except KeyboardInterrupt:
        return 130
    except Exception as exc:
        writer.emit(dict(state='error',detail=failure(exc),alert=False))
        return 1
    finally:
        stop.set()
        writer.close()


if __name__=='__main__':
    raise SystemExit(main())
