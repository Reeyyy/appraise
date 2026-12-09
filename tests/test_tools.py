import hashlib
import io
import tarfile
import urllib.error
import zipfile
from collections.abc import Callable
from pathlib import Path

import pytest

from appraise import tools

LOCATE = tools.locate  # the real one: every other test fakes it, so nothing downloads

type Serve = Callable[[bytes], list[str]]


@pytest.fixture
def serve(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Serve:
    """Answer every download with the given bytes; returns the URLs asked for."""
    monkeypatch.setattr(tools, "CACHE", tmp_path / "cache")
    monkeypatch.setattr("shutil.which", lambda _: None)
    asked: list[str] = []

    def using(data: bytes) -> list[str]:
        def urlopen(url: str, timeout: float) -> io.BytesIO:
            assert timeout == tools.TIMEOUT_SECONDS
            asked.append(url)
            return io.BytesIO(data)

        monkeypatch.setattr("urllib.request.urlopen", urlopen)
        return asked

    return using


def tool(data: bytes, program: str = "scanner", archive: str | None = None) -> tools.Tool:
    digest = hashlib.sha256(data).hexdigest()
    download = tools.Download("https://example.com/scanner", digest, program, archive)
    return tools.Tool("scanner", "1.0", {"any": download})


def zipped(files: dict[str, bytes]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for name, data in files.items():
            archive.writestr(name, data)
    return buffer.getvalue()


def tarred(files: dict[str, bytes]) -> bytes:
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as archive:
        for name, data in files.items():
            info = tarfile.TarInfo(name)
            info.size = len(data)
            archive.addfile(info, io.BytesIO(data))
    return buffer.getvalue()


def test_every_tool_is_pinned_with_a_checksum_for_each_platform() -> None:
    pinned = tools.load_tools()

    assert set(pinned) == {"gitleaks", "osv-scanner", "opengrep", "opengrep-rules"}
    for name in ("gitleaks", "osv-scanner", "opengrep"):
        assert set(pinned[name].downloads) == {
            "linux-x64", "linux-arm64", "macos-x64", "macos-arm64", "windows-x64",
        }  # fmt: skip
    every = [d for t in pinned.values() for d in t.downloads.values()]
    assert all(d.url.startswith("https://") and len(d.sha256) == 64 for d in every)
    assert pinned["gitleaks"].downloads["windows-x64"].archive == "zip"
    assert pinned["gitleaks"].downloads["linux-x64"].archive == "tar.gz"
    assert pinned["osv-scanner"].downloads["linux-x64"].archive is None
    assert pinned["opengrep-rules"].downloads["any"].archive == "tar.gz"


@pytest.mark.parametrize(
    ("system", "machine", "expected"),
    [("linux", "x86_64", "linux-x64"), ("darwin", "arm64", "macos-arm64"),
     ("win32", "AMD64", "windows-x64"), ("linux", "aarch64", "linux-arm64"),
     ("sunos5", "x86_64", None), ("linux", "riscv64", None)],
)  # fmt: skip
def test_platform_key_names_the_download_for_this_machine(
    monkeypatch: pytest.MonkeyPatch, system: str, machine: str, expected: str | None
) -> None:
    monkeypatch.setattr("sys.platform", system)
    monkeypatch.setattr("platform.machine", lambda: machine)

    assert tools.platform_key() == expected


@pytest.mark.parametrize(
    ("data", "archive", "program"),
    [(zipped({"bin/scanner": b"run me"}), "zip", "bin/scanner"),
     (tarred({"bin/scanner": b"run me"}), "tar.gz", "bin/scanner"),
     (b"run me", None, "scanner")],
)  # fmt: skip
def test_a_tool_is_downloaded_checked_and_unpacked_once(
    serve: Serve, tmp_path: Path, data: bytes, archive: str | None, program: str
) -> None:
    asked = serve(data)
    scanner = tool(data, program, archive)

    first, second = LOCATE(scanner), LOCATE(scanner)

    assert first == second == tmp_path / "cache" / "scanner-1.0" / program
    assert first.read_bytes() == b"run me"
    assert asked == ["https://example.com/scanner"]
    assert [p.name for p in (tmp_path / "cache").iterdir()] == ["scanner-1.0"]  # no staging left


def test_a_download_that_fails_its_checksum_is_never_unpacked(serve: Serve, tmp_path: Path) -> None:
    serve(b"tampered")
    scanner = tool(b"genuine")

    with pytest.raises(tools.ToolMissingError, match=r"couldn't be downloaded \(its checksum was"):
        LOCATE(scanner)
    assert not (tmp_path / "cache").exists()


@pytest.mark.parametrize("name", ["../escape", "/etc/passwd", "C:/evil", "a/../../b"])
def test_a_zip_reaching_outside_its_folder_is_refused(serve: Serve, name: str) -> None:
    data = zipped({name: b"x", "scanner": b"x"})
    serve(data)

    with pytest.raises(tools.ToolMissingError, match="unsafe path"):
        LOCATE(tool(data, archive="zip"))


@pytest.mark.parametrize(
    ("error", "reason"),
    [(urllib.error.URLError("unreachable"), "no connection"),
     (urllib.error.HTTPError("https://x", 404, "Not Found", {}, None), "HTTP Error 404: Not Found"),  # type: ignore[arg-type]
     (OSError(), "OSError")],
)  # fmt: skip
def test_a_failed_download_says_why(
    serve: Serve, monkeypatch: pytest.MonkeyPatch, error: Exception, reason: str
) -> None:
    serve(b"")

    def urlopen(*_: object, **__: object) -> None:
        raise error

    monkeypatch.setattr("urllib.request.urlopen", urlopen)

    with pytest.raises(tools.ToolMissingError) as raised:
        LOCATE(tool(b"x"))
    assert str(raised.value) == f"scanner couldn't be downloaded ({reason})"


def test_a_copy_on_path_stands_in_when_there_is_no_download(
    serve: Serve, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    serve(b"")
    elsewhere = tools.Tool("scanner", "1.0", {"plan9-x64": tool(b"x").downloads["any"]})

    with pytest.raises(tools.ToolMissingError, match="has no download for this platform"):
        LOCATE(elsewhere)
    monkeypatch.setattr("shutil.which", lambda name: str(tmp_path / name))
    assert LOCATE(elsewhere) == tmp_path / "scanner"


def test_another_process_finishing_first_is_fine_but_a_stray_folder_is_not(
    serve: Serve, tmp_path: Path
) -> None:
    serve(b"run me")
    download = tool(b"run me").downloads["any"]
    finished, stray = tmp_path / "finished", tmp_path / "stray"
    finished.mkdir()
    (finished / "scanner").write_bytes(b"run me")
    stray.mkdir()
    (stray / "other").write_bytes(b"")

    tools._fetch(download, finished)
    with pytest.raises(OSError):  # noqa: PT011  # whatever the platform calls it
        tools._fetch(download, stray)
    assert sorted(p.name for p in tmp_path.iterdir()) == ["finished", "stray"]
