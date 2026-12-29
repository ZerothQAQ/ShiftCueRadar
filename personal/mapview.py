"""Observer radar. Only an explicit screenshot action saves a rendered panel."""
from functools import lru_cache
from pathlib import Path
import ctypes, math, os, time, queue, sys, tempfile
import tkinter as tk
from PIL import Image, ImageDraw, ImageFont, ImageTk, ImageFilter
import numpy as np
from .overlay import Native,Shortcuts,clock,ZONES
from . import settings
import locale_ui as ui
from locale_ui import VERSION, tr, english

W=342
H=518
LEFT=9
TOP=66
SIDE=324
CROP=(3,0,267,264)
BG='#101921'
CAP='#192630'
INK='#f3f6f6'
DIM='#adc1ca'
JADE='#5fe1c2'
GOLD='#ffda62'
PINK='#ff565f'
AMBER='#ffa346'
BLUE='#759aff'
MUTE='#435562'
DATA=Path(__file__).resolve().parents[1]/'testing'
FONTS=Path(os.environ.get('WINDIR','C:/Windows'))/'Fonts'
LABELS={'approach':'接近','contact':'接触','hurt':'掉血','fight':'交火','kill':'击杀'}
LABELS_EN={'approach':'Closing','contact':'Contact','hurt':'HP loss','fight':'Fight','kill':'Kill'}
ZONES_EN={11:'Top left',12:'Top',13:'Top right',21:'Left',22:'Center',23:'Right',
          31:'Bottom left',32:'Bottom',33:'Bottom right'}
COLOR={'approach':GOLD,'contact':AMBER,'hurt':'#ff8660','fight':PINK,'kill':'#fd73b0'}
SOURCES={'window':'游戏小地图','synced':'同步观战','broadcast':'广播 · 未对时',
         'replay':'历史回放','demo':'历史广播','screen_demo':'模拟小地图'}
SOURCES_EN={'window':'Game minimap','synced':'Synced feed','broadcast':'Feed · Unsynced',
            'replay':'Replay','demo':'Feed replay','screen_demo':'Simulated map'}
BUTTONS=(('shot',149),('size',191),('lock',233),('hide',276),('exit',319))
HOME=Path(sys.executable).parent if getattr(sys,'frozen',False) else Path(__file__).resolve().parents[1]


def save_panel(picture,directory):
    """Export the already painted pixels. No desktop capture or clipboard access."""
    directory.mkdir(exist_ok=True,parents=True)
    prefix=time.strftime('ShiftCue_%Y%m%d_%H%M%S_')
    with tempfile.NamedTemporaryFile(dir=directory,prefix=prefix,suffix='.png',delete=False) as f:
        try:
            picture.save(f,format='PNG',compress_level=2)
            f.flush()
        except OSError:
            f.close()
            Path(f.name).unlink(missing_ok=True)
            raise
        return Path(f.name)

def project(x,y):
    return .5+(144.+.01265*x)*281/300,1.5+(150.-.01265*y)*290/310


def point(u,v):
    return LEFT+(u-CROP[0])*SIDE/264, TOP+(v-CROP[1])*SIDE/264


def frame_xy(x,y):
    return point(*project(x,y))


def box_for_zone(z):
    row,col=divmod(z,10)
    x=[-10500,-3584,3584,10500]
    y=[11100,3584,-3584,-10300]
    a,b=frame_xy(x[col-1],y[row-1]);c,d=frame_xy(x[col],y[row])
    return max(LEFT+3,a),max(TOP+3,b),min(LEFT+SIDE-3,c),min(TOP+SIDE-3,d)


def size_for(scale):
    return round(W*scale),round(H*scale)


@lru_cache(maxsize=100)
def _font(sz,strong,en):
    name=('segoeuib.ttf' if strong else 'segoeui.ttf') if en else ('msyhbd.ttc' if strong else 'msyh.ttc')
    if not en and not (FONTS/name).is_file():
        name='msyh.ttc' if (FONTS/'msyh.ttc').is_file() else 'segoeui.ttf'
    return ImageFont.truetype(str(FONTS/name),sz)


def font(sz,strong=False):
    # Language is part of the cache key so a live switch also swaps the font.
    return _font(sz,strong,english())


@lru_cache(maxsize=1)
def reference():
    # Route density of anonymous training positions; no historical player icons.
    with np.load(DATA/'reference.npz',allow_pickle=False)as z:
        density=z['density'].astype('f')
    h=Image.fromarray((np.clip(np.log1p(density)/6.,0,1)*255).astype('uint8'))
    a=np.array(h.filter(ImageFilter.GaussianBlur(1.35))).astype(float)/255
    b=np.array(h.filter(ImageFilter.GaussianBlur(.36))).astype(float)/255
    v=np.clip(.68*a+.32*b,0,1)
    rgb=np.array([8,17,24])+v[:,:,None]*np.array([58,74,82])
    return Image.fromarray(rgb.astype('uint8')).crop(CROP)


def describe(site):
    label=tr(LABELS,LABELS_EN)[site['kind']]
    if site.get('base'):label=tr('压入基地','Base push')
    if site['kind']=='kill' and not site.get('confirmed'):label=tr('阵亡','Death')
    if site.get('recent'):return tr('刚'+label,'Recent '+label.lower())
    return label


def stale_view(raw,age):
    if raw.get('state')in ('ended','error'):return raw
    if age>(1.55 if raw.get('source') in ('window','synced','screen_demo')else 4.7):
        return dict(source=raw.get('source'),state='waiting',match=raw.get('match'),
                    detail=tr('数据停滞，已清除标记','No fresh data. Markers cleared.'))
    return raw


def render(message, scale=1., tick=0., locked=False, keys=None, hover=None,
           capturable=False, notice=''):
    zoom=2. if scale<1.6 else 2.5
    zones=tr(ZONES,ZONES_EN)
    def unit(x):return round(zoom*x)
    def xy(*a):return tuple(unit(x)for x in a)
    im=Image.new('RGB',xy(W,H),BG)
    d=ImageDraw.Draw(im)
    def line(paths,c,w=1):
        d.line([xy(x,y) for x,y in paths],fill=c,width=max(1,unit(w)),joint='curve')
    def rect(a,b,c,e,color,corner=0,stroke=None,w=1):
        d.rounded_rectangle(xy(a,b,c,e),unit(corner),color,outline=stroke,width=unit(w))
    def dot(x,y,r,color,outline=None,w=1):
        d.ellipse(xy(x-r,y-r,x+r,y+r),fill=color,outline=outline,width=unit(w))
    def text(x,y,s,sz=12,c=INK,bold=False,anchor='lm',limit=330,halo=False):
        s=str(s)
        f=font(unit(sz),bold)
        while sz>10 and f.getlength(s)>limit*zoom:
            sz-=.5
            f=font(unit(sz),bold)
        if f.getlength(s)>limit*zoom:
            while s and f.getlength(s+'…')>limit*zoom:s=s[:-1]
            s+='…'
        d.text(xy(x,y),s,fill=c,font=f,anchor=anchor,stroke_width=unit(1.1) if halo else 0,stroke_fill=BG)
    state=message.get('state','waiting')
    source=message.get('source','window')
    raw=message.get('image')
    seats=message.get('seats') or []
    sites=message.get('contacts')or []
    pre=message.get('forecast')
    detail=message.get('detail','')
    broadcast_ended=getattr(detail,'code',None)=='stream_ended'
    if hasattr(detail,'resolve'):detail=detail.resolve()
    top=message.get('top') or []
    if state in ('waiting','stale','error','ended'):
        sites=[];seats=[];pre=None;raw=None;top=[]
    lead=sites[0] if sites else None
    color=COLOR[lead['kind']] if lead else GOLD if pre else JADE
    rect(0,0,W,34,CAP)
    dot(16,17,3.5,color if state not in ('error','waiting','ended')else DIM)
    text(26,16,'ShiftCue',13 if capturable and english() else 15,INK,True)
    text(108,17,tr('可录屏','Recordable') if capturable else VERSION,
         8 if capturable and english() else 10.5,GOLD if capturable else DIM,True,'mm',43)
    titles={'shot':tr('截图','Snap'),'size':tr('缩放','Zoom'),
            'lock':tr('解锁','Unlock') if locked else tr('穿透','Lock'),
            'hide':tr('隐藏','Hide'),'exit':'×'}
    for action,x in BUTTONS:
        title=titles[action]
        if hover==action:rect(x-20,4,x+20,30,'#344650',4)
        text(x,16,title,18 if action=='exit'else 12,JADE if locked and action=='lock'else INK,False,'mm',37)
    text(13,49,tr(SOURCES,SOURCES_EN).get(source,tr('观战雷达','Radar')),12,JADE,True,limit=107)
    if message.get('match'):text(172,49,'#'+str(message['match']),11,DIM,False,'mm',100)
    if message.get('waiting_clock'):
        text(W-13,49,tr('等待赛时','Reading clock'),11,GOLD,True,'rm',98)
    else:
        text(W-13,49,clock(message.get('second')),16,INK,True,'rm')
    has_map=raw is not None or bool(seats)
    if raw is not None:
        canvas=Image.fromarray(raw[:,:,::-1].copy()).crop(CROP)
    else:canvas=reference()
    im.paste(canvas.resize(xy(SIDE,SIDE),Image.Resampling.BILINEAR),xy(LEFT,TOP))
    if raw is None:
        for v in (-3584,3584):
            x,y=frame_xy(v,v)
            for j in range(5,SIDE-3,9):
                line([(x,TOP+j),(x,TOP+j+3)],'#526776',.55)
                line([(LEFT+j,y),(LEFT+j+3,y)],'#526776',.55)
        text(LEFT+9,TOP+14,tr('坐标投影','Projected positions'),10,'#8da5b1')
        if not seats:
            rect(LEFT+20,TOP+125,W-LEFT-20,TOP+197,BG,6,'#324654')
            title={'ended':tr('回看结束','Replay ended'),'error':tr('连接异常','Connection error')}.get(
                state,tr('等待广播','Waiting for broadcast') if source=='broadcast' else tr('等待观战画面','Waiting for spectator view'))
            if broadcast_ended:title=tr('本局结束','Match ended')
            text(W/2,TOP+148,title,16,INK,True,'mm',265)
            text(W/2,TOP+175,detail or tr('请在游戏中显示默认小地图','Show the default minimap in game.'),12,DIM,False,'mm',265)
    # A forecast is a coarse zone, never draw a fake exact impact point.
    if pre:
        a,b,c,e=box_for_zone(pre['zone'])
        for x,dx in [(a,16),(c,-16)]:
            for y,dy in [(b,16),(e,-16)]:
                line([(x+dx,y),(x,y),(x,y+dy)],BG,5)
                line([(x+dx,y),(x,y),(x,y+dy)],GOLD,2.8)
        text((a+c)/2,b+9,tr('预警','Alert'),11,GOLD,True,'mm',60,True)
    # Native frames already contain the game's player portraits.
    if raw is None:
        assigned=[]
        for s in seats:
            if not s.get('xyz'):continue
            x,y=frame_xy(*s['xyz'][:2])
            x=max(LEFT+10,min(W-LEFT-10,x));y=max(TOP+13,min(TOP+SIDE-10,y))
            ink=AMBER if s['team']==2 else BLUE
            # Separate overlapping slot labels without changing their true location.
            for r in (0,13,19,25,31,38):
                best=None
                for deg in range(0,360,30):
                    a=math.radians(deg)
                    u,v=x+r*math.cos(a),y+r*math.sin(a)
                    if not LEFT+9<=u<=W-LEFT-9 or not TOP+13<=v<=TOP+SIDE-10:continue
                    if all(math.hypot(u-i,(v-j)*.86)>17.5 for i,j in assigned):
                        best=u,v
                        break
                if best:break
            if best and r>0:
                line([(x,y),best],ink,.8)
                dot(x,y,1.8,ink)
                x,y=best
            assigned.append((x,y))
            dot(x,y,8.5,'#091018',ink,1.8)
            text(x,y-.5,s.get('slot',''),9.6,INK,True,'mm')
            if s.get('hp')is not None and s.get('cap'):
                pct=min(1,max(0,s['hp']/s['cap']))
                rect(x-8,y-13,x+8,y-10,'#08111b',1)
                rect(x-8,y-13,x-8+pct*16,y-10,ink if pct>.35 else PINK,1)
    t=(tick%1.)
    tags=[]
    for j,site in reversed(list(enumerate(sites[:4]))):
        if 'u'in site:x,y=point(site['u'],site['v']);r=site['r']*SIDE/264
        else:x,y=frame_xy(site['x'],site['y']);r=site['radius']*.01265*281/300*SIDE/264
        r=max(19,min(36,r))
        c=COLOR[site['kind']]
        xp=min(W-LEFT-r-2,max(LEFT+r+2,x))
        yp=min(TOP+SIDE-r-2,max(TOP+r+2,y))
        if abs(xp-x)+abs(yp-y)>5:
            line([(xp,yp),(max(LEFT+3,min(W-LEFT-3,x)),max(TOP+3,min(TOP+SIDE-3,y)))],c,1.6)
        x,y=xp,yp
        if not j:
            rr=r+3+t*7
            if x-rr>LEFT and x+rr<W-LEFT and y-rr>TOP and y+rr<TOP+SIDE:
                dot(x,y,rr,None,c,.8)
        # Broken rings mark proximity; solid rings are direct fight or health observations.
        angles=[(8,77),(98,167),(188,257),(278,347)] if site['kind']in ('contact','approach') else [(0,360)]
        for a,b in angles:
            d.arc(xy(x-r-1,y-r-1,x+r+1,y+r+1),a,b,fill='#160e14',width=unit(4.4))
            d.arc(xy(x-r,y-r,x+r,y+r),a,b,fill=c,width=unit(2.5 if not j else 2.))
        if site['kind']=='kill':
            for mul in [-1,1]:
                line([(x-6,y-6*mul),(x+6,y+6*mul)],BG,4.5)
                line([(x-6,y-6*mul),(x+6,y+6*mul)],c,2.5)
        tags.append((j,x,y,r,c,describe(site)))
    occupied=[]
    for j,x,y,r,c,label in reversed(tags):
        half=8+font(unit(11),True).getlength(label)/(2*zoom)
        u=max(LEFT+half+2,min(W-LEFT-half-2,x))
        for v in (y-r-8,y+r+7,y-r+1,y+r-2):
            if TOP+10<v<TOP+SIDE-10 and all(abs(u-a)>w+half+2 or abs(v-b)>19 for a,b,w in occupied):
                rect(u-half,v-9,u+half,v+9,c,4,'#13191e',.8)
                text(u,v-.5,label,11,'#17161a',True,'mm')
                occupied.append((u,v,half));break
    rect(LEFT,TOP,W-LEFT,TOP+SIDE,None,1,'#41515b',.7)
    if lead:
        status=describe(lead)+' · '+zones.get(lead['zone'],tr('附近','Nearby'))
        counts=lead.get('counts',[0,0])
        text(W-15,411,tr('橙 %d    蓝 %d','Orange %d   Blue %d')%tuple(counts),13,DIM,True,'rm',103)
    elif pre:status=tr('预警 · ','Alert · ')+zones.get(pre['zone'],'')
    else:status=tr('观察中','Watching') if has_map else (tr('回看完成','Replay complete') if state=='ended' else tr('等待信号','Waiting for signal'))
    text(14,411,status,18,color,True,limit=201 if lead else 312)
    hero=lead.get('hero_name') if lead else None
    if lead:
        explain={'kill':tr('击杀事件','Kill confirmed') if lead.get('confirmed') else tr('上次存活位置 · 阵亡推断','Likely death at last known position'),
                 'fight':tr('敌方英雄伤害已确认','Enemy hero damage confirmed'),
                 'hurt':tr('附近有敌人，生命值下降','HP dropped near an enemy'),
                 'contact':tr('小地图图标靠近 · 仅凭图标无法判断伤害','Icons are close. The minimap cannot verify damage.') if 'u' in lead else tr('双方距离近 · 此处暂无已确认伤害','Heroes are close. No confirmed damage here.'),
                 'approach':tr('对方多人压入基地','Several enemies are entering the base') if lead.get('base') else tr('双方正在快速靠近','Opponents are closing in fast')}[lead['kind']]
        if lead.get('recent') and 'u' in lead:explain=tr('刚才的标记位置 · 短暂保留','Last known position, shown briefly')
        if hero:explain+=' · '+hero
    elif has_map:
        explain=tr('小地图镜像 · 可见范围内未发现接触','No contact visible on the minimap') if raw is not None else tr('暂无接触或受击信号','No contact or damage detected')
    elif state=='ended':explain=tr('关闭后可重新选择观战或回看模式','Reopen the radar to watch another match.')
    elif broadcast_ended:explain=tr('切换比赛时请重新输入局码','Enter a new match ID to switch games.')
    elif state=='error':explain=tr('请检查公开比赛代码和网络状态','Check the public match ID and your connection.')
    elif source=='broadcast':explain=tr('仅查询当前局码 · 未与游戏画面对时','This feed is not synced to the game window.')
    else:explain=tr('请保持默认小地图可见，使用无边框窗口','Use borderless mode and show the default minimap.')
    text(14,437,explain,12.5,INK,limit=314)
    if pre:
        sub=tr('团战预警    ','Teamfight risk    ')+zones.get(pre['zone'],'')+tr('   ·   风险分 %.3f','   ·   Score %.3f')%pre['score']
    elif len(sites)>1:
        sub=tr('另有标记    ','Also    ')+'   ·   '.join(zones.get(p['zone'],tr('附近','Nearby'))+' '+describe(p) for p in sites[1:3])
    elif top and not lead:
        sub=tr('关注   ','Watch   ')+'    '.join(zones[item['zone']]+' %.2f'%item['score'] for item in top[:3])
    else:
        sub=(detail if has_map and not lead else '') or tr('黄框预警   ·   虚圈接近   ·   红圈交火','Yellow box · Alert     Dashes · Close     Red ring · Fight')
    if message.get('fallback'):
        fallback=message['fallback']
        sub=tr('仅地图 · ','Minimap only · ')+(fallback.resolve() if hasattr(fallback,'resolve') else str(fallback))
    text(14,460,sub,12,GOLD if pre or message.get('fallback') else DIM,limit=314)
    line([(12,479),(W-12,479)],'#293e48')
    # Draw a gear without depending on an installed icon font.
    active=hover=='settings'
    if active:rect(7,483,39,511,'#344650',5)
    teeth=[]
    for tooth in range(8):
        for offset,radius in ((-.34,7),(-.18,10),(.18,10),(.34,7)):
            angle=(tooth+offset)*math.pi/4
            teeth.append(xy(23+radius*math.cos(angle),497+radius*math.sin(angle)))
    d.polygon(teeth,fill=JADE if active else DIM)
    dot(23,497,3.7,'#344650' if active else BG)
    line([(43,488),(43,506)],'#344650')
    k=keys if keys is not None else {'lock':'Ctrl+Alt+L','hide':'Ctrl+Alt+H','shot':'Ctrl+Alt+S'}
    hints=[k[a]+' '+titles[a] for a in ('shot','lock','hide') if a in k]
    footer=notice or '   '.join(hints) or tr('点击标题栏按钮操作','Use the title bar buttons')
    if active:footer=tr('设置','Settings')
    if not notice and hover=='lock':footer=tr('解除鼠标穿透','Disable click-through') if locked else tr('鼠标穿透 · 点击可操作游戏','Click-through passes clicks to the game')
    if not notice and hover=='shot':footer=tr('保存当前雷达面板为 PNG','Save this radar panel as a PNG')
    if message.get('offer_feed') and not locked and not active and not notice:
        rect(50,482,334,513,'#8df4d8' if hover=='request' else JADE,6)
        text(192,497,tr('请求本局广播 · 可能占用 1 个观战席位',
                        'Request feed · may use 1 spectator slot'),12,BG,True,'mm',272)
    else:
        text(190,497,footer,11,JADE if active else GOLD if notice else DIM,False,'mm',284)
    return im.resize(size_for(scale),Image.Resampling.LANCZOS)


class Window:
    def __init__(self,root,keys,messages,stop,allow_capture=False,screenshot_dir=None,request=None):
        self.root,self.keys,self.messages,self.stop=root,keys,messages,stop
        self.request=request
        self.offer_visible=False
        self.allow_capture=allow_capture
        self.capturable=allow_capture
        self.screenshot_dir=Path(screenshot_dir) if screenshot_dir is not None else HOME/'screenshots'
        self.notice='';self.notice_until=0.
        root.withdraw()
        self.settings_open=False
        self.update_title()
        root.overrideredirect(True)
        root.attributes('-topmost',True)
        root.attributes('-alpha',.999)
        self.label=tk.Label(root,bd=0,padx=0,pady=0,highlightthickness=0,bg=BG)
        self.label.pack()
        self.hidden=self.locked=False
        self.hover=self.drag=self.pressed=None
        self.raw={}
        self.arrival=time.monotonic()
        self.scale=min(1.35,max(.88,root.winfo_fpixels('1i')/96))
        self.zoom=0
        self.xy=(22,86)
        self.label.bind('<Motion>',self.move)
        self.label.bind('<ButtonPress-1>',self.start)
        self.label.bind('<ButtonRelease-1>',self.release)
        self.label.bind('<B1-Motion>',self.move)
        root.protocol('WM_DELETE_WINDOW',stop.set)
        self.shown=None
        self.resize()
        root.update_idletasks()
        self.native=Native(root)
    def update_title(self):
        self.root.title('ShiftCue · '+ui.tr('观战雷达','Spectator Radar')+' '+ui.VERSION)
    def preference(self,key):
        self.notice=''
        if key in ('back','done'):
            self.settings_open=False
        elif key in ('zh','en'):
            if key=='zh' and not settings.HAS_ZH:
                self.notice='Install Microsoft YaHei to display Chinese'
            elif not ui.remember_language(key):
                self.notice=ui.tr('语言仅本次生效，无法保存设置','Could not save language for next time')
            self.update_title()
        elif key=='capture':
            enable=not self.allow_capture
            if self.native.set_exclusion(not enable):
                self.allow_capture=self.capturable=enable
            else:
                # A failed protection request must never be advertised as safe.
                self.capturable=self.allow_capture or not self.native.exclude()
                self.notice=ui.tr('Windows 未能应用此设置','Windows could not apply this setting')
        self.notice_until=time.monotonic()+3
        self.shown=None
        self.hover=None
        self.paint()
    def resize(self):
        self.ratio=min(self.scale*(1,1.28,1.6,.78)[self.zoom],(self.root.winfo_screenheight()-60)/H,
                       (self.root.winfo_screenwidth()-42)/W)
        w,h=size_for(self.ratio)
        self.root.geometry(f'{w}x{h}')
        self.shown=None
        self.paint()
    def restore(self):
        # Protect the first visible frame as well as the restored Tk wrapper.
        if not self.allow_capture:self.native.exclude()
        self.root.state('normal')
        self.root.update_idletasks()
        self.native=Native(self.root)
        self.xy=self.native.move(*self.xy,*size_for(self.ratio))
        self.capturable=self.allow_capture or not self.native.exclude()
        self.hidden=self.locked=False
        self.paint()
    def button(self,e):
        if self.settings_open:return settings.button(e.x/self.ratio,e.y/self.ratio)
        if self.offer_visible and 50<=e.x/self.ratio<=334 and 482<=e.y/self.ratio<=513:
            return 'request'
        if e.y/self.ratio>=480 and 0<=e.x/self.ratio<=41:return 'settings'
        if e.y/self.ratio>34:return None
        x=e.x/self.ratio
        return next((k for k,c in BUTTONS if abs(x-c)<21),None)
    def move(self,e):
        if self.locked:return
        if self.drag:
            self.xy=self.native.move(e.x_root-self.drag[0],e.y_root-self.drag[1],*size_for(self.ratio))
        else:
            self.hover=self.button(e)
            self.label.configure(cursor='hand2' if self.hover else 'fleur')
    def start(self,e):
        if self.locked:return
        self.pressed=self.button(e)
        if not self.pressed:self.drag=(e.x_root-self.xy[0],e.y_root-self.xy[1])
    def release(self,e):
        if self.pressed and self.pressed==self.button(e):self.action(self.pressed)
        self.drag=self.pressed=None
    def action(self,key):
        if key=='request' and self.offer_visible and not self.locked and not self.hidden:
            if self.request.click(self.raw.get('match')):
                self.notice=tr('正在核对本局与观战空位','Checking match and available slots')
                self.notice_until=time.monotonic()+2
            self.paint()
            return
        if key=='settings' and not self.locked:
            self.settings_open=True
            self.notice='';self.hover=None;self.shown=None
            self.paint()
            return
        if self.settings_open and key in settings.BUTTONS:
            self.preference(key)
            return
        if key=='exit':self.stop.set()
        if key=='shot' and not self.hidden:
            try:
                save_panel(self.picture,self.screenshot_dir)
                self.notice=tr('已保存雷达截图 · 程序目录下的 screenshots 文件夹','Saved in the screenshots folder beside the app')
            except OSError:
                self.notice=tr('截图保存失败 · 请检查目录写入权限和剩余空间','Save failed. Check folder access and disk space.')
            self.notice_until=time.monotonic()+3
            self.paint()
        if key=='size':
            self.zoom=(self.zoom+1)%4
            self.resize()
            self.xy=self.native.move(*self.xy,*size_for(self.ratio))
        if key in ('lock','hide')and key in self.keys.keys:
            if self.hidden:self.restore()
            elif key=='hide':
                self.hidden=True;self.root.withdraw()
            else:self.locked=self.native.lock(not self.locked)
    def paint(self):
        now=time.monotonic()
        data=stale_view(self.raw,now-self.arrival)
        notice=self.notice if now<self.notice_until else ''
        self.offer_visible=bool(self.request and not self.settings_open and not self.locked
                                and not self.hidden and not notice and self.hover!='settings'
                                and data.get('state') not in ('error','ended')
                                and self.request.available(data.get('match')))
        if self.offer_visible:data=dict(data,offer_feed=True)
        ident=(None if self.settings_open else self.arrival,data.get('state'),self.locked,self.hover,
               self.settings_open,ui.english(),self.allow_capture,self.offer_visible,
               int(now*5)if data.get('contacts')else 0,tuple(self.keys.keys.items()),self.capturable,notice)
        if ident==self.shown:return
        self.shown=ident
        if self.settings_open:
            self.picture=settings.draw_settings(self.ratio,self.hover,self.allow_capture,
                                                self.capturable,self.keys.keys.get('shot'),notice)
        else:
            self.picture=render(data,self.ratio,now,self.locked,self.keys.keys,self.hover,self.capturable,notice)
        self.image=ImageTk.PhotoImage(self.picture,master=self.root)
        self.label.configure(image=self.image)
    def pump(self):
        if self.stop.is_set():self.root.quit();return
        if self.keys.keys and not self.keys.is_alive():
            self.keys.keys.clear();self.restore()
        while True:
            try:self.action(self.keys.events.get_nowait())
            except queue.Empty:break
        while True:
            try:self.raw=self.messages.get_nowait()
            except queue.Empty:break
            self.arrival=time.monotonic()
            if self.raw is None:self.stop.set();self.root.quit();return
        if not self.hidden:self.paint()
        self.root.after(40,self.pump)


def run(messages,stop,allow_capture=False,request=None):
    try:ctypes.WinDLL('user32').SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
    except AttributeError:ctypes.WinDLL('user32').SetProcessDPIAware()
    root=tk.Tk()
    root.withdraw()
    keys=Shortcuts(screenshot=True)
    try:
        keys.start();keys.ready.wait(1)
        window=Window(root,keys,messages,stop,allow_capture=allow_capture,request=request)
        if not stop.is_set():
            window.restore()
            root.after(0,window.pump)
            root.mainloop()
    finally:
        stop.set();keys.done.set();keys.join(timeout=.5)
        root.destroy()
