"""Build or package the Windows radar. Distribution inputs are explicitly selected."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import zipfile

from locale_ui import VERSION

ROOT = Path(__file__).resolve().parent
DATA = ['heroes.json', 'settings.json', 'combat.json', 'short.csv', 'replay.npz',
        'reference.npz', 'net.npz', 'dyn.npz', 'adv.npz', 'deep.npz', 'prior.npz']
ENTRIES = [
    ('原生小地图', 'Game minimap', '--window'),
    ('广播同步观战', 'Synced spectator', '--sync'),
    ('只看公开广播', 'Public broadcast', '--broadcast'),
    ('模拟小地图', 'Minimap simulation', '--screen-demo'),
    ('回看交火与击杀', 'Fight and kill replay', '--demo'),
    ('回看团战预测', 'Forecast replay', '--replay'),
    ('同步观战并记录', 'Synced spectator with logging', '--sync --log'),
]


def digest(path):
    with path.open('rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest()


def build(output):
    cmd = [sys.executable, '-m', 'PyInstaller', '--windowed', '--onedir', '--noupx',
           '--icon', 'NONE', '--name', 'ShiftCueRadar', '--distpath', str(output)]
    for name in ('scipy', 'sklearn', 'matplotlib', 'pandas', 'pytest', 'IPython'):
        cmd += ['--exclude-module', name]
    for name in DATA:
        cmd += ['--add-data', f'testing/{name};testing']
    cmd += ['--add-data', 'window_local/vision_weights.npz;window_local', 'app2.py']
    subprocess.run(cmd, cwd=ROOT, check=True)
    return output / 'ShiftCueRadar'


def assemble(args):
    if os.name != 'nt':
        raise SystemExit('Build on Windows x64.')
    output = args.out.resolve()
    output.mkdir(exist_ok=False, parents=True)
    app = args.app or build(output / 'dist')
    if not (app/'ShiftCueRadar.exe').is_file():
        raise FileNotFoundError('ShiftCueRadar.exe')
    for name in DATA:
        if digest(app/'_internal'/'testing'/name) != digest(ROOT/'testing'/name):
            raise ValueError('Unexpected model or sample: '+name)
    results = []
    for lang, code, label in [('zh', 'zh-CN', 0), ('en', 'en-US', 1)]:
        dest = output/code
        dest.mkdir()
        (dest/'screenshots').mkdir()
        shutil.copytree(app/'_internal', dest/'_internal')
        shutil.copy2(app/'ShiftCueRadar.exe', dest)
        shutil.copy2(args.ffmpeg, dest/'ffmpeg.exe')
        shutil.copytree(args.licenses, dest/'licenses')
        for name in ('README.md','README.zh-CN.md','THIRD_PARTY.md'):
            shutil.copy2(ROOT/name, dest)
        shutil.copytree(ROOT/'docs', dest/'docs')
        (dest/'language.txt').write_text(lang,encoding='ascii')
        for n, entry in enumerate(ENTRIES, start=1):
            file = dest / f'{n:02d}-{entry[label]}.cmd'
            file.write_text('@echo off\nstart "" "%~dp0ShiftCueRadar.exe" '+entry[2]+'\n',
                            encoding='ascii',newline='\r\n')
        subprocess.run([str(dest/'ShiftCueRadar.exe'),'--check-local'], cwd=dest, check=True,
                       creationflags=subprocess.CREATE_NO_WINDOW,timeout=50)
        report = json.loads((dest/'selftest.json').read_bytes())
        print(code,report,flush=True)
        if not report['ok'] or not report['screenshot'] or report['language']!=lang:
            raise RuntimeError('Package check failed')
        (dest/'selftest.json').unlink()
        path = output/f'ShiftCueRadar-{VERSION}-Win64-{code}.zip'
        folder = path.stem
        with zipfile.ZipFile(path, 'x', zipfile.ZIP_DEFLATED, compresslevel=5) as archive:
            for item in sorted(dest.rglob('*')):
                archive.write(item, folder+'/'+item.relative_to(dest).as_posix())
        with zipfile.ZipFile(path) as archive:
            problem=archive.testzip()
            if problem:raise ValueError(problem)
        results.append(f'{digest(path)}  {path.name}')
        print(results[-1],flush=True)
    (output/'SHA256SUMS.txt').write_text('\n'.join(results)+'\n', encoding='ascii', newline='\n')


if __name__ == '__main__':
    cli = argparse.ArgumentParser()
    cli.add_argument('--app', type=Path, help='Use an existing clean PyInstaller onedir build')
    cli.add_argument('--out',type=Path,default=ROOT/'out')
    cli.add_argument('--ffmpeg',type=Path,required=True,help='Windows FFmpeg with gfxcapture')
    cli.add_argument('--licenses',type=Path,required=True,help='Notices matching the supplied binaries')
    assemble(cli.parse_args())
