# PyInstaller spec. Build on Windows from the repo root:  pyinstaller packaging/music-tagger.spec
# Optional: put ffmpeg.exe and ffprobe.exe in packaging/vendor/ffmpeg/ to bundle them.
from pathlib import Path

from PyInstaller.utils.hooks import collect_all

root = Path(SPECPATH).parent

datas, binaries, hiddenimports = [], [], []
# yt-dlp loads extractors dynamically; certifi/curl_cffi etc. come from yt-dlp[default].
for pkg in ("yt_dlp", "yt_dlp_ejs", "certifi"):
    try:
        d, b, h = collect_all(pkg)
    except Exception:
        continue
    datas += d
    binaries += b
    hiddenimports += h

ffmpeg_dir = root / "packaging" / "vendor" / "ffmpeg"
if ffmpeg_dir.is_dir():
    datas.append((str(ffmpeg_dir), "ffmpeg"))

a = Analysis(
    [str(root / "packaging" / "run.py")],
    pathex=[str(root)],
    datas=datas,
    binaries=binaries,
    hiddenimports=hiddenimports,
    excludes=["tkinter", "pytest"],
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="MusicTagger",
    console=False,  # no terminal window; use --debug and debug.log for diagnostics
    upx=False,
)
coll = COLLECT(exe, a.binaries, a.datas, name="MusicTagger")
