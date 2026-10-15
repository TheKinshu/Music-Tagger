# Music Tagger

Desktop app to download music (MP3) or videos (MP4) from YouTube and tag your MP3 files. See `Spec.txt` for the full specification.

## Requirements

- Python 3.12+ and [Poetry](https://python-poetry.org/)
- **FFmpeg** (downloading is disabled without it)
  - macOS: `brew install ffmpeg`
  - Windows: `winget install Gyan.FFmpeg`
  - Linux: `sudo apt install ffmpeg`
- Recommended: a JavaScript runtime (Deno or Node.js). YouTube needs one to unlock all formats, and yt-dlp uses it automatically.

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

- Downloads: `<download folder>/Music/<Album or "No Album">/Artist - Title.mp3` and `<download folder>/Videos/Title.mp4` (the folder is set in Settings; default `~/Music/Music Tagger`)
- Settings, history (`history.json`) and debug logs: the app data folder (`~/Library/Application Support/MusicTagger` on macOS, `%LOCALAPPDATA%\MusicTagger` on Windows, `~/.local/share/MusicTagger` on Linux)

## Project layout

```
music_tagger/
  models.py        Pydantic models: settings, history, track metadata + validation
  storage.py       JSON persistence (settings.json, history.json)
  downloader.py    yt-dlp wrapper (no GUI code)
  tagging.py       ID3 read/write (mutagen) + moving files when the album changes
  filenames.py     Safe file/folder names
  ffmpeg.py        FFmpeg detection
  library.py       Scanning the Music / Videos folders
  ui/              PySide6 GUI (main window, tabs, queue, dialogs)
tests/
```

## TODO

- Decide how users will update the app and yt-dlp (see Spec.txt section 6).
- Packaging into an executable (after everything is working).
