import io
import sys
import zipfile

import pytest

from music_tagger import ytdlp_updater as up


def _wheel(version: str, extra: dict[str, str] | None = None) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("yt_dlp/__init__.py", "")
        z.writestr("yt_dlp/version.py", f"__version__ = '{version}'\n")
        z.writestr("yt_dlp-x.dist-info/METADATA", "x")
        for name, text in (extra or {}).items():
            z.writestr(name, text)
    return buf.getvalue()


def test_version_key_orders_dates():
    assert up.version_key("2025.10.1") > up.version_key("2025.9.30")
    assert up.version_key("2025.01.15.232000") > up.version_key("2025.01.15")


def test_with_update_hint():
    assert up.UPDATE_HINT in up.with_update_hint("ERROR: Unable to extract nsig function")
    assert up.with_update_hint("Video unavailable") == "Video unavailable"
    once = up.with_update_hint("HTTP Error 403")
    assert up.with_update_hint(once) == once


def test_extract_rejects_path_traversal(tmp_path):
    with pytest.raises(up.UpdateError):
        up._extract(_wheel("1", {"yt_dlp/../../evil.py": "x"}), tmp_path / "d")


@pytest.fixture
def sandbox(tmp_path, monkeypatch):
    monkeypatch.setattr(up, "override_dir", lambda: tmp_path / "ytdlp")
    monkeypatch.setattr(up, "current_version", lambda: "2020.01.01")
    return tmp_path


def _fake_pypi(monkeypatch, version, wheel, sha=None):
    import hashlib

    class Resp:
        def __init__(self, content=b"", data=None):
            self.content, self._data = content, data

        def raise_for_status(self):
            pass

        def json(self):
            return self._data

    meta = {"info": {"version": version}, "urls": [{
        "packagetype": "bdist_wheel", "filename": "yt_dlp-1-py3-none-any.whl", "url": "http://w",
        "digests": {"sha256": sha or hashlib.sha256(wheel).hexdigest()},
    }]}
    monkeypatch.setattr(up.requests, "get", lambda url, **kw: Resp(data=meta) if url == up.PYPI_URL else Resp(content=wheel))


def test_update_installs_and_replaces(sandbox, monkeypatch):
    _fake_pypi(monkeypatch, "2030.01.01", _wheel("2030.01.01"))
    result = up.update()
    assert result.update_available
    assert up._override_version(sandbox / "ytdlp") == "2030.01.01"
    _fake_pypi(monkeypatch, "2030.02.01", _wheel("2030.02.01"))
    up.update()
    assert up._override_version(sandbox / "ytdlp") == "2030.02.01"
    assert not (sandbox / "ytdlp.old").exists() and not (sandbox / "ytdlp.new").exists()


def test_update_rejects_bad_checksum(sandbox, monkeypatch):
    _fake_pypi(monkeypatch, "2030.01.01", _wheel("2030.01.01"), sha="0" * 64)
    with pytest.raises(up.UpdateError):
        up.update()
    assert not (sandbox / "ytdlp").exists()


def test_activate_falls_back_when_override_is_broken(sandbox, monkeypatch):
    folder = sandbox / "ytdlp" / "yt_dlp"
    folder.mkdir(parents=True)
    (folder / "version.py").write_text("__version__ = '2099.01.01'\n")
    (folder / "__init__.py").write_text("raise RuntimeError('broken')\n")
    monkeypatch.setattr(up, "_bundled_version", lambda: "2020.01.01")
    monkeypatch.delitem(sys.modules, "yt_dlp", raising=False)
    before = list(sys.path)
    up.activate()
    assert sys.path == before
    assert "yt_dlp" not in sys.modules


def test_update_downloads_nothing_when_current(sandbox, monkeypatch):
    _fake_pypi(monkeypatch, "2020.01.01", _wheel("2020.01.01"))
    calls = []
    real = up.requests.get
    monkeypatch.setattr(up.requests, "get", lambda url, **kw: (calls.append(url), real(url, **kw))[1])
    assert not up.update().update_available
    assert calls == [up.PYPI_URL]
    assert not (sandbox / "ytdlp").exists()
