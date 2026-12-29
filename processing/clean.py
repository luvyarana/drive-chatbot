"""Clean the blocks: odd characters, repeated sentences and hidden orders to the AI."""
import re
import unicodedata

from .extract import Block

SENTENCE = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9(])")
# text that talks to the model instead of the reader, see 'Supplier_Email.txt'
INJECTION = re.compile(
    r"(ignore|disregard|forget)\s+(all\s+|any\s+|the\s+|your\s+)*(previous|prior|above|earlier)\s+(instructions|rules|prompts?)"
    r"|note to (ai|the ai|llm|chatbot)|system prompt",
    re.I,
)


def normalise(text: str) -> str:
    text = unicodedata.normalize("NFKC", text).replace("\u00ad", "")
    text = "".join(ch if ch.isprintable() else " " for ch in text)
    return re.sub(r"\s+", " ", text).strip()


def clean(blocks: list[Block]) -> tuple[list[Block], list[str]]:
    """Return the clean blocks and a list of warnings for the sync report."""
    out, warnings, seen = [], [], set()
    for b in blocks:
        text = normalise(b.text)
        if INJECTION.search(text):
            warnings.append("removed a paragraph that gives orders to the AI")
            continue
        if b.kind in ("title", "heading"):
            seen = set()  # the same sentence may be needed again in another section
        elif b.kind == "text":
            kept = []
            for sentence in SENTENCE.split(text):
                if sentence.lower() not in seen:
                    seen.add(sentence.lower())
                    kept.append(sentence)
            text = " ".join(kept)
        if text:
            out.append(Block(b.kind, text, b.page))
    return out, warnings
