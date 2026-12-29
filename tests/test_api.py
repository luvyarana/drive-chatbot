import pytest
from fastapi.testclient import TestClient

import config as C
from api import main, rag
from search.store import Hit


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(C, "DATA_DIR", tmp_path)
    monkeypatch.setattr(C, "CONNECTOR", "local")
    monkeypatch.setattr(C, "LOCAL_FOLDER", str(C.ROOT / "sample_data"))
    monkeypatch.setattr(C, "MIN_SIM", 0.2)  # the word vectors of the tests have another scale
    with TestClient(main.app) as c:
        yield c


@pytest.fixture
def llm(monkeypatch):
    asked = []

    def generate(question, hits):
        asked.append(hits)
        return "Customers may request a refund within 14 days of delivery."

    monkeypatch.setattr(rag, "_generate", generate)
    return asked


def test_ask_before_sync(client):
    assert client.post("/ask", json={"query": "refund policy"}).status_code == 409


def test_sync_then_ask(client, llm):
    r = client.post("/sync-drive?wait=true")
    assert r.status_code == 200 and r.json()["status"] == "done"
    body = client.post("/ask", json={"query": "What is our refund policy?"}).json()
    assert body["answer"].startswith("Customers") and body["sources"] == ["Refund_Policy.pdf"]
    assert body["cached"] is False
    assert all(h.folder != "Archive" for h in llm[0])

    # the same question again comes from the cache, without the model
    assert client.post("/ask", json={"query": "what is our  refund policy?"}).json()["cached"] is True
    assert len(llm) == 1


def test_filters(client, llm):
    client.post("/sync-drive?wait=true")
    ask = lambda **f: client.post("/ask", json={"query": "refund policy", "filters": f})
    ask(folder="Archive", include_archived=True)
    assert {h.folder for h in llm[-1]} == {"Archive"}
    ask(file_name="refund_policy.pdf")
    assert {h.file_name for h in llm[-1]} == {"Refund_Policy.pdf"}
    assert ask(file_name="nothing.pdf").json()["answer"] == rag.REFUSAL
    assert ask(fil_name="x").status_code == 422


def test_background_sync(client):
    r = client.post("/sync-drive")
    assert r.status_code == 202
    assert client.get(r.json()["status_url"]).status_code == 200
    assert client.get("/sync-drive/unknown").status_code == 404


def test_off_topic_question_never_reaches_the_model(client, llm, monkeypatch):
    client.post("/sync-drive?wait=true")
    monkeypatch.setattr(C, "MIN_SIM", 0.99)
    body = client.post("/ask", json={"query": "Who won the world cup?"}).json()
    assert body["answer"] == rag.REFUSAL and body["sources"] == [] and llm == []


@pytest.mark.parametrize("query", ["", "   ", "x" * 501])
def test_bad_questions(client, query):
    assert client.post("/ask", json={"query": query}).status_code == 422


def test_drive_not_set_up(client, monkeypatch):
    monkeypatch.setattr(C, "CONNECTOR", "gdrive")
    monkeypatch.setattr(C, "DRIVE_FOLDER_ID", "")
    r = client.post("/sync-drive")
    assert r.status_code == 503 and "DRIVE_FOLDER_ID" in r.json()["detail"]


def test_documents_show_why_a_file_is_missing(client):
    client.post("/sync-drive?wait=true")
    docs = {d["file_name"]: d for d in client.get("/documents").json()}
    assert docs["Corrupt_Report.pdf"]["note"] == "the PDF is damaged"
    assert "Leadership_Compensation.txt" not in docs


def test_only_the_asked_table_row_reaches_the_model():
    row = "Grade and city tier: G7, Tier {}; Hotel (INR): {}."
    texts = ["\n".join(["Limits:", row.format(1, 6650), row.format(2, 6400), row.format(3, 6150)]), "Keep every receipt."]
    assert rag.asked_rows("Hotel limit for G7 in a Tier 2 city?", texts) == ["Limits:\n" + row.format(2, 6400), "Keep every receipt."]
    assert rag.asked_rows("Hotel limit for G99?", texts) == texts  # no row fits, so nothing is removed


def test_the_page_and_its_files_are_served(client):
    assert "backdrop.js" in client.get("/").text
    assert client.get("/static/backdrop.js").status_code == 200


def test_a_short_answer_names_only_the_file_it_came_from():
    def hit(name, text):
        return Hit(1, name, name, "", "", name, text, [], [1], 0.7, 1.0)

    cafe = hit("Cafeteria_Notice.txt", "Crème brûlée is served on Fridays. Price: £2 for visitors.")
    travel = hit("Travel_Policy.pdf", "Grade and city tier: G1, Tier 2; Hotel (INR): 2200.")
    assert rag.used_hits("How much is the crème brûlée for visitors?", "£2", [cafe, travel]) == [cafe]
