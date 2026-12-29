"""Read-only operator feed. Screen contact detection runs independently of the stream."""
from collections import deque
from email.utils import parsedate_to_datetime
from http.client import HTTPException
from urllib.error import HTTPError
import json, math, queue, time, threading
from pathlib import Path
import numpy as np
import broadcast
from forecast import Ranker, ZONES, suggest, COOLDOWN
from engine import Ensemble
from engagement import Tracker
from relay import csv_frames, sample_second, failure, packet, StatusText, localized_top
from locale_ui import tr

DATA=Path(__file__).resolve().parent/'testing'
NAMES=json.loads((DATA/'heroes.json').read_bytes())
CONFIG=json.loads((DATA/'settings.json').read_bytes())
THRESHOLD=float(CONFIG['threshold'])
KEY=CONFIG['key']


def seats_of(heroes,f):
    return [dict(slot=j+1,hero_id=int(h),team=2+j//6,
                 xyz=[round(float(v),2)for v in seat[:3]] if np.isfinite(seat[0])else None,
                 hp=int(seat[3]) if np.isfinite(seat[3])else None,
                 cap=int(seat[4]) if np.isfinite(seat[4])else None)
                 for j,(h,seat) in enumerate(zip(heroes,f))]


def minimal(rows):
    # Tracking continues if a previously unseen item/skill is present.
    found=[]
    for r in rows:
        try:
            s,team=int(r['slot']),int(r['team'])
            if not 1<=s<=12 or team!=2+(s-1)//6 or int(r['hero_id'])<=0:continue
            alive=int(r['alive'])
            if alive not in (0,1):continue
            xyz=[float(r[k])for k in 'xyz'] if alive else None
            if xyz and any(not math.isfinite(v)or abs(v)>40000 for v in xyz):continue
            found.append(dict(slot=s,team=team,hero_id=int(r['hero_id']),xyz=xyz,
                     hp=int(r['hp']) if r.get('hp') not in ('',None) else None,
                     cap=int(r['max_hp']) if r.get('max_hp')not in ('',None) else None))
        except (KeyError,ValueError,TypeError,OverflowError):continue
    return sorted(found,key=lambda v:v['slot']) if len({r['slot']for r in found})==12 else []


def model_scores(ensemble,frames,stamp,heroes):
    scores=ensemble.step(np.stack(frames),stamp)[KEY]
    return [dict(suggest(frames[-1],heroes,ZONES[j],frames[-3]),score=float(scores[j]))
            for j in np.argsort(-scores,kind='stable')[:3]]


class Structured:
    """Fight flags are processed at sensor rate, regardless of forecast availability."""
    def __init__(self,mid):
        self.mid=mid
        self.ranker=Ranker(DATA/'prior.npz')
        self.ensemble=Ensemble(DATA,[KEY])
        self.history=deque(maxlen=7)
        self.last_second=None
        self.tracker=Tracker()
        self.identity=None
        self.last_t=None
        self.upcoming=None
        self.forecast=None
        self.events=deque(maxlen=8192)

    def event(self,e):
        if e.get('match')==self.mid:
            self.events.append(e)

    def predict(self,second,heroes,frame):
        if second is None:return
        if frame is None or self.last_second!=second-1 or second<300:
            self.history.clear()
        self.last_second=second
        if frame is None or second<300:
            self.upcoming=None
            return
        self.history.append(frame)
        if len(self.history)==7:
            self.upcoming=(second,model_scores(self.ensemble,self.history,second,heroes))

    def direct(self,t,seats,second=None,frame=None):
        if self.last_t is not None and (t<self.last_t or t-self.last_t>1.5):
            self.clear()
        self.last_t=t
        heroes=tuple(s['hero_id']for s in seats)
        if heroes and self.identity and heroes!=self.identity:
            self.clear()
        if heroes:self.identity=heroes
        if len(seats)!=12:
            self.history.clear()
            self.upcoming=self.forecast=None
        else:self.predict(second,heroes,frame)
        # Do not expose a score before the corresponding decision second.
        if self.upcoming and self.upcoming[0]<=t:
            self.forecast=self.upcoming
            self.upcoming=None
        top=self.forecast[1] if self.forecast and 0<=t-self.forecast[0]<1.25 else []
        ready=[]
        while self.events and self.events[0]['t']<=t+.00001:
            raw=self.events.popleft()
            if t-raw['t']>1.1:continue
            v=next((r for r in seats if r['slot']==raw['victim']),None)
            if v:
                raw=dict(raw,hero=v['hero_id'])
                if raw.get('x') is None and v.get('xyz'):
                    raw.update(zip('xyz',v['xyz']))
            ready.append(raw)
        contacts=self.tracker.update(t,seats,ready)
        return dict(t=float(t),second=int(t),seats=seats,top=top,contacts=contacts,
                    remaining=max(0,7-len(self.history),306-int(t)),threshold=THRESHOLD,
                    model='ShiftCue-229',match=self.mid)

    def rows(self,rows):
        if not rows:
            self.clear()
            return None
        t=float(rows[0]['t'])
        if not math.isfinite(t) or not all(int(r['match_id'])==self.mid and float(r['t'])==t for r in rows):
            raise ValueError('invalid sample')
        seats=minimal(rows)
        second=sample_second(t)
        frame=None
        if second and seats:
            try:
                _,f,unknown=self.ranker.decode(rows)
                if not unknown:frame=f
            except (TypeError,ValueError,KeyError,OverflowError):pass
        return self.direct(t,seats,second,frame)

    def clear(self):
        self.history.clear()
        self.events.clear()
        self.tracker=Tracker()
        self.forecast=self.upcoming=self.last_t=self.last_second=self.identity=None


class Alerts:
    """Cooldown applies to the forecast counter only, never to contacts or the map."""
    def __init__(self):
        self.total=0;self.last=-100;self.focus=None;self.until=-100

    def show(self,rec,source):
        t=rec['t']
        top=rec['top']
        if t<self.last:
            self.last=-100
            self.focus=None
        if top and top[0]['score']>=rec['threshold']:
            self.focus=top[0];self.until=t+3.
        fresh=bool(top and top[0]['score']>=rec['threshold'] and t-self.last>=COOLDOWN)
        if fresh:
            self.last=t;self.total+=1
        focus=self.focus if self.focus and t<=self.until else None
        rec=dict(rec,top=localized_top(top))
        if focus:focus=localized_top([focus])[0]
        return dict(schema=2,source=source,state='ready'if top else 'tracking',
                    alert=fresh,forecast=focus,total=self.total,detail='',**rec)


def playback(demo,stop,pace=1.):
    source='demo' if demo else 'replay'
    actions=Alerts()
    def records():
        if demo:
            engine=Structured(156376917)
            pending=deque(json.loads((DATA/'combat.json').read_bytes()))
            for rows in csv_frames(DATA/'short.csv'):
                while pending and pending[0]['t']<=float(rows[0]['t']):
                    engine.event(pending.popleft())
                yield engine.rows(rows)
        else:
            with np.load(DATA/'replay.npz',allow_pickle=False)as z:
                engine=Structured(int(z['match']))
                heroes=tuple(map(int,z['heroes']))
                for t,f in zip(z['time'],z['frames'],strict=True):
                    yield engine.direct(float(t),seats_of(heroes,f),int(t),f)
    start=first=None
    for rec in records():
        if rec is None:continue
        if first is None:first=rec['t'];start=time.monotonic()
        if pace and stop.wait(max(0,start+(rec['t']-first)/pace-time.monotonic())):return
        yield actions.show(rec,source)


class VisualMemory:
    """Keep a visibly labelled trace of brief contacts; never feed it to prediction."""
    def __init__(self):
        self.past=[]
        self.prev=None
        self.clock=None

    def displayed(self,r,now):
        clock=r.get('clock')
        if (self.prev is None or not 0<now-self.prev<.65 or
            (self.clock is not None and (clock is None or not 0<=clock-self.clock<=1))):
            self.past=[]
        self.prev=now
        self.clock=clock
        if r.get('image') is None or r.get('state')=='paused':
            self.past=[]
            return []
        marks=[(now,c) for c in r['contacts']]
        for old,c in self.past:
            if now-old>.87 or len(marks)>=3:continue
            if all(math.hypot(c['u']-p['u'],c['v']-p['v'])>max(32,c['r']+p['r']-5) for _,p in marks):
                marks.append((old,c))
        self.past=marks
        return [v if ts==now else dict(v,recent=True)for ts,v in marks]


def from_screen(r,memory=None,stamp=None):
    scores=r.get('scores')or []
    top=[dict(zone=ZONES[i],score=float(scores[i]))for i in sorted(range(len(scores)),key=scores.__getitem__,reverse=True)[:3]]
    visible=r['image'] is not None
    return dict(schema=2,source='window',match=None,second=r.get('second'),model='vision-7.5',
           image=r['image'],seats=[],top=top,
           contacts=memory.displayed(r,stamp) if memory else (r.get('contacts',[]) if visible else []),
           alert=bool(r['alert']and r.get('sample',True)),threshold=r['threshold'],total=0,
           state=('ready'if top else 'tracking')if visible else 'waiting',detail=r.get('reason',''))


class SyncBuffer:
    """Delay structured frames until the visible clock catches up; never lead the image."""
    def __init__(self):
        self.history=deque(maxlen=950)
        self.arrivals=deque()
        self.last=-1
        self.updated=None

    def push(self,r,now):
        if r is None or (self.history and (r['t']<=self.history[-1]['t'] or r['t']-self.history[-1]['t']>1.5)):
            self.history.clear();self.arrivals.clear();self.last=-1
        if r is None:return
        self.history.append(r);self.updated=now
        self.arrivals.append((now,r['t']))
        while self.arrivals and now-self.arrivals[0][0]>13:self.arrivals.popleft()

    def take(self,now,clock=None,synchronized=True):
        if not self.history or now-self.updated>5:return None,tr('等待广播','Waiting for broadcast')
        last=self.history[-1]
        if synchronized:
            if clock is None:return None,tr('等待游戏时钟','Waiting for game clock')
            row=next((r for r in reversed(self.history) if r['t']<=clock+.00001),None)
            if not row or clock-row['t']>.45:
                return None,tr('广播差 %+.1f 秒','Broadcast offset %+.1fs')%(last['t']-clock)
        else:
            wall,game=self.arrivals[0]
            if now-wall<5 or abs((last['t']-game)-(now-wall))>3.5:return None,tr('跳过积压数据','Skipping old frames')
            if now-self.updated<.14:return None,'hold'
            row=last
        if row['t']<self.last:return None,tr('等待时钟恢复','Waiting for clock to resume')
        if row['t']==self.last:return None,'hold'
        if not synchronized and 0<=self.last<row['t'] and row['t']-self.last<4.0:
            # A short exchange can start and finish within a single SSE batch.
            # Preserve witnessed impacts only, identified explicitly as recent.
            sites=list(row['contacts'])
            for older in reversed(self.history):
                if older['t']<=self.last:break
                for p in older['contacts']:
                    if not p.get('confirmed') or p['t']<=self.last or row['t']-p['t']>3.25:continue
                    if any(math.hypot(q['x']-p['x'],q['y']-p['y'])<max(q['radius'],p['radius'])
                           and (q.get('confirmed') or q['kind']=='kill') for q in sites):continue
                    sites=[q for q in sites if math.hypot(q['x']-p['x'],q['y']-p['y'])>=p['radius']]
                    sites.append(dict(p,recent=True))
            sites.sort(key=lambda p:(p.get('confirmed',False),not p.get('recent'),p['strength']),reverse=True)
            row=dict(row,contacts=sites[:4])
        self.last=row['t']
        return row,''


def _retry_delay(exc,backoff):
    if isinstance(exc,broadcast.NotListed):
        return None if exc.reason=='wrong_mode' else backoff
    if isinstance(exc,HTTPError):
        if exc.code not in (404,408,410,425,429) and not 500<=exc.code<600:
            return None
        wait=max(backoff,60 if exc.code==429 else 0)
        hint=(exc.headers or {}).get('Retry-After','').strip()
        if hint:
            try:
                seconds=int(hint) if hint.isdecimal() else parsedate_to_datetime(hint).timestamp()-time.time()
                wait=min(threading.TIMEOUT_MAX,max(wait,math.ceil(seconds)))
            except (ValueError,TypeError,OverflowError,OSError):
                pass
        return wait
    if isinstance(exc,(OSError,HTTPException)):return backoff
    if isinstance(exc,RuntimeError) and str(exc) in (
            'stream_closed','stream_error','stream_imbalance','clock_reversed','missing_sse'):
        return backoff
    return None


class FeedRequest:
    """A click can interrupt a missing-URL wait, never an HTTP rate limit."""
    def __init__(self,mid):
        self.mid=mid
        self._lock=threading.Lock()
        self._clicked=threading.Event()
        self._offered=False
        self._permit=False
        self._next=0.

    def available(self,mid):
        with self._lock:
            return mid==self.mid and self._offered

    def cooling_down(self):
        with self._lock:
            return time.monotonic()<self._next

    def click(self,mid):
        with self._lock:
            if mid!=self.mid or not self._offered:return False
            self._offered=False
            self._clicked.set()
            return True

    def wait(self,stop,delay):
        until=time.monotonic()+delay
        with self._lock:
            self._clicked.clear()
            self._offered=time.monotonic()>=self._next
        while not stop.is_set():
            left=until-time.monotonic()
            if left<=0 or self._clicked.wait(min(left,.10)):break
        with self._lock:
            self._offered=False
            self._permit=self._clicked.is_set() and not stop.is_set()
            return self._permit

    def consume(self,mid):
        with self._lock:
            if not self._permit or self.mid!=mid:return False
            self._permit=False
            self._next=time.monotonic()+600
            return True

    def disarm(self):
        with self._lock:
            self._permit=False


def _receive(mid,stop,network,request=None):
    """One stream at a time, rechecking the same code on each new connection."""
    backoff=10;manual=False
    def authorize(code):
        return not stop.is_set() and request.consume(code)
    while not stop.is_set():
        offer=False
        try:
            processor=Structured(mid)
            options={'authorize':authorize} if manual else {}
            for rows in broadcast.frames(mid,on_combat=processor.event,**options):
                if stop.is_set():return
                record=processor.rows(rows)
                network.put((time.monotonic(),record),timeout=2)
                if record is not None:backoff=10
            network.put((-1.,StatusText('stream_ended')))
            return
        except Exception as exc:
            delay=_retry_delay(exc,backoff)
            reason=failure(exc)
            offer=isinstance(exc,broadcast.NotListed) and exc.can_request
            if offer and request and request.cooling_down():
                reason=StatusText('requested')
            if isinstance(exc,HTTPError):exc.close()
        finally:
            if manual:request.disarm()
        if stop.is_set():return
        if delay is None:
            network.put((-1.,reason))
            return
        network.put((time.monotonic()+delay,reason))
        manual=False
        if offer and request is not None and request.mid==mid:
            manual=request.wait(stop,delay)
        elif stop.wait(delay):return
        if stop.is_set():return
        backoff=min(60,2*backoff)
        network.put((0.,StatusText('requesting' if manual else 'reconnecting')))


def live(mid,stop,screen=None,request=None):
    """Capture and stream never block one another. Local contacts survive network loss."""
    network=queue.Queue(maxsize=300)
    visuals=deque(maxlen=2)
    cached=SyncBuffer()
    def camera():
        try:
            for row in screen():
                if stop.is_set():return
                visuals.append((time.monotonic(),row))
        except Exception as e:
            visuals.append((time.monotonic(),dict(failed=failure(e))))
    if screen:
        capture_task=threading.Thread(target=camera,daemon=True)
        capture_task.start()
    if mid:
        args=(mid,stop,network) if request is None else (mid,stop,network,request)
        threading.Thread(target=_receive,args=args,daemon=True).start()
    actions=Alerts()
    synced=bool(screen and mid)
    source='synced' if synced else 'window' if screen else 'broadcast'
    memory=VisualMemory()
    remote=None;serial=-1;last_sent=-20;last_remote=-20
    error='';retry_at=0.;start=time.monotonic()
    flashes=None;until=0.;count=0;last_clock=None
    while not stop.is_set():
        now=time.monotonic()
        for _ in range(128):
            try:stamp,item=network.get_nowait()
            except queue.Empty:break
            if isinstance(item,str):
                error=item;retry_at=stamp
                cached=SyncBuffer();remote=None
                actions.focus=None
                start=now
                break
            error='';retry_at=0.
            cached.push(item,stamp)
            if item is None:remote=None;actions.focus=None
        if retry_at<0 and not screen:
            yield packet(source,mid,'error',error)
            return
        status=error.resolve() if isinstance(error,StatusText) else error
        if retry_at>now:
            status+=tr(' · %d秒后重试',' · retry in %ds')%math.ceil(retry_at-now)
        elif mid and not error and now-(cached.updated or start)>45:
            status=tr('等待有效广播帧','Waiting for valid frames')
        if screen:
            if not visuals or now-visuals[-1][0]>1.5:
                if now-last_sent>1:
                    yield packet('window',mid,'waiting',tr('等待游戏窗口','Waiting for game window'))
                    last_sent=now
                stop.wait(.025);continue
            stamp,raw=visuals[-1]
            if 'failed' in raw:
                yield packet(source,mid,'error',raw['failed'])
                return
            if stamp==serial:
                stop.wait(.018);continue
            serial=stamp
            current=from_screen(raw,memory,stamp)
            if current['image'] is None or raw.get('clock') is None:
                remote=None;flashes=None
            if current['alert']:count+=1
            if current['alert']and current['top']:flashes=current['top'][0];until=now+3.
            current.update(total=count,forecast=flashes if now<until else None)
            if not mid:
                yield current
                last_sent=now
                continue
            sec=raw.get('clock')
            if sec is None or sec!=last_clock:remote=None
            last_clock=sec
            received,msg=cached.take(now,sec,True) if not status else (None,status)
            if received:
                remote=actions.show(received,'synced');last_remote=now
            if remote and sec is not None and now-last_remote<1.35 and current['image'] is not None:
                # Never draw inconsistent projected and observed rosters as two layers.
                view=dict(remote,image=current['image'],second=sec,clock_verified=True)
                if not view['contacts']:
                    view.update(contacts=current['contacts'])
                yield view
                remote=dict(remote,alert=False)
            else:
                current.update(match=mid,source='window',fallback=msg if msg!='hold' else tr('等待同步','Waiting for sync'),clock_verified=False)
                if sec is None and current.get('image') is not None:
                    current['waiting_clock']=True
                yield current
            last_sent=now
        else:
            received,msg=cached.take(now,synchronized=False) if not status else (None,status)
            if received:
                yield actions.show(received,'broadcast')
                last_sent=now
            elif msg!='hold' and now-last_sent>=1.:
                yield packet(source,mid,'waiting',msg)
                last_sent=now
            stop.wait(.05)
    if screen:
        capture_task.join(1.3)
