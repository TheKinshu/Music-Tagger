# Music Tagger

Desktop app to download music (MP3) or videos (MP4) from YouTube and tag your MP3 files. See `Spec.txt` for the full specification.

## Requirements

- Python 3.12+ and [Poetry](https://python-poetry.org/)
- **FFmpeg** (downloading is disabled without it)
  - macOS: `brew install ffmpeg`
  - Windows: `winget install Gyan.FFmpeg`
  - Linux: `sudo apt install ffmpeg`
- Recommended: a JavaScript runtime (Deno or Node.js). YouTube needs one to unlock all formats, and yt-dlp uses it automatically.

## Lyrics

The tag editor (single file) has a **Lyrics** box. Lyrics are saved in the mp3 (ID3 `USLT` frame) in the Genius.com layout: `[Verse 1: Artist]` / `[Chorus]` headers on their own line and one blank line between sections. They're tidied into that layout when you save, or when you click **Tidy**.

**Find on Genius…** searches Genius for the title and artist and fills in the lyrics. It needs a free access token: sign in at <https://genius.com/api-clients>, create an API client, click "Generate Access Token" and paste it into Settings → Tagging. The lyrics are read from the Genius web page, so this may stop working if Genius changes their site.

## Windows build (no Python needed)

Windows users can run a prebuilt folder app that bundles Python, all dependencies and FFmpeg.

- **Get it from GitHub:** run the *Build Windows app* workflow (Actions tab → Run workflow), or push a tag like `v1.0`. Download the `MusicTagger-windows` artifact, unzip it and run `MusicTagger.exe`.
- **Build locally on Windows:** `pip install poetry pyinstaller`, then `poetry install`, optionally put `ffmpeg.exe` and `ffprobe.exe` in `packaging/vendor/ffmpeg/`, then `pyinstaller packaging/music-tagger.spec --noconfirm`. The result is `dist/MusicTagger/`.

Keep the whole unzipped folder together. Windows SmartScreen may warn because the exe is unsigned: click *More info → Run anyway*.

## Run

```sh
poetry install
poetry run music-tagger           # normal
poetry run music-tagger --debug   # debug mode: verbose log, console output, log file
```

`python -m music_tagger --debug` also works, as does setting `MUSIC_TAGGER_DEBUG=1`.

## Tests

```sh
poetry run pytest
```

The tests never contact YouTube. The tag tests need FFmpeg to create a sample MP3 and are skipped without it.

## Where things are saved

- Downloads: `<download folder>/Music/<Album or "No Album">/Title - Artist.mp3` and `<download folder>/Videos/Title.mp4` (the folder is set in Settings; default `~/Music/Music Tagger`)
- Settings, history (`history.json`) and debug logs: the app data folder (`~/Library/Application Support/MusicTagger` on macOS, `%LOCALAPPDATA%\MusicTagger` on Windows, `~/.local/share/MusicTagger` on Linux)

## Project layout

```
music_tagger/
  models.py        Pydantic models: settings, history, track metadata + validation
  storage.py       JSON persistence (settings.json, history.json)
  downloader.py    yt-dlp wrapper (no GUI code)
  tagging.py       ID3 read/write (mutagen) + moving files when the album changes
  lyrics.py        Formatting lyrics in the Genius layout
  genius.py        Genius search + reading lyrics from song pages
  musicbrainz.py   MusicBrainz lookups
  filenames.py     Safe file/folder names
  ffmpeg.py        FFmpeg detection
  library.py       Scanning the Music / Videos folders
  ui/              PySide6 GUI (main window, tabs, queue, dialogs)
tests/
```

## TODO

- Decide how users will update the app and yt-dlp (see Spec.txt section 6).
