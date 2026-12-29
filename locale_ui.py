"""One operator UI language per process. Launchers can override the package default."""
import os
import sys
from pathlib import Path

VERSION = '0.3.1'
LANGS = ('zh', 'en')
BASE = Path(sys.executable).parent if getattr(sys, 'frozen', False) else Path(__file__).resolve().parent
_language = 'zh'


def english():
    return _language == 'en'


def tr(zh, en):
    return en if english() else zh


def set_language(code):
    global _language
    if code not in LANGS:
        raise ValueError('invalid_language')
    _language = code


def package_language():
    try:
        target = (BASE / 'language.txt').read_text(encoding='utf-8-sig').strip()
        if target in LANGS:
            return target
    except (OSError, UnicodeError):
        pass
    return 'zh'


def preference_path():
    folder = Path(os.environ.get('LOCALAPPDATA') or Path.home()) / 'ShiftCue'
    return folder / ('language-' + package_language() + '.txt')


def select_language(code=None):
    if code is None:
        try:
            pref = preference_path().read_text(encoding='utf-8').strip()
        except (OSError, UnicodeError):
            pref = None
        code = pref if pref in LANGS else package_language()
    set_language(code)


def remember_language(code):
    set_language(code)
    try:
        target = preference_path()
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(code, encoding='utf-8')
        return True
    except OSError:
        return False
