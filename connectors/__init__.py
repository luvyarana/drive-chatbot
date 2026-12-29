import config as C

from .base import Connector, ConnectorError, RemoteFile
from .google_drive import GoogleDrive
from .local_folder import LocalFolder


def make_connector() -> Connector:
    if C.CONNECTOR == "gdrive":
        return GoogleDrive()
    if C.CONNECTOR == "local":
        return LocalFolder()
    raise ConnectorError(f"CONNECTOR must be gdrive or local, not {C.CONNECTOR}")
