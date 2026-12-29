"""In-panel preferences. This window stays inside the radar capture boundary."""
from functools import lru_cache
import os
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont
from locale_ui import VERSION, english, tr

FONT_DIR = Path(os.environ.get('WINDIR', 'C:/Windows')) / 'Fonts'
HAS_ZH = (FONT_DIR/'msyh.ttc').is_file()
BUTTONS = {
    'back': (10, 5, 88, 44), 'zh': (18, 99, 166, 137),
    'en': (176, 99, 324, 137), 'capture': (12, 182, 330, 242),
    'done': (18, 456, 324, 498),
}


def button(x, y):
    for action, (a, b, c, d) in BUTTONS.items():
        if a <= x <= c and b <= y <= d:
            return action
    return None


@lru_cache(32)
def _font(size, bold, chinese):
    file = ('msyhbd.ttc' if bold else 'msyh.ttc') if chinese and HAS_ZH else (
        'segoeuib.ttf' if bold else 'segoeui.ttf')
    return ImageFont.truetype(str(FONT_DIR/file), size)


def draw_settings(scale, hover, requested, capturable, shot_key, notice=''):
    z = 3
    canvas = Image.new('RGB', (342*z, 518*z), '#101921')
    draw = ImageDraw.Draw(canvas)
    mint, ink, dim, gold = '#5fe1c2', '#f3f6f6', '#adc1ca', '#ffda62'
    def box(coords, color, radius=8, edge=None):
        draw.rounded_rectangle(tuple(int(i*z) for i in coords), radius*z, color,
                               outline=edge, width=z)
    def label(x, y, value, size=12, color=ink, bold=False, anchor='lm', width=306):
        chinese = not english() or any('\u4e00' <= ch <= '\u9fff' for ch in value)
        size = int(size*z)
        face = _font(size, bold, chinese)
        while size > 9*z and face.getlength(value) > width*z:
            size -= 1
            face = _font(size, bold, chinese)
        draw.text((x*z, y*z), value, fill=color, font=face, anchor=anchor)
    box((0, 0, 342, 49), '#192630', 0)
    if hover == 'back':
        box(BUTTONS['back'], '#283d49')
    draw.line([(25*z,18*z),(19*z,24*z),(25*z,30*z)],fill=mint,width=2*z)
    label(32, 24, tr('返回','Back'), 13, mint, True)
    label(171, 24, tr('雷达设置','Radar settings'), 15, ink, True, 'mm')
    label(323, 24, VERSION, 11, dim, False, 'rm')
    label(18, 76, tr('界面语言','Language'), 14, ink, True)
    for action, title in [('zh', '简体中文' if HAS_ZH else 'Chinese'), ('en','English')]:
        active = (action == 'en') == english()
        box(BUTTONS[action], '#163833' if active else '#213542' if hover==action else '#192630',
            edge=mint if active else '#405361')
        label(92 if action=='zh' else 250, 117, title, 13, mint if active else dim, True, 'mm')
    label(18, 165, tr('屏幕捕获','Screen capture'), 14, ink, True)
    box(BUTTONS['capture'], '#203442' if hover=='capture' else '#192630')
    label(25, 201, tr('允许系统截图与录屏','Allow screenshots and recording'), 13, ink, True, width=232)
    label(25, 223, tr('仅本次运行，重启后关闭','Off again on next launch'), 11.5, dim)
    box((269,200,313,224), gold if requested else '#455866', 12)
    x = 301 if requested else 281
    draw.ellipse(((x-9)*z,203*z,(x+9)*z,221*z),fill='#101921' if requested else ink)
    if requested:
        lines = [tr('已允许系统截屏，桌面采集可能录到雷达。','Desktop capture can include the radar.'),
                 tr('直播前请关闭并试录确认。','Turn this off and test before going live.')]
    elif capturable:
        lines = [tr('Windows 未能排除雷达，仍可能被录到。','Windows could not exclude the radar.'),
                 tr('请检查采集方式，直播前先试录。','Check your capture setup before going live.')]
    else:
        lines = [tr('已请求 Windows 从系统捕获中排除雷达。','Windows capture exclusion is on.'),
                 tr('采集卡等设备仍可能拍到，请先试录。','Some devices may still record it. Test first.')]
    for i, line in enumerate(lines):
        label(18, 265+i*20, line, 12, gold if capturable else dim)
    box((18,310,324,311), '#334652', 0)
    label(18, 336, tr('单独保存雷达','Save the radar only'), 14, ink, True)
    label(324, 336, shot_key or tr('顶部截图按钮','Snap button'), 12, mint, True, 'rm', 125)
    label(18, 364, tr('随时可用，无需打开系统截图。','Works even when system capture is off.'), 12, dim)
    label(18, 384, tr('PNG 保存在程序目录的 screenshots 文件夹。','PNGs go to screenshots beside the app.'), 12, dim)
    if notice:
        label(171, 426, notice, 12, gold, False, 'mm')
    box(BUTTONS['done'], '#8df4d8' if hover=='done' else mint)
    label(171, 477, tr('返回雷达','Back to radar'), 14, '#102127', True, 'mm')
    return canvas.resize((round(342*scale), round(518*scale)), Image.Resampling.LANCZOS)
