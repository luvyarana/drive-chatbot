"""Ask every question in tests/golden.json and check the answer and its sources.

Run after the first sync: python -m scripts.eval
Add --samples to write docs/SAMPLE_QUERIES.md too.
"""
import json
import sys
import time

import config as C
from api import rag
from search.store import Store

store = Store()
store.clear_answers()  # test the model, not the cache
gold = json.loads((C.ROOT / "tests" / "golden.json").read_text(encoding="utf-8"))
good_answers = good_sources = 0
inside, outside, samples = [], [], []

for g in gold:
    start = time.time()
    r = rag.ask(store, g["q"], filters=g.get("filters"))
    seconds = time.time() - start
    text = r["answer"].lower()
    if g.get("refuse"):
        answer_ok, source_ok = r["answer"] == rag.REFUSAL, r["sources"] == []
        outside.append(r["best_similarity"])
    else:
        answer_ok = all(w in text for w in g["words"]) and not any(w in text for w in g.get("not", []))
        # a Google Doc has no .docx in its name
        source_ok = len(r["sources"]) == 1 and r["sources"][0].startswith(g["source"])
        inside.append(r["best_similarity"])
    good_answers += answer_ok
    good_sources += source_ok
    wrong = " and ".join(n for n, ok in (("answer", answer_ok), ("source", source_ok)) if not ok)
    print(f"{r['best_similarity']:.2f} {seconds:5.1f}s  {g['q'][:55]:56}{'CHECK ' + wrong if wrong else 'ok'}")
    if wrong:
        print("      ", r["answer"], r["sources"])
    samples.append((g, r))

print(f"\nanswers {good_answers}/{len(gold)}, sources {good_sources}/{len(gold)}")
print(f"lowest score of a question from the documents {min(inside):.2f}, highest of the others {max(outside):.2f}")

if "--samples" in sys.argv:
    out = ["# Sample queries and outputs", "", f"Real answers of `{C.CHAT_MODEL}`, written by `python -m scripts.eval --samples`.", ""]
    for g, r in samples:
        body = {"query": g["q"], **({"filters": g["filters"]} if g.get("filters") else {})}
        out += ["```json", json.dumps(body, ensure_ascii=False), json.dumps({"answer": r["answer"], "sources": r["sources"]}, indent=2, ensure_ascii=False), "```", ""]
    (C.ROOT / "docs").mkdir(exist_ok=True)
    (C.ROOT / "docs" / "SAMPLE_QUERIES.md").write_text("\n".join(out), encoding="utf-8")
