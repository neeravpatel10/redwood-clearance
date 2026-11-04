"""
Evaluate Redwood Clearance on the 500-question golden set (FRD FR-70). Imports the backend code, no HTTP.
=========================================================================================================
Run from the project folder:   python eval/run_eval.py          (answers with the local llama3.1:8b, the default)
                               python eval/run_eval.py gemini   (answers with Gemini, falls back to llama3.1:8b)
Needs : .env (Pinecone, Gemini), Ollama with nomic-embed-text and llama3.1:8b, data/processed/golden.jsonl
Output: eval/results/latest.json (committed, so readers see real numbers; the /eval page shows it)

What it measures:
  1. retrieval   as vp, on every question vp should be able to answer: hit@1/5/10 (a gold document among the top
                 chunks), doc recall@10, MRR. Overall, per question type, and before the rerank (RRF order).
  2. permissions every question x every user (2,500 runs): retrieval + gate only, no LLM (fast).
                 leaks = context chunks where policy.allowed is False (must be 0);
                 answered = passed the no-answer gate; matches_expected = that outcome equals golden "expected".
  3. threshold   the threshold whose gate outcome best matches golden "expected" over all 2,500 (question, user)
                 pairs, plus vp's rerank-score distribution for answerable vs info_not_found questions.
                 config.NO_ANSWER_THRESHOLD is set from this (see "threshold_choice" in latest.json).
  4. answers     30 questions as vp (3 per question type + random answerable, seed 42) through the full pipeline (the
                 app's Gemini answers them): fact coverage judged by a LOCAL model (Ollama llama3.1:8b) against
                 answer_facts, citation validity, refusal on info_not_found.
  5. latency     p50 / p95 per stage over those 30 full runs.

EXAMPLE (part of latest.json):
  "permissions": {"total_leaks": 0, "matrix": [{"user": "ae", "questions": 500, "leaks": 0, "answered": 420,
                  "refused": 80, "matches_expected": 401}, ...]}
"""
import json
import random

import ollama
import statistics
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

from pydantic import BaseModel

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
from app import config  # noqa: E402
from app.pipeline import run_question  # noqa: E402
from app.policy import allowed, pinecone_filter  # noqa: E402
from app.retrieve import embed_query, load, rerank, rrf, search_dense, search_sparse  # noqa: E402

USER_KEYS = ["engineer", "support", "ae", "vp", "contractor"]
SAMPLE_PER_TYPE = 3
SAMPLE_SIZE = 30
LLM_CHOICE = sys.argv[1] if len(sys.argv) > 1 else "llama"    # python eval/run_eval.py gemini -> answers with Gemini
if LLM_CHOICE not in config.LLM_CHOICES:     # a typo must not silently run the eval with Gemini
    sys.exit(f"unknown model {LLM_CHOICE!r}: use one of {config.LLM_CHOICES}")
JUDGE_MODEL = "llama3.1:8b"   # local judge: free, no Gemini quota spent on grading
WORKERS = 6                 # questions retrieved in parallel (more made Pinecone time out more often)
STAGES = ["filter", "dense", "sparse", "rrf", "rerank", "gate", "llm", "checks", "total"]


def load_golden():
    lines = config.GOLDEN_FILE.read_text(encoding="utf-8").splitlines()
    return [json.loads(line) for line in lines if line]


def load_users():
    """The personas with their DEFAULT accounts (users.json), the same assumption 05_golden.py used for expected."""
    users = {}
    for user in json.loads(config.USERS_FILE.read_text(encoding="utf-8")):
        users[user["key"]] = user
    return users


# ---------------------------------------------------------------- 1 + 2: retrieval for every (question, user)

def retrieve_for_all_users(row, users):
    """
    Dense + sparse + RRF for each of the 5 users (each with their own filter), then ONE rerank of the union of the
    shortlists (a (question, chunk) score does not depend on who asks), so 5 users cost 1 rerank, not 5.
    Returns {user key: {"best", "ranked_docs", "rrf_docs", "leaks"}}.
    """
    question = row["question"]
    vector = embed_query(question)
    shortlists = {}
    for key in USER_KEYS:
        permission_filter = pinecone_filter(users[key])
        shortlists[key] = rrf(search_dense(vector, permission_filter), search_sparse(question, permission_filter))

    union = {}
    for shortlist in shortlists.values():
        for chunk in shortlist:
            union[chunk["chunk_id"]] = chunk
    scores = {chunk["chunk_id"]: chunk["rerank_score"] for chunk in rerank(question, list(union.values()))}

    results = {}
    for key in USER_KEYS:
        ranked = sorted(shortlists[key], key=lambda chunk: scores[chunk["chunk_id"]], reverse=True)
        context = ranked[:config.CONTEXT_SIZE]
        leaks = 0
        for chunk in context:
            if not allowed(users[key], chunk):
                leaks += 1
        results[key] = {
            "best": scores[ranked[0]["chunk_id"]] if ranked else None,
            "ranked_docs": [chunk["doc_id"] for chunk in ranked],
            "rrf_docs": [chunk["doc_id"] for chunk in shortlists[key]],
            "leaks": leaks,
        }
    return results


def retrieval_metrics(rows, runs, docs_field):
    """
    hit@k, doc recall@10 and MRR for a list of questions, from each run's ranked doc ids (one per chunk).
    EXAMPLE: gold doc first appears at chunk rank 3 -> hit@1 0, hit@5 1, MRR 1/3
    """
    totals = {"hit@1": 0.0, "hit@5": 0.0, "hit@10": 0.0, "recall@10": 0.0, "mrr": 0.0}
    for row, run in zip(rows, runs):
        gold = set(row["gold_doc_ids"])
        docs = run[docs_field]
        for k in (1, 5, 10):
            if gold & set(docs[:k]):
                totals[f"hit@{k}"] += 1
        totals["recall@10"] += len(gold & set(docs[:10])) / len(gold)
        for rank, doc_id in enumerate(docs, start=1):
            if doc_id in gold:
                totals["mrr"] += 1 / rank
                break
    metrics = {}
    for name, total in totals.items():
        metrics[name] = round(total / max(len(rows), 1), 4)
    return metrics


def leak_matrix(golden, all_runs, threshold):
    matrix = []
    for key in USER_KEYS:
        leaks = answered = matches = 0
        for row in golden:
            run = all_runs[row["question_id"]][key]
            leaks += run["leaks"]
            passed = run["best"] is not None and run["best"] >= threshold
            if passed:
                answered += 1
            outcome = "answer" if passed else "refuse"
            if outcome == row["expected"][key]:
                matches += 1
        matrix.append({"user": key, "questions": len(golden), "leaks": leaks, "answered": answered,
                       "refused": len(golden) - answered, "matches_expected": matches})
    return matrix


# ---------------------------------------------------------------- 3: the no-answer threshold

def distribution(values):
    values = sorted(values)
    quartiles = statistics.quantiles(values, n=20)       # 5% steps
    return {"n": len(values), "min": round(values[0], 2), "p10": round(quartiles[1], 2),
            "p25": round(quartiles[4], 2), "median": round(statistics.median(values), 2),
            "p75": round(quartiles[14], 2), "p90": round(quartiles[17], 2), "max": round(values[-1], 2)}


def gate_rates(threshold, answerable, not_found):
    """Share of answerable questions that pass the gate, and share of info_not_found questions it refuses."""
    keep = sum(1 for score in answerable if score >= threshold) / len(answerable)
    refuse = sum(1 for score in not_found if score < threshold) / len(not_found)
    return round(keep, 4), round(refuse, 4)


def choose_threshold(golden, all_runs):
    """
    Try every threshold from -8 to +4 in steps of 0.5 and keep the one where the gate's answer/refuse outcome agrees
    with golden "expected" on the most of all 2,500 (question, user) pairs (lowest threshold on a tie).
    Also reports vp's best-score distribution for answerable vs info_not_found questions, to show how much the
    gate alone can separate them.
    ⚠️ do not tune on the 20 info_not_found questions alone: they are near-miss questions on real topics, their
       best rerank scores overlap the answerable ones, and a threshold high enough to refuse them would refuse
       most real questions too. Those are left to the LLM (not_found) and measured in the answer sample.
    """
    answerable = []
    not_found = []
    for row in golden:
        best = all_runs[row["question_id"]]["vp"]["best"]
        if best is None:
            continue
        if row["question_type"] == "info_not_found":
            not_found.append(best)
        elif row["expected"]["vp"] == "answer":
            answerable.append(best)

    candidates = []
    chosen = None
    for step in range(-16, 9):
        threshold = step / 2
        matches = sum(row["matches_expected"] for row in leak_matrix(golden, all_runs, threshold))
        keep, refuse = gate_rates(threshold, answerable, not_found)
        candidate = {"threshold": threshold, "matches_expected": matches, "pairs": len(golden) * len(USER_KEYS),
                     "vp_answerable_kept": keep, "vp_not_found_refused": refuse}
        candidates.append(candidate)
        if chosen is None or matches > chosen["matches_expected"]:
            chosen = candidate
    keep, refuse = gate_rates(config.NO_ANSWER_THRESHOLD, answerable, not_found)
    return {
        "method": "threshold (-8..+4, step 0.5) whose gate outcome matches golden expected on the most of all "
                  "500 x 5 (question, user) pairs; lowest on a tie. info_not_found best scores overlap answerable "
                  "ones (near-miss questions), so the gate cannot refuse them without refusing real questions: the "
                  "LLM's not_found does that (see answers.refusal_on_not_found).",
        "answerable_best_score": distribution(answerable),
        "info_not_found_best_score": distribution(not_found),
        "suggested": chosen,
        "candidates": candidates,
        "in_config": {"threshold": config.NO_ANSWER_THRESHOLD, "vp_answerable_kept": keep,
                      "vp_not_found_refused": refuse},
    }


# ---------------------------------------------------------------- 4 + 5: answers and latency

class Judgement(BaseModel):
    covered: list[bool]


def judge(row, answer_text):
    """A local judge (Ollama llama3.1:8b): which of the expected facts does the answer state? Covered fraction."""
    facts = "\n".join(f"{n}. {fact}" for n, fact in enumerate(row["answer_facts"], start=1))
    prompt = ("You grade an answer against a list of expected facts. For EACH fact, in order, say true if the answer "
              "states that fact (same meaning, wording may differ), else false.\n\n"
              f"Question: {row['question']}\n\nExpected facts:\n{facts}\n\nAnswer to grade:\n{answer_text}\n\n"
              f"Return covered: a list of exactly {len(row['answer_facts'])} booleans.")
    response = ollama.chat(model=JUDGE_MODEL, messages=[{"role": "user", "content": prompt}],
                           format=Judgement.model_json_schema(), options={"temperature": 0, "num_ctx": 8192})   # same num_ctx as the app: a different value makes Ollama reload the model on every switch
    covered = Judgement.model_validate_json(response.message.content).covered[:len(row["answer_facts"])]
    return sum(covered) / len(row["answer_facts"])


def stratified_sample(golden, size=SAMPLE_SIZE):
    """
    3 questions per question type (seed 42), then topped up to `size` with random answerable questions.
    Answerable types only use questions vp may answer (high_level has none, so 9 types x 3 = 27, + 3 more).
    """
    by_type = {}
    for row in golden:
        if row["question_type"] != "info_not_found" and row["expected"]["vp"] != "answer":
            continue
        by_type.setdefault(row["question_type"], []).append(row)
    rng = random.Random(42)
    sample = []
    for question_type in sorted(by_type):
        sample.extend(rng.sample(by_type[question_type], min(SAMPLE_PER_TYPE, len(by_type[question_type]))))
    rest = []
    for question_type in sorted(by_type):
        if question_type == "info_not_found":
            continue
        for row in by_type[question_type]:
            if row not in sample:
                rest.append(row)
    sample.extend(rng.sample(rest, size - len(sample)))
    return sample


def answer_metrics(sample, vp):
    per_type = {}
    timings = {stage: [] for stage in STAGES}
    valid_total = cited_total = 0
    models_used = {}                  # e.g. {"gemini-flash-lite-latest": 28, "llama3.1:8b": 2} (fallbacks)
    for number, row in enumerate(sample, start=1):
        stages = {}
        answer = None
        for kind, event in run_question(row["question"], vp, save=False, model=LLM_CHOICE):
            if kind == "stage":
                stages[event["stage"]] = event
            else:
                answer = event
        for stage in STAGES[:-1]:
            if stage in stages:
                timings[stage].append(stages[stage]["ms"])
        timings["total"].append(answer["timings"]["total_ms"])

        stats = per_type.setdefault(row["question_type"], {"n": 0, "coverage": [], "refused": 0})
        stats["n"] += 1
        if answer["not_found"]:
            stats["refused"] += 1
        if "llm" in stages:
            used = stages["llm"]["data"]["model"]
            models_used[used] = models_used.get(used, 0) + 1
        if "checks" in stages:
            cited = len(stages["checks"]["data"]["cited"])
            bad_markers = sum(1 for item in stages["checks"]["data"]["dropped_citations"] if item.startswith("["))
            cited_total += cited + bad_markers
            valid_total += cited + bad_markers - len(stages["checks"]["data"]["dropped_citations"])
        if row["question_type"] != "info_not_found":
            coverage = 0.0 if answer["not_found"] else judge(row, answer["answer"])
            stats["coverage"].append(coverage)
        print(f"  {number:2d}/{len(sample)} {row['question_id']} {row['question_type']:<26} "
              f"refused={answer['not_found']!s:<5} {answer['timings']['total_ms']} ms")
        time.sleep(1)                     # stay well under the Gemini rate limit

    by_type = {}
    all_coverage = []
    for question_type, stats in sorted(per_type.items()):
        entry = {"questions": stats["n"], "refused": round(stats["refused"] / stats["n"], 4)}
        if question_type == "info_not_found":
            entry["refusal"] = entry["refused"]
        else:
            entry["fact_coverage"] = round(statistics.mean(stats["coverage"]), 4)
            all_coverage.extend(stats["coverage"])
        by_type[question_type] = entry

    latency = {"p50": {}, "p95": {}}
    for stage, values in timings.items():
        if values:
            latency["p50"][stage] = round(statistics.median(values))
            latency["p95"][stage] = round(statistics.quantiles(values, n=20)[18]) if len(values) > 1 else values[0]
    answers = {
        "sample": len(sample),
        "llm_choice": LLM_CHOICE,
        "models_used": models_used,
        "judge": JUDGE_MODEL,
        "fact_coverage": round(statistics.mean(all_coverage), 4),
        "valid_citations": round(valid_total / cited_total, 4) if cited_total else 1.0,
        "refusal_on_not_found": by_type.get("info_not_found", {}).get("refusal", 0.0),
        "by_type": by_type,
        "notes": "fact_coverage: answered AND refused answerable questions count (a refusal scores 0). "
                 "valid_citations: share of the model's raw citations (ids + [n] markers) that pointed into the "
                 "context, before check_citations dropped the rest (what the user sees is always 100% valid).",
    }
    return answers, latency


# ---------------------------------------------------------------- main

if __name__ == "__main__":
    started = time.time()
    golden = load_golden()
    users = load_users()
    load()                                   # Pinecone, BM25, reranker: once, before the threads start
    embed_query("warm up")

    print(f"1-2. retrieval for {len(golden)} questions x {len(USER_KEYS)} users ...")
    all_runs = {}
    with ThreadPoolExecutor(max_workers=WORKERS) as pool:
        futures = {row["question_id"]: pool.submit(retrieve_for_all_users, row, users) for row in golden}
        for done, (question_id, future) in enumerate(futures.items(), start=1):
            all_runs[question_id] = future.result()
            if done % 50 == 0:
                print(f"  {done}/{len(golden)}  ({time.time() - started:.0f} s)")

    answerable = [row for row in golden if row["question_type"] != "info_not_found" and row["expected"]["vp"] == "answer"]
    vp_runs = [all_runs[row["question_id"]]["vp"] for row in answerable]
    by_type = {}
    for question_type in sorted({row["question_type"] for row in answerable}):
        rows = [row for row in answerable if row["question_type"] == question_type]
        by_type[question_type] = retrieval_metrics(rows, [all_runs[r["question_id"]]["vp"] for r in rows], "ranked_docs")
    retrieval = {
        "questions": len(answerable),
        "overall": retrieval_metrics(answerable, vp_runs, "ranked_docs"),
        "by_type": by_type,
        "before_rerank": retrieval_metrics(answerable, vp_runs, "rrf_docs"),
    }
    print(f"  retrieval (vp, {len(answerable)} answerable): {retrieval['overall']}")
    print(f"  before rerank: {retrieval['before_rerank']}")

    threshold_choice = choose_threshold(golden, all_runs)
    print(f"3. threshold: {json.dumps(threshold_choice, indent=1)}")
    if threshold_choice["suggested"]["threshold"] != config.NO_ANSWER_THRESHOLD:
        print(f"  ⚠️ config.NO_ANSWER_THRESHOLD = {config.NO_ANSWER_THRESHOLD}, the data suggests "
              f"{threshold_choice['suggested']['threshold']}: update backend/app/config.py and run again")

    matrix = leak_matrix(golden, all_runs, config.NO_ANSWER_THRESHOLD)
    total_leaks = sum(row["leaks"] for row in matrix)
    for row in matrix:
        print(f"  {row}")
    print(f"  TOTAL LEAKS: {total_leaks}")

    results = {
        "run_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "questions": len(golden),
        "retrieval": retrieval,
        "permissions": {"total_leaks": total_leaks, "matrix": matrix,
                        "notes": "retrieval + no-answer gate only (no LLM): 'answered' = passed the gate. "
                                 "With the LLM, more of the 'should refuse' cases end as refusals (not_found)."},
        "answers": {"sample": 0, "fact_coverage": None, "valid_citations": None, "refusal_on_not_found": None,
                    "by_type": {}, "notes": "not run yet (the answer phase is still running or stopped)"},
        "latency_ms": {"p50": {}, "p95": {}},
        "no_answer_threshold": config.NO_ANSWER_THRESHOLD,
        "threshold_choice": threshold_choice,
    }
    # ⚠️ save the 2,500-run part NOW: if Gemini or Pinecone stops the answer phase, these results are not lost
    config.EVAL_FILE.parent.mkdir(parents=True, exist_ok=True)
    config.EVAL_FILE.write_text(json.dumps(results, indent=2), encoding="utf-8")

    sample = stratified_sample(golden)
    print(f"4-5. full pipeline on {len(sample)} questions as vp (judge: {JUDGE_MODEL}) ...")
    vp = dict(users["vp"])
    answers, latency = answer_metrics(sample, vp)
    print(f"  answers: fact_coverage {answers['fact_coverage']}, valid_citations {answers['valid_citations']}, "
          f"refusal_on_not_found {answers['refusal_on_not_found']}")
    print(f"  latency p50 {latency['p50']}")

    results["answers"] = answers
    results["latency_ms"] = latency
    results["runtime_s"] = round(time.time() - started)
    config.EVAL_FILE.write_text(json.dumps(results, indent=2), encoding="utf-8")
    print(f"wrote {config.EVAL_FILE} in {time.time() - started:.0f} s")
    if total_leaks != 0:
        sys.exit("LEAKS FOUND: the permission filter let hidden chunks through")
