"""Wrap the PyInstaller onedir build into one exe that unpacks once.

Layout of dist/VaultPass.exe:
    [launcher][stored zip of the onedir folder][32-byte footer]

The footer is ``VLTPS001`` + uint64 zip length + 16 hex chars of the zip sha256.
The launcher reads only that footer on later starts.
"""

from __future__ import annotations

import hashlib
import os
import shutil
import struct
import subprocess
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ONEDIR = ROOT / "build" / "onedir" / "VaultPass"
LAUNCHER_CS = Path(__file__).resolve().parent / "VaultPassLauncher.cs"
DIST = ROOT / "dist" / "VaultPass.exe"
MAGIC = b"VLTPS001"


def find_csc() -> Path:
    windir = Path(os.environ.get("WINDIR", r"C:\Windows"))
    candidates = [
        windir / "Microsoft.NET" / "Framework64" / "v4.0.30319" / "csc.exe",
        windir / "Microsoft.NET" / "Framework" / "v4.0.30319" / "csc.exe",
    ]
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    raise SystemExit(
        "Could not find csc.exe (.NET Framework 4). "
        "It is required to compile the single-file launcher."
    )


def compile_launcher() -> Path:
    out = ROOT / "build" / "launcher.exe"
    out.parent.mkdir(parents=True, exist_ok=True)
    if out.exists():
        out.unlink()
    subprocess.check_call(
        [
            str(find_csc()),
            "/nologo",
            "/target:winexe",
            "/optimize+",
            "/codepage:65001",
            "/reference:System.IO.Compression.dll",
            "/reference:System.IO.Compression.FileSystem.dll",
            "/reference:System.Windows.Forms.dll",
            "/reference:System.Drawing.dll",
            f"/out:{out}",
            str(LAUNCHER_CS),
        ]
    )
    return out


def zip_runtime() -> Path:
    exe = ONEDIR / "VaultPass.exe"
    if not exe.is_file():
        raise SystemExit(f"Missing onedir build: {exe}")
    zip_path = ROOT / "build" / "vaultpass-runtime.zip"
    if zip_path.exists():
        zip_path.unlink()
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_STORED) as archive:
        for path in sorted(ONEDIR.rglob("*")):
            if path.is_file():
                archive.write(path, path.relative_to(ONEDIR).as_posix())
    return zip_path


def write_exe(launcher: Path, payload: Path) -> None:
    digest = hashlib.sha256()
    size = 0
    with payload.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
            size += len(chunk)
    build_id = digest.hexdigest()[:16].encode("ascii")
    footer = MAGIC + struct.pack("<Q", size) + build_id

    DIST.parent.mkdir(parents=True, exist_ok=True)
    tmp = DIST.with_suffix(".exe.tmp")
    if tmp.exists():
        tmp.unlink()
    with tmp.open("wb") as out, launcher.open("rb") as launch, payload.open("rb") as packed:
        shutil.copyfileobj(launch, out)
        shutil.copyfileobj(packed, out)
        out.write(footer)
    try:
        tmp.replace(DIST)
    except OSError as exc:
        raise SystemExit(
            f"Could not write {DIST}. Close VaultPass if it is running.\n{exc}"
        ) from exc
    megabytes = DIST.stat().st_size / (1024 * 1024)
    print(f"Built {DIST} ({megabytes:.1f} MB)")
    print(f"Runtime id {build_id.decode('ascii')}")
    print("First open unpacks once. Later opens reuse that cache.")


def main() -> None:
    launcher = compile_launcher()
    payload = zip_runtime()
    write_exe(launcher, payload)


if __name__ == "__main__":
    try:
        main()
    except subprocess.CalledProcessError as exc:
        sys.exit(exc.returncode or 1)
