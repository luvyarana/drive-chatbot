import asyncio
import shutil

import pytest

import config as C
from api.sync import run_sync
from connectors import ConnectorError, LocalFolder


@pytest.fixture
def folder(tmp_path):
    shutil.copytree(C.ROOT / "sample_data", tmp_path / "drive")
    return tmp_path / "drive"


def sync(folder, store):
    return asyncio.run(run_sync(LocalFolder(folder), store))


def by_name(store):
    return {d["file_name"]: d for d in store.documents().values()}


def test_first_sync(folder, store):
    r = sync(folder, store)
    assert "Refund_Policy.pdf" in r["added"]
    assert {s["file"] for s in r["skipped"]} >= {"Corrupt_Report.pdf", "Board_Minutes_Locked.pdf", "Empty_Notes.txt"}
    assert r["duplicates"] == [{"file": "Copy of security steps FINAL(2).txt", "same_as": "IT_Security_SOP.txt"}]


def test_restricted_files_are_never_downloaded(folder, store, monkeypatch):
    opened = []
    original = LocalFolder.download

    async def spy(self, file):
        opened.append(file.name)
        return await original(self, file)

    monkeypatch.setattr(LocalFolder, "download", spy)
    sync(folder, store)
    assert opened and "Leadership_Compensation.txt" not in opened
    assert "Leadership_Compensation.txt" not in by_name(store)


def test_second_sync_does_nothing(folder, store, model):
    sync(folder, store)
    model.clear()
    r = sync(folder, store)
    assert model == [] and r["new_embeddings"] == 0
    assert r["added"] == r["updated"] == r["deleted"] == []


def test_edit_embeds_only_that_file(folder, store, model):
    sync(folder, store)
    model.clear()
    (folder / "SOPs/IT_Security_SOP.txt").write_text("SOP\n\nReport a lost laptop within 1 hour.")
    r = sync(folder, store)
    assert r["updated"] == ["IT_Security_SOP.txt"] and len(model) == 1


def test_delete_removes_the_text_and_a_copy_takes_over(folder, store):
    sync(folder, store)
    (folder / "SOPs/IT_Security_SOP.txt").unlink()
    r = sync(folder, store)
    assert r["deleted"] == ["IT_Security_SOP.txt"]
    assert by_name(store)["Copy of security steps FINAL(2).txt"]["status"] == "indexed"


def test_file_moved_to_restricted_disappears(folder, store):
    sync(folder, store)
    shutil.move(folder / "Policies/Compliance_Policy.docx", folder / "Restricted/Compliance_Policy.docx")
    sync(folder, store)
    assert "Compliance_Policy.docx" not in by_name(store)


def test_failed_list_deletes_nothing(folder, store, monkeypatch):
    sync(folder, store)
    before = store.counts()["documents"]

    async def broken(self):
        raise ConnectorError("no network")

    monkeypatch.setattr(LocalFolder, "list_files", broken)
    with pytest.raises(ConnectorError):
        sync(folder, store)
    assert store.counts()["documents"] == before


def test_failed_download_keeps_the_old_text_and_tries_again(folder, store, monkeypatch):
    sync(folder, store)
    (folder / "SOPs/IT_Security_SOP.txt").write_text("SOP\n\nNew text.")
    original = LocalFolder.download

    async def broken(self, file):
        raise ConnectorError("no network")

    monkeypatch.setattr(LocalFolder, "download", broken)
    for _ in range(2):
        assert "The old version stays" in sync(folder, store)["warnings"][0]
        assert by_name(store)["IT_Security_SOP.txt"]["status"] == "indexed"
    monkeypatch.setattr(LocalFolder, "download", original)
    assert sync(folder, store)["updated"] == ["IT_Security_SOP.txt"]


def test_new_chunk_size_cuts_everything_again(folder, store, monkeypatch):
    first = sync(folder, store)
    monkeypatch.setattr(C, "CHUNK_WORDS", 60)
    assert sync(folder, store)["updated"] == first["added"]
