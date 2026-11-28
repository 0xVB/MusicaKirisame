<div align="center">
<img src="docs/Col256.png" alt="Musica Kirisame Logo">
<h1>Musica Kirisame</h1>
<p>A free & open source music utility tool for downloading & organizing your music library from Youtube Music, Spotify, MusicBrainz, and Soundcloud.
</p>
</div>

## Run

Install Python dependencies and start the application:

```powershell
python -m pip install -r requirements.txt
python main.py
```

Drag-and-drop support is provided by `tkinterdnd2`. Add files or folders with
the toolbar if drag-and-drop is unavailable.

## Edit and download

Select an idle or failed song and choose **Edit** to enter metadata manually.
When applying metadata, choose source artwork, keep the file's existing cover,
or select a local image. A selected song's original embedded artwork is shown
in the details panel. The details area scrolls independently of its fixed
actions and audio preview controls.

Choose **Download** to fetch a single track from YouTube Music or Spotify.
Downloaded audio is left without its source metadata until you choose **Apply**.
YouTube downloads use yt-dlp and Spotify downloads use spotDL; both require
FFmpeg to be installed and either available on `PATH` or selected in Musica's
FFmpeg setting. If FFmpeg is missing, Musica
prompts before opening the link form. You can install the essentials build
from gyan.dev, select an existing `ffmpeg.exe` and save it for Musica only, or
add its directory to the current user's `PATH`. Installed FFmpeg binaries are
kept beside the application executable; Musica offers to restart after
installation so the updated environment is available.

Downloads can be queued. Musica fetches metadata for queued tracks before
downloading their audio one at a time, and shows each track's current phase in
the song list. Files use the title as their name unless that name already
exists in the destination.

On startup, Musica can register the per-user `Musica://` link handler. External
apps can request downloads with `Musica://Download/Youtube/VIDEO_ID` or
`Musica://Download/Spotify/SONG_ID`. SoundCloud tracks use the artist and track
path directly:

`Musica://Download/Soundcloud/artist-name/track-name`

For example, the SoundCloud link
`https://soundcloud.com/artist-name/song-name` is written as
`Musica://Download/Soundcloud/artist-name/song-name`. URI operation names,
provider names, and query parameter names are not case-sensitive.

Requests are forwarded to the existing window when Musica is already running.
Bulk requests can use
`Musica://BulkDL/Youtube?Ids=VIDEO_ID_1,VIDEO_ID_2` or
`Musica://BulkDL/Spotify?Ids=SONG_ID_1,SONG_ID_2`. For SoundCloud, encode each
track URL in the `Ids` value, for example:
`Musica://BulkDL/SoundCloud?Ids=https%3A%2F%2Fsoundcloud.com%2Fartist-name%2Fsong-name`.
Repeated `Ids` query parameters are also accepted. Bulk requests use the
destination selected in the
Download dialog, which is saved across launches (initially the user's Music
folder).

To add a local file in the idle state, use `Musica://AddSong?FilePath=...`.
Optional `Title=...` overrides the prefilled search text, and
`SearchOn=Youtube`, `Spotify`, `SoundCloud`, or `MusicBrainz` chooses the provider (default:
YouTube Music); the user can review these settings and start the search. For a
specific associated source track, use
`Musica://AddAssociated?FilePath=...&Platform=Youtube&Id=...` or
`Musica://AddAssociated?FilePath=...&Platform=Spotify&Id=...`. SoundCloud
associated tracks use `Platform=SoundCloud` and an encoded track URL:
`Musica://AddAssociated?FilePath=...&Platform=SoundCloud&Id=https%3A%2F%2Fsoundcloud.com%2Fartist-name%2Fsong-name`.
Associated
requests fetch metadata first and add the local file only when the lookup
succeeds; the fetched metadata is its single ready-to-apply match. `FilePath`
and other query values must be URL-encoded when they contain reserved
characters such as spaces, `&`, or `#`.

All URI requests are forwarded to the existing window when Musica is already
running. Downloaded files are marked separately from files that were only
tagged by the app.

## Search providers

- **YouTube Music** works without credentials.
- **MusicBrainz** uses its public recording search API.
- **Spotify** uses SpotAPI to search public catalogue data without API keys.

Searches show up to five results. Review and edit the title, artist, and album,
drag and zoom the square cover-art crop if needed, and choose **Apply** to write
the metadata and mark the file as processed. After applying or removing a song,
Musica selects the neighboring row for rapid review. Folder scanning skips
marked files by any version by default; its folder options can instead skip only
files marked by the current version or include all files.
