import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import sysconfig
import tempfile
from pathlib import Path

from PIL import Image

from ffmpeg_installer import findFFmpeg
from files import sanitizeFilename
from metadata import clearMetadata, markDownloaded, readCoverArt
from search import (
    SOUNDCLOUD,
    SPOTIFY,
    YOUTUBE_MUSIC,
    searchYoutubeMusicVideoId,
)


class DownloadCancelled(RuntimeError):
    pass


def _check_cancelled(cancel_event):
    if cancel_event and cancel_event.is_set():
        raise DownloadCancelled("Download was cancelled.")


def _report_progress(progress_callback, phase, fraction=None):
    if progress_callback:
        progress_callback(phase, fraction)


def _spotdl_executable() -> str | None:
    executable = shutil.which("spotdl") or shutil.which("spotdl.exe")
    if executable:
        return executable

    script_directories = {
        sysconfig.get_path("scripts"),
        str(Path(sys.executable).resolve().parent),
    }
    try:
        script_directories.add(sysconfig.get_path("scripts", scheme="nt_user"))
    except (KeyError, ValueError):
        pass

    for directory in script_directories:
        if not directory:
            continue
        candidate = Path(directory) / "spotdl.exe"
        if candidate.is_file():
            return str(candidate)

    if importlib.util.find_spec("spotdl"):
        return None

    raise RuntimeError(
        "Spotify downloads require spotDL in the current Python environment. "
        f"Install it with: \"{sys.executable}\" -m pip install spotdl"
    )


def _run_spotdl(
    arguments: list[str],
    cancel_event=None,
    progress_callback=None,
) -> subprocess.CompletedProcess:
    executable = _spotdl_executable()
    if executable is None:
        command = [sys.executable, "-m", "spotdl", *arguments]
    else:
        command = [executable, *arguments]
    _check_cancelled(cancel_event)
    _report_progress(
        progress_callback,
        "Fetching metadata" if arguments[0] == "save" else "Downloading",
    )
    executable = findFFmpeg()
    environment = os.environ.copy()
    if executable:
        ffmpeg_directory = str(Path(executable).resolve().parent)
        environment["PATH"] = (
            ffmpeg_directory + os.pathsep + environment.get("PATH", "")
        )
    with tempfile.TemporaryFile(mode="w+t", encoding="utf-8") as output_file:
        process = subprocess.Popen(
            command,
            stdout=output_file,
            stderr=subprocess.STDOUT,
            env=environment,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        try:
            while process.poll() is None:
                if cancel_event and cancel_event.is_set():
                    try:
                        process.terminate()
                    except OSError:
                        if process.poll() is None:
                            raise
                    try:
                        process.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        try:
                            process.kill()
                        except OSError:
                            if process.poll() is None:
                                raise
                        process.wait()
                    raise DownloadCancelled("Download was cancelled.")
                try:
                    process.wait(timeout=0.1)
                except subprocess.TimeoutExpired:
                    continue
        except Exception:
            if process.poll() is None:
                try:
                    process.terminate()
                except OSError:
                    if process.poll() is None:
                        raise
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    try:
                        process.kill()
                    except OSError:
                        if process.poll() is None:
                            raise
                    process.wait()
            raise
        output_file.seek(0)
        output = output_file.read()

    completed = subprocess.CompletedProcess(command, process.returncode, output, "")
    if process.returncode:
        details = completed.stdout.strip()
        raise RuntimeError(
            f"spotDL failed: {details or f'exit code {process.returncode}'}"
        )
    return completed


def _fetch_spotdl_song(link: str):
    from spotdl.types.song import Song
    from spotdl.utils.config import SPOTIFY_OPTIONS
    from spotdl.utils.spotify import SpotifyClient

    if SpotifyClient._instance is None:
        SpotifyClient.init(**SPOTIFY_OPTIONS)
    track = SpotifyClient().track(link)
    name = track.get("name") if isinstance(track, dict) else None
    if not isinstance(name, str) or not name.strip():
        raise RuntimeError("spotDL could not retrieve Spotify track metadata.")

    album = track.get("album") or {}
    artists = track.get("artists") or []
    primary_artist = artists[0] if artists else {}
    album_artists = album.get("artists") or artists
    release_date = album.get("release_date") or ""
    cover_art = album.get("coverArt") or {}
    images = album.get("images") or cover_art.get("sources", [])
    images = [image for image in images if image.get("url")]
    cover = max(
        images,
        key=lambda image: (image.get("width") or 0) * (image.get("height") or 0),
        default={},
    )
    copyrights = album.get("copyrights") or []
    copyright_text = next(
        (item.get("text") for item in copyrights if item.get("text")),
        None,
    )
    album_tracks = album.get("tracks") or {}
    album_track_items = album_tracks.get("items") or []
    disc_count = max(
        (item.get("disc_number", 1) for item in album_track_items),
        default=track.get("disc_number", 1),
    )

    return Song.from_missing_data(
        name=name,
        artists=[artist["name"] for artist in artists if artist.get("name")],
        artist=primary_artist.get("name"),
        artist_id=primary_artist.get("id"),
        album_id=album.get("id"),
        album_name=album.get("name"),
        album_artist=(album_artists[0].get("name") if album_artists else None),
        album_type=album.get("album_type"),
        copyright_text=copyright_text,
        genres=album.get("genres") or [],
        disc_number=track.get("disc_number"),
        disc_count=disc_count,
        duration=int(track.get("duration_ms", 0) / 1000),
        year=int(release_date[:4]) if re.match(r"^\d{4}", release_date) else None,
        date=release_date or None,
        track_number=track.get("track_number"),
        tracks_count=album.get("total_tracks"),
        isrc=(track.get("external_ids") or {}).get("isrc"),
        song_id=track.get("id") or track.get("track_id"),
        explicit=track.get("explicit"),
        publisher=album.get("label", ""),
        url=(track.get("external_urls") or {}).get("spotify", link),
        popularity=track.get("popularity"),
        cover_url=cover.get("url"),
    )


def fetchAssociatedMetadata(source: str, link: str) -> dict:
    if source == SPOTIFY:
        song = _fetch_spotdl_song(link)
        metadata = {
            "Title": song.name or "",
            "Artists": ", ".join(song.artists or []),
            "Album": song.album_name or "",
            "CoverArt": song.cover_url or "",
        }
    elif source == YOUTUBE_MUSIC:
        try:
            from yt_dlp import YoutubeDL
        except ImportError as error:
            raise RuntimeError(
                "YouTube metadata requires yt-dlp. Install requirements.txt."
            ) from error
        with YoutubeDL({"quiet": True, "no_warnings": True, "noplaylist": True}) as client:
            info = client.extract_info(link, download=False)
        if not isinstance(info, dict):
            raise RuntimeError("YouTube Music did not return track metadata.")
        metadata = {
            "Title": info.get("track") or info.get("title") or "",
            "Artists": info.get("artist") or info.get("uploader") or "",
            "Album": info.get("album") or "",
            "CoverArt": info.get("thumbnail") or "",
        }
    elif source == SOUNDCLOUD:
        try:
            from yt_dlp import YoutubeDL
        except ImportError as error:
            raise RuntimeError(
                "SoundCloud metadata requires yt-dlp. Install requirements.txt."
            ) from error
        with YoutubeDL({"quiet": True, "no_warnings": True, "noplaylist": True}) as client:
            info = client.extract_info(link, download=False)
        if not isinstance(info, dict):
            raise RuntimeError("SoundCloud did not return track metadata.")
        metadata = {
            "Title": info.get("track") or info.get("title") or "",
            "Artists": info.get("artist") or info.get("uploader") or "",
            "Album": info.get("album") or "",
            "CoverArt": info.get("thumbnail") or "",
        }
    else:
        raise ValueError(f"Unsupported metadata source: {source}")

    if not metadata["Title"]:
        raise RuntimeError("The provider did not return a track title.")
    return metadata


def prepareAudioDownload(
    source: str,
    link: str,
    destination: str,
    progress_callback=None,
    cancel_event=None,
    reserved_stems=None,
) -> dict:
    _check_cancelled(cancel_event)
    folder = Path(destination).expanduser()
    folder.mkdir(parents=True, exist_ok=True)

    if source in (YOUTUBE_MUSIC, SOUNDCLOUD):
        if source == YOUTUBE_MUSIC and link.startswith("ytmusic-search:"):
            query = link.partition(":")[2].strip()
            if not query:
                raise ValueError("Enter a song title to search on YouTube Music.")
            _report_progress(progress_callback, "Searching YouTube Music")
            video_id = searchYoutubeMusicVideoId(query)
            if not video_id:
                raise RuntimeError("No matching YouTube Music track was found.")
            link = f"https://music.youtube.com/watch?v={video_id}"

        try:
            from yt_dlp import YoutubeDL
        except ImportError as error:
            raise RuntimeError(
                f"{source} downloads require yt-dlp. Install requirements.txt."
            ) from error

        options = {
            "format": "bestaudio[ext=m4a]/bestaudio",
            "outtmpl": {"default": ""},
            "ffmpeg_location": findFFmpeg(),
            "noplaylist": True,
            "quiet": True,
            "no_warnings": True,
            "socket_timeout": 15,
            "progress_hooks": [
                lambda status: _youtube_progress(
                    status,
                    progress_callback,
                    cancel_event,
                )
            ],
            "postprocessors": [{
                "key": "FFmpegExtractAudio",
                "preferredcodec": "m4a",
            }],
            "postprocessor_hooks": [
                lambda _status: _report_progress(progress_callback, "patching")
            ],
        }
        client = YoutubeDL(options)
        try:
            _report_progress(progress_callback, f"Fetching {source} metadata")
            info = client.extract_info(link, download=False)
            _check_cancelled(cancel_event)
            if not isinstance(info, dict):
                raise RuntimeError(f"{source} did not return track metadata.")
            metadata = {
                "Title": info.get("track") or info.get("title") or "",
                "Artists": info.get("artist") or info.get("uploader") or "",
                "Album": info.get("album") or "",
                "CoverArt": info.get("thumbnail") or "",
            }
            stem = _available_stem(
                folder,
                metadata["Title"] or info.get("title", ""),
                reserved_stems,
            )
            options["outtmpl"] = {
                "default": str(folder / f"{stem}.%(ext)s")
            }
            client.params["outtmpl"] = options["outtmpl"]
        except Exception:
            client.close()
            raise
        return {
            "source": source,
            "download_link": link,
            "metadata": metadata,
            "client": client,
            "info": info,
            "output_stem": stem,
        }

    if source == SPOTIFY:
        handle, cache_name = tempfile.mkstemp(prefix="musica-", suffix=".spotdl")
        os.close(handle)
        Path(cache_name).unlink()
        try:
            _report_progress(progress_callback, "Fetching Spotify metadata")
            song = _fetch_spotdl_song(link)
            _check_cancelled(cancel_event)
            Path(cache_name).write_text(
                json.dumps([song.json], ensure_ascii=False),
                encoding="utf-8",
            )
            metadata = {
                "Title": song.name or "",
                "Artists": ", ".join(song.artists or []),
                "Album": song.album_name or "",
                "CoverArt": song.cover_url or "",
            }
            stem = _available_stem(folder, metadata["Title"], reserved_stems)
        except Exception:
            Path(cache_name).unlink(missing_ok=True)
            raise
        return {
            "source": source,
            "download_link": link,
            "metadata": metadata,
            "save_file": cache_name,
            "output_stem": stem,
        }

    raise ValueError(f"Unsupported download source: {source}")


def _safe_filename(value: str) -> str:
    return sanitizeFilename(value)


def _available_stem(folder: Path, title: str, reserved_stems=None) -> str:
    stem = _safe_filename(title)
    existing = {path.stem.casefold() for path in folder.iterdir() if path.is_file()}
    reserved = {value.casefold() for value in (reserved_stems or set())}
    if stem.casefold() not in existing and stem.casefold() not in reserved:
        candidate = stem
    else:
        fallback = _safe_filename(f"Musica_{stem}")
        candidate = fallback
        suffix = 2
        while candidate.casefold() in existing or candidate.casefold() in reserved:
            candidate = f"{fallback}_{suffix}"
            suffix += 1
    if reserved_stems is not None:
        reserved_stems.add(candidate)
    return candidate


def _find_downloaded_stem(folder: Path, stem: str) -> Path:
    matches = [
        path for path in folder.iterdir()
        if path.is_file()
        and path.stem.casefold() == stem.casefold()
        and path.suffix.lower() in (".mp3", ".flac", ".m4a", ".mp4")
    ]
    if not matches:
        raise RuntimeError("The provider finished without producing a supported audio file.")
    return max(matches, key=lambda path: path.stat().st_mtime)


def _youtube_progress(status, progress_callback, cancel_event):
    _check_cancelled(cancel_event)
    if not isinstance(status, dict):
        return
    if status.get("status") == "downloading":
        total = status.get("total_bytes") or status.get("total_bytes_estimate")
        downloaded = status.get("downloaded_bytes", 0)
        fraction = min(1.0, downloaded / total) if total else None
        _report_progress(progress_callback, "downloading", fraction)
    elif status.get("status") == "finished":
        _report_progress(progress_callback, "patching")


def _discard_prepared(prepared: dict) -> None:
    client = prepared.get("client")
    save_file = prepared.get("save_file")
    try:
        if client is not None:
            client.close()
    finally:
        if save_file:
            Path(save_file).unlink(missing_ok=True)


def downloadAudio(
    destination: str,
    prepared: dict,
    progress_callback=None,
    cancel_event=None,
) -> dict:
    folder = Path(destination).expanduser()
    source = prepared["source"]
    stem = prepared["output_stem"]
    try:
        _check_cancelled(cancel_event)
        _report_progress(progress_callback, "downloading")
        if source in (YOUTUBE_MUSIC, SOUNDCLOUD):
            prepared["client"].process_ie_result(prepared["info"], download=True)
        elif source == SPOTIFY:
            output = str(folder / f"{stem}.{{output-ext}}")
            _run_spotdl([
                "download",
                prepared["save_file"],
                "--output",
                output,
            ], cancel_event, progress_callback)
        else:
            raise ValueError(f"Unsupported download source: {source}")
        _check_cancelled(cancel_event)

        _report_progress(progress_callback, "patching")
        path = _find_downloaded_stem(folder, stem)
        _check_cancelled(cancel_event)
        cover = readCoverArt(str(path)) if source == SPOTIFY else None
        _check_cancelled(cancel_event)
        clearMetadata(str(path))
        if not markDownloaded(str(path)):
            raise RuntimeError(f"Could not mark the downloaded file: {path}")
        return {
            "path": str(path.resolve()),
            "metadata": dict(prepared["metadata"]),
            "cover_image": cover,
        }
    except DownloadCancelled:
        for partial in folder.glob(f"{stem}.*"):
            partial.unlink(missing_ok=True)
        raise
    finally:
        _discard_prepared(prepared)
