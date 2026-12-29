"""Anonymous minimap observation, V6 point detection and V7.5 local_lr.

Input is a caller-supplied BGR map crop. Nothing here captures the screen,
opens game files, launches a client, alters the working directory or trains.
Team 0 is orange, team 1 is blue. All features use previous observations only.
"""
from collections import deque
from pathlib import Path
import hashlib
import io
import math
import cv2
import numpy as np
from locale_ui import tr
from . import vision_math as vm

APP=Path(__file__).resolve().parent
ZONES=tuple(int(n)for n in vm.ZONES)
WEIGHTS_SHA='7663fe0a3550ffec41ff9ea960af7aa402d8872d61b349ad37086278a7a5da15'
HISTORY=11
COOLDOWN=15
MIN_SECONDS=300

def world(points):
    """Convert rounded native crop pixels to V7.5 input, never pad missing players."""
    x=np.full((12,2),np.nan,'f')
    n=[0,0]
    for side,u,v in points:
        x[6*side+n[side]]=((u-.5)*300/281-143.5)/.01265,(149.5-(v-1.5)*310/290)/.01265
        n[side]+=1
    return x

def features(history,game_second):
    """Same ordering and arithmetic as V7.5 inputs(), evaluated on one 11-second prefix."""
    if history.shape!=(11,12,2):raise ValueError(tr('需要 11 帧历史点列','Expected 11 frames of marker history'))
    now,*earlier=vm.snapshot(history[[10,8,5,0]])
    visible=np.isfinite(history[-1,:,0]).sum()
    cols=[*now.T,np.full(9,visible/12.),vm.ZONES!=22,np.full(9,game_second/1800.)]
    for old in earlier:
        delta=now-old
        cols.extend([delta[:,0],delta[:,3],delta[:,2],np.minimum(now[:,0],old[:,0]),
                     np.abs(delta[:,0])+np.abs(delta[:,1])])
    pressure=np.stack(cols,axis=-1).astype('f')
    motion=vm.motion(history,False)[0]
    local=vm.extract(history)[0][0]
    return np.concatenate([pressure,motion,local],axis=1)

class Engine:
    def __init__(self):
        data=(APP/'vision_weights.npz').read_bytes()
        if hashlib.sha256(data).hexdigest()!=WEIGHTS_SHA:
            raise ValueError(tr('观战助手模型文件校验失败','Minimap model verification failed'))
        with np.load(io.BytesIO(data),allow_pickle=False)as z:
            self.model={k:z[k]for k in z.files}
        self.threshold=float(self.model['threshold'])
        self.tree_ids=np.arange(len(self.model['value']))
        self.reset()

    def reset(self):
        self.history=deque(maxlen=HISTORY)
        self.timing=deque(maxlen=HISTORY)
        self.previous=None
        self.previous_tick=None
        self.last_advance=None
        self.last_alert=-math.inf
        self.last_alert_tick=-math.inf

    def _proba(self,x):
        """Evaluate the 80 shallow numeric trees without importing sklearn or unpickling."""
        d=self.model
        rows=np.arange(len(x))[:,None]
        cols=self.tree_ids
        idx=np.zeros((len(x),len(cols)),dtype=np.intp)
        for _ in range(int(d['depth'])):
            left=x[rows,d['feature_idx'][cols,idx]]<=d['num_threshold'][cols,idx]
            idx=np.where(left,d['left'][cols,idx],d['right'][cols,idx])
        y=d['baseline']+d['value'][cols,idx].sum(axis=1)
        return 1/(1+np.exp(-y))

    def detect(self,bgr,occlusion=False):
        """Return current observed markers in crop pixels. None denotes an absent/invalid map."""
        if not isinstance(bgr,np.ndarray) or bgr.shape!=(292,282,3) or bgr.dtype!=np.uint8:
            return None
        frame=vm.prep(bgr)
        if not vm.visible(frame) and not (occlusion and vm.base_occluded(bgr)):return None
        candidates,x=vm.features(frame)
        if not candidates:return []
        raw=vm.band(candidates,self._proba(x))
        # V7.5 packs the six observation slots of each side separately.
        return [vm.native(pt)[:3]for side in (0,1)for pt in raw if pt[0]==side]

    def predict(self,history,game_second):
        x=features(history,game_second)
        d=self.model
        score=np.clip((x-d['mu'])/d['sd'],-5.,5.)@d['coef']+d['bias']
        return (1./(1.+np.exp(-score))).tolist()

    def step(self,bgr,game_second,now,allow_alert=True):
        """Sample at roughly 1 Hz. 'points' is current; scores use the 11 prior frames."""
        return self.step_points(self.detect(bgr),game_second,now,allow_alert)

    def step_points(self,detected,game_second,now,allow_alert=True):
        """Use an already processed 5 Hz marker frame at a trusted second boundary."""
        pts=detected or []
        counts=[sum(pt[0]==s for pt in pts)for s in (0,1)]
        result=dict(state='unknown',counts=counts,points=pts,zone=None,scores=[0.]*9,
                    threshold=self.threshold,alert=False,warmup=HISTORY,reason='')
        def blocked(reason):
            result['reason']=reason
            return result
        if detected is None:
            self.history.clear()
            return blocked(tr('未识别小地图','Minimap not detected'))
        if not (isinstance(game_second,(int,float,np.integer,np.floating)) and math.isfinite(game_second)
                and 0<=game_second<86400 and isinstance(now,(int,float,np.integer,np.floating))
                and math.isfinite(now)):
            self.history.clear()
            return blocked(tr('等待赛时','Waiting for game time'))
        tick=int(game_second)
        if self.previous is not None:
            elapsed=now-self.previous
            delta=tick-self.previous_tick
            if elapsed<=0 or elapsed>1.85 or delta<0 or delta>2:
                self.history.clear()
                self.last_advance=now
                if delta<0:self.last_alert_tick=-math.inf
            elif elapsed<.55:
                result['warmup']=max(0,HISTORY-len(self.history))
                return blocked(tr('等待下一秒','Waiting for the next second'))
        if tick!=self.previous_tick:self.last_advance=now
        self.previous=now
        self.previous_tick=tick
        if now-self.last_advance>=1.9:
            self.history.clear()
            return blocked(tr('赛时暂停','Game clock paused'))
        if len(self.history)<HISTORY:
            self.timing.append((tick,now))
            self.history.append(world(pts))
            result['warmup']=HISTORY+1-len(self.history)
            if min(counts)<1 or sum(counts)<4:return blocked(tr('可见点过少','Too few visible markers'))
            result['state']='warming'
            return blocked(tr('正在采集走位','Tracking movement'))
        before=np.stack(self.history)
        old_tick,old_time=self.timing[0]
        self.timing.append((tick,now))
        self.history.append(world(pts))
        result['warmup']=0
        if abs((tick-old_tick)-(now-old_time))>2.1:
            return blocked(tr('请保持正常播放速度','Use normal playback speed'))
        prior=np.isfinite(before[:,:,0]).reshape(HISTORY,2,6).sum(axis=2)
        if min(counts)<1 or sum(counts)<4 or prior[-1].min()<1 or prior[-1].sum()<4:
            return blocked(tr('可见点过少','Too few visible markers'))
        if (prior.min(1)>0).sum()<7:return blocked(tr('可见历史不足','Need more marker history'))
        scores=self.predict(before,tick)
        if not np.isfinite(scores).all():
            self.history.clear()
            result['warmup']=HISTORY
            return blocked(tr('分数不可用','Score unavailable'))
        idx=int(np.argmax(scores))
        result.update(state='ready',scores=scores,zone=ZONES[idx])
        if not allow_alert:return blocked(tr('等待时钟恢复','Waiting for the clock to resume'))
        if tick<MIN_SECONDS:return blocked(tr('前五分钟仅观察','Tracking only until 5:00'))
        if min(counts)<2 or sum(counts)<6 or prior[-1].min()<2 or prior[-1].sum()<6:
            return blocked(tr('可见点较少，仅观察','Few visible markers · tracking only'))
        if scores[idx]<self.threshold:return result
        if now-self.last_alert<COOLDOWN or tick-self.last_alert_tick<COOLDOWN:
            return blocked(tr('提醒冷却中','Alert cooldown'))
        self.last_alert=now;self.last_alert_tick=tick
        result['alert']=True
        return result
