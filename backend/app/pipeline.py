"""
One question, start to finish, as a stream of events (what POST /ask sends to the browser).
===========================================================================================
run_question(question, user) is a generator. It yields ("stage", event) the moment each stage finishes, then
("answer", event). main.py turns each into a server-sent event; eval/run_eval.py just collects them.

Stages, in order (FR-50):
    auth      who is asking (token already checked by auth.current_user; assignments applied)
    filter    policy.pinecone_filter(user), built BEFORE any search
    dense     nomic vector search, top 30, with the filter
    sparse    BM25 search, top 30, with the same filter
    rrf       merge the two rankings (k = 60), shortlist of 30
    rerank    MiniLM cross-encoder, keep the best 6 as context
    gate      best rerank score >= NO_ANSWER_THRESHOLD? if not: refuse, no LLM call
    llm       second permission check on the 6 chunks (FR-23), then Gemini
    checks    citation check, policy violations, confidential banner
    done      total time

EXAMPLE:
    for kind, event in run_question("What did Satellite Grove ask for?", ae):
        print(kind, event.get("stage"), event.get("ms"))
    -> stage auth 0 / stage filter 0 / stage dense 410 / ... / stage done 4120 / answer None None
"""
import time

from app import config
from app.answer import (ask_llm, build_prompt, check_citations, confidential_warning, make_sources,
                        no_answer_gate)
from app.policy import allowed, pinecone_filter
from app.retrieve import embed_query, rerank, rrf, search_dense, search_sparse
from app.trace import Trace


def top_ids(chunks, score_field, how_many=5):
    """EXAMPLE: [{"chunk_id": "dsid_1::00", "score": 0.71}, ...] (the first `how_many`, rounded scores)"""
    top = []
    for chunk in chunks[:how_many]:
        top.append({"chunk_id": chunk["chunk_id"], "score": round(chunk[score_field], 4)})
    return top


def second_check(user, context):
    """
    FR-23: check every context chunk again with policy.allowed, right before the LLM sees it.
    The filter should already have removed them, so `removed` is always empty unless something is broken.
    Returns (kept chunks, removed chunk ids).
    """
    kept = []
    removed = []
    for chunk in context:
        if allowed(user, chunk):
            kept.append(chunk)
        else:
            removed.append(chunk["chunk_id"])
    return kept, removed


def run_question(question, user, save=True, model="llama"):
    trace = Trace(user=user["key"], question=question)

    started = time.perf_counter()
    yield "stage", trace.stage("auth", started, {
        "user": user["key"], "role": user["role"], "departments": user["departments"],
        "clearance": user["clearance"], "accounts": user["accounts"]})

    # ⚠️ the filter is built from the signed-in user BEFORE the searches, never from anything in the question
    started = time.perf_counter()
    permission_filter = pinecone_filter(user)
    yield "stage", trace.stage("filter", started, {"filter": permission_filter, "user": user["key"]})

    started = time.perf_counter()
    dense = search_dense(embed_query(question), permission_filter)
    yield "stage", trace.stage("dense", started, {
        "count": len(dense), "top": top_ids(dense, "score"), "filter": permission_filter})

    started = time.perf_counter()
    sparse = search_sparse(question, permission_filter)
    yield "stage", trace.stage("sparse", started, {
        "count": len(sparse), "top": top_ids(sparse, "score"), "filter": permission_filter})

    started = time.perf_counter()
    shortlist = rrf(dense, sparse)
    yield "stage", trace.stage("rrf", started, {
        "count": len(shortlist), "k": config.RRF_K, "top": top_ids(shortlist, "rrf_score")})

    started = time.perf_counter()
    ranked = rerank(question, shortlist)
    context = ranked[:config.CONTEXT_SIZE]
    yield "stage", trace.stage("rerank", started, {
        "count": len(context), "shortlist": len(shortlist), "model": config.RERANK_MODEL,
        "top": top_ids(context, "rerank_score", how_many=config.CONTEXT_SIZE)})

    started = time.perf_counter()
    passed, best = no_answer_gate(ranked)
    yield "stage", trace.stage("gate", started, {
        "best": None if best is None else round(best, 4), "threshold": config.NO_ANSWER_THRESHOLD,
        "passed": passed})

    result = {"answer": config.REFUSAL, "not_found": True, "cited": [], "dropped": []}
    if passed:
        started = time.perf_counter()
        context, removed = second_check(user, context)
        llm_data = {"model": None, "context_chunks": len(context), "policy_violations": len(removed)}
        raw = {"cited_chunk_ids": []}
        if len(context) > 0:
            prompt = build_prompt(question, context)
            llm_data["prompt_chars"] = len(prompt)
            raw, llm_data["model"], fallback = ask_llm(prompt, model)
            if fallback:
                llm_data["fallback"] = fallback
            result = check_citations(raw, context)
        yield "stage", trace.stage("llm", started, llm_data)

        started = time.perf_counter()
        warning = confidential_warning(result["cited"])
        yield "stage", trace.stage("checks", started, {
            "cited": raw["cited_chunk_ids"], "dropped_citations": result["dropped"],
            "policy_violations": len(removed), "removed_chunk_ids": removed, "warning": warning is not None})
    else:
        warning = None

    total_ms = trace.total_ms()
    yield "stage", trace.stage("done", trace.started, {"total_ms": total_ms, "not_found": result["not_found"]})

    trace.answer = {
        "trace_id": trace.trace_id, "answer": result["answer"], "not_found": result["not_found"],
        "warning": warning, "sources": make_sources(result["cited"]), "timings": {"total_ms": total_ms},
    }
    if save:
        trace.save()
    yield "answer", trace.answer
