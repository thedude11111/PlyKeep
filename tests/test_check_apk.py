"""Disposable synthetic ZIP/ELF fixtures; no Android SDK, device or project data."""

import io
import struct
import zipfile

import pytest

from tools import check_apk as apk


def elf(abi="arm64-v8a", align=apk.PAGE, offset=0, vaddr=0):
    data = bytearray(120)
    data[:6] = b"\x7fELF\x02\x01"
    struct.pack_into("<H", data, 18, apk.ABIS[abi])
    struct.pack_into("<Q", data, 32, 64)
    struct.pack_into("<HH", data, 54, 56, 1)
    struct.pack_into("<IIQQQQQQ", data, 64, 1, 5, offset, vaddr, 0, 1, 1, align)
    return bytes(data)


def archive(entries):
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", compression=zipfile.ZIP_DEFLATED) as target:
        for name, data in entries.items():
            target.writestr(name, data)
    return out.getvalue()


def fixture(tmp_path, *, change=None, stored=False, aligned=True):
    entries = dict.fromkeys(apk.REQUIRED, b"placeholder")
    entries["assets/chaquopy/app.imy"] = archive(dict.fromkeys(apk.APP_REQUIRED, b"pyc"))
    entries["assets/chaquopy/bootstrap.imy"] = archive({})
    entries["assets/chaquopy/stdlib-common.imy"] = archive({})
    for abi in apk.ABIS:
        entries[f"lib/{abi}/libpython3.13.so"] = elf(abi)
        entries[f"assets/chaquopy/stdlib-{abi}.imy"] = archive({"module.so": elf(abi)})
        entries[f"assets/chaquopy/bootstrap-native/{abi}/module.so"] = elf(abi)
    if change:
        change(entries)
    path = tmp_path / "synthetic.apk"
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as target:
        for name, data in entries.items():
            info = zipfile.ZipInfo(name)
            info.compress_type = zipfile.ZIP_DEFLATED
            if stored and name.startswith("lib/"):
                info.compress_type = zipfile.ZIP_STORED
                if aligned:
                    pad = (-(target.fp.tell() + 30 + len(name.encode()))) % apk.PAGE
                    if pad < 4:
                        pad += apk.PAGE
                    info.extra = struct.pack("<HH", 0xCAFE, pad - 4) + bytes(pad - 4)
            target.writestr(info, data)
    return path


@pytest.mark.parametrize("stored", [False, True])
def test_valid_apk_checks_both_abis_and_nested_libraries(tmp_path, stored):
    path = fixture(tmp_path, stored=stored)
    before = path.read_bytes()
    report = apk.inspect_apk(path)
    assert report["ok"], report["errors"]
    assert len(report["native_libraries"]) == 6
    assert report["nested_archives"] == 5
    assert len(report["sha256"]) == 64
    assert path.read_bytes() == before


def test_rejects_unaligned_direct_zip_payload(tmp_path):
    report = apk.inspect_apk(fixture(tmp_path, stored=True, aligned=False))
    assert any("ZIP offset" in error for error in report["errors"])


@pytest.mark.parametrize("location", ["direct", "bootstrap", "nested"])
def test_rejects_4k_elf_in_each_location(tmp_path, location):
    def change(entries):
        if location == "direct":
            entries["lib/arm64-v8a/libpython3.13.so"] = elf(align=4096)
        elif location == "bootstrap":
            entries["assets/chaquopy/bootstrap-native/arm64-v8a/module.so"] = elf(align=4096)
        else:
            entries["assets/chaquopy/stdlib-arm64-v8a.imy"] = archive(
                {"module.so": elf(align=4096)}
            )

    report = apk.inspect_apk(fixture(tmp_path, change=change))
    assert any("incompatible alignment 4096" in error for error in report["errors"])


@pytest.mark.parametrize(
    "data, error",
    [
        (b"fake", "ELF64"),
        (elf("x86_64"), "machine"),
        (elf()[:100], "program header"),
        (elf(offset=apk.PAGE), "truncated ELF LOAD"),
        (elf(vaddr=1), "alignment"),
        (elf(align=24576), "alignment"),
    ],
)
def test_malformed_elf(data, error):
    with pytest.raises(ValueError, match=error):
        apk.elf_loads(data, "arm64-v8a")


@pytest.mark.parametrize(
    "name, data",
    [
        ("assets/games.sqlite3", b"private"),
        ("assets/games.sqlite3-wal", b"private"),
        ("assets/renamed.bin", b"SQLite format 3\x00rest"),
        ("assets/renamed.txt", b"-----BEGIN OPENSSH PRIVATE KEY-----"),
        ("assets/tests/trace.json", b"test"),
        ("assets/pairing.json", b"private"),
        ("assets/extra.apk", b"test package"),
    ],
)
def test_rejects_accidental_data_without_printing_contents(tmp_path, name, data):
    path = fixture(tmp_path, change=lambda entries: entries.update({name: data}))
    report = apk.inspect_apk(path)
    assert any(name in error for error in report["errors"])
    assert "BEGIN OPENSSH" not in str(report)


def test_checks_nested_data_and_missing_recorder_module(tmp_path):
    def change(entries):
        modules = dict.fromkeys(apk.APP_REQUIRED - {"mobile.pyc"}, b"pyc")
        modules["secret.db"] = b"private"
        entries["assets/chaquopy/app.imy"] = archive(modules)
        del entries["assets/pieces/wK.svg"]

    report = apk.inspect_apk(fixture(tmp_path, change=change))
    assert any("missing mobile.pyc" in error for error in report["errors"])
    assert any("missing assets/pieces/wK.svg" in error for error in report["errors"])
    assert any("app.imy!secret.db" in error for error in report["errors"])


def test_phone_only_and_known_runtime_test_module(tmp_path):
    def change(entries):
        for name in list(entries):
            if "x86_64" in name:
                del entries[name]
        entries["assets/chaquopy/stdlib-arm64-v8a.imy"] = archive({"_xxtestfuzz.so": elf()})
        entries["assets/chaquopy/cacert.pem"] = b"-----BEGIN CERTIFICATE-----"

    path = fixture(tmp_path, change=change)
    assert apk.inspect_apk(path, ("arm64-v8a",))["ok"]
    assert not apk.inspect_apk(path)["ok"]


def test_corrupt_nested_archive_fails_closed(tmp_path):
    path = fixture(
        tmp_path,
        change=lambda entries: entries.update({"assets/chaquopy/stdlib-common.imy": b"not a ZIP"}),
    )
    assert any("invalid nested ZIP" in e for e in apk.inspect_apk(path)["errors"])


def test_rejects_empty_essential_asset(tmp_path):
    path = fixture(tmp_path, change=lambda entries: entries.update({"assets/mobile.js": b""}))
    assert any("empty essential asset" in e for e in apk.inspect_apk(path)["errors"])


@pytest.mark.parametrize(
    "name",
    [
        "assets/engine.js",
        "assets/review.js",
        "assets/stockfish/stockfish-19-lite-single.js",
        "assets/stockfish/stockfish-19-lite-single.wasm",
        "assets/notices/stockfish.txt",
    ],
)
def test_offline_analysis_assets_are_required_and_nonempty(tmp_path, name):
    for value in (None, b""):

        def change(entries, value=value):
            if value is None:
                del entries[name]
            else:
                entries[name] = value

        errors = apk.inspect_apk(fixture(tmp_path, change=change))["errors"]
        assert any(name in error for error in errors)
        assert any("missing" in error or "empty essential" in error for error in errors)


def test_offline_analysis_python_is_required(tmp_path):
    def change(entries):
        entries["assets/chaquopy/app.imy"] = archive(
            dict.fromkeys(apk.APP_REQUIRED - {"dgtledger/analysis.pyc"}, b"pyc")
        )

    errors = apk.inspect_apk(fixture(tmp_path, change=change))["errors"]
    assert any("missing dgtledger/analysis.pyc" in error for error in errors)


def test_duplicate_and_unsafe_archive_names_fail(tmp_path):
    path = fixture(tmp_path)
    with zipfile.ZipFile(path, "a") as target:
        with pytest.warns(UserWarning, match="Duplicate name"):
            target.writestr("assets/mobile.js", b"extra")
        target.writestr("../escape.txt", b"never extracted")
    errors = apk.inspect_apk(path)["errors"]
    assert any("duplicate ZIP" in e for e in errors)
    assert any("unsafe archive path" in e for e in errors)


def test_cli_exit_status(tmp_path, capsys):
    assert apk.main([str(fixture(tmp_path))]) == 0
    assert '"ok": true' in capsys.readouterr().out
    path = tmp_path / "invalid.apk"
    path.write_bytes(b"not an APK")
    assert apk.main([str(path)]) == 1
    assert '"ok": false' in capsys.readouterr().out
