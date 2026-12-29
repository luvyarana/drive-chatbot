"""What every source of documents has to offer. A new source only needs these two methods."""
from dataclasses import dataclass
from typing import Protocol


class ConnectorError(Exception):
    """The source can't be reached or is not set up. The message tells the user what to do."""


@dataclass
class RemoteFile:
    doc_id: str
    name: str
    folder: str  # path below the synced folder, '' for the folder itself
    mime: str  # type after the download, so a Google Doc counts as a Word file
    version: str  # changes only when the content changes
    modified: str = ""
    link: str = ""
    size: int = 0
    export: bool = False  # a Google Doc has no file of its own and must be exported


class Connector(Protocol):
    source: str

    async def list_files(self) -> list[RemoteFile]: ...

    async def download(self, file: RemoteFile) -> bytes: ...

    async def close(self) -> None: ...
