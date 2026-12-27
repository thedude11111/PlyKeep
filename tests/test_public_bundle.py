"""Anonymous, disposable fixtures only; no devices, downloads or live game data."""

import hashlib
import io
import json
import stat
import tarfile
import zipfile

import pytest

from tools import check_public as public


def zipped(entries):
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for name, data in entries.items():
            archive.writestr(name, data)
    return out.getvalue()


def tarred(entries, mode="w:gz"):
    out = io.BytesIO()
    with tarfile.open(fileobj=out, mode=mode) as archive:
        for name, data in entries.items():
            info = tarfile.TarInfo(name)
            info.size = len(data)
            archive.addfile(info, io.BytesIO(data))
    return out.getvalue()


def inspect(tmp_path, data, name="public.zip", **limits):
    path = tmp_path / name
    path.write_bytes(data)
    before = path.read_bytes()
    report = public.inspect_public(path, **limits)
    assert path.read_bytes() == before
    return report


def reasons(report):
    return [item["reason"] for item in report["findings"]]


def user_path():
    # Construct anonymous paths so fixture source is not itself a path leak.
    return b"C:" + b"\\" + b"Users" + b"\\sample\\Documents\\fixture.txt"


def test_public_source_notices_certificates_tests_and_identifiers_are_allowed(tmp_path):
    data = zipped(
        {
            "README.md": b"Read the privacy guide before sharing a game.",
            "tests/fixtures/synthetic.txt": b"fixture",
            "upstream/AUTHORS": b"Upstream contributors",
            "upstream/cacert.pem": b"-----BEGIN CERTIFICATE-----\nZml4dHVyZQ==\n"
            b"-----END CERTIFICATE-----\n",
            "upstream/build.txt": b"/" + b"home/container/build/module.c",
            "manifest.json": b'{"id":"00000000-0000-0000-0000-000000000000"}',
        }
    )
    report = inspect(tmp_path, data)
    assert report["ok"] and report["complete"]
    assert report["files"] == 7
    assert report["archives"] == 1


@pytest.mark.parametrize(
    "name",
    [
        "saved.pgn",
        "saved.sqlite3",
        "saved.db-wal",
        "saved.sqlite-shm",
        "saved.sqlite3-journal",
        "pairing.json",
        "identity.json",
        "saved.phone.identity",
        "id_ed25519",
        "release.keystore",
        "signing.jks",
        ".env",
        ".env.production",
        ".local/library.bin",
        "android/local.properties",
        "android/.gradle/settings",
        ".data/snapshot.bin",
        ".git/config",
        ".ssh/config",
        ".venv/config",
        "__pycache__/source.pyc",
    ],
)
def test_private_artifact_names_are_review_candidates(tmp_path, name):
    report = inspect(tmp_path, zipped({name: b"synthetic"}))
    assert not report["ok"] and report["complete"]
    assert "local game, database, identity, key or working data name" in reasons(report)


@pytest.mark.parametrize("label", ["PRIVATE KEY", "ENCRYPTED PRIVATE KEY"])
def test_empty_key_header_is_enough_to_stop_packaging(tmp_path, label):
    # No key or encoded body is needed, even a truncated header needs review.
    header = f"-----BEGIN {label}-----\n".encode()
    report = inspect(tmp_path, zipped({"note": header}))
    assert not report["ok"] and "private key content" in reasons(report)


@pytest.mark.parametrize(
    "data, reason",
    [
        (b"SQLite format 3\x00" + bytes(128), "SQLite database content"),
        (
            b'[Event "Practice"]\n[White "Anonymous"]\n[Black "Anonymous"]\n[Result "*"]\n*\n',
            "PGN game content",
        ),
        (
            b'{"certificate":"fixture","key":"fixture","password":"fixture","token":"fixture"}',
            "saved receiver identity record",
        ),
        (
            (
                b'{"uid":"fixture","white":"Anonymous","black":"Anonymous",'
                b'"moves":[],"started":"2000-01-01"}'
            ),
            "saved game record with player and game identifiers",
        ),
    ],
)
def test_content_checks_work_after_renaming(tmp_path, data, reason):
    report = inspect(tmp_path, zipped({"anonymous.dat": data}))
    assert reason in reasons(report)
    assert report["complete"] and not report["ok"]


@pytest.mark.parametrize(
    "make_path",
    [
        user_path,
        lambda: user_path().replace(b"\\", b"/"),
        lambda: user_path().replace(b"\\", b"\\\\"),
        lambda: ("/" + "Users/sample/Documents/fixture.txt").encode(),
        lambda: ("/" + "home/sample/Documents/fixture.txt").encode(),
        lambda: ("/" + "home/sample/.config/fixture.txt").encode(),
        lambda: user_path().decode().encode("utf-16-le"),
    ],
)
def test_generic_machine_paths_in_text_bytecode_or_utf16(tmp_path, make_path):
    report = inspect(tmp_path, zipped({"module.pyc": b"prefix\x00" + make_path()}))
    assert "machine user path in content" in reasons(report)
    serialized = json.dumps(report)
    assert "sample" not in serialized and "fixture.txt" not in serialized


def test_pairing_payload_without_arbitrary_identifier_blacklist(tmp_path):
    code = b"dgt-ledger/1" + b"|192.0.2.1|8767|" + b"0" * 64 + b"|" + b"1" * 64
    report = inspect(tmp_path, zipped({"anonymous.txt": code}))
    assert "saved pairing code content" in reasons(report)
    assert code.decode() not in json.dumps(report)


def test_mixed_nested_packages_and_disguised_zip_and_tar(tmp_path):
    db = b"SQLite format 3\x00" + bytes(128)
    data = zipped(
        {
            "runtime.imy": zipped(
                {
                    "package.whl": zipped(
                        {
                            "payload.bin": tarred({"renamed.bin": db}),
                        }
                    )
                }
            )
        }
    )
    report = inspect(tmp_path, data, "synthetic.apk")
    assert report["archives"] == 4
    assert "SQLite database content" in reasons(report)
    assert (
        next(
            item["location"]
            for item in report["findings"]
            if item["reason"] == "SQLite database content"
        )
        == "root/0/0/0/0"
    )


def test_dependency_examples_are_scoped_but_database_bytes_are_never_ignored(tmp_path, monkeypatch):
    example = tarred({"example.pgn": b"fixture"})
    monkeypatch.setitem(
        public.SOURCES, public.CHESS, ("", hashlib.sha256(example).hexdigest(), len(example))
    )
    package = zipped(
        {
            "wheels/dependency.whl": zipped({"example.txt": user_path()}),
            "runtime/vendor/example.pgn": b"fixture",
            "assets/chaquopy/stdlib-common.imy": zipped({"module.pyc": user_path()}),
            public.CHESS: example,
        }
    )
    report = inspect(tmp_path, package)
    assert report["ok"] and report["upstream_files"] == 7
    assert "reduced upstream" in report["scope"]
    unscoped = inspect(tmp_path, package, include_upstream=True)
    assert not unscoped["ok"] and unscoped["upstream_files"] == 0
    assert "machine user path in content" in reasons(unscoped)
    contaminated = zipped(
        {
            "wheels/dependency.whl": zipped(
                {
                    "anonymous.bin": b"SQLite format 3\x00" + bytes(128),
                }
            )
        }
    )
    report = inspect(tmp_path, contaminated)
    assert "SQLite database content" in reasons(report)


def test_only_the_identified_link_in_the_pinned_source_is_accepted(tmp_path, monkeypatch):
    def engine(link, contents):
        directory = public.ENGINE.removesuffix(".tar.gz")
        out = io.BytesIO()
        with tarfile.open(fileobj=out, mode="w:gz") as archive:
            info = tarfile.TarInfo(f"{directory}/examples/src")
            info.type = tarfile.SYMTYPE
            info.linkname = link
            archive.addfile(info)
            info = tarfile.TarInfo(f"{directory}/src/data")
            info.size = len(contents)
            archive.addfile(info, io.BytesIO(contents))
        return out.getvalue()

    reference = engine("../src", b"example")
    monkeypatch.setitem(
        public.SOURCES, public.ENGINE, ("", hashlib.sha256(reference).hexdigest(), len(reference))
    )
    report = inspect(tmp_path, zipped({public.ENGINE: reference}))
    assert report["ok"] and report["verified_links"] == 1
    changed = inspect(tmp_path, zipped({public.ENGINE: engine("../src", user_path())}))
    assert not changed["complete"] and changed["verified_links"] == 0
    assert "dependency source does not match published checksum" in reasons(changed)
    assert "machine user path in content" in reasons(changed)
    other = engine("../../outside", b"example")
    monkeypatch.setitem(
        public.SOURCES, public.ENGINE, ("", hashlib.sha256(other).hexdigest(), len(other))
    )
    assert not inspect(tmp_path, zipped({public.ENGINE: other}))["complete"]


def test_app_package_and_ordinary_nested_wheel_keep_full_checks(tmp_path):
    package = zipped(
        {
            "assets/chaquopy/app.imy": zipped({"module.pyc": user_path()}),
            "nested.whl": zipped({"source.py": user_path()}),
        }
    )
    report = inspect(tmp_path, package)
    assert report["upstream_files"] == 0
    assert reasons(report).count("machine user path in content") == 2


def test_encrypted_zip_member_is_reported_without_opening_it(tmp_path):
    data = bytearray(zipped({"anonymous.txt": b"fixture"}))
    # Mark the synthetic member encrypted in both ZIP headers, with no real key.
    local = data.index(b"PK\x03\x04")
    central = data.index(b"PK\x01\x02")
    data[local + 6] |= 1
    data[central + 8] |= 1
    report = inspect(tmp_path, data)
    assert "encrypted member not inspected" in reasons(report)
    assert not report["complete"] and not report["ok"]


def test_checkout_ignores_only_root_git_and_does_not_read_its_pointer(tmp_path):
    (tmp_path / ".git").write_text("gitdir: nonexistent-private-metadata", encoding="utf-8")
    (tmp_path / "module.py").write_text("# public source\n", encoding="utf-8")
    assert public.inspect_public(tmp_path)["ok"]
    nested = tmp_path / "package"
    nested.mkdir()
    (nested / ".git").write_text("fixture", encoding="utf-8")
    assert not public.inspect_public(tmp_path)["ok"]


def test_checkout_link_not_followed(tmp_path):
    link = tmp_path / "link"
    try:
        link.symlink_to("absent-synthetic-target")
    except OSError:
        pytest.skip("Creating symlinks needs local OS permission")
    report = public.inspect_public(tmp_path)
    assert not report["ok"] and not report["complete"]
    assert "link or reparse point not inspected" in reasons(report)


@pytest.mark.parametrize("kind", ["zip", "tar"])
def test_links_in_archives_are_not_followed_or_extracted(tmp_path, kind):
    out = io.BytesIO()
    if kind == "zip":
        with zipfile.ZipFile(out, "w") as archive:
            info = zipfile.ZipInfo("link")
            info.create_system = 3
            info.external_attr = (stat.S_IFLNK | 0o777) << 16
            archive.writestr(info, "absent-synthetic-target")
        name = "public.zip"
    else:
        with tarfile.open(fileobj=out, mode="w:gz") as archive:
            info = tarfile.TarInfo("link")
            info.type = tarfile.SYMTYPE
            info.linkname = "absent-synthetic-target"
            archive.addfile(info)
        name = "public.tar.gz"
    report = inspect(tmp_path, out.getvalue(), name)
    assert "link or special member not inspected" in reasons(report)
    assert not report["complete"]
    assert not (tmp_path / "link").exists()


@pytest.mark.parametrize("name", ["../anonymous.txt", "/anonymous.txt", "X:/anonymous.txt"])
def test_unsafe_member_paths_are_reported_without_extraction(tmp_path, name):
    report = inspect(tmp_path, zipped({name: b"fixture"}))
    assert "absolute or traversing member path" in reasons(report)
    assert name not in json.dumps(report)


@pytest.mark.parametrize(
    "limit, value, reason",
    [
        ("max_file_bytes", 128, "expanded byte limit exceeded"),
        ("max_total_bytes", 260, "expanded byte limit exceeded"),
        ("max_members", 1, "member count limit exceeded"),
        ("max_depth", 1, "nested package depth limit exceeded"),
    ],
)
def test_bounded_scans_fail_closed(tmp_path, limit, value, reason):
    data = zipped({"inner.zip": zipped({"payload.bin": bytes(1024)})})
    report = inspect(tmp_path, data, **{limit: value})
    assert not report["complete"] and not report["ok"]
    assert reason in reasons(report)


@pytest.mark.parametrize(
    "name, data, reason",
    [
        ("public.zip", b"invalid fixture", "unreadable package"),
        ("public.zip", zipped({"nested.whl": b"invalid fixture"}), "unreadable package"),
        ("public.tar.gz", b"invalid fixture", "unreadable package"),
        ("public.7z", b"invalid fixture", "unsupported package format"),
    ],
)
def test_unreadable_and_unsupported_packages_cannot_pass(tmp_path, name, data, reason):
    report = inspect(tmp_path, data, name)
    assert not report["ok"] and not report["complete"]
    assert reason in reasons(report)


def test_cli_failure_is_anonymous_and_read_only(tmp_path, capsys):
    path = tmp_path / "anonymous.sqlite3"
    path.write_bytes(b"SQLite format 3\x00")
    assert public.main([str(path)]) == 1
    output = capsys.readouterr().out
    assert str(tmp_path) not in output and path.name not in output
    assert not json.loads(output)["ok"]
    absent = tmp_path / "missing-anonymous.zip"
    assert public.main([str(absent)]) == 1
    output = capsys.readouterr().out
    assert absent.name not in output and str(tmp_path) not in output
    assert not json.loads(output)["complete"]
