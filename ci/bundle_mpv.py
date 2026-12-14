"""Stage the pinned Windows mpv build before NSIS collects the package files."""

import hashlib
import os
from pathlib import Path
import shutil
import struct
import subprocess
from tempfile import TemporaryDirectory
from urllib.request import urlopen


RELEASE = "20261210"
REVISION = "afd386480c"
UPSTREAM = "https://github.com/shinchiro/mpv-winbuild-cmake"
ARCHIVES = {
    32: ("i686", "74ef18a631270a62f94199656fed4b220d6d6526217b0c4ddda662fff3d5ce27"),
    64: ("x86_64", "f91b579ecbbf620c7dcd4de100e5a79589fb5ea224e9d2e95c78c792d5eea63a"),
}


def bundle_mpv(destination):
    arch, expected_hash = ARCHIVES[struct.calcsize("P") * 8]
    release_url = f"{UPSTREAM}/releases/tag/{RELEASE}"
    archive_name = f"mpv-{arch}-{RELEASE}-git-{REVISION}.7z"
    archive_url = f"{UPSTREAM}/releases/download/{RELEASE}/{archive_name}"
    seven_zip = shutil.which("7z") or Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "7-Zip" / "7z.exe"
    if not Path(seven_zip).is_file():
        raise RuntimeError("Install 7-Zip to build the Windows package with mpv.")

    destination = Path(destination).resolve()
    with TemporaryDirectory() as work:
        archive = Path(work) / archive_name
        with urlopen(archive_url, timeout=60) as response, archive.open("wb") as output:
            shutil.copyfileobj(response, output)
        if hashlib.sha256(archive.read_bytes()).hexdigest() != expected_hash:
            raise RuntimeError(f"Checksum mismatch for {archive_name}")

        subprocess.run(
            [str(seven_zip), "x", "-y", f"-o{destination}", str(archive),
             "mpv.exe", "mpv.com", "d3dcompiler_43.dll"],
            check=True,
        )
        if not all((destination / file).is_file() for file in ("mpv.exe", "mpv.com", "d3dcompiler_43.dll")):
            raise RuntimeError(f"Missing runtime files in {archive_name}")

    source_url = f"https://github.com/mpv-player/mpv/tree/{REVISION}"
    with urlopen(f"https://raw.githubusercontent.com/mpv-player/mpv/{REVISION}/LICENSE.GPL", timeout=30) as response:
        (destination / "LICENSE.GPL").write_bytes(response.read())
    (destination / "SOURCE.txt").write_text(
        f"Unmodified mpv Windows build: {release_url}\n"
        f"Binary archive: {archive_url}\n"
        f"mpv source: {source_url}\n"
        f"Build recipes and dependency sources: {UPSTREAM}\n"
        "See the release's linked workflow run for this build's dependency revisions.\n",
        encoding="utf-8",
    )
