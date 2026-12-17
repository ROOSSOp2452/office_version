import os
import runpy
import sys
from pathlib import Path

root = Path(os.environ['DOCVER_SMOKE_ROOT'])
policy = runpy.run_path(str(Path(SPECPATH) / 'bundle-policy.py'))
a = Analysis([str(root / 'smoke.py')], pathex=[], binaries=[], datas=[], hiddenimports=[])
if sys.platform == 'win32':
    a.binaries = policy['filter_toc'](a.binaries)
    a.datas = policy['filter_toc'](a.datas)
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name='qt-smoke', console=True, upx=False)
coll = COLLECT(exe, a.binaries, a.datas, name='qt-smoke', upx=False)
