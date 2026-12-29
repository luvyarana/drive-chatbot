"""The real connector against a small imitation of the Drive API."""
import asyncio
import re

import httpx
import pytest

import config as C
from api.sync import run_sync
from connectors import ConnectorError, GoogleDrive, google_drive
from processing.extract import DOCX

SAMPLES = C.ROOT / "sample_data"


class FakeDrive:
    def __init__(self):
        self.folders = {"root": [], "hr": []}
        self.content, self.requests, self.fail = {}, [], 0
        self.add("root", "hr", "HR", google_drive.FOLDER)
        self.add("hr", "doc", "Leave_Policy", google_drive.GOOGLE_DOC, (SAMPLES / "HR/Leave_Policy.docx").read_bytes())
        self.add("root", "sop", "IT_Security_SOP.txt", "text/plain", b"SOP-SEC-014\n\nReport a lost laptop within 2 hours.")

    def add(self, parent, id, name, mime, data=b""):
        f = {"id": id, "name": name, "mimeType": mime, "modifiedTime": "2026-12-01T00:00:00Z", "webViewLink": f"https://drive/{id}"}
        if not mime.startswith("application/vnd.google-apps"):
            f.update(md5Checksum=str(hash(data)), size=str(len(data)))
        self.folders[parent].append(f)
        self.content[id] = data

    def file(self, id):
        return next(f for files in self.folders.values() for f in files if f["id"] == id)

    def __call__(self, request):
        path = request.url.path.removeprefix("/drive/v3/files")
        self.requests.append(path)
        assert request.headers["authorization"] == "Bearer test"
        if self.fail:
            self.fail -= 1
            return httpx.Response(429, text="rateLimitExceeded")
        if path == "":
            parent = re.match(r"'(\w+)' in parents and trashed = false", request.url.params["q"]).group(1)
            files, start = self.folders[parent], int(request.url.params.get("pageToken", 0))
            body = {"files": files[start : start + 1]}  # one file per page, to test the paging
            if start + 1 < len(files):
                body["nextPageToken"] = str(start + 1)
            return httpx.Response(200, json=body)
        if path == "/root":
            return httpx.Response(200, json={"id": "root"})
        if path.endswith("/export"):
            assert request.url.params["mimeType"] == DOCX
            return httpx.Response(200, content=self.content[path.split("/")[1]])
        if request.url.params.get("alt") == "media":
            return httpx.Response(200, content=self.content[path[1:]])
        return httpx.Response(404)


@pytest.fixture(autouse=True)
def no_waiting(monkeypatch):
    async def sleep(seconds):
        pass

    monkeypatch.setattr(google_drive.asyncio, "sleep", sleep)


def sync(drive, store, folder="root"):
    async def go():
        client = httpx.AsyncClient(transport=httpx.MockTransport(drive))
        connector = GoogleDrive(folder, client=client, token="test")
        try:
            return await run_sync(connector, store)
        finally:
            await connector.close()

    return asyncio.run(go())


def test_reads_subfolders_pages_and_google_docs(store):
    r = sync(FakeDrive(), store)
    assert r["added"] == ["IT_Security_SOP.txt", "Leave_Policy"]
    doc = store.documents()["doc"]
    assert doc["folder"] == "HR" and doc["source"] == "gdrive" and doc["link"] == "https://drive/doc"


def test_rename_needs_no_download_and_no_embedding(store, model):
    drive = FakeDrive()
    sync(drive, store)
    model.clear(), drive.requests.clear()
    drive.file("sop")["name"] = "SOP-SEC-014.txt"
    r = sync(drive, store)
    assert r["renamed"] == ["/IT_Security_SOP.txt to /SOP-SEC-014.txt"]
    assert model == [] and "/sop" not in drive.requests


def test_edit_and_trash(store):
    drive = FakeDrive()
    sync(drive, store)
    drive.file("sop")["md5Checksum"], drive.content["sop"] = "new", b"SOP-SEC-014\n\nReport it within 1 hour."
    drive.folders["hr"].clear()
    r = sync(drive, store)
    assert r["updated"] == ["IT_Security_SOP.txt"] and r["deleted"] == ["Leave_Policy"]


def test_waits_when_drive_is_busy(store):
    drive = FakeDrive()
    drive.fail = 2
    assert len(sync(drive, store)["added"]) == 2


def test_folder_that_is_not_shared_is_an_error_and_deletes_nothing(store):
    drive = FakeDrive()
    sync(drive, store)
    with pytest.raises(ConnectorError, match="Share the folder"):
        sync(drive, store, folder="other")
    assert store.counts()["documents"] == 2


def test_missing_key(tmp_path):
    with pytest.raises(ConnectorError, match="was not found"):
        GoogleDrive("root", key_file=tmp_path / "nothing.json")
