"""Turn a file into blocks of text: titles, headings, paragraphs and table rows."""
import io
import re
import zipfile
from collections import Counter
from dataclasses import dataclass
from xml.etree import ElementTree

import pymupdf

import config as C

pymupdf.no_recommend_layout()  # no advert in the log
pymupdf.TOOLS.mupdf_display_errors(False)  # damaged files are reported by CannotRead

PDF = "application/pdf"
DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
TXT = "text/plain"
SUPPORTED = {PDF, DOCX, TXT}


class CannotRead(Exception):
    """The file can't be used. The message says why and ends up in the sync report."""


@dataclass
class Block:
    kind: str  # title, heading, text or row
    text: str
    page: int = 1


def extract(data: bytes, mime: str) -> list[Block]:
    if not data.strip():
        raise CannotRead("the file is empty")
    readers = {PDF: _pdf, DOCX: _docx, TXT: _txt}
    if mime not in readers:
        raise CannotRead(f"file type {mime} is not supported")
    blocks = [b for b in readers[mime](data) if b.text.strip()]
    if not blocks:
        raise CannotRead("no text found in the file")
    return blocks


def _row(header: list[str], cells: list[str]) -> str:
    """'G7, Tier 2 | 6400' under 'Grade | Hotel' becomes 'Grade: G7, Tier 2; Hotel: 6400'."""
    pairs = []
    for name, cell in zip(header, cells):
        cell = " ".join((cell or "").split())
        name = " ".join((name or "").split())
        if cell:
            pairs.append(f"{name}: {cell}" if name else cell)
    return "; ".join(pairs) + "." if pairs else ""


def _rows(table: list[list[str]], page: int) -> list[Block]:
    if not table:
        return []
    if len(table) == 1:
        return [Block("row", " | ".join(c or "" for c in table[0]), page)]
    return [Block("row", _row(table[0], r), page) for r in table[1:] if r != table[0]]


# ---------- PDF ----------

def _pdf(data: bytes) -> list[Block]:
    try:
        doc = pymupdf.open(stream=data, filetype="pdf")
    except Exception:
        raise CannotRead("the PDF is damaged")
    if doc.needs_pass:
        raise CannotRead("the PDF is locked with a password")
    if doc.page_count == 0:
        raise CannotRead("the PDF is damaged")

    pages, sizes = [], Counter()
    for number, page in enumerate(doc, start=1):
        if page.get_text().strip():
            lines, tables = _pdf_page(page)
            for line in lines:
                sizes[line["size"]] += len(line["text"])
        else:
            lines, tables = None, None  # a picture of a page: needs text recognition
        pages.append((number, page, lines, tables))

    body = sizes.most_common(1)[0][0] if sizes else 0
    biggest = max(sizes, default=0)
    blocks = []
    for number, page, lines, tables in pages:
        if lines is None:
            blocks += _ocr(page, number)
        else:
            new = _pdf_blocks(lines, tables, body, biggest, number)
            # a paragraph that runs over the page end is put back together
            if blocks and new and blocks[-1].kind == new[0].kind == "text" and blocks[-1].text[-1] not in ".!?:":
                blocks[-1].text += " " + new.pop(0).text
            blocks += new
    return blocks


def _pdf_page(page):
    """Lines of the page without header, footer and tables, plus the tables."""
    top, bottom = page.rect.height * 0.05, page.rect.height * 0.94
    found = page.find_tables().tables
    tables = [{"y": t.bbox[1], "rows": t.extract()} for t in found]
    lines = []
    for block in page.get_text("dict")["blocks"]:
        for line in block.get("lines", []):
            x0, y0, x1, y1 = line["bbox"]
            text = "".join(s["text"] for s in line["spans"]).strip()
            in_table = any(
                t.bbox[0] - 2 <= x0 and x1 <= t.bbox[2] + 2 and t.bbox[1] - 2 <= y0 and y1 <= t.bbox[3] + 2
                for t in found
            )
            if text and y0 > top and y1 < bottom and not in_table:
                size = round(max(s["size"] for s in line["spans"]), 1)
                lines.append({"text": text, "size": size, "y": y0, "block": block["number"]})
    lines.sort(key=lambda line: line["y"])
    return lines, tables


def _pdf_blocks(lines, tables, body, biggest, page):
    """Larger letters make a heading. Normal lines are joined back into paragraphs."""
    out, para, last = [], [], None

    def close():
        if para:
            out.append((para[0]["y"], [Block("text", " ".join(p["text"] for p in para), page)]))
            para.clear()

    for line in lines:
        if line["size"] > body + 1:
            close()
            kind = "title" if line["size"] == biggest and page == 1 else "heading"
            out.append((line["y"], [Block(kind, line["text"], page)]))
            last = None
            continue
        if last is not None and line["y"] - last > body * 1.9:  # a gap starts a new paragraph
            close()
        para.append(line)
        last = line["y"]
    close()
    out += [(t["y"], _rows(t["rows"], page)) for t in tables]
    return [b for _, group in sorted(out, key=lambda item: item[0]) for b in group]


def _ocr(page, number) -> list[Block]:
    """Read a scanned page with the Tesseract that is built into PyMuPDF."""
    if not (C.TESSDATA_DIR / "eng.traineddata").exists():
        raise CannotRead("the PDF is scanned and the OCR data is missing, run: python -m scripts.get_ocr_data")
    seen = page.get_textpage_ocr(language="eng", dpi=200, full=True, tessdata=str(C.TESSDATA_DIR))
    lines = [ln.strip() for ln in page.get_text(textpage=seen).splitlines() if ln.strip()]
    # 'Late delivery penalty:' and '2 percent per week' can be read as two lines
    joined = []
    for line in lines:
        if joined and joined[-1].endswith(":"):
            joined[-1] += " " + line
        else:
            joined.append(line)
    if not joined:
        return []
    return [Block("title", joined[0], number)] + [Block("text", ln, number) for ln in joined[1:]]


# ---------- Word and Google Docs (exported as Word, so tables survive) ----------

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


def _docx(data: bytes) -> list[Block]:
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            info = z.getinfo("word/document.xml")
            if info.file_size > C.MAX_FILE_MB * 5 * 1024 * 1024:
                raise CannotRead("the document is too large")
            xml = z.read(info)
        if b"<!DOCTYPE" in xml[:2000] or b"<!ENTITY" in xml:
            raise CannotRead("the Word file is damaged")
        body = ElementTree.fromstring(xml).find(f"{W}body")
    except (zipfile.BadZipFile, KeyError, ElementTree.ParseError):
        raise CannotRead("the Word file is damaged")

    in_table = {id(p) for t in body.iter(f"{W}tbl") for p in t.iter(f"{W}p")}
    blocks = []
    for node in body.iter():
        if node.tag == f"{W}tbl":
            table = [
                [" ".join(_word_text(p) for p in cell.iter(f"{W}p")) for cell in row.findall(f"{W}tc")]
                for row in node.findall(f"{W}tr")
            ]
            blocks += _rows(table, 1)
        elif node.tag == f"{W}p" and id(node) not in in_table:
            text = _word_text(node).strip()
            style = node.find(f"{W}pPr/{W}pStyle")
            style = style.get(f"{W}val", "").lower() if style is not None else ""
            is_title = style in ("title", "heading1") and not any(b.kind == "title" for b in blocks)
            kind = "title" if is_title else "heading" if style.startswith(("heading", "title")) else "text"
            blocks.append(Block(kind, text))
    return blocks


def _word_text(p) -> str:
    return "".join(
        n.text or "" if n.tag == f"{W}t" else " " for n in p.iter() if n.tag in (f"{W}t", f"{W}tab", f"{W}br")
    )


# ---------- plain text ----------

def _txt(data: bytes) -> list[Block]:
    for encoding in ("utf-8-sig", "cp1252", "latin-1"):
        try:
            text = data.decode(encoding)
            break
        except UnicodeDecodeError:
            continue
    parts = [re.sub(r"[ \t]+", " ", ln).strip() for ln in text.replace("\r\n", "\n").split("\n")]
    parts = [p for p in parts if p]
    if not parts:
        return []
    # a short first line without a full stop is the title
    first = "title" if len(parts) > 1 and len(parts[0].split()) <= 12 and parts[0][-1] not in ".!?" else "text"
    return [Block(first, parts[0])] + [Block("text", p) for p in parts[1:]]
