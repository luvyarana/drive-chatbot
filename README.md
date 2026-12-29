# Drive Chatbot: ask questions about the files in a Google Drive folder

It reads PDFs, Google Docs, Word and text files from a Drive folder, and answers questions from them with the names of the files it used. Both models run on your own computer with Ollama, so no document text is sent to an AI service.

![The page after a sync and three questions](docs/screenshot.jpg)

More questions with real answers: [docs/SAMPLE_QUERIES.md](docs/SAMPLE_QUERIES.md)

## 1. Architecture

```mermaid
flowchart LR
  D[Google Drive folder] -->|POST /sync-drive| C[connectors]
  C --> P[processing: extract, clean, chunk]
  P --> E[embedding: nomic-embed-text]
  E --> S[(search: SQLite + FAISS)]
  Q[POST /ask] --> S
  S -->|best 4 chunks| L[llama3.2:3b]
  L --> A[answer + sources]
```

| Folder | What it does |
| --- | --- |
| `connectors/` | Lists and downloads files. `google_drive.py` for Drive, `local_folder.py` for a run without Google |
| `processing/` | Extracts text, cleans it and cuts it into chunks |
| `embedding/` | Turns text into vectors, in batches of 16, never twice for the same text |
| `search/` | Stores documents, chunks and vectors, and searches them |
| `api/` | The endpoints, the sync and the answering |

## 2. Setup

You need Python 3.11 or newer and [Ollama](https://ollama.com).

```bash
ollama pull llama3.2:3b
ollama pull nomic-embed-text

git clone https://github.com/luvyarana/drive-chatbot
cd drive-chatbot
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
python -m scripts.get_ocr_data    # 4 MB, needed for scanned PDFs
cp .env.example .env
```

**Connect Google Drive**

1. In [Google Cloud](https://console.cloud.google.com), create a project and enable the Google Drive API.
2. Create a service account, add a JSON key, and save it in this folder as `service-account.json`. Git ignores this file.
3. Share the Drive folder with the service account's email as Viewer.
4. Put the folder's ID in `.env` as `DRIVE_FOLDER_ID`. It is the last part of the folder's address.

The app asks only for read access, and it sees only what is shared with the service account.

**Run it**

```bash
uvicorn api.main:app
```

Open http://127.0.0.1:8000, or http://127.0.0.1:8000/docs for the API page.

**Without Google:** set `CONNECTOR=local` in `.env`. It then reads the folder `sample_data`.

**With Docker:** `docker compose up --build`. Ollama still runs on the computer itself. The image has not been built and tested yet.

## 3. API

| Endpoint | What it does |
| --- | --- |
| `POST /sync-drive` | Starts a sync in the background and returns a `job_id`. `?wait=true` answers when it is done |
| `GET /sync-drive/{job_id}` | The report: added, updated, renamed, deleted, skipped with reasons |
| `POST /ask` | Answers a question |
| `GET /documents` | Every file, and why it can't be searched if that is the case |
| `GET /health` | Number of documents and chunks, time of the last sync |

```bash
curl -X POST "http://127.0.0.1:8000/sync-drive?wait=true"

curl -X POST http://127.0.0.1:8000/ask -H "Content-Type: application/json" \
  -d '{"query": "What is our refund policy?"}'
```

```json
{
  "answer": "Customers may request a refund within 14 days of delivery. ...",
  "sources": ["Refund_Policy.pdf"],
  "passages": [{"file_name": "Refund_Policy.pdf", "pages": [1], "similarity": 0.724, "...": "..."}],
  "best_similarity": 0.724,
  "cached": false
}
```

**Filters:** `{"query": "...", "filters": {"folder": "Policies", "file_name": "...", "doc_id": "...", "include_archived": true}}`

Errors: 409 no documents yet or a sync is already running, 422 a question that is empty or over 500 characters, 503 Ollama or Drive is not ready, with the reason.

## 4. How it works, and why

- **Incremental sync.** Drive gives a checksum for each file. Unchanged files are not downloaded again, a renamed file only gets its new name, and a deleted file disappears from the answers. If the list from Drive is incomplete, the sync stops, so nothing is deleted by mistake.
- **Chunks follow the headings.** Small sections share a chunk of about 120 words, and long ones continue with an overlap. A table row is never split, and it carries its column names: `Grade and city tier: G7, Tier 2; Hotel (INR): 6400`.
- **Two searches together.** Vectors find the meaning, BM25 finds exact words such as `G7` or `SOP-SEC-014`. The two rankings are joined with reciprocal rank fusion.
- **It refuses when nothing fits.** If the best similarity is below 0.60, the model is not asked.
- **Sources are checked.** Only files that share the facts of the answer are named, not everything that was found.
- **Only the right table row.** If a question names a code or number, like `G7` and `Tier 2`, the model gets only the rows that contain all of them. Small models mix up neighbouring rows.
- **Two caches.** Vectors are kept by text. Answers are kept until a document changes.
- **FAISS, not OpenSearch.** It needs no server and is exact and fast for one folder of documents.

**Difficult files in the sample data**

| File | What happens |
| --- | --- |
| Scanned vendor agreement | Read with OCR |
| Locked, damaged, empty, or a photo | Skipped, with the reason in the report |
| Old text encoding | Read correctly (`crème brûlée`, `£2`) |
| Refund policy of 2024 in `Archive` | Left out, unless `include_archived` is true |
| Copy of the security steps | Only one of the two is searched |
| Salaries in `Restricted` | Never downloaded |
| Email with a hidden order to the AI | That paragraph is removed and reported |

`sample_data/` is the test data from the assignment. All companies, people and figures in it are fictional.

## 5. Tests and results

```bash
python -m pytest             # 41 tests, no Google and no model needed
python -m scripts.eval       # 23 questions with the real model, after a sync
```

With the files in a real Google Drive folder, on a Mac, 23 of 23 answers and sources were right. The first sync took 9.6 seconds, and a second one without changes took 5 seconds and made no new embeddings. The first run got 22 of 23, because the model read a neighbouring table row. That is why it now gets only the row that was asked for. 17 questions have an answer in the files, 6 must be refused. The lowest score of a question with an answer was 0.62, the highest of the others 0.58.

**After changes in Drive** (one file edited, one renamed, one deleted together with its Word copy), the sync took 5.7 seconds and made 1 new embedding:

| Change | Question | Before | After |
| --- | --- | --- | --- |
| New version of `Refund_Policy.pdf` | What is our refund policy? | 14 days | 10 days |
| `IT_Security_SOP.txt` renamed to `SOP-SEC-014.txt` | What should I do if I lose my laptop? | source has the old name | source has the new name |
| `Leave_Policy` deleted | How many earned leaves does an intern get? | 6 | refused |

The 23 questions expect the original files, so run them before you make these changes.

The page's moving smoke is the "Flue" gradient from [getlayers.ai](https://www.getlayers.ai), drawn with plain WebGL2. The font is Unbounded, under the SIL Open Font License.

## 6. Known limitations

- The cut-off of 0.60 was chosen with the same questions that test it, and the gap is small. Other documents may need another value (`MIN_SIM`).
- A 3B model sometimes words an answer badly. A larger one can be set with `CHAT_MODEL`.
- Everybody who can open the app can ask about every synced file. It has no login, so run it only on your own computer.
- The filter for hidden orders knows common phrases only. The prompt is the second line of defence.
- Each question stands alone, so "and for interns?" does not work.
- OCR is set up for English. Sheets, slides and pictures are skipped.
