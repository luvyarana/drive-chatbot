"""One sync: compare the source with the store and process only what changed."""
import asyncio
import hashlib
from datetime import datetime, timezone

import config as C
from connectors import Connector, ConnectorError, RemoteFile
from embedding import embedder
from processing import chunker, clean, extract
from search.store import Store


def _is_in(folder: str, names: list[str]) -> bool:
    return any(part.lower() in names for part in folder.split("/"))


def _process(file: RemoteFile, data: bytes):
    """Everything that is slow and needs no network. Runs in a thread."""
    blocks, warnings = clean.clean(extract.extract(data, file.mime))
    if not blocks:
        raise extract.CannotRead("nothing usable is left after cleaning")
    chunks = chunker.chunk(blocks, file.name)
    text = "\n".join(c.for_search() for c in chunks)
    return chunks, warnings, hashlib.sha256(text.encode()).hexdigest()


async def run_sync(connector: Connector, store: Store) -> dict:
    report = {k: [] for k in ("added", "updated", "renamed", "deleted", "duplicates", "skipped", "warnings")}
    report.update(unchanged=0, new_embeddings=0)
    known = store.documents()
    # changed settings mean that every document must be cut and embedded again
    settings = f"{C.EMBED_MODEL}/{C.CHUNK_WORDS}/{C.OVERLAP_WORDS}/{connector.source}"
    if store.get_state("settings") != settings:
        known = {k: {**d, "version": None} for k, d in known.items()}

    files = await connector.list_files()
    allowed = [f for f in files if not _is_in(f.folder, C.EXCLUDED_FOLDERS)]
    hidden = len(files) - len(allowed)
    if hidden:
        report["skipped"].append({"file": f"{hidden} file(s)", "reason": "in a restricted folder, not downloaded"})

    for doc_id in known.keys() - {f.doc_id for f in allowed}:
        store.delete_document(doc_id)
        report["deleted"].append(known[doc_id]["file_name"])

    gate = asyncio.Semaphore(C.DOWNLOADS_AT_ONCE)

    async def handle(file: RemoteFile):
        old = known.get(file.doc_id)
        doc = {
            "doc_id": file.doc_id, "file_name": file.name, "folder": file.folder, "mime": file.mime,
            "source": connector.source, "link": file.link, "modified": file.modified, "version": file.version,
            "archived": int(_is_in(file.folder, C.ARCHIVE_FOLDERS)),
        }
        moved = old and (old["file_name"], old["folder"]) != (file.name, file.folder)
        if old and old["version"] == file.version and old["status"] != "failed":
            if moved:
                store.save_document({**old, **doc})
                report["renamed"].append(f"{old['folder']}/{old['file_name']} to {file.folder}/{file.name}")
            else:
                report["unchanged"] += 1
            if old["status"] == "skipped":
                report["skipped"].append({"file": file.name, "reason": old["note"]})
            return
        async with gate:
            try:
                if file.mime not in extract.SUPPORTED:
                    raise extract.CannotRead(f"file type {file.mime} is not supported")
                if file.size > C.MAX_FILE_MB * 1024 * 1024:
                    raise extract.CannotRead(f"larger than {C.MAX_FILE_MB} MB")
                data = await connector.download(file)
                chunks, warnings, text_hash = await asyncio.to_thread(_process, file, data)
                keys, new = await asyncio.to_thread(
                    embedder.embed_chunks, [c.for_search() for c in chunks], store
                )
            except (extract.CannotRead, ConnectorError) as e:
                # a file that can't be read stays skipped, a failed download is tried again next time
                status = "skipped" if isinstance(e, extract.CannotRead) else "failed"
                if status == "failed" and old and old["status"] == "indexed" and old["version"] is not None:
                    report["warnings"].append(f"{file.name}: {e}. The old version stays")
                    store.save_document({**old, "version": ""})
                    return
                store.save_document({**doc, "status": status, "note": str(e)}, [], [])
                report["skipped"].append({"file": file.name, "reason": str(e)})
                return
        store.save_document({**doc, "text_hash": text_hash, "status": "indexed", "note": ""}, chunks, keys)
        report["new_embeddings"] += new
        report["warnings"] += [f"{file.name}: {w}" for w in warnings]
        report["updated" if old else "added"].append(file.name)

    # all files are finished before an error is passed on, so nothing keeps writing in the background
    results = await asyncio.gather(*(handle(f) for f in allowed), return_exceptions=True)
    for r in results:
        if isinstance(r, BaseException):
            raise r

    report["duplicates"] = _mark_copies(store)
    store.remove_unused_vectors()
    store.set_state("settings", settings)
    store.set_state("last_sync", datetime.now(timezone.utc).isoformat(timespec="seconds"))
    for name in ("added", "updated", "renamed", "deleted"):
        report[name].sort()
    return report


def _mark_copies(store: Store) -> list[dict]:
    """Of files with the same text only one is searched. If it is deleted, a copy takes its place."""
    groups = {}
    for d in store.documents().values():
        if d["status"] in ("indexed", "duplicate"):
            groups.setdefault(d["text_hash"], []).append(d)
    copies = []
    for group in groups.values():
        group.sort(key=lambda d: (d["archived"], d["modified"], d["doc_id"]))
        for i, d in enumerate(group):
            status = "duplicate" if i else "indexed"
            note = f"same text as {group[0]['file_name']}" if i else ""
            if (d["status"], d["note"]) != (status, note):
                store.save_document({**d, "status": status, "note": note})
            if i:
                copies.append({"file": d["file_name"], "same_as": group[0]["file_name"]})
    return copies
