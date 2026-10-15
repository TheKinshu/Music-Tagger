import shutil
import subprocess
from pathlib import Path

import pytest


@pytest.fixture
def mp3_file(tmp_path: Path) -> Path:
    """A real one-second silent mp3 (needs FFmpeg)."""
    if not shutil.which("ffmpeg"):
        pytest.skip("FFmpeg is not installed")
    path = tmp_path / "source.mp3"
    subprocess.run(
        ["ffmpeg", "-loglevel", "error", "-f", "lavfi", "-i", "anullsrc=r=44100:cl=mono", "-t", "1", "-q:a", "9", str(path)],
        check=True,
    )
    return path
