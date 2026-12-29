"""Read the client image of Deadlock only. No desktop fallback, injection or input emulation."""
from pathlib import Path
from ctypes import wintypes as W
import ctypes as C
import threading,subprocess,time,sys
from dataclasses import dataclass
ROOT=Path(__file__).resolve().parent
def _ffmpeg():
    # Never run a binary selected by cwd or PATH. Frozen builds use a sidecar.
    if getattr(sys, 'frozen', False):
        return Path(sys.executable).resolve().parent / 'ffmpeg.exe'
    return ROOT.parent / 'ffmpeg.exe'

FF=_ffmpeg()
FRAME=282*316*3

def normalized(w,h):
    if w<640 or h<360 or not 1.20<=w/h<=4.0:raise ValueError('window size')
    return 2*round(w*360/h)
def pack(width):
    return (f'split=2[a][b];[a]crop=282:292:{width-282}:428[m];'
            f'[b]crop=69:24:{width//2-34}:8,pad=282:24:0:0:black[c];[m][c]vstack=inputs=2,format=bgr24[out]')
def command(hwnd,w,h):
    if not isinstance(hwnd,int) or hwnd<=0:raise ValueError('HWND required')
    width=normalized(w,h)
    graph=(f'gfxcapture=hwnd={hwnd}:max_framerate=5:capture_border=0:capture_cursor=0:'
           f'width={width}:height=720:resize_mode=scale,hwdownload,format=bgra,'+pack(width))
    return [str(FF),'-hide_banner','-nostdin','-loglevel','error','-filter_complex_threads','1','-filter_complex',graph,
        '-map','[out]','-an','-fps_mode','passthrough','-pix_fmt','bgr24','-f','rawvideo','pipe:1']
def unpack(blob):
    if len(blob)!=FRAME:raise ValueError('bad frame')
    import numpy as np
    b=np.frombuffer(blob,dtype=np.uint8).reshape(316,282,3)
    return b[:292],b[292:,:69].copy()

@dataclass(frozen=True)
class Source:
    hwnd:int
    pid:int
    w:int
    h:int

def bind(lib,fn,rv,*args):
    func=getattr(lib,fn)
    func.argtypes=args
    func.restype=rv
    return func
def game_window():
    u=C.WinDLL('user32');k=C.WinDLL('kernel32')
    cb=C.WINFUNCTYPE(W.BOOL,W.HWND,W.LPARAM)
    visible=bind(u,'IsWindowVisible',W.BOOL,W.HWND)
    iconic=bind(u,'IsIconic',W.BOOL,W.HWND)
    rect=bind(u,'GetClientRect',W.BOOL,W.HWND,C.POINTER(W.RECT))
    title=bind(u,'GetWindowTextW',C.c_int,W.HWND,W.LPWSTR,C.c_int)
    cls=bind(u,'GetClassNameW',C.c_int,W.HWND,W.LPWSTR,C.c_int)
    winpid=bind(u,'GetWindowThreadProcessId',W.DWORD,W.HWND,C.POINTER(W.DWORD))
    query=bind(k,'QueryFullProcessImageNameW',W.BOOL,W.HANDLE,W.DWORD,W.LPWSTR,C.POINTER(W.DWORD))
    op=bind(k,'OpenProcess',W.HANDLE,W.DWORD,W.BOOL,W.DWORD)
    close=bind(k,'CloseHandle',W.BOOL,W.HANDLE)
    candidates=[]
    @cb
    def visit(hwnd,_):
        if not visible(hwnd):return True
        name=C.create_unicode_buffer(180);wc=C.create_unicode_buffer(80)
        title(hwnd,name,len(name));cls(hwnd,wc,len(wc))
        if 'deadlock' not in name.value.lower() and not wc.value.upper().startswith('SDL'):return True
        pid=W.DWORD()
        if not winpid(hwnd,C.byref(pid)):return True
        handle=op(0x1000,False,pid.value) # QUERY_LIMITED_INFORMATION for executable name only
        if not handle:return True
        try:
            path=C.create_unicode_buffer(32768);size=W.DWORD(len(path))
            if not query(handle,0,path,C.byref(size)) or Path(path.value).name.casefold()!='deadlock.exe':return True
        finally:close(handle)
        r=W.RECT()
        if rect(hwnd,C.byref(r)):
            candidates.append((iconic(hwnd),Source(hwnd,pid.value,r.right,r.bottom)))
        return True
    bind(u,'EnumWindows',W.BOOL,cb,W.LPARAM)(visit,0)
    if not candidates:return None,'absent'
    minimized,s=max(candidates,key=lambda item:(not item[0],item[1].w*item[1].h))
    if minimized:return None,'minimized'
    try:normalized(s.w,s.h)
    except ValueError:return None,'size'
    return s,'ok'

class Reader:
    def __init__(self,source):
        self.source=source
        self.last=None
        self.message=''
        self.started=time.monotonic()
        self.proc=subprocess.Popen(command(source.hwnd,source.w,source.h),stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,stderr=subprocess.PIPE,bufsize=FRAME*2,creationflags=subprocess.CREATE_NO_WINDOW)
        threading.Thread(target=self.drain,daemon=True).start()
        threading.Thread(target=self.errors,daemon=True).start()
    def drain(self):
        try:
            while True:
                buf=self.proc.stdout.read(FRAME)
                if len(buf)!=FRAME:break
                self.last=(time.monotonic(),buf)
        except (OSError,ValueError):pass
        finally:self.proc.stdout.close()
    def errors(self):
        try:
            for line in self.proc.stderr:
                self.message=line.decode('utf8','replace').strip()[:220]
        except (OSError,ValueError):pass
        finally:self.proc.stderr.close()
    def close(self):
        if self.proc.poll() is None:
            self.proc.terminate()
            try:self.proc.wait(timeout=1.2)
            except subprocess.TimeoutExpired:
                self.proc.kill();self.proc.wait(timeout=1)
        self.last=None

class Capture:
    def __init__(self):
        self.reader=None
        self.retry=0.
        self.last_error=''
        self.serial=0
    def stop(self):
        r,self.reader=self.reader,None
        if r:r.close()
    def poll(self):
        now=time.monotonic()
        src,code=game_window()
        if self.reader and self.reader.source!=src:
            self.stop();self.retry=0
        if not src:return code,None
        if not FF.is_file():return 'missing',None
        if self.reader is None:
            if now<self.retry:return 'lost',None
            self.reader=Reader(src);self.serial+=1
            return 'starting',None
        r=self.reader
        stamp,buf=r.last or (r.started,None)
        if r.proc.poll() is not None or now-stamp>5.0:
            self.stop();self.retry=now+3.
            self.last_error=r.message or 'no fresh frames'
            return 'lost',None
        if not buf:return 'starting',None
        if now-stamp>.65:return 'stale',None
        return 'ok',(stamp,*unpack(buf))
