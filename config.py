"""All settings in one place. Each one can be changed in the .env file."""
import os
from pathlib import Path

ROOT = Path(__file__).parent


def _load_env(path=ROOT / ".env"):
    """Read KEY=value lines from .env. A variable that is already set wins."""
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            key, value = line.split("=", 1)
            os.environ.setdefault(key.strip(), value.strip().strip("\"'"))


_load_env()


def _names(key, default):
    return [n.strip().lower() for n in os.getenv(key, default).split(",") if n.strip()]


# where the documents come from
CONNECTOR = os.getenv("CONNECTOR", "gdrive")  # gdrive, or local for a run without Google
DRIVE_FOLDER_ID = os.getenv("DRIVE_FOLDER_ID", "")
GOOGLE_KEY_FILE = os.getenv("GOOGLE_KEY_FILE", "service-account.json")
LOCAL_FOLDER = os.getenv("LOCAL_FOLDER", "sample_data")
EXCLUDED_FOLDERS = _names("EXCLUDED_FOLDERS", "Restricted")  # never downloaded
ARCHIVE_FOLDERS = _names("ARCHIVE_FOLDERS", "Archive")  # only searched on request
MAX_FILE_MB = int(os.getenv("MAX_FILE_MB", "20"))
DOWNLOADS_AT_ONCE = int(os.getenv("DOWNLOADS_AT_ONCE", "4"))

# models, both run by Ollama
OLLAMA_URL = os.getenv("OLLAMA_URL", "http://localhost:11434")
EMBED_MODEL = os.getenv("EMBED_MODEL", "nomic-embed-text")
CHAT_MODEL = os.getenv("CHAT_MODEL", "llama3.2:3b")
EMBED_BATCH = int(os.getenv("EMBED_BATCH", "16"))

# chunks and search
CHUNK_WORDS = int(os.getenv("CHUNK_WORDS", "120"))
OVERLAP_WORDS = int(os.getenv("OVERLAP_WORDS", "25"))
TOP_K = int(os.getenv("TOP_K", "4"))
MIN_SIM = float(os.getenv("MIN_SIM", "0.60"))  # below this the question is refused

DATA_DIR = Path(os.getenv("DATA_DIR", str(ROOT / "data")))
TESSDATA_DIR = Path(os.getenv("TESSDATA_DIR", str(ROOT / "tessdata")))
