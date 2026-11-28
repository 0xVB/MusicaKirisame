from collections.abc import Mapping
import time

import requests
from spotapi import Public
from spotapi.exceptions import SongError
from ytmusicapi import YTMusic


YOUTUBE_MUSIC = "YouTube Music"
SPOTIFY = "Spotify"
SOUNDCLOUD = "SoundCloud"
MUSICBRAINZ = "MusicBrainz"
SEARCH_SOURCES = (YOUTUBE_MUSIC, SPOTIFY, SOUNDCLOUD, MUSICBRAINZ)


def getYoutubeThumbnail(videoId: str) -> str:
    if not videoId or videoId == "Unknown":
        return ""

    for quality in ("maxresdefault", "sddefault", "hqdefault", "mqdefault", "default"):
        url = f"https://i.ytimg.com/vi/{videoId}/{quality}.jpg"
        try:
            response = requests.head(url, timeout=5)
            if response.status_code == 200:
                return url
        except requests.RequestException:
            continue

    return ""


def searchYoutubeMusic(query: str) -> list[dict]:
    results = YTMusic().search(query, limit=5)
    unified = []
    for result in results:
        if result.get("resultType") not in ("song", "video"):
            continue
        artists = result.get("artists") or []
        album = result.get("album") or {}
        unified.append({
            "Title": result.get("title", "Unknown"),
            "Artists": ", ".join(artist.get("name", "Unknown") for artist in artists),
            "Album": album.get("name", "Unknown"),
            "CoverArt": getYoutubeThumbnail(result.get("videoId", "")),
        })
        if len(unified) == 5:
            break
    return unified


def searchYoutubeMusicVideoId(query: str) -> str:
    for result in YTMusic().search(query, limit=5):
        if result.get("resultType") in ("song", "video") and result.get("videoId"):
            return result["videoId"]
    return ""


def _search_spotify_once(query: str) -> list[dict]:
    unified = []
    for page in Public.song_search(query):
        entries = page if isinstance(page, list) else [page]
        for entry in entries:
            if not isinstance(entry, Mapping):
                continue
            track = entry.get("item", entry)
            if isinstance(track, Mapping):
                track = track.get("data", track)
            if not isinstance(track, Mapping):
                continue

            title = track.get("name") or track.get("title")
            if not title:
                continue

            artist_data = track.get("artists") or []
            artists = (
                artist_data.get("items", [])
                if isinstance(artist_data, Mapping)
                else artist_data
            )
            artist_names = []
            for artist in artists:
                if isinstance(artist, str):
                    artist_names.append(artist)
                    continue
                if not isinstance(artist, Mapping):
                    continue
                profile = artist.get("profile") or artist
                if isinstance(profile, Mapping) and profile.get("name"):
                    artist_names.append(profile["name"])

            album = track.get("albumOfTrack") or track.get("album_of_track") or {}
            if not isinstance(album, Mapping):
                album = {}
            cover_art = album.get("coverArt") or album.get("cover_art") or {}
            if not isinstance(cover_art, Mapping):
                cover_art = {}
            sources = cover_art.get("sources") or []
            cover_url = (
                sources[0].get("url", "")
                if sources and isinstance(sources[0], Mapping)
                else ""
            )
            unified.append({
                "Title": title,
                "Artists": ", ".join(artist_names),
                "Album": album.get("name") or "Unknown",
                "CoverArt": cover_url,
            })
            if len(unified) == 5:
                return unified
    return unified


def searchSpotify(query: str) -> list[dict]:
    for attempt in range(2):
        try:
            return _search_spotify_once(query)
        except (SongError, requests.RequestException):
            if attempt == 1:
                raise
            time.sleep(0.5)
    return []


def searchMusicBrainz(query: str) -> list[dict]:
    response = requests.get(
        "https://musicbrainz.org/ws/2/recording/",
        params={"query": query, "fmt": "json", "limit": 5},
        headers={"User-Agent": "VeebsMusicUtil/1.0 (music metadata utility)"},
        timeout=20,
    )
    response.raise_for_status()

    unified = []
    for recording in response.json().get("recordings", []):
        releases = recording.get("releases", [])
        release = releases[0] if releases else {}
        release_id = release.get("id")
        unified.append({
            "Title": recording.get("title") or "Unknown",
            "Artists": ", ".join(
                artist.get("name", "Unknown")
                for artist in recording.get("artist-credit", [])
                if isinstance(artist, dict) and artist.get("name")
            ),
            "Album": release.get("title") or "Unknown",
            "CoverArt": (
                f"https://coverartarchive.org/release/{release_id}/front-250"
                if release_id else ""
            ),
        })
    return unified


def searchSoundCloud(query: str) -> list[dict]:
    try:
        from yt_dlp import YoutubeDL
    except ImportError as error:
        raise RuntimeError(
            "SoundCloud search requires yt-dlp. Install requirements.txt."
        ) from error

    with YoutubeDL({
        "quiet": True,
        "no_warnings": True,
        "extract_flat": "in_playlist",
        "skip_download": True,
    }) as client:
        response = client.extract_info(f"scsearch5:{query}", download=False)

    unified = []
    for result in (response or {}).get("entries", []) if isinstance(response, dict) else []:
        if not isinstance(result, dict):
            continue
        unified.append({
            "Title": result.get("track") or result.get("title") or "Unknown",
            "Artists": result.get("artist") or result.get("uploader") or "Unknown",
            "Album": result.get("album") or "Unknown",
            "CoverArt": result.get("thumbnail") or "",
        })
        if len(unified) == 5:
            break
    return unified


def searchMetadata(query: str, source: str) -> list[dict]:
    if source == YOUTUBE_MUSIC:
        return searchYoutubeMusic(query)
    if source == SPOTIFY:
        return searchSpotify(query)
    if source == MUSICBRAINZ:
        return searchMusicBrainz(query)
    if source == SOUNDCLOUD:
        return searchSoundCloud(query)
    raise ValueError(f"Unsupported search source: {source}")
