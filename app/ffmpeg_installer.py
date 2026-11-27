import ctypes
import hashlib
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import winreg
import zipfile
from pathlib import Path, PurePosixPath

import requests


_ARCHIVE_URL = (
    "https://www.gyan.dev/ffmpeg/builds/ffmpeg-release-essentials.zip"
)


def _application_directory() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


_INSTALL_DIRECTORY = _application_directory()
_EXECUTABLES = ("ffmpeg.exe", "ffprobe.exe", "ffplay.exe")


class FFmpegInstallCancelled(RuntimeError):
    pass


class FFmpegPathUpdateError(RuntimeError):
    pass


def _report_progress(callback, phase, fraction=None):
    if callback:
        callback(phase, fraction)


def _check_cancelled(cancel_event):
    if cancel_event and cancel_event.is_set():
        raise FFmpegInstallCancelled("FFmpeg setup was cancelled.")


def findFFmpeg() -> str | None:
    configured = getFFmpegPath()
    if configured and Path(configured).is_file():
        return configured
    return shutil.which("ffmpeg") or shutil.which("ffmpeg.exe")


def getFFmpegPath() -> str | None:
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Musica") as key:
            value, _ = winreg.QueryValueEx(key, "FFmpegPath")
            return value
    except FileNotFoundError:
        return None


def saveFFmpegPath(executable_path: str) -> str:
    executable = Path(executable_path).expanduser()
    if executable.is_dir():
        executable = executable / "ffmpeg.exe"
    executable = executable.resolve()
    if executable.name.lower() != "ffmpeg.exe" or not executable.is_file():
        raise ValueError("Select an existing ffmpeg.exe file.")
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, r"Software\Musica") as key:
        winreg.SetValueEx(
            key,
            "FFmpegPath",
            0,
            winreg.REG_SZ,
            str(executable),
        )
    return str(executable)


def _ps_quote(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def _download_archive(
    archive_path: Path,
    progress_callback=None,
    cancel_event=None,
) -> None:
    _report_progress(progress_callback, "Checking the FFmpeg checksum")
    _check_cancelled(cancel_event)
    checksum_response = requests.get(_ARCHIVE_URL + ".sha256", timeout=30)
    checksum_response.raise_for_status()
    expected_hash = checksum_response.text.strip().split()[0].lower()
    if not re.fullmatch(r"[a-f0-9]{64}", expected_hash):
        raise RuntimeError("The FFmpeg download returned an invalid SHA-256 checksum.")

    digest = hashlib.sha256()
    with requests.get(
        _ARCHIVE_URL,
        stream=True,
        timeout=(30, 120),
    ) as response:
        response.raise_for_status()
        try:
            content_length = int(response.headers.get("Content-Length", ""))
        except ValueError:
            content_length = 0
        downloaded = 0
        _report_progress(progress_callback, "Downloading FFmpeg", 0.0)
        with archive_path.open("wb") as archive_file:
            for chunk in response.iter_content(chunk_size=1024 * 1024):
                _check_cancelled(cancel_event)
                if chunk:
                    digest.update(chunk)
                    archive_file.write(chunk)
                    downloaded += len(chunk)
                    fraction = (
                        min(1.0, downloaded / content_length)
                        if content_length > 0 else None
                    )
                    _report_progress(progress_callback, "Downloading FFmpeg", fraction)
    if digest.hexdigest() != expected_hash:
        raise RuntimeError("The FFmpeg archive did not match its published checksum.")


def _extract_binaries(
    archive_path: Path,
    binary_directory: Path,
    progress_callback=None,
    cancel_event=None,
) -> None:
    found = set()
    with zipfile.ZipFile(archive_path) as archive:
        entries = archive.infolist()
        binaries = [
            entry for entry in entries
            if PurePosixPath(entry.filename).parent.name.lower() == "bin"
            and PurePosixPath(entry.filename).name.lower() in _EXECUTABLES
        ]
        for index, entry in enumerate(binaries):
            _check_cancelled(cancel_event)
            path = PurePosixPath(entry.filename)
            name = path.name.lower()
            destination = binary_directory / name
            with archive.open(entry) as source, destination.open("wb") as target:
                shutil.copyfileobj(source, target)
            found.add(name)
            _report_progress(
                progress_callback,
                "Preparing FFmpeg binaries",
                (index + 1) / max(1, len(binaries)),
            )
    missing = set(_EXECUTABLES) - found
    if missing:
        raise RuntimeError(
            "The FFmpeg archive is missing required binaries: "
            + ", ".join(sorted(missing))
        )


def _elevated_install(
    binary_directory: Path,
    status_path: Path,
    install_path: str | None = None,
    copy_binaries: bool = True,
    progress_callback=None,
    cancel_event=None,
) -> None:
    install_path = install_path or str(_INSTALL_DIRECTORY)
    _check_cancelled(cancel_event)
    copy_script = """
    foreach ($name in @('ffmpeg.exe', 'ffprobe.exe', 'ffplay.exe')) {
        Copy-Item -LiteralPath (Join-Path $source $name) -Destination $destination -Force
    }
""" if copy_binaries else ""
    script = f"""
$ErrorActionPreference = 'Stop'
try {{
    $source = {_ps_quote(str(binary_directory))}
    $destination = {_ps_quote(install_path)}
    $status = {_ps_quote(str(status_path))}
    New-Item -ItemType Directory -Force -Path $destination | Out-Null
{copy_script}
}} catch {{
    [IO.File]::WriteAllText($status, ('INSTALL_ERROR: ' + $_.Exception.Message))
    exit 1
}}
[IO.File]::WriteAllText($status, 'OK')
"""
    script_path = status_path.with_suffix(".ps1")
    script_path.write_text(script, encoding="utf-8")
    powershell = shutil.which("powershell.exe") or shutil.which("powershell")
    if not powershell:
        raise RuntimeError("Windows PowerShell could not be found.")

    _report_progress(
        progress_callback,
        "Waiting for administrator permission",
    )
    _check_cancelled(cancel_event)
    shell_execute = ctypes.windll.shell32.ShellExecuteW
    shell_execute.argtypes = [
        ctypes.c_void_p,
        ctypes.c_wchar_p,
        ctypes.c_wchar_p,
        ctypes.c_wchar_p,
        ctypes.c_wchar_p,
        ctypes.c_int,
    ]
    shell_execute.restype = ctypes.c_void_p
    result = shell_execute(
        None,
        "runas",
        powershell,
        f'-NoProfile -ExecutionPolicy Bypass -File "{script_path}"',
        None,
        0,
    )
    if result is None or result <= 32:
        if result == 5:
            raise RuntimeError("Windows denied permission to install FFmpeg.")
        if result == 1223:
            raise FFmpegInstallCancelled("FFmpeg setup was cancelled.")
        raise RuntimeError(f"Could not start the elevated installer (error {result}).")

    deadline = time.monotonic() + 300
    while not status_path.exists():
        if time.monotonic() >= deadline:
            raise TimeoutError("Timed out waiting for the elevated FFmpeg installer.")
        time.sleep(0.25)
    status = status_path.read_text(encoding="utf-8")
    if status != "OK":
        raise RuntimeError(status)


def _add_directory_to_process_path(directory: Path) -> None:
    directory_text = str(directory.resolve())
    existing = os.environ.get("PATH", "").split(os.pathsep)
    if not any(
        value and os.path.normcase(os.path.abspath(value)) == os.path.normcase(directory_text)
        for value in existing
    ):
        os.environ["PATH"] = directory_text + os.pathsep + os.environ.get("PATH", "")

def add_to_path(directory: str, scope: str = "user") -> bool:
    directory = os.path.normpath(os.path.abspath(directory))

    if not os.path.isdir(directory):
        raise FileNotFoundError(directory)

    if scope.lower() == "user":
        root = winreg.HKEY_CURRENT_USER
        subkey = "Environment"
    elif scope.lower() == "system":
        root = winreg.HKEY_LOCAL_MACHINE
        subkey = (
            r"SYSTEM\CurrentControlSet\Control"
            r"\Session Manager\Environment"
        )
    else:
        raise ValueError("Scope must be 'user' or 'system'")

    access = winreg.KEY_READ | winreg.KEY_SET_VALUE

    with winreg.OpenKey(
        root, subkey, 0, access
    ) as key:

        try:
            current, value_type = winreg.QueryValueEx(
                key, "Path"
            )
        except FileNotFoundError:
            current = ""
            value_type = winreg.REG_EXPAND_SZ

        entries = current.split(";") if current else []

        normalized = {
            os.path.normcase(os.path.normpath(p))
            for p in entries if p.strip()
        }

        if os.path.normcase(directory) in normalized:
            return False

        updated = current.rstrip(";")
        updated = f"{updated};{directory}" if updated else directory

        winreg.SetValueEx(
            key, "Path", 0, value_type, updated
        )

    # Notify Windows that environment variables changed.
    HWND_BROADCAST = 0xFFFF
    WM_SETTINGCHANGE = 0x001A
    SMTO_ABORTIFHUNG = 0x0002

    ctypes.windll.user32.SendMessageTimeoutW(
        HWND_BROADCAST,
        WM_SETTINGCHANGE,
        0,
        "Environment",
        SMTO_ABORTIFHUNG,
        5000,
        None
    )

    return True

def registerFFmpegPath(
    executable_path: str,
    progress_callback=None,
    cancel_event=None,
) -> str:
    executable = saveFFmpegPath(executable_path)
    executable_path = Path(executable)
    _check_cancelled(cancel_event)
    _report_progress(progress_callback, "Adding FFmpeg to the current user's PATH")
    try:
        add_to_path(str(executable_path.parent))
    except OSError as error:
        _add_directory_to_process_path(executable_path.parent)
        raise FFmpegPathUpdateError(
            f"FFmpeg is saved in Musica's settings at {executable_path}, but "
            f"its folder could not be added to the current user's PATH: {error}"
        ) from error
    _add_directory_to_process_path(executable_path.parent)
    return str(executable)


def installFFmpeg(progress_callback=None, cancel_event=None) -> str:
    existing = findFFmpeg()
    if existing:
        return existing
    if os.name != "nt":
        raise RuntimeError("Automatic FFmpeg installation is only supported on Windows.")

    with tempfile.TemporaryDirectory(prefix="musica-ffmpeg-") as temporary:
        temporary_path = Path(temporary)
        archive_path = temporary_path / "ffmpeg.zip"
        binary_directory = temporary_path / "bin"
        binary_directory.mkdir()
        status_path = temporary_path / "install.status"
        _download_archive(archive_path, progress_callback, cancel_event)
        _check_cancelled(cancel_event)
        _extract_binaries(
            archive_path,
            binary_directory,
            progress_callback,
            cancel_event,
        )
        _elevated_install(
            binary_directory,
            status_path,
            progress_callback=progress_callback,
            cancel_event=cancel_event,
        )

    executable = str(_INSTALL_DIRECTORY / "ffmpeg.exe")
    saveFFmpegPath(executable)
    try:
        add_to_path(str(_INSTALL_DIRECTORY))
    except OSError as error:
        _add_directory_to_process_path(_INSTALL_DIRECTORY)
        raise FFmpegPathUpdateError(
            f"FFmpeg was installed and saved in Musica's settings at "
            f"{executable}, but its folder could not be added to the current "
            f"user's PATH: {error}"
        ) from error
    _add_directory_to_process_path(_INSTALL_DIRECTORY)
    return executable
