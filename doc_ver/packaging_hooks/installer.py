from pathlib import Path
from tempfile import TemporaryDirectory
import os
import subprocess
from zipfile import ZIP_DEFLATED, ZipFile


def build(root):
    bundle = root / "dist" / "FolioHistory"
    compiler = Path(os.environ["WINDIR"]) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"
    (root / "build").mkdir(exist_ok=True)
    with TemporaryDirectory(dir=root / "build") as temp:
        uninstall = Path(temp) / "Uninstall.exe"
        subprocess.run(
            [str(compiler), "/nologo", "/target:winexe", "/platform:x64",
             "/reference:System.Windows.Forms.dll", "/out:" + str(uninstall),
             str(root / "packaging_hooks/Uninstall.cs")],
            check=True,
        )
        payload = Path(temp) / "payload.zip"
        with ZipFile(payload, "w", ZIP_DEFLATED, compresslevel=5) as archive:
            for path in bundle.rglob("*"):
                if path.is_file():
                    archive.write(path, path.relative_to(bundle))
        setup = Path(temp) / "FolioHistorySetup.exe"
        subprocess.run(
            [
                str(compiler),
                "/nologo",
                "/target:winexe",
                "/platform:x64",
                "/reference:System.IO.Compression.dll",
                "/reference:System.IO.Compression.FileSystem.dll",
                "/reference:System.Windows.Forms.dll",
                "/resource:" + str(payload) + ",payload",
                "/resource:" + str(uninstall) + ",uninstall",
                "/out:" + str(setup),
                str(root / "packaging_hooks/Setup.cs"),
            ],
            check=True,
        )
        setup.replace(root / "dist" / setup.name)
