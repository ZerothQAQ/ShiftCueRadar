"""V7.5 inference kernels copied from the validated local observer snapshot."""

import math
import cv2
import numpy as np

SIDE=(300,310)

def kernel():
    y,x=np.ogrid[-12:13,-12:13]
    r=(x*x+y*y)**.5
    def ring(radius,sd):
        m=np.exp(-((r-radius)/sd)**2)
        return m/m.sum()
    k=ring(8,1.45)-.47*ring(4.7,1.65)-.38*ring(11,1.3)
    return k.astype('f')
FILT=kernel()
def scores(frame):
    b,g,r=cv2.split(frame.astype('f'))
    orange=np.clip((r-b-45)/115,0,1)*np.clip((g-b-5)/52,0,1)*np.clip((r-g+10)/58,0,1)
    blue=np.clip((b-r-33)/80,0,1)*np.clip((b-g-9)/49,0,1)
    for c in (orange,blue):
        yield cv2.filter2D(c,-1,FILT)

DY,DX=np.mgrid[-10:11,-10:11]
RR=np.hypot(DX,DY)
RINGS=[RR<=4,(RR>4)&(RR<=6),(RR>6)&(RR<9),RR>=9]
def features(frame):
    # Candidate generation and image features never see the replay labels or timestamps.
    heat=list(scores(frame));B,G,R=cv2.split(frame.astype('f'))
    O=np.clip((R-B-38)/120,0,1)*np.clip((G-B-2)/62,0,1)
    A=np.clip((B-R-30)/80,0,1)*np.clip((B-G-3)/51,0,1)
    lum=(R+G+B)/3/255
    edge=cv2.magnitude(cv2.Sobel(lum,-1,1,0),cv2.Sobel(lum,-1,0,1))
    all_points=[];feat=[]
    for team,m in enumerate(heat):
        y,x=np.nonzero((m>=cv2.dilate(m,np.ones((7,7),'uint8')))&(m>.052))
        keep=((x-143)**2+(y-146)**2<130**2)&(y<263)&(y>14)
        y,x=y[keep],x[keep]
        if not len(x):continue
        ii=m[y,x].argsort()[-58:]
        y,x=y[ii],x[ii]
        all_points.extend((team,int(a),int(b))for a,b in zip(x,y))
        row=[m[y,x],heat[1-team][y,x]]
        for pixel in ((O,A)[team],(A,O)[team],lum,edge):
            patch=pixel[y[:,None,None]+DY,x[:,None,None]+DX]
            for mask in RINGS:
                vv=patch[:,mask]
                row.extend((vv.mean(axis=1),vv.std(axis=1),vv.max(axis=1),(vv>.3).mean(axis=1)))
        feat.append(np.stack(row,axis=1))
    return all_points,np.vstack(feat)if feat else np.empty((0,66))
def band(pairs,score,cut=.5):
    keep=[]
    for n in np.argsort(score)[::-1]:
        if score[n]<cut:break
        team,x,y=pairs[n]
        same=[q for q in keep if q[0]==team]
        if len(same)<6 and all((x-q[1])**2+(y-q[2])**2>=8.5**2 for q in same):
            keep.append([team,x,y,float(score[n])])
    return keep

def visible(im):
    # Presence of both bases at known places is required for this HUD layout.
    b,g,r=cv2.split(im.astype('f'))
    return bool(((b-r>60)&(b-g>36)&(b>150))[13:51,128:188].sum()>=150 and
                ((r-b>65)&(g-b>40)&(r>140))[226:274,103:149].sum()>=90)

def base_occluded(native):
    """Narrow continuity check for a base covered by several opponent markers.

    Use only after a verified frame, with a readable clock. Require the upper
    base, all three upper gate silhouettes and some remaining lower-base ink.
    A solid blue rectangle has no silhouette and fails the upper occupancy bound.
    """
    b,g,r=cv2.split(native.astype('f'))
    blue=((b-r>60)&(b-g>35)&(b>150))
    orange=((r-b>65)&(g-b>40)&(r>140))
    return (400 <= blue[14:49,120:180].sum() <= 1050
            and orange[213:260,96:140].sum() >= 65
            and all(38 <= blue[y-9:y+9,x-9:x+9].sum() <= 195
                    for x,y in ((72,83),(150,101),(210,82))))

def project(x,y):
    return 1+(143.5+.01265*x)*281/300-.5,2+(149.5-.01265*y)*290/310-.5

def prep(img):
    if img is None or img.shape!=(292,282,3):raise ValueError('wrong crop')
    return cv2.resize(img[-290:,-281:],SIDE)

def native(pt):
    team,x,y,q=pt
    return [int(team),round(1+(x+.5)*281/300-.5,4),round(2+(y+.5)*290/310-.5,4),float(q)]

ANCHORS=np.array([(x,y) for y in range(-9000,9001,3000) for x in range(-9000,9001,3000)],dtype="f")
ZONES=np.array([11,12,13,21,22,23,31,32,33])
GROUPS=[np.flatnonzero((3-np.searchsorted([-3584,3584],ANCHORS[:,1],side="right"))*10+1+np.searchsorted([-3584,3584],ANCHORS[:,0],side="right")==z)for z in ZONES]

def snapshot(points):
    # Team maxima at common spatial anchors. No slot joins between frames.
    n=len(points)
    parts=[]
    for chunk in range(0,n,512):
        p=points[chunk:chunk+512]
        d2=((p[:,None]-ANCHORS[None,:,None])**2).sum(-1)
        d2=np.nan_to_num(d2,nan=1e10)
        def mass(scale):
            w=np.exp(-d2/(2*scale**2)).reshape(len(p),len(ANCHORS),2,6).sum(-1,dtype='d')
            return w.min(-1),w.max(-1)
        both,peak=mass(2100)
        inner,_=mass(1100);outer,_=mass(3400)
        allvars=np.stack([both,peak,inner,outer,peak-both],axis=-1)
        allzones=[]
        for ix in GROUPS:
            best=ix[both[:,ix].argmax(1)]
            allzones.append(allvars[np.arange(len(p)),best])
        parts.append(np.stack(allzones,axis=1))
    return np.concatenate(parts).astype('f')

def sorted_points(x):
    a=x.reshape(len(x),2,6,2)
    ix=np.lexsort((a[...,1],a[...,0]),axis=2)
    return np.take_along_axis(a,ix[...,None],axis=2).reshape(x.shape)

def link(points,carry):
    # No seat IDs across frames. Distances in world units, velocity from already observed pairs.
    n=len(points)
    p=sorted_points(points)
    xy=np.full_like(p,np.nan)
    w=np.zeros((n,12),'f'); vel=np.zeros_like(p);matched=np.zeros_like(w)
    for base in (0,6):
        prev=[]
        for i,row in enumerate(p[:,base:base+6].tolist()):
            now=[(x,y,0) for x,y in row if math.isfinite(x) and math.isfinite(y)]
            edges=[]
            for j,(x,y,_) in enumerate(now):
                for k,(u,v,a) in enumerate(prev):
                    d=(x-u)**2+(y-v)**2
                    if d<=(750*(a+1)+250)**2:edges.append((d,a,j,k))
            used=set();found=set()
            for _,a,j,k in sorted(edges):
                if j in found or k in used:continue
                found.add(j);used.add(k)
                x,y,_=now[j];u,v,_=prev[k]
                dx=(x-u)/(a+1);dy=(y-v)/(a+1)
                factor=min(1.,750/max(1.,math.hypot(dx,dy)))
                vel[i,base+j]=(dx*factor,dy*factor);matched[i,base+j]=1
            if carry:
                old=sorted(((x,y,a+1) for k,(x,y,a) in enumerate(prev) if a<2 and k not in used),
                           key=lambda z:(z[2],z[0],z[1]))
                now+=old[:6-len(now)]
            for j,(x,y,a) in enumerate(now):
                xy[i,base+j]=(x,y);w[i,base+j]=.6**a
            prev=now
    return xy,w,vel,matched

def motion(points,carry):
    xy,w,vel,matched=link(points,carry)
    frames=[]
    for i in range(0,len(xy),256):
        part=slice(i,i+256)
        x=xy[part];v=vel[part];q=w[part,None];m=matched[part,None]
        def kernel(p):
            d=np.nan_to_num(((p[:,None]-ANCHORS[None,:,None])**2).sum(-1),nan=1.e10)
            return np.exp(-d/(2*2100**2))*q
        mass=kernel(x)
        pred=kernel(x+v*2)
        def pressure(v):return v.reshape(len(x),len(ANCHORS),2,6).sum(-1).min(-1)
        speed=np.linalg.norm(v,axis=2)[:,None]/750.
        now=pressure(mass); ahead=pressure(pred)
        new=(q==1)&(m==0);lag=(q<1)&(q>0)
        total=mass.sum(-1)+.05
        vals=np.stack([now,ahead,(pred-mass).clip(min=0).sum(-1),(mass-pred).clip(min=0).sum(-1),
                       (speed*mass).sum(-1)/total,ahead-now,(new*mass).sum(-1),(lag*mass).sum(-1),
                       ((q==1)*mass).sum(-1)/total,(m*mass).sum(-1)/total],axis=2)
        ix=np.stack([idx[now[:,idx].argmax(1)] for idx in GROUPS],1)
        frames.append(vals[np.arange(len(x))[:,None],ix])
    a=np.concatenate(frames)
    extra=np.stack([a[10:,:,0]-a[9:-1,:,0],a[10:,:,1]-a[7:-3,:,1],
                    np.broadcast_to(((w[10:]<1)&(w[10:]>0)).sum(1)[:,None]/12,a[10:,:,0].shape)],-1)
    return np.concatenate([a[10:],extra],2).astype('f')

NAMES=['pair_center','visible','inner_min','inner_max','outer_min','outer_max',
       'mass_min','nearest','close_pairs','centroid_gap','near_run','near_count',
       'observed_both','parallel_3s','gap_closing_3s','spread_gain_3s']
for _lag in (1,3,6):
    NAMES.extend(f'{name}_{_lag}s' for name in ('mass_gain','inner_gain','closing','paired'))
_FALLBACK=np.array([(x,y) for y in (7000,0,-7000) for x in (-7000,0,7000)],dtype='f')
_INNER=1500**2
_OUTER=3400**2
_NEAR=1200**2
_CAP=6800**2

def _d2(a,b):
    return (a[...,0]-b[...,0])**2+(a[...,1]-b[...,1])**2

def _canonical(a):
    # Coordinates are world units. Invalid pairs are ignored as one observation.
    v=a.reshape(len(a),2,6,2)
    valid=np.isfinite(v).all(-1)&(np.abs(v)<=1e6).all(-1)
    v=np.where(valid[...,None],v,0.).astype('f')
    ix=np.lexsort((v[...,1],v[...,0],~valid),axis=-1)
    return (np.take_along_axis(v,ix[...,None],axis=2).reshape(len(a),12,2),
            np.take_along_axis(valid,ix,axis=2).reshape(len(a),12))

def _centers(x,valid,cross):
    n=len(x)
    mid=((x[:,:6,None]+x[:,None,6:])*.5).reshape(n,36,2)
    d2=_d2(mid[:,:,None],x[:,None])
    w=np.exp(-d2/(2*1800**2))*valid[:,None]
    density=np.minimum(w[:,:,:6].sum(-1),w[:,:,6:].sum(-1))
    score=density*np.exp(-cross.reshape(n,36)/(2*2000**2))
    # Turn the two cuts on each axis into a zero-based row-major index.
    col=(mid[...,0]>=-3584).astype('i')+(mid[...,0]>=3584)
    row=(mid[...,1]<3584).astype('i')+(mid[...,1]<-3584)
    zone=row*3+col
    eligible=(cross.reshape(n,36)<=_CAP)
    bins=np.where(eligible[:,None]&(zone[:,None]==np.arange(9)[None,:,None]),score[:,None],-1.)
    ix=bins.argmax(-1)
    supported=bins.max(-1)>=0
    chosen=mid[np.arange(n)[:,None],ix]
    return np.where(supported[...,None],chosen,_FALLBACK),supported

def _stats(r2,weights,xy,center):
    # All summaries refer to the same fixed current centre, including the historical comparisons.
    n=len(r2)
    def teams(a):return a.reshape(n,9,2,6).sum(-1)
    mass=teams(weights)
    local=xy[:,None]-center[:,:,None]
    rel=(weights[...,None]*local).reshape(n,9,2,6,2).sum(3)/np.maximum(mass[...,None],.00001)
    gap=np.sqrt(_d2(rel[:,:,0],rel[:,:,1]))
    radius=_d2(local.reshape(n,9,2,6,2),rel[:,:,:,None])
    rms=np.sqrt((weights.reshape(n,9,2,6)*radius).sum(-1)/np.maximum(mass,.00001))
    return mass.min(-1),rel,gap,rms.mean(-1)

def _block(a):
    x,valid=_canonical(a)
    n=len(x)-10
    cross=_d2(x[:,:6,None],x[:,None,6:])
    cross[~(valid[:,:6,None]&valid[:,None,6:])]=np.inf
    center,supported=_centers(x[10:],valid[10:],cross[10:])
    near_run=np.zeros((n,9),'i')
    count=np.zeros_like(near_run);observed=np.zeros_like(near_run)
    running=np.ones((n,9),dtype=bool)
    fields={}
    for lag in range(7):
        span=slice(10-lag,10-lag+n)
        r2=_d2(center[:,:,None],x[span,None])
        outer=(r2<=_OUTER)&valid[span,None]
        pair=outer[:,:,:6,None]&outer[:,:,None,6:]
        close=pair&(cross[span,None]<=_NEAR)
        num_close=close.sum((-2,-1))
        contact=num_close>0
        both=outer[:,:,:6].any(-1)&outer[:,:,6:].any(-1)
        running&=contact
        near_run+=running;count+=contact;observed+=both
        if lag not in (0,1,3,6):continue
        inner=((r2<=_INNER)&outer).reshape(n,9,2,6).sum(-1)
        minimum=inner.min(-1)
        nearest=np.sqrt(np.where(pair,cross[span,None],_CAP).min((-2,-1)))
        weights=np.exp(-r2/(2*1700**2))*outer
        if lag in (0,3):
            mass,avg,gap,spread=_stats(r2,weights,x[span],center)
        else:
            mass=weights.reshape(n,9,2,6).sum(-1).min(-1)
        if lag==0:
            outer_count=outer.reshape(n,9,2,6).sum(-1)
            fields.update(pair_center=supported,visible=np.broadcast_to(valid[10:].sum(-1)[:,None]/12,(n,9)),
                          inner_min=minimum,inner_max=inner.max(-1),outer_min=outer_count.min(-1),
                          outer_max=outer_count.max(-1),mass_min=mass,nearest=nearest,close_pairs=num_close,
                          centroid_gap=np.where(both,gap,6800.))
            base_mass,base_inner,base_dist,base_valid=mass,minimum,nearest,both
            base_avg,base_gap,base_spread=avg,gap,spread
        else:
            paired=base_valid&both
            fields[f'mass_gain_{lag}s']=base_mass-mass
            fields[f'inner_gain_{lag}s']=base_inner-minimum
            fields[f'closing_{lag}s']=np.where(paired,(nearest-base_dist)/lag,0.)
            fields[f'paired_{lag}s']=paired
            if lag==3:
                velocity=(base_avg-avg)/lag
                align=(velocity[:,:,0]*velocity[:,:,1]).sum(-1)
                fields['parallel_3s']=np.where(paired,np.sqrt(np.maximum(align,0)),0.)
                fields['gap_closing_3s']=np.where(paired,(gap-base_gap)/lag,0.)
                fields['spread_gain_3s']=np.where(paired,(base_spread-spread)/lag,0.)
    fields.update(near_run=near_run,near_count=count,observed_both=observed)
    return np.stack([fields[k] for k in NAMES],axis=-1).astype('f'),center

def extract(x):
    """Accept [T+10,12,2] points. Row i uses only snapshots i through i+10 inclusive."""
    a=np.asarray(x)
    if a.ndim!=3 or a.shape[1:]!=(12,2) or len(a)<10 or a.dtype.kind not in 'iuf':
        raise ValueError('expected numeric 1Hz points of shape [T+10,12,2]')
    xout=np.empty((len(a)-10,9,len(NAMES)),dtype='f')
    centers=np.empty((len(a)-10,9,2),dtype='f')
    for i in range(0,len(xout),384):
        end=min(i+384,len(xout))
        xout[i:end],centers[i:end]=_block(a[i:end+10])
    return xout,centers
