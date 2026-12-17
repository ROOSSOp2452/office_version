"""Runs INSIDE a builder using that platform's Python, never host cross-compilation."""
import os
from pathlib import Path
import re
import runpy
import shutil
import subprocess
import sys
import tempfile
from urllib.parse import urlsplit

version = os.environ.get("DOCVER_VERSION", "")
if not re.fullmatch(r"(?:0|[1-9][0-9]{0,4})\.(?:0|[1-9][0-9]{0,4})\.(?:0|[1-9][0-9]{0,4})(?:-(?:alpha|beta|rc)\.[1-9][0-9]{0,3})?", version):
    raise SystemExit("Invalid DOCVER_VERSION")
mode = os.environ.get("DOCVER_PACKAGING", "onefile")
if mode not in ("onefile", "onedir"):
    raise SystemExit("Invalid packaging mode")
server = os.environ.get("DOCVER_SERVER_URL", "").rstrip("/")
parts_url = urlsplit(server)
if (not (parts_url.scheme == "https" or (parts_url.scheme == "http" and parts_url.hostname in ("localhost", "127.0.0.1", "::1")))
        or not parts_url.hostname or parts_url.username or parts_url.password
        or parts_url.path or parts_url.query or parts_url.fragment
        ):
    raise SystemExit("DOCVER_SERVER_URL must be HTTPS (or HTTP loopback), without credentials")
commit = os.environ.get("DOCVER_SOURCE_COMMIT", "")
if not re.fullmatch(r"[0-9a-f]{40}", commit):
    raise SystemExit("DOCVER_SOURCE_COMMIT must be an immutable full commit")
# A Linux archive always contains an onedir bundle; Windows always ships a wizard.
if sys.platform != "win32":
    mode = "onedir"
os.environ["DOCVER_PACKAGING"] = mode
base = Path(os.environ.get("DOCVER_SOURCE_ROOT", str(Path(__file__).resolve().parent)))
output = Path(os.environ.get("DOCVER_OUTPUT_DIR", "Z:/output" if sys.platform == "win32" else "/output"))
output.mkdir(parents=True, exist_ok=True)
os.environ["PYINSTALLER_CONFIG_DIR"] = os.environ.get("DOCVER_CACHE_DIR", "Z:/cache" if sys.platform == "win32" else "/cache")
subprocess.run([sys.executable, "-m", "pip", "check"], check=True)
with tempfile.TemporaryDirectory(prefix="docver-build-") as temporary:
    work = Path(temporary)
    os.environ["FOLIO_HOME"] = str(work / "isolated-history")
    source = work / "source"
    # Copy only desktop code into the isolated packaging directory.
    shutil.copytree(base / "doc_ver/folio", source / "folio",
                    ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "tests.py", "test_*.py"))
    shutil.copyfile(base / "doc_ver/launch.py", source / "launch.py")
    (source / "packaging_hooks").mkdir()
    shutil.copyfile(base / "doc_ver/packaging_hooks/hook-django.py", source / "packaging_hooks/hook-django.py")
    icon = base / "desktop/docver.ico"
    if not icon.exists():
        icon = base / "doc_ver/static/dashboard/assets/images/favicon.ico"
    shutil.copyfile(icon, source / "app.ico")
    shutil.copyfile(base / "desktop/update-public-key.pem", source / "folio/update-public-key.pem")
    from cryptography.hazmat.primitives.serialization import load_pem_public_key
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
    if not isinstance(load_pem_public_key((source / "folio/update-public-key.pem").read_bytes()), Ed25519PublicKey):
        raise SystemExit("Provision a valid Ed25519 desktop public update key before building")
    (source / "folio/version.py").write_text(f'VERSION = {version!r}\n', encoding="utf-8")
    (source / "folio/build_config.py").write_text(
        f'SERVER_URL = {server!r}\nSOURCE_COMMIT = {commit!r}\n', encoding="utf-8")
    parts = tuple(int(v) for v in version.split("-")[0].split(".")) + (0,)
    (source / "version.txt").write_text(
        "VSVersionInfo(ffi=FixedFileInfo(filevers=" + repr(parts) + ", prodvers=" + repr(parts) +
        ", mask=0x3f, flags=0, OS=0x40004, fileType=1, subtype=0, date=(0,0)), "
        "kids=[StringFileInfo([StringTable('040904B0', [StringStruct('ProductName', 'Doc-Ver'), "
        f"StringStruct('FileVersion', {version!r}), StringStruct('ProductVersion', {version!r})])]), "
        "VarFileInfo([VarStruct('Translation', [1033, 1200])])])", encoding="utf-8")
    os.environ["DOCVER_BUILD_SOURCE"] = str(source)
    subprocess.run([sys.executable, "-m", "compileall", "-q", str(source)], check=True)
    subprocess.run([sys.executable, "-m", "PyInstaller", "--noconfirm", "--distpath", str(work / "dist"),
                    "--workpath", str(work / "build"), str(base / "desktop/build.spec")], cwd=source, check=True)
    name = "Doc-Ver" if sys.platform == "win32" else "DocVer-linux-x64"
    if mode == "onedir" and sys.platform != "win32":
        archive = shutil.make_archive(str(work / name), "zip", work / "dist", name)
        shutil.copyfile(archive, output / (name + ".zip"))
    if sys.platform == "win32":
        policy = runpy.run_path(str(base / "docker/bundle-policy.py"))
        payload = work / "dist" / ("Doc-Ver" if mode == "onedir" else "Doc-Ver.exe")
        names = policy["verify_payload"](payload)
        if not any(name.replace("\\", "/").rsplit("/", 1)[-1].lower() == "qwindows.dll" for name in names):
            raise SystemExit("Windows payload is missing qwindows.dll")
        compiler = os.environ.get("DOCVER_ISCC", "C:/InnoSetup/ISCC.exe")
        bundle = work / "dist" / "Doc-Ver" if mode == "onedir" else work / "installer-payload"
        if mode == "onefile":
            bundle.mkdir()
            shutil.copyfile(work / "dist/Doc-Ver.exe", bundle / "Doc-Ver.exe")
        subprocess.run([compiler, "/DBundleDir=" + str(bundle), "/DOutputDir=" + str(output),
                        "/DAppVersion=" + version, str(base / "desktop/installer.iss")], check=True)
print("Build completed:", version, mode)
