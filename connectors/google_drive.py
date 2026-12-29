"""Read-only Google Drive connector. It signs in with a service account."""
import asyncio
import random
from pathlib import Path

import httpx
from google.auth.exceptions import GoogleAuthError
from google.auth.transport.requests import Request
from google.oauth2 import service_account

import config as C
from processing.extract import DOCX

from .base import ConnectorError, RemoteFile

API = "https://www.googleapis.com/drive/v3"
SCOPES = ["https://www.googleapis.com/auth/drive.readonly"]
FOLDER = "application/vnd.google-apps.folder"
GOOGLE_DOC = "application/vnd.google-apps.document"
FIELDS = "nextPageToken, incompleteSearch, files(id, name, mimeType, md5Checksum, modifiedTime, size, webViewLink)"


class GoogleDrive:
    source = "gdrive"

    def __init__(self, folder_id=None, key_file=None, client=None, token=None):
        self.folder_id = folder_id or C.DRIVE_FOLDER_ID
        if not self.folder_id:
            raise ConnectorError("DRIVE_FOLDER_ID is missing in the .env file")
        self._token = token  # only the tests pass a token
        self._account = None if token else self._sign_in(key_file or C.GOOGLE_KEY_FILE)
        self._client = client or httpx.AsyncClient(timeout=60)

    @staticmethod
    def _sign_in(key_file):
        path = Path(key_file)
        path = path if path.is_absolute() else C.ROOT / path
        if not path.exists():
            raise ConnectorError(f"The service account key {path.name} was not found")
        try:
            return service_account.Credentials.from_service_account_file(str(path), scopes=SCOPES)
        except ValueError:
            raise ConnectorError(f"{path.name} is not a service account key")

    async def _headers(self):
        if self._account is not None:
            if not self._account.valid:
                try:
                    await asyncio.to_thread(self._account.refresh, Request())
                except GoogleAuthError as e:
                    raise ConnectorError("Google did not accept the service account key") from e
            self._token = self._account.token
        return {"Authorization": f"Bearer {self._token}"}

    async def _get(self, url, **params) -> httpx.Response:
        """GET with a few retries, because Drive limits how fast it can be asked."""
        for attempt in range(5):
            try:
                r = await self._client.get(url, params=params, headers=await self._headers())
            except httpx.HTTPError as e:
                if attempt == 4:
                    raise ConnectorError("Google Drive can't be reached") from e
            else:
                busy = r.status_code == 429 or r.status_code >= 500 or (r.status_code == 403 and "ateLimit" in r.text)
                if r.is_success:
                    return r
                if not busy or attempt == 4:
                    raise ConnectorError(self._explain(r))
            await asyncio.sleep(2**attempt / 2 + random.random() / 4)

    @staticmethod
    def _explain(r) -> str:
        if r.status_code == 404:
            return "Drive doesn't show this folder or file. Share the folder with the service account's email"
        if r.status_code == 403 and "accessNotConfigured" in r.text:
            return "The Google Drive API is not switched on in this Google Cloud project"
        return f"Google Drive answered with error {r.status_code}"

    async def list_files(self) -> list[RemoteFile]:
        """All files below the folder. Any error stops the sync, so no document is deleted by mistake."""
        # an unshared folder gives an empty list, not an error, so ask for the folder itself first
        await self._get(f"{API}/files/{self.folder_id}", fields="id", supportsAllDrives="true")
        files, waiting, seen = [], [(self.folder_id, "")], set()
        while waiting:
            folder_id, path = waiting.pop()
            if folder_id in seen:
                continue
            seen.add(folder_id)
            page = None
            while True:
                params = {
                    "q": f"'{folder_id}' in parents and trashed = false",
                    "fields": FIELDS,
                    "pageSize": 1000,
                    "supportsAllDrives": "true",
                    "includeItemsFromAllDrives": "true",
                }
                if page:
                    params["pageToken"] = page
                body = (await self._get(f"{API}/files", **params)).json()
                if body.get("incompleteSearch"):
                    raise ConnectorError("Google Drive returned an incomplete list, try again")
                for f in body.get("files", []):
                    if f["mimeType"] == FOLDER:
                        waiting.append((f["id"], f"{path}/{f['name']}".strip("/")))
                    else:
                        files.append(self._file(f, path))
                page = body.get("nextPageToken")
                if not page:
                    break
        return files

    @staticmethod
    def _file(f, path) -> RemoteFile:
        is_doc = f["mimeType"] == GOOGLE_DOC
        return RemoteFile(
            doc_id=f["id"],
            name=f["name"],
            folder=path,
            mime=DOCX if is_doc else f["mimeType"],
            # a Google Doc has no checksum, so its time of change is used
            version=f.get("md5Checksum") or f.get("modifiedTime", ""),
            modified=f.get("modifiedTime", ""),
            link=f.get("webViewLink", ""),
            size=0 if is_doc else int(f.get("size", 0)),
            export=is_doc,
        )

    async def download(self, file: RemoteFile) -> bytes:
        if file.export:
            r = await self._get(f"{API}/files/{file.doc_id}/export", mimeType=DOCX)
        else:
            r = await self._get(f"{API}/files/{file.doc_id}", alt="media", supportsAllDrives="true")
        return r.content

    async def close(self):
        await self._client.aclose()
