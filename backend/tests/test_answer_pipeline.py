"""
Unit tests (no network) for the retrieval merge, the answer checks and the FR-23 second permission check.
Run from the project folder:  pytest backend/tests/test_answer_pipeline.py

    rrf                   ranks are merged with 1 / (60 + rank); a chunk in both lists wins
    no_answer_gate        below the threshold -> refuse; empty -> refuse
    check_citations       made-up ids and out-of-range [n] are dropped; markers match the sources; refusal rules
    confidential_warning  banner only for confidential / restricted cited chunks
    run_question (FR-23)  with a deliberately WRONG filter, the second check removes the hidden chunk before the LLM
                          and the trace logs the policy violation
"""
import json

import pytest

from app import config, pipeline
from app.answer import check_citations, confidential_warning, make_sources, no_answer_gate
from app.policy import matches_filter
from app.retrieve import rrf

USERS = {user["key"]: user for user in json.loads(config.USERS_FILE.read_text(encoding="utf-8"))}


def chunk(chunk_id, level="internal", department="engineering", account="", source="slack", score=0.0):
    return {"chunk_id": chunk_id, "score": score, "text": f"{chunk_id} | part 1\nsome text", "access_level": level,
            "department": department, "account": account, "source": source, "doc_id": chunk_id.split("::")[0],
            "title": chunk_id, "timestamp": "2026-01-01"}


# ---------------------------------------------------------------- rrf

def test_rrf_merges_ranks():
    dense = [chunk("a::00"), chunk("b::00"), chunk("c::00")]
    sparse = [chunk("c::00"), chunk("d::00")]
    merged = rrf(dense, sparse, k=60)
    scores = {c["chunk_id"]: c["rrf_score"] for c in merged}
    assert scores["a::00"] == pytest.approx(1 / 61)
    assert scores["c::00"] == pytest.approx(1 / 63 + 1 / 61)        # 3rd in dense, 1st in sparse
    assert merged[0]["chunk_id"] == "c::00"                          # in both lists -> first
    assert len(merged) == 4


def test_rrf_keeps_the_shortlist_size():
    dense = [chunk(f"d{i}::00") for i in range(30)]
    sparse = [chunk(f"s{i}::00") for i in range(30)]
    assert len(rrf(dense, sparse, keep=30)) == 30


# ---------------------------------------------------------------- gate

def test_gate():
    assert no_answer_gate([{"rerank_score": 1.0}], threshold=-2.0) == (True, 1.0)
    assert no_answer_gate([{"rerank_score": -3.0}], threshold=-2.0) == (False, -3.0)
    assert no_answer_gate([], threshold=-2.0) == (False, None)


# ---------------------------------------------------------------- citations

CONTEXT = [chunk("a::00"), chunk("b::00", level="confidential", department="sales", source="hubspot"),
           chunk("c::00")]


def test_made_up_ids_and_markers_are_dropped():
    result = {"answer": "Fact one [1]. Fact two [9].", "cited_chunk_ids": ["a::00", "zzz::00"], "not_found": False}
    checked = check_citations(result, CONTEXT)
    assert checked["dropped"] == ["zzz::00", "[9]"]
    assert "[9]" not in checked["answer"]
    assert [n for n, _c in checked["cited"]] == [1]


def test_markers_and_sources_match():
    result = {"answer": "Fact [2].", "cited_chunk_ids": ["b::00", "c::00"], "not_found": False}
    checked = check_citations(result, CONTEXT)
    sources = make_sources(checked["cited"])
    assert [s["n"] for s in sources] == [2, 3]
    for source in sources:
        assert f"[{source['n']}]" in checked["answer"]           # [3] was cited by id only: marker appended
    assert sources[0]["snippet"] == CONTEXT[1]["text"][:300]


def test_no_valid_citation_means_refusal():
    result = {"answer": "Something made up.", "cited_chunk_ids": ["zzz::00"], "not_found": False}
    checked = check_citations(result, CONTEXT)
    assert checked["answer"] == config.REFUSAL
    assert checked["not_found"] is True
    assert checked["cited"] == []


def test_not_found_means_refusal():
    result = {"answer": "I don't know.", "cited_chunk_ids": [], "not_found": True}
    assert check_citations(result, CONTEXT)["answer"] == config.REFUSAL


# ---------------------------------------------------------------- confidential banner

def test_warning_only_for_confidential_or_restricted():
    assert confidential_warning([(1, CONTEXT[0])]) is None
    warning = confidential_warning([(1, CONTEXT[0]), (2, CONTEXT[1])])
    assert warning == "Contains confidential information: confidential (hubspot). Do not share outside sales."


# ---------------------------------------------------------------- FR-23: second check with a wrong filter

FAKE_INDEX = [
    chunk("public::00", level="public", department="company", score=0.9),
    chunk("eng::00", level="internal", department="engineering", score=0.8),
    chunk("secret::00", level="confidential", department="sales", account="Proxima Bank", score=0.95),
]


def fake_search(permission_filter):
    """A tiny local 'Pinecone': returns every fake chunk the filter lets through, best score first."""
    hits = [dict(c) for c in FAKE_INDEX if matches_filter(permission_filter, c)]
    return sorted(hits, key=lambda c: c["score"], reverse=True)


def test_second_check_removes_chunk_let_through_by_a_wrong_filter(monkeypatch):
    contractor = dict(USERS["contractor"])
    wrong_filter = {"access_level": {"$in": ["public", "internal", "confidential"]}}     # the bug we simulate
    seen_by_llm = []

    def fake_llm(prompt, choice):
        seen_by_llm.append(prompt)
        return {"answer": "Public fact [1].", "cited_chunk_ids": ["public::00"], "not_found": False}, "fake", None

    def fake_rerank(question, chunks):
        return [dict(c, rerank_score=c["score"] * 10) for c in sorted(chunks, key=lambda c: -c["score"])]

    monkeypatch.setattr(pipeline, "pinecone_filter", lambda user: wrong_filter)
    monkeypatch.setattr(pipeline, "embed_query", lambda question: [0.0])
    monkeypatch.setattr(pipeline, "search_dense", lambda vector, f: fake_search(f))
    monkeypatch.setattr(pipeline, "search_sparse", lambda question, f: fake_search(f))
    monkeypatch.setattr(pipeline, "rerank", fake_rerank)
    monkeypatch.setattr(pipeline, "ask_llm", fake_llm)

    events = list(pipeline.run_question("What discount did Proxima Bank get?", contractor, save=False))
    stages = {event["stage"]: event["data"] for kind, event in events if kind == "stage"}
    answer = events[-1][1]

    assert "secret::00" in [c["chunk_id"] for c in stages["rerank"]["top"]]   # the wrong filter let it through
    assert stages["checks"]["policy_violations"] == 1
    assert stages["checks"]["removed_chunk_ids"] == ["secret::00"]
    assert "secret::00" not in seen_by_llm[0]                                  # removed BEFORE the LLM call
    assert all(source["chunk_id"] != "secret::00" for source in answer["sources"])
    assert answer["not_found"] is False


def test_gemini_failure_falls_back_to_llama(monkeypatch):
    from app import answer

    def quota_gone(prompt, retries=5):
        raise RuntimeError("429 RESOURCE_EXHAUSTED")

    monkeypatch.setattr(answer, "ask_gemini", quota_gone)
    monkeypatch.setattr(answer, "ask_llama", lambda prompt: {"answer": "x", "cited_chunk_ids": [], "not_found": True})
    result, model, reason = answer.ask_llm("prompt", "gemini")
    assert model == "llama3.1:8b" and "RESOURCE_EXHAUSTED" in reason and result["answer"] == "x"
    result, model, reason = answer.ask_llm("prompt", "llama")
    assert model == "llama3.1:8b" and reason is None


def test_llama_chunk_numbers_become_markers(monkeypatch):
    from types import SimpleNamespace
    from app import answer
    reply = '{"answer": "Valid for 18 months.", "cited_chunks": [2], "not_found": false}'
    monkeypatch.setattr(answer.ollama, "chat", lambda **kw: SimpleNamespace(message=SimpleNamespace(content=reply)))
    result = answer.ask_llama("prompt")
    assert result == {"answer": "Valid for 18 months. [2]", "cited_chunk_ids": [], "not_found": False}
    context = [{"chunk_id": "a::00", "access_level": "internal"}, {"chunk_id": "b::00", "access_level": "internal"}]
    checked = answer.check_citations(result, context)
    assert checked["not_found"] is False and [n for n, chunk in checked["cited"]] == [2]


def test_llama_runaway_output_becomes_refusal(monkeypatch):
    from types import SimpleNamespace
    from app import answer, config
    cut_off = '{"answer": "The SSE stream sends event: done as event: done as event: done as'   # num_predict cap hit
    monkeypatch.setattr(answer.ollama, "chat", lambda **kw: SimpleNamespace(message=SimpleNamespace(content=cut_off)))
    assert answer.ask_llama("prompt") == {"answer": config.REFUSAL, "cited_chunk_ids": [], "not_found": True}
