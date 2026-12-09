"""The scanners Appraise runs, which it downloads for itself on first use.

Each tool is pinned to one release, and every download is checked against the
SHA-256 digest pinned in tools.toml before anything in it is run. Tools live in the
user's cache, one folder per version, so updating Appraise to a new pin fetches
the new release and never touches the old one. A copy already on PATH is used
only when a download isn't possible, for example offline or on an unusual
platform.
"""

import hashlib
import io
import platform
import shutil
import stat
import sys
import tarfile
import tempfile
import threading
import tomllib
import urllib.error
import urllib.request
import zipfile
from collections.abc import Mapping
from dataclasses import dataclass
from importlib.resources import files
from pathlib import Path

CACHE = Path.home() / ".cache" / "appraise" / "tools"
TIMEOUT_SECONDS = 120


@dataclass(frozen=True)
class Download:
    url: str
    sha256: str
    program: str
    """The file to run, inside the archive or as the download itself."""
    archive: str | None
    """``zip`` or ``tar.gz``, or None when the download is the program."""


@dataclass(frozen=True)
class Tool:
    name: str
    version: str
    downloads: Mapping[str, Download]
    """By platform, as ``platform_key`` names it, or ``any``."""


def load_tools() -> dict[str, Tool]:
    """The pinned tools, from ``tools.toml``."""
    data = tomllib.loads(files("appraise").joinpath("tools.toml").read_text(encoding="utf-8"))
    return {
        name: Tool(
            name,
            entry["version"],
            {
                key: Download(
                    item["url"],
                    item["sha256"],
                    item["program"],
                    item.get("archive") or _archive(item["url"]),
                )
                for key, item in entry["downloads"].items()
            },
        )
        for name, entry in data.items()
    }


def _archive(url: str) -> str | None:
    return next((kind for kind in ("zip", "tar.gz") if url.endswith(f".{kind}")), None)


_LOCKS: dict[str, threading.Lock] = {}
_LOCKS_LOCK = threading.Lock()


class ToolMissingError(Exception):
    """A tool could not be downloaded and isn't installed either."""


def platform_key() -> str | None:
    """This machine as the tools' downloads name it, or None if none is published for it."""
    system = {"linux": "linux", "darwin": "macos", "win32": "windows"}.get(sys.platform)
    machine = platform.machine().lower()
    arch = {"x86_64": "x64", "amd64": "x64", "arm64": "arm64", "aarch64": "arm64"}.get(machine)
    return f"{system}-{arch}" if system and arch else None


def locate(tool: Tool) -> Path:
    """The tool's program, downloading and checking it the first time.

    Raises ToolMissingError, with a reason that fits after "was skipped because",
    when there is no download for this platform or it fails, and the tool isn't
    on PATH either.
    """
    download = tool.downloads.get("any") or tool.downloads.get(platform_key() or "")
    if download is None:
        return _installed(tool, f"{tool.name} has no download for this platform")
    folder = CACHE / f"{tool.name}-{tool.version}"
    program = folder / download.program
    with _lock(tool.name):
        if not program.exists():
            try:
                _fetch(download, folder)
            except (OSError, urllib.error.URLError, ValueError) as error:
                return _installed(tool, f"{tool.name} couldn't be downloaded ({_reason(error)})")
    return program


def _installed(tool: Tool, reason: str) -> Path:
    found = shutil.which(tool.name)
    if found is None:
        raise ToolMissingError(reason)
    return Path(found)


def _lock(name: str) -> threading.Lock:
    with _LOCKS_LOCK:
        return _LOCKS.setdefault(name, threading.Lock())


def _fetch(download: Download, folder: Path) -> None:
    """Download, verify and unpack into ``folder``, which appears only once complete."""
    with urllib.request.urlopen(download.url, timeout=TIMEOUT_SECONDS) as response:  # noqa: S310  # pinned https URLs
        data = response.read()
    digest = hashlib.sha256(data).hexdigest()
    if digest != download.sha256:
        message = f"its checksum was {digest[:12]}…, not the pinned {download.sha256[:12]}…"
        raise ValueError(message)

    folder.parent.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix=f".{folder.name}-", dir=folder.parent))
    try:
        if download.archive == "zip":
            with zipfile.ZipFile(io.BytesIO(data)) as archive:
                _check_members(archive.namelist())
                archive.extractall(staging)  # noqa: S202  # paths checked just above
        elif download.archive == "tar.gz":
            with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as archive:
                archive.extractall(staging, filter="data")
        else:
            (staging / download.program).write_bytes(data)
        program = staging / download.program
        program.chmod(program.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
        try:
            staging.rename(folder)
        except OSError:
            if not (folder / download.program).exists():  # not another process's copy
                raise
    finally:
        shutil.rmtree(staging, ignore_errors=True)


def _check_members(names: list[str]) -> None:
    """Refuse a zip whose paths would land outside the folder it's unpacked into."""
    for name in names:
        if name.startswith(("/", "\\")) or ".." in Path(name).parts or ":" in name:
            message = f"the archive holds an unsafe path: {name}"
            raise ValueError(message)


def _reason(error: Exception) -> str:
    if isinstance(error, urllib.error.URLError) and not isinstance(error, urllib.error.HTTPError):
        return "no connection"
    return str(error) or type(error).__name__
