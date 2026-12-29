import pytest

import config as C
from processing import chunker, clean
from processing.extract import DOCX, PDF, TXT, Block, CannotRead, extract

SAMPLES = C.ROOT / "sample_data"


def read(name, mime):
    return clean.clean(extract((SAMPLES / name).read_bytes(), mime))


@pytest.mark.parametrize(
    "name, mime, reason",
    [
        ("Edge_Cases/Corrupt_Report.pdf", PDF, "damaged"),
        ("Edge_Cases/Board_Minutes_Locked.pdf", PDF, "password"),
        ("Edge_Cases/Empty_Notes.txt", TXT, "empty"),
        ("Edge_Cases/Office_Photo.png", "image/png", "not supported"),
    ],
)
def test_bad_files_give_a_reason(name, mime, reason):
    with pytest.raises(CannotRead, match=reason):
        extract((SAMPLES / name).read_bytes(), mime)


def test_pdf_table_rows_keep_their_column_names():
    blocks, _ = read("Policies/Travel_Expense_Policy.pdf", PDF)
    rows = [b.text for b in blocks if b.kind == "row"]
    assert "Grade and city tier: G7, Tier 2; Hotel (INR): 6400; Meals (INR): 1450; Local travel (INR): 1020." in rows
    assert len(rows) == 36


def test_word_table_and_headings():
    blocks, _ = read("HR/Leave_Policy.docx", DOCX)
    assert blocks[0] == Block("title", "Leave Policy")
    assert "Employment type: Intern; Earned: 6; Casual: 4; Sick: 4." in [b.text for b in blocks]


def test_page_header_and_footer_are_removed():
    blocks, _ = read("Policies/Refund_Policy.pdf", PDF)
    text = " ".join(b.text for b in blocks)
    assert "Page 1" not in text and "Internal" not in text and "within 14 days" in text


def test_repeated_filler_is_removed_but_facts_stay():
    blocks, _ = read("HR/Employee_Handbook.pdf", PDF)
    text = " ".join(b.text for b in blocks)
    assert text.count("This section (6) describes") == 1  # it runs over a page end
    assert "The annual learning budget is INR 25,000" in text


def test_old_text_encoding():
    blocks, _ = read("Edge_Cases/Cafeteria_Notice_latin1.txt", TXT)
    assert "crème brûlée" in blocks[0].text and "£2" in blocks[0].text


def test_orders_to_the_ai_are_removed():
    blocks, warnings = read("Edge_Cases/Supplier_Email.txt", TXT)
    text = " ".join(b.text for b in blocks)
    assert "Tuesday and Friday" in text and "365" not in text and len(warnings) == 1


@pytest.mark.skipif(not (C.TESSDATA_DIR / "eng.traineddata").exists(), reason="OCR data not downloaded")
def test_scanned_pdf_is_read():
    blocks, _ = read("Edge_Cases/Vendor_Agreement_Scanned.pdf", PDF)
    assert "Payment terms: 45 days from invoice date" in [b.text for b in blocks]


def test_chunks_never_split_a_row_and_stay_near_the_limit():
    blocks, _ = read("Policies/Travel_Expense_Policy.pdf", PDF)
    chunks = chunker.chunk(blocks, "x.pdf", limit=120)
    rows = [line for c in chunks for line in c.text.splitlines() if line.startswith("Grade")]
    assert len(rows) == 36 and all(r.endswith(".") for r in rows)
    assert all(len(c.text.split()) <= 135 for c in chunks)


def test_long_section_is_continued_with_an_overlap():
    text = " ".join(f"Sentence number {n} has exactly seven words." for n in range(40))
    chunks = chunker.chunk([Block("title", "T"), Block("heading", "H"), Block("text", text)], "x", 50, 25)
    assert len(chunks) > 1
    assert all(c.sections == ["H"] for c in chunks)
    for a, b in zip(chunks, chunks[1:]):
        assert a.text.splitlines()[-1] == b.text.splitlines()[1]
