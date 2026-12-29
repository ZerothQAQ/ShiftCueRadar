"""Local-only operator build. The HUD pixels never enter logs, JSON or UDP."""
from relay import Writer, packet, failure
from pathlib import Path
import argparse
import datetime
import json
import os
import queue
import sys
import threading
import time
from feed2 import NAMES, live, playback, FeedRequest
from window_local import radar, grab
from personal.mapview import run
from personal.settings import HAS_ZH
from locale_ui import LANGS, VERSION, tr, select_language, english, set_language, package_language
from sample_map import example

HOME=Path(sys.executable).parent if getattr(sys,'frozen',False)else Path(__file__).parent


def ask(sync,allow_capture=False):
    import tkinter as tk
    from tkinter.simpledialog import askinteger
    root=tk.Tk()
    root.withdraw()
    try:
        return askinteger('ShiftCue · '+tr('观战雷达','Spectator Radar')+' '+VERSION,
            (tr('系统截图模式，桌面录屏可能录到雷达。请勿用于直播。\n','Screen recording may include the radar. Do not use on air.\n') if allow_capture else '')
            +tr('输入当前公开 6v6 观战局码，请先核对比赛。\n','Enter the public ID of the 6v6 match you are watching.\n')
            +(tr('等待广播时自动重试，继续显示本机小地图。','The minimap stays active while the broadcast reconnects.') if sync
              else tr('等待广播时自动重试，未经游戏窗口校时。','Retries automatically. Broadcast time may differ from the game.')),
            parent=root,minvalue=1,maxvalue=2**63-1)
    finally:
        root.destroy()


def messages(args,stop):
    if args.demo or args.replay:
        yield from playback(args.demo,stop)
    elif args.screen_demo:
        yield from example(True)
    else:
        yield from live(args.sync or args.broadcast,stop,None if args.broadcast else radar,
                        request=args.request)


def annotate(m):
    for key in ('top','contacts'):
        for site in m.get(key,[]):
            if site.get('hero'):
                site['hero_name']=NAMES.get(str(site['hero']))
    return m


def public(m):
    return {k:v for k,v in m.items() if k!='image'}


def runner(args,q,stop):
    last=packet('window',None,'waiting')
    writer=log=None
    try:
        writer=Writer(args.udp)
        if args.log:
            folder=Path(os.environ.get('LOCALAPPDATA',HOME))/'ShiftCue'/'records'
            folder.mkdir(parents=True,exist_ok=True)
            stamp=datetime.datetime.now().strftime('%Y%m%d_%H%M%S_%f')
            log=(folder/f'{stamp}_radar.jsonl').open('x',encoding='utf8')
        for message in messages(args,stop):
            if stop.is_set():return
            last=annotate(message)
            q.put(last)
            line=public(last)
            writer.emit(line)
            if log and log.tell()<24_000_000:
                log.write(json.dumps(line,ensure_ascii=False,allow_nan=False)+'\n')
                log.flush()
        if last['state']not in ('error','ended') and not stop.is_set():
            if args.replay:note=tr('35:45 中央预警，35:53 首次达到 3v3','35:45 center alert, 35:53 first 3v3')
            elif args.screen_demo:note=tr('模拟小地图演示完成','Minimap simulation complete')
            else:note=tr('20:11 左侧交火，20:14 出现击杀','20:11 fight on the left, 20:14 kill')
            q.put(packet(last['source'],last['match'],'ended',note,second=last['second']))
    except Exception as exc:
        q.put(packet(last['source'],last['match'],'error',failure(exc)))
    finally:
        if writer:writer.close()
        if log:log.close()


def check(screen=False):
    import ssl, tkinter as tk, traceback, tempfile
    from PIL import Image
    from personal.mapview import Window,Shortcuts,render
    status={'version':VERSION,'language':'en' if english() else 'zh'}
    try:
        ctx=ssl.create_default_context()
        assert ctx.check_hostname and ctx.verify_mode==ssl.CERT_REQUIRED
        status['tls']=True
        status['capture']=grab.FF.is_file()
        assert status['capture']
        stop=threading.Event()
        results=list(playback(True,stop,0))
        fights=[r for r in results if any(v['kind']=='fight' for v in r['contacts'])]
        deaths=[r for r in results if any(v['kind']=='kill'for v in r['contacts'])]
        review=list(playback(False,stop,0))
        status.update(alerts=[r['second']for r in review if r['alert']],
                      fight=fights[0]['t'],kill=deaths[0]['t'],zone=fights[0]['contacts'][0]['zone'])
        assert status['fight']<status['kill'] and status['zone']==21 and status['alerts']==[2145]
        r=tk.Tk();r.withdraw()
        try:
            q=queue.Queue()
            win=Window(r,Shortcuts(),q,stop)
            for row in [results[0],fights[0],deaths[0],review[13]]:
                win.raw=annotate(row)
                win.arrival=time.monotonic()
                win.paint()
                r.update_idletasks()
                assert not r.winfo_viewable()
            assert win.native.lock(True)and not win.native.lock(False)
            with tempfile.TemporaryDirectory() as folder:
                win.screenshot_dir=Path(folder)
                displayed=win.picture
                win.action('shot')
                saved,=win.screenshot_dir.glob('*.png')
                with Image.open(saved) as image:
                    assert image.size==displayed.size and image.tobytes()==displayed.tobytes()
                status['screenshot']=True
            for i in range(4):win.action('size')
        finally:r.destroy()
        if screen:
            n=double=detected=0
            for message in example(False):
                json.dumps(public(message),allow_nan=False)
                n+=1
                if message['contacts']:detected+=1
                if len(message['contacts'])>1:
                    double+=1
                    if double==1:render(message)
            assert n==120 and detected>0 and double>0
            status.update(local_frames=n,local_contacts=detected,multiple=double)
        status['ok']=True
    except Exception as e:
        status.update(ok=False,error=type(e).__name__,location=[(Path(f.filename).name,f.lineno)for f in traceback.extract_tb(e.__traceback__)])
    (HOME/'selftest.json').write_text(json.dumps(status,indent=2),encoding='utf8')
    return 0 if status['ok']else 1


def main():
    parser=argparse.ArgumentParser()
    group=parser.add_mutually_exclusive_group()
    for flag in ('demo','replay','window','screen-demo','check','check-local'):
        group.add_argument('--'+flag,action='store_true')
    group.add_argument('--sync',type=int,nargs='?',const=-1)
    group.add_argument('--broadcast',type=int,nargs='?',const=-1)
    parser.add_argument('--udp',type=int)
    parser.add_argument('--log',action='store_true')
    parser.add_argument('--lang',choices=LANGS)
    parser.add_argument('--allow-capture',action='store_true',help='Allow system screenshots and desktop recording of this radar')
    args=parser.parse_args()
    default = package_language() if args.check or args.check_local else None
    select_language(args.lang or default)
    if not HAS_ZH:set_language('en')
    if args.check or args.check_local:return check(args.check_local)
    if args.sync==-1 or args.broadcast==-1:
        value=ask(args.sync==-1,args.allow_capture)
        if not value:return 0
        if args.sync==-1:args.sync=value
        else:args.broadcast=value
    q=queue.Queue()
    stop=threading.Event()
    mid=args.sync or args.broadcast
    args.request=FeedRequest(mid) if mid else None
    worker=threading.Thread(target=runner,args=(args,q,stop),daemon=True)
    worker.start()
    try:run(q,stop,allow_capture=args.allow_capture,request=args.request)
    finally:
        stop.set()
        worker.join(1.5)
    return 0


if __name__=='__main__':raise SystemExit(main())
