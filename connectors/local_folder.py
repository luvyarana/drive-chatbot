"""The same connector for a folder on this computer. Used by the tests and for a run without Google."""
import hashlib
import mimetypes
from datetime import datetime, timezone
from pathlib import Path

import config as C
from processing.extract import DOCX

from .base import ConnectorError, RemoteFile

mimetypes.add_type(DOCX, ".docx")


class LocalFolder:
    source = "local"

    def __init__(self, folder=None):
        folder = Path(folder or C.LOCAL_FOLDER)
        self.root = (folder if folder.is_absolute() else C.ROOT / folder).resolve()
        if not self.root.is_dir():
            raise ConnectorError(f"The folder {self.root.name} was not found")

    async def list_files(self) -> list[RemoteFile]:
        files = []
        for path in sorted(self.root.rglob("*")):
            if path.is_file() and not path.is_symlink() and not path.name.startswith("."):
                where = path.relative_to(self.root)
                files.append(
                    RemoteFile(
                        doc_id=hashlib.sha256(where.as_posix().encode()).hexdigest()[:16],
                        name=path.name,
                        folder=where.parent.as_posix().strip("."),
                        mime=mimetypes.guess_type(path.name)[0] or "application/octet-stream",
                        version=hashlib.md5(path.read_bytes()).hexdigest(),
                        modified=datetime.fromtimestamp(path.stat().st_mtime, timezone.utc).isoformat(),
                        size=path.stat().st_size,
                    )
                )
        return files

    async def download(self, file: RemoteFile) -> bytes:
        return (self.root / file.folder / file.name).read_bytes()

    async def close(self):
        pass
