"""Disposable dependency caches only; no SDK, production data or network access."""

import io

import pytest

from tools import prepare_android as android


@pytest.fixture
def cache(tmp_path, monkeypatch):
    monkeypatch.setattr(android, "OUT", tmp_path / "generated")
    components = {
        "stockfish-19-lite-single.js": b"synthetic engine glue",
        "stockfish-19-lite-single.wasm": b"synthetic wasm",
    }
    license_text = b"synthetic upstream GPL license"
    monkeypatch.setattr(
        android,
        "STOCKFISH",
        {name: (android.pi_pack.sha(data), len(data)) for name, data in components.items()},
    )
    monkeypatch.setattr(android, "STOCKFISH_LICENSE", android.pi_pack.sha(license_text))
    original = android.pinned_file

    def pinned(path, url, digest, size, fetch):
        if path.name == "Copying.txt":
            size = len(license_text)
        return original(path, url, digest, size, fetch)

    monkeypatch.setattr(android, "pinned_file", pinned)
    components["Copying.txt"] = license_text
    calls = []

    def fetch(url, timeout):
        assert timeout == 60
        calls.append(url)
        return io.BytesIO(components[url.rsplit("/", 1)[1]])

    monkeypatch.setattr(android.urllib.request, "urlopen", fetch)
    return components, calls


def test_fetch_only_pinned_members_then_prepare_offline(cache, monkeypatch):
    components, calls = cache
    android.stockfish(True)
    assert calls == [
        android.STOCKFISH_RELEASE + "stockfish-19-lite-single.js",
        android.STOCKFISH_RELEASE + "stockfish-19-lite-single.wasm",
        "https://unpkg.com/stockfish@19.0.2/Copying.txt",
    ]
    folder = android.OUT / "assets" / "stockfish"
    for name, data in components.items():
        assert (folder / name).read_bytes() == data
    notice = android.OUT / "assets" / "notices" / "stockfish.txt"
    assert notice.read_bytes() == android.STOCKFISH_NOTICE + components["Copying.txt"]
    assert b"/tree/v19.0.2" in notice.read_bytes()

    def no_network(*args, **kwargs):
        raise AssertionError("offline preparation must never connect")

    monkeypatch.setattr(android.urllib.request, "urlopen", no_network)
    notice.write_bytes(b"stale generated notice")
    android.stockfish()
    assert notice.read_bytes() == android.STOCKFISH_NOTICE + components["Copying.txt"]


def test_missing_cache_requires_explicit_fetch(cache):
    _, calls = cache
    with pytest.raises(ValueError, match="Use --fetch"):
        android.stockfish()
    assert calls == []


@pytest.mark.parametrize("fetch", [False, True])
@pytest.mark.parametrize("same_size", [False, True])
def test_corrupt_cache_is_preserved_and_never_refetched(cache, fetch, same_size):
    components, calls = cache
    android.stockfish(True)
    calls.clear()
    path = android.OUT / "assets" / "stockfish" / "stockfish-19-lite-single.wasm"
    corrupt = b"x" * (len(components[path.name]) if same_size else 1)
    path.write_bytes(corrupt)
    with pytest.raises(ValueError, match="Unexpected Stockfish"):
        android.stockfish(fetch)
    assert path.read_bytes() == corrupt
    assert calls == []


def test_bad_download_is_not_written(tmp_path, monkeypatch):
    monkeypatch.setattr(android.urllib.request, "urlopen", lambda *a, **k: io.BytesIO(b"bad"))
    path = tmp_path / "download.wasm"
    with pytest.raises(ValueError, match="digest"):
        android.pinned_file(path, "https://example.invalid/test", "0" * 64, 3, True)
    assert not path.exists()


def test_mobile_sources_include_analysis():
    assert "analysis" in android.CAPTURE
