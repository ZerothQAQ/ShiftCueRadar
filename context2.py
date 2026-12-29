"""Same seven observations at deployment and in training. Agent slots stay aligned."""
import numpy as np
from forecast import zones,snapshot,temporal,ZONES

# Counts below are per (decision second, region), across the training games only.
CHECKS=('双方各至少三人靠近','双方各至少两人且有英雄掉血','最近敌对组合高差高于 400',
        '六秒内至少两名英雄净掉血','双方均有英雄两秒净掉血','同时有两名以上支援者靠近',
        '附近至少两名低血量英雄','附近两名英雄武器阶级领先元灵','附近两名英雄元灵阶级领先武器',
        '附近三名以上英雄已学大招','近两秒最近组合距离缩短 600 以上','两秒内原地拉开 600 以上')

def extended(f,axis,detail=False):
    basic=temporal(snapshot(f),axis)
    # Construct an enemy-pair anchor with an explicit validity mask.
    valid=np.isfinite(f[:,:,:3]).all(2)&(f[:,:,3]>0)
    p=np.where(valid[:,:,None],f[:,:,:3],0.)
    p[:,:,2]*=1.65
    pos=p[6:]; mask=valid[6:]; n=len(pos)
    seat=f[6:]
    left=pos[:,:6,None]
    right=pos[:,None,6:]
    delta=left-right
    centers=((left+right)*.5).reshape(n,36,3)
    code=zones(centers[:,:,0],centers[:,:,1])
    enemy=(mask[:,:6,None]&mask[:,None,6:]).reshape(n,36)
    d2=np.square(delta).sum(-1).reshape(n,36)
    pool=np.where((code[:,:,None]==ZONES)&enemy[:,:,None],d2[:,:,None],2e9)
    ix=pool.argmin(1)
    origin=centers[np.arange(n)[:,None],ix]
    anchor=pool.min(1)<5500**2
    valid_now=mask[:,:,None]&anchor[:,None]
    # Predicted support uses a fixed current anchor and past trajectory only.
    def distances(a):
        return np.sqrt(np.square(a[:,:,None]-origin[:,None]).sum(-1))
    gap=distances(pos)
    inside=(gap<2450)&valid_now
    close=(gap<4250)&valid_now
    ring=(gap>=1650)&(gap<5000)&valid_now
    hp=seat[:,:,3];cap=seat[:,:,4]
    pct=np.nan_to_num(hp/np.maximum(cap,1),nan=0.).clip(0,1)
    feats=[]; triggers=[]
    def two(v):
        a,b=v[:,:6].sum(1),v[:,6:].sum(1)
        feats.extend((np.minimum(a,b),a+b))
    def total(v):feats.append(v.sum(1))
    def third(d,m):
        z=np.where(m,d,8000)
        a,b=np.partition(z[:,:6],2,axis=1)[:,2],np.partition(z[:,6:],2,axis=1)[:,2]
        feats.extend((np.maximum(a,b),np.minimum(a,b)))
    third(gap,valid_now)
    for r in (1100,1700,3200):
        two((gap<r)&valid_now)
    two((pct[:,:,None]<.6)&close)
    two((pct[:,:,None]>.75)&close)
    two((seat[:,:,5,None]==1)&close)
    total((seat[:,:,12,None]>=2)&close)
    # Heroes whose current skill ranks and loadout specialize near a developing fight.
    diff=seat[:,:,6]-seat[:,:,7]
    gun=(diff[:,:,None]>=3)&close
    spirit=(diff[:,:,None]<=-3)&close
    two(gun);two(spirit)
    for a in (seat[:,:,8],np.nan_to_num(seat[:,:,9:12]).max(2),cap/1000):
        two(np.where(close,a[:,:,None],0.))
    two((abs(pos[:,:,2,None]-origin[:,None,:,2])<300)&close)
    two((abs(pos[:,:,2,None]-origin[:,None,:,2])>=650)&close)
    # Count distinct opposing heroes and components that are already in range.
    pair_distance=np.where(enemy,d2,2e9).reshape(n,6,6)
    nearest=np.concatenate([pair_distance.min(2),pair_distance.min(1)],axis=1)
    for r in (900,1650,2450):
        two((nearest[:,:,None]<r*r)&close)
    damage={};moving={}
    for lag in (2,6):
        past=slice(6-lag,len(f)-lag)
        observed=valid[past]&mask
        prior=distances(p[past])
        # A health drop can be damage from any source. Do not infer a PvP hit.
        loss=np.where(observed,(f[past,:,3]-hp)/np.maximum(1,cap),0.).clip(-1,1)
        loss=np.nan_to_num(loss)
        valid_motion=observed[:,:,None]&valid_now
        approach=np.where(valid_motion,(prior-gap)/lag,0.)
        support=(approach>155)&ring
        moving[lag]=support
        two(support)
        two((approach < -165)&close)
        two((approach > 95)&inside)
        total((approach>245)&(gap<5000)&valid_motion&(seat[:,:,5,None]==1))
        two((approach>155)&ring&(pct[:,:,None]>.6))
        projected=np.maximum(0,gap-approach.clip(-475,475)*3)
        third(projected,valid_motion)
        two((projected<1800)&valid_motion)
        hurt=(loss[:,:,None]>.035)&close
        damage[lag]=hurt
        two(hurt)
        two((loss[:,:,None]>.12)&close)
        two((loss[:,:,None]<-.04)&close)
        two((loss[:,:,None]>.035)&inside)
        two(np.where(close,np.maximum(0,loss)[:,:,None],0.))
        total((loss[:,:,None]>.035)&(approach<0)&close)
        total((loss[:,:,None]>.035)&(nearest[:,:,None]<1600**2)&close)
        total(support & (nearest[:,:,None]>1800**2))
        total((gap<2000)&(prior>=2000)&valid_motion)
        total((gap>2100)&(prior<=2100)&valid_motion)
        total((gap<4000)&(prior>4000)&valid_motion)
        # Drop all changes across respawn, even if a unit reused a slot.
        prior_pos=p[past]
        a=ix//6;b=ix%6+6;u=np.arange(n)[:,None]
        prev_pair=np.linalg.norm(prior_pos[u,a]-prior_pos[u,b],axis=2)
        approach_pair=np.where(anchor & observed[u,a] & observed[u,b],prev_pair-basic[:,:,9],0.)
        feats.append(approach_pair)
        if lag==2:pair2=approach_pair
    for lag in (1,3,4):
        past=slice(6-lag,len(f)-lag)
        moved=valid[past]&mask
        loss=np.where(moved,(f[past,:,3]-hp)/np.maximum(1,cap),0.)
        two((loss[:,:,None]>.035)&close)
    dist_change=np.where(valid[4:-2]&mask,np.linalg.norm(pos-p[4:-2],axis=2),0.)
    two((dist_change[:,:,None]>900)&close)
    # Compare this instant to its past: sustained activity, transit and reversals.
    for col in (3,4,9,11,12,14,17,19):
        vals=basic[:,:,col]
        feats.append(vals-(basic[:,:,col+39]*1.75-basic[:,:,col+78]*.75))
    x=np.concatenate([basic,np.stack(feats,axis=2).astype('f')],axis=2)
    if not np.isfinite(x).all():raise ValueError('non-finite feature')
    if not detail:return x
    triggers=[basic[:,:,3]>=3,(basic[:,:,3]>=2)&damage[2].any(1),
              (basic[:,:,10]>400)&anchor,damage[6].sum(1)>=2,
              damage[2][:,:6].any(1)&damage[2][:,6:].any(1),moving[2].sum(1)>=2,
              ((pct[:,:,None]<.45)&close).sum(1)>=2,gun.sum(1)>=2,spirit.sum(1)>=2,
              ((seat[:,:,5,None]==1)&close).sum(1)>=3,pair2>=600,pair2<=-600]
    return x,np.stack(triggers,axis=2).sum((0,1))
