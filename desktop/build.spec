# Shared spec, executed by Windows Python under Wine or native Linux Python.
import os
import sys
import runpy
from pathlib import Path
from PyInstaller.utils.hooks import collect_data_files, collect_submodules

root = Path(os.environ['DOCVER_BUILD_SOURCE'])
windows = sys.platform == 'win32'
name = 'Doc-Ver' if windows else 'DocVer-linux-x64'
onefile = os.environ.get('DOCVER_PACKAGING', 'onefile') == 'onefile'
hidden = collect_submodules('folio') + collect_submodules('django.template') + collect_submodules('django.templatetags')
hidden += ['watchdog.observers.read_directory_changes', 'keyring.backends.Windows'] if windows else ['watchdog.observers.inotify', 'keyring.backends.SecretService'] + collect_submodules('secretstorage')
data = collect_data_files('django') + collect_data_files('docx') + collect_data_files('pptx')
data += [(str(root / 'folio/migrations'), 'folio/migrations'), (str(root / 'folio/update-public-key.pem'), 'folio')]
data += [(str(root / 'app.ico'), '.')]
a = Analysis([str(root / 'launch.py')], pathex=[str(root)], binaries=[], datas=data,
             hiddenimports=hidden, hookspath=[str(root / 'packaging_hooks')],
             excludes=['tkinter', 'doc_ver', 'user', 'website', 'releases', 'psycopg'], noarchive=False)
if windows:
    policy = runpy.run_path(str(Path(SPECPATH).parent / 'docker/bundle-policy.py'))
    a.binaries = policy['filter_toc'](a.binaries)
    a.datas = policy['filter_toc'](a.datas)
pyz = PYZ(a.pure)
options = dict(name=name, console=False, debug=False, strip=False, upx=False,
               icon=str(root / 'app.ico'), version=str(root / 'version.txt') if windows else None)
if onefile:
    exe = EXE(pyz, a.scripts, a.binaries, a.datas, [], **options)
else:
    exe = EXE(pyz, a.scripts, [], exclude_binaries=True, **options)
    coll = COLLECT(exe, a.binaries, a.datas, strip=False, upx=False, name=name)
