"""The web API. Run it with: uvicorn api.main:app"""
import asyncio
import logging
import uuid
from contextlib import asynccontextmanager
from datetime import datetime, timezone

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field, field_validator

import config as C
from connectors import ConnectorError, make_connector
from embedding.embedder import ModelError
from search.store import Store

from . import rag
from .sync import run_sync

log = logging.getLogger("drive-chatbot")


@asynccontextmanager
async def lifespan(app: FastAPI):
    app.state.store = Store()
    app.state.jobs = {}
    app.state.running = None  # the task of the sync that runs now
    yield
    if app.state.running and not app.state.running.done():
        await app.state.running


app = FastAPI(title="Drive Chatbot", lifespan=lifespan)
app.mount("/static", StaticFiles(directory=C.ROOT / "static"), name="static")


@app.exception_handler(ModelError)
@app.exception_handler(ConnectorError)
def not_ready(request, exc):
    return JSONResponse({"detail": str(exc)}, status_code=503)


class Filters(BaseModel):
    model_config = ConfigDict(extra="forbid")  # a typing mistake is an error, not a filter that does nothing
    file_name: str | None = None
    folder: str | None = None
    doc_id: str | None = None
    include_archived: bool = False


class Question(BaseModel):
    query: str = Field(min_length=2, max_length=500)
    top_k: int | None = Field(default=None, ge=1, le=10)
    filters: Filters = Filters()

    @field_validator("query")
    @classmethod
    def not_blank(cls, value):
        if len(value.strip()) < 2:
            raise ValueError("the question is empty")
        return value.strip()


@app.get("/", include_in_schema=False)
def home():
    return FileResponse(C.ROOT / "static" / "index.html")


async def _sync_job(app: FastAPI, job: dict, connector):
    try:
        job["report"] = await run_sync(connector, app.state.store)
        job["status"] = "done"
    except (ConnectorError, ModelError) as e:
        job.update(status="failed", error=str(e))
    except Exception:
        log.exception("sync failed")
        job.update(status="failed", error="Unexpected error, see the server log")
    finally:
        await connector.close()
        job["finished"] = _now()


def _now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


@app.post("/sync-drive", status_code=202)
async def sync_drive(request: Request, wait: bool = Query(False, description="Answer only when the sync is done")):
    """Start a sync. It runs in the background, so questions still work meanwhile."""
    state = request.app.state
    if state.running and not state.running.done():
        raise HTTPException(409, "A sync is already running")
    connector = make_connector()  # a missing key or folder is reported right here
    job = {"job_id": uuid.uuid4().hex[:12], "status": "running", "started": _now()}
    state.jobs[job["job_id"]] = job
    for old in list(state.jobs)[:-20]:  # keep the last 20 reports
        del state.jobs[old]
    state.running = asyncio.create_task(_sync_job(request.app, job, connector))
    if wait:
        await asyncio.shield(state.running)
        return JSONResponse(job, status_code=200 if job["status"] == "done" else 502)
    return {**job, "status_url": f"/sync-drive/{job['job_id']}"}


@app.get("/sync-drive/{job_id}")
def sync_status(job_id: str, request: Request):
    job = request.app.state.jobs.get(job_id)
    if job is None:
        raise HTTPException(404, "Unknown job_id")
    return job


@app.post("/ask")
def ask(body: Question, request: Request):
    store = request.app.state.store
    if not store.counts()["documents"]:
        raise HTTPException(409, "No documents yet. Call POST /sync-drive first")
    return rag.ask(store, body.query, body.top_k, body.filters.model_dump())


@app.get("/documents")
def documents(request: Request):
    """Every file that was found, with the reason if it can't be searched."""
    fields = ("doc_id", "file_name", "folder", "source", "status", "note", "archived", "modified", "link")
    return [{**{f: d[f] for f in fields}, "archived": bool(d["archived"])} for d in request.app.state.store.documents().values()]


@app.get("/health")
def health(request: Request):
    store = request.app.state.store
    return {"status": "ok", "connector": C.CONNECTOR, "last_sync": store.get_state("last_sync"), **store.counts()}
