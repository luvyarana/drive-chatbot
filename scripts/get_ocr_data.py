"""Download the English text recognition data (4 MB) that scanned PDFs need.

Run: python -m scripts.get_ocr_data
"""
import httpx

import config as C

URL = "https://raw.githubusercontent.com/tesseract-ocr/tessdata_fast/main/eng.traineddata"

target = C.TESSDATA_DIR / "eng.traineddata"
if target.exists():
    print("already there:", target)
else:
    r = httpx.get(URL, follow_redirects=True, timeout=120)
    r.raise_for_status()
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(r.content)
    print("saved", target, len(r.content), "bytes")
