"""SQLite keeps documents, chunks and vectors. FAISS searches by meaning, SQLite FTS5 by words."""
import json
import re
import sqlite3
import threading
from dataclasses import dataclass

import faiss
import numpy as np

import config as C

SCHEMA = """
CREATE TABLE IF NOT EXISTS documents (
    doc_id TEXT PRIMARY KEY, file_name TEXT, folder TEXT, mime TEXT, source TEXT, link TEXT,
    modified TEXT, version TEXT, text_hash TEXT, status TEXT, note TEXT, archived INTEGER
);
CREATE TABLE IF NOT EXISTS chunks (
    id INTEGER PRIMARY KEY AUTOINCREMENT, doc_id TEXT, position INTEGER, title TEXT, chunk_text TEXT,
    sections TEXT, pages TEXT, vector_key TEXT
);
CREATE INDEX IF NOT EXISTS chunks_by_doc ON chunks(doc_id);
CREATE VIRTUAL TABLE IF NOT EXISTS words USING fts5(body, tokenize = "porter unicode61");
CREATE TABLE IF NOT EXISTS vectors (key TEXT PRIMARY KEY, vector BLOB);
CREATE TABLE IF NOT EXISTS answers (key TEXT PRIMARY KEY, body TEXT);
CREATE TABLE IF NOT EXISTS state (name TEXT PRIMARY KEY, value TEXT);
"""
# words that say nothing about the topic
STOP = set(
    "a an and are as at be by can do does for from has have how i if in is it many me much my of on or our "
    "should that the their them there they this to us was we what when where which who why will with you your".split()
)


@dataclass
class Hit:
    chunk_id: int
    doc_id: str
    file_name: str
    folder: str
    link: str
    title: str
    text: str
    sections: list
    pages: list
    similarity: float  # cosine, only from the vectors
    score: float  # the two rankings together


class Store:
    def __init__(self, path=None):
        path = path or C.DATA_DIR / "store.db"
        if str(path) != ":memory:":
            path.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.executescript(SCHEMA)
        self.lock = threading.RLock()  # a question and a sync can run at the same time
        self._index = None

    # ---------- documents ----------

    def documents(self) -> dict[str, dict]:
        with self.lock:
            return {r["doc_id"]: dict(r) for r in self.db.execute("SELECT * FROM documents ORDER BY folder, file_name")}

    def save_document(self, doc: dict, chunks=None, keys=None):
        """Write one document in one transaction. Without chunks only its details change."""
        columns = ("doc_id file_name folder mime source link modified version text_hash status note archived").split()
        with self.lock, self.db:
            self.db.execute(
                f"INSERT OR REPLACE INTO documents ({', '.join(columns)}) VALUES ({', '.join('?' * len(columns))})",
                [doc.get(c) for c in columns],
            )
            if chunks is not None:
                self._drop_chunks(doc["doc_id"])
                for position, (c, key) in enumerate(zip(chunks, keys)):
                    row = self.db.execute(
                        "INSERT INTO chunks (doc_id, position, title, chunk_text, sections, pages, vector_key) "
                        "VALUES (?, ?, ?, ?, ?, ?, ?)",
                        (doc["doc_id"], position, c.title, c.text, json.dumps(c.sections), json.dumps(c.pages), key),
                    )
                    self.db.execute("INSERT INTO words (rowid, body) VALUES (?, ?)", (row.lastrowid, c.for_search()))
            self._changed()

    def delete_document(self, doc_id: str):
        with self.lock, self.db:
            self._drop_chunks(doc_id)
            self.db.execute("DELETE FROM documents WHERE doc_id = ?", (doc_id,))
            self._changed()

    def _drop_chunks(self, doc_id):
        self.db.execute("DELETE FROM words WHERE rowid IN (SELECT id FROM chunks WHERE doc_id = ?)", (doc_id,))
        self.db.execute("DELETE FROM chunks WHERE doc_id = ?", (doc_id,))

    def _changed(self):
        """Old answers may be wrong now, and the FAISS index has to be built again."""
        self.db.execute("DELETE FROM answers")
        self._index = None

    def counts(self) -> dict:
        with self.lock:
            one = lambda sql: self.db.execute(sql).fetchone()[0]
            return {
                "documents": one("SELECT COUNT(*) FROM documents WHERE status = 'indexed'"),
                "chunks": one("SELECT COUNT(*) FROM chunks"),
                "cached_vectors": one("SELECT COUNT(*) FROM vectors"),
                "cached_answers": one("SELECT COUNT(*) FROM answers"),
            }

    # ---------- caches ----------

    def has_vector(self, key: str) -> bool:
        with self.lock:
            return self.db.execute("SELECT 1 FROM vectors WHERE key = ?", (key,)).fetchone() is not None

    def save_vectors(self, keys: list[str], vectors: np.ndarray):
        with self.lock, self.db:
            rows = [(k, v.astype("float32").tobytes()) for k, v in zip(keys, vectors)]
            self.db.executemany("INSERT OR REPLACE INTO vectors VALUES (?, ?)", rows)

    def remove_unused_vectors(self):
        with self.lock, self.db:
            self.db.execute("DELETE FROM vectors WHERE key NOT IN (SELECT vector_key FROM chunks)")

    def cached_answer(self, key: str) -> dict | None:
        with self.lock:
            row = self.db.execute("SELECT body FROM answers WHERE key = ?", (key,)).fetchone()
            return json.loads(row["body"]) if row else None

    def cache_answer(self, key: str, body: dict):
        with self.lock, self.db:
            self.db.execute("INSERT OR REPLACE INTO answers VALUES (?, ?)", (key, json.dumps(body)))

    def clear_answers(self):
        with self.lock, self.db:
            self.db.execute("DELETE FROM answers")

    def get_state(self, name: str):
        with self.lock:
            row = self.db.execute("SELECT value FROM state WHERE name = ?", (name,)).fetchone()
            return row["value"] if row else None

    def set_state(self, name: str, value: str):
        with self.lock, self.db:
            self.db.execute("INSERT OR REPLACE INTO state VALUES (?, ?)", (name, value))

    # ---------- search ----------

    def _faiss(self):
        """Exact search. For a few thousand chunks it is fast, and no result is lost."""
        if self._index is None:
            rows = self.db.execute("SELECT c.id, v.vector FROM chunks c JOIN vectors v ON v.key = c.vector_key").fetchall()
            if not rows:
                return None
            matrix = np.stack([np.frombuffer(r["vector"], dtype="float32") for r in rows])
            index = faiss.IndexIDMap2(faiss.IndexFlatIP(matrix.shape[1]))
            index.add_with_ids(matrix, np.array([r["id"] for r in rows], dtype="int64"))
            self._index = index
        return self._index

    def _allowed(self, filters: dict) -> list[int]:
        """The chunks that may be searched. Copies are left out, and old files too unless asked for."""
        where, values = ["d.status = 'indexed'"], []
        if not filters.get("include_archived"):
            where.append("d.archived = 0")
        if filters.get("file_name"):
            where.append("d.file_name = ? COLLATE NOCASE")
            values.append(filters["file_name"])
        if filters.get("folder"):
            folder = filters["folder"].strip("/")
            where.append("(d.folder = ? COLLATE NOCASE OR substr(d.folder, 1, ?) = ? COLLATE NOCASE)")
            values += [folder, len(folder) + 1, folder + "/"]
        if filters.get("doc_id"):
            where.append("d.doc_id = ?")
            values.append(filters["doc_id"])
        sql = "SELECT c.id FROM chunks c JOIN documents d ON d.doc_id = c.doc_id WHERE " + " AND ".join(where)
        return [r["id"] for r in self.db.execute(sql, values)]

    def search(self, question: str, vector: np.ndarray, k: int, filters: dict | None = None) -> list[Hit]:
        with self.lock:
            index, allowed = self._faiss(), self._allowed(filters or {})
            if index is None or not allowed:
                return []
            selector = faiss.IDSelectorBatch(np.array(allowed, dtype="int64"))
            sims, ids = index.search(vector.reshape(1, -1), len(allowed), params=faiss.SearchParameters(sel=selector))
            similarity = {int(i): float(s) for i, s in zip(ids[0], sims[0]) if i >= 0}
            by_meaning = list(similarity)
            by_words = [i for i in self._word_search(question) if i in similarity]

            # reciprocal rank fusion: a chunk that is high in either list comes first
            score = {}
            for ranking in (by_meaning, by_words):
                for rank, i in enumerate(ranking):
                    score[i] = score.get(i, 0) + 1 / (20 + rank)
            best = sorted(score, key=lambda i: -score[i])[:k]
            rows = {
                r["id"]: r
                for r in self.db.execute(
                    "SELECT c.*, d.file_name, d.folder, d.link FROM chunks c JOIN documents d ON d.doc_id = c.doc_id "
                    f"WHERE c.id IN ({', '.join('?' * len(best))})",
                    best,
                )
            }
        return [
            Hit(i, r["doc_id"], r["file_name"], r["folder"], r["link"], r["title"], r["chunk_text"],
                json.loads(r["sections"]), json.loads(r["pages"]), similarity[i], score[i])
            for i in best
            for r in [rows[i]]
        ]

    def _word_search(self, question: str) -> list[int]:
        """BM25 finds exact words such as G7 or SOP-SEC-014, where vectors are weak."""
        words = [w for w in re.findall(r"\w+", question.lower()) if w not in STOP]
        if not words:
            return []
        query = " OR ".join(f'"{w}"' for w in words)
        rows = self.db.execute("SELECT rowid FROM words WHERE words MATCH ? ORDER BY bm25(words) LIMIT 50", (query,))
        return [r["rowid"] for r in rows]
