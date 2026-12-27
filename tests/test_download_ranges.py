"""Regenerated downloads cannot be resumed by seeking into a newer database."""

import hashlib
import io
import zipfile
from contextlib import closing

import pytest
from fastapi.testclient import TestClient

from dgtledger.backup import verify
from dgtledger.runtime import Runtime
from dgtledger.store import Store
from dgtledger.web import create_app


@pytest.mark.parametrize("method,route", [("GET", "/api/snapshot"), ("POST", "/api/collection")])
def test_retry_after_a_write_returns_one_whole_verified_file(tmp_path, method, route):
    with (
        closing(Store(tmp_path / "board.db")) as store,
        TestClient(
            create_app(Runtime(store)), base_url="http://localhost", headers={"X-Ledger": "1"}
        ) as client,
    ):
        first = client.request(method, route)
        assert first.status_code == 200
        client.post("/api/import", content="1. e4 e5 *").raise_for_status()
        # A partial response here would splice an old prefix onto a new file.
        retry = client.request(method, route, headers={"Range": "bytes=512-"})
        assert retry.status_code == 200
        assert "content-range" not in retry.headers
        assert retry.headers["accept-ranges"] == first.headers["accept-ranges"] == "none"
        assert hashlib.sha256(retry.content).hexdigest() == retry.headers["x-sha256"]
        assert not list(tmp_path.glob("dgt-export-*"))
        data = retry.content
        if method == "POST":
            with zipfile.ZipFile(io.BytesIO(data)) as archive:
                data = archive.read("ledger.sqlite3")
        restored = tmp_path / "download.sqlite3"
        restored.write_bytes(data)
        assert verify(restored)["games"] == 1

        # Ordinary static files retain normal FileResponse behavior.
        asset = client.get("/static/icon.svg", headers={"Range": "bytes=0-7"})
        assert asset.status_code == 206
        assert asset.content == client.get("/static/icon.svg").content[:8]
