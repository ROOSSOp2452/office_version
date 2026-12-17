"""Prepare/reuse one toolchain, tagged for an immutable application commit."""
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
import sys

CONTEXT_FILES = ("Dockerfile", ".dockerignore", "builder-entrypoint.sh", "requirements.desktop.txt",
                 "build-icu.sh", "icu-forwarder.py", "bundle-policy.py", "validate-toolchain.py", "smoke.spec")


def output(*args):
    return subprocess.check_output(args, text=True).strip()


def toolchain_fingerprint(inputs, files):
    fingerprint = hashlib.sha256(json.dumps(inputs, sort_keys=True).encode())
    for name, data in sorted(files.items()):
        fingerprint.update(name.encode() + b"\0" + data + b"\0")
    return fingerprint.hexdigest()


def main():
    os.chdir(Path(__file__).resolve().parents[1])
    commit = os.environ.get("RELEASE_SOURCE_COMMIT") or output("git", "rev-parse", "HEAD")
    if not re.fullmatch(r"[0-9a-f]{40}", commit):
        raise SystemExit("RELEASE_SOURCE_COMMIT must be a full Git commit")
    subprocess.run(["git", "cat-file", "-e", commit + "^{commit}"], check=True)
    subprocess.run([sys.executable, "scripts/verify-source.py", "--commit", commit], check=True)
    inputs = {key: os.environ.get(key, default) for key, default in {
        "UBUNTU_IMAGE": "", "APT_SNAPSHOT": "", "PYTHON_WINDOWS_VERSION": "3.13.5",
        "PYTHON_WINDOWS_SHA256": "", "INNO_VERSION": "6.7.4", "INNO_SHA256": ""}.items()}
    if not re.fullmatch(r"ubuntu:24\.04@sha256:[0-9a-f]{64}", inputs["UBUNTU_IMAGE"]):
        raise SystemExit("Set a verified ubuntu:24.04@sha256 digest")
    if not re.fullmatch(r"[0-9]{8}T[0-9]{6}Z", inputs["APT_SNAPSHOT"]):
        raise SystemExit("Set a fixed APT_SNAPSHOT (YYYYMMDDTHHMMSSZ)")
    for name in ("PYTHON_WINDOWS_SHA256", "INNO_SHA256"):
        if not re.fullmatch(r"[0-9a-f]{64}", inputs[name]):
            raise SystemExit("Set a verified " + name)
    for name in ("PYTHON_WINDOWS_VERSION", "INNO_VERSION"):
        if not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", inputs[name]):
            raise SystemExit("Invalid " + name)
    if inputs["PYTHON_WINDOWS_VERSION"] != "3.13.5" or inputs["INNO_VERSION"] != "6.7.4":
        raise SystemExit("This reviewed toolchain requires Python 3.13.5 and Inno Setup 6.7.4")
    files = {name: subprocess.check_output(["git", "show", f"{commit}:docker/{name}"])
             for name in CONTEXT_FILES}
    fingerprint = toolchain_fingerprint(inputs, files)
    label = "io.docver.toolchain=" + fingerprint
    tag = "docver-builder:" + commit
    existing = subprocess.run(["docker", "image", "inspect", tag], capture_output=True, text=True)
    if existing.returncode == 0:
        details = json.loads(existing.stdout)[0]
        if (details["Config"].get("Labels") or {}).get("io.docver.toolchain") != fingerprint:
            raise SystemExit("Commit tag already names a different toolchain; commit reviewed input changes first.")
        identity = details["Id"]
    else:
        candidates = output("docker", "image", "ls", "--quiet", "--no-trunc", "--filter", "label=" + label).splitlines()
        if candidates:
            identity = candidates[0]
            subprocess.run(["docker", "tag", identity, tag], check=True)
            print("Reused prepared toolchain:", identity)
        else:
            with tempfile.TemporaryDirectory(prefix="docver-toolchain-") as directory:
                for name, data in files.items():
                    (Path(directory) / name).write_bytes(data)
                command = ["docker", "build", "--platform", "linux/amd64", "--label", label, "--tag", tag]
                for key, value in inputs.items():
                    command += ["--build-arg", f"{key}={value}"]
                subprocess.run([*command, directory], check=True)
            identity = output("docker", "image", "inspect", "--format", "{{.Id}}", tag)
    print("RELEASE_SOURCE_COMMIT=" + commit)
    print("BUILD_IMAGE=" + identity)
    print("Prepared tag:", tag)
    print("Copy immutable inputs to BOTH host environments and restart Doc-Ver services.")


if __name__ == "__main__":
    main()
