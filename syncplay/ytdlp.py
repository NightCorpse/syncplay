"""Download the official stable yt-dlp executable for Windows."""

import hashlib
import json
import os
from pathlib import Path
import platform
import re
from tempfile import TemporaryDirectory
from urllib.request import urlopen


RELEASES_API = "https://api.github.com/repos/yt-dlp/yt-dlp/releases/latest"
DOWNLOAD_BASE = "https://github.com/yt-dlp/yt-dlp/releases/download"
WINDOWS_ASSETS = {
    "AMD64": "yt-dlp.exe",
    "ARM64": "yt-dlp_arm64.exe",
    "X86": "yt-dlp_x86.exe",
}


def windowsExecutablePath():
    architecture = os.environ.get("PROCESSOR_ARCHITEW6432") or os.environ.get("PROCESSOR_ARCHITECTURE") or platform.machine()
    asset = WINDOWS_ASSETS.get(architecture.upper())
    if asset:
        localData = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
        return localData / "Syncplay" / "yt-dlp" / asset
    return None


def updateWindowsExecutable(executable):
    with urlopen(RELEASES_API, timeout=15) as response:
        release = json.load(response)
    tag = release["tag_name"]
    if not re.fullmatch(r"\d{4}\.\d{2}\.\d{2}(?:\.\d+)?", tag):
        raise ValueError("Unexpected yt-dlp release tag")
    asset = next((asset for asset in release["assets"] if asset["name"] == executable.name), None)
    digest = asset.get("digest") if asset else None
    if not digest or not re.fullmatch(r"sha256:[a-f0-9]{64}", digest):
        raise ValueError("Missing SHA-256 for {}".format(executable.name))
    expectedHash = digest.split(":", 1)[1]
    if executable.is_file():
        with executable.open("rb") as installed:
            sha256 = hashlib.sha256()
            for chunk in iter(lambda: installed.read(1024 * 1024), b""):
                sha256.update(chunk)
        if sha256.hexdigest() == expectedHash:
            return

    executable.parent.mkdir(parents=True, exist_ok=True)
    # Stage beside the destination so replacement is atomic and a bad download
    # never overwrites the last working copy.
    with TemporaryDirectory(prefix="download-", dir=executable.parent) as directory:
        staged = Path(directory) / executable.name
        sha256 = hashlib.sha256()
        url = "{}/{}/{}".format(DOWNLOAD_BASE, tag, executable.name)
        with urlopen(url, timeout=15) as response, staged.open("wb") as output:
            for chunk in iter(lambda: response.read(1024 * 1024), b""):
                sha256.update(chunk)
                output.write(chunk)
        if sha256.hexdigest() != expectedHash:
            raise ValueError("yt-dlp SHA-256 mismatch")
        staged.replace(executable)
