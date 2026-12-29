"""Cut a document into chunks that follow its headings and never split a table row."""
from dataclasses import dataclass, field

import config as C

from .clean import SENTENCE
from .extract import Block


@dataclass
class Chunk:
    title: str
    text: str
    sections: list[str] = field(default_factory=list)
    pages: list[int] = field(default_factory=list)

    def for_search(self) -> str:
        """The title is part of what is embedded, so a short chunk still says what it is about."""
        return f"{self.title}\n{self.text}"


def _words(text: str) -> int:
    return len(text.split())


def _pieces(block: Block, limit: int) -> list[str]:
    """A long paragraph becomes sentences, and a sentence that is still too long is cut by words."""
    if block.kind == "row" or _words(block.text) <= limit:
        return [block.text]
    out = []
    for sentence in SENTENCE.split(block.text):
        words = sentence.split()
        out += [" ".join(words[i : i + limit]) for i in range(0, len(words), limit)]
    return out


def chunk(blocks: list[Block], file_name: str, limit=None, overlap=None) -> list[Chunk]:
    limit = limit or C.CHUNK_WORDS
    overlap = C.OVERLAP_WORDS if overlap is None else overlap
    title = next((b.text for b in blocks if b.kind == "title"), file_name.rsplit(".", 1)[0].replace("_", " "))

    # 1. group the pieces by section
    sections, current = [], {"name": "", "parts": []}
    for b in blocks:
        if b.kind == "title":
            continue
        if b.kind == "heading":
            sections.append(current)
            current = {"name": b.text.rstrip(":"), "parts": []}
            continue
        current["parts"] += [(piece, b.page, b.kind) for piece in _pieces(b, limit)]
    sections = [s for s in sections + [current] if s["parts"]]

    # 2. fill chunks: small sections share one, a long section is continued with an overlap
    chunks, lines, names, pages, size = [], [], [], set(), 0

    def close():
        nonlocal lines, names, pages, size
        if lines:
            chunks.append(Chunk(title, "\n".join(lines), names, sorted(pages)))
        lines, names, pages, size = [], [], set(), 0

    for s in sections:
        total = sum(_words(p) for p, _, _ in s["parts"])
        if size and size + total > limit:
            close()
        if s["name"]:
            lines.append(f"{s['name']}:")
            names.append(s["name"])
        last = None
        for piece, page, kind in s["parts"]:
            if size and size + _words(piece) > limit:
                close()
                if s["name"]:
                    lines.append(f"{s['name']} (continued):")
                    names.append(s["name"])
                # table rows stand alone, so only normal text needs the overlap
                if last and last[2] == "text" and kind == "text" and _words(last[0]) <= overlap:
                    lines.append(last[0])
                    pages.add(last[1])
                    size += _words(last[0])
            lines.append(piece)
            pages.add(page)
            size += _words(piece)
            last = (piece, page, kind)
    close()
    if not chunks:  # only a title
        chunks = [Chunk(title, title, [], [blocks[0].page])]
    return chunks
