"""Compile the per-user installation wizard."""
import os
import subprocess
from folio.version import VERSION

def build(root):
    subprocess.run([os.environ.get("DOCVER_ISCC", "C:/InnoSetup/ISCC.exe"),
                    "/DBundleDir=" + str(root / "dist/Doc-Ver"),
                    "/DOutputDir=" + str(root / "dist"), "/DAppVersion=" + VERSION,
                    str(root.parent / "desktop/installer.iss")], check=True)
