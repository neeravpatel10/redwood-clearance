# API spec (FastAPI, `http://localhost:8000`)

CORS: allow `http://localhost:3000`. All bodies JSON. Auth: `Authorization: Bearer <jwt>` on everything except
`/health` and `/auth/*`. Errors: `{"detail": "..."}` with 400 / 401 / 403 / 404.

## Auth
| Method | Path | Body | Returns |
|---|---|---|---|
| GET | `/health` | | `{"status": "ok", "index": "redwood", "chunks": 27412}` |
| POST | `/auth/login` | `{"username", "password"}` | `{"token", "user": User}` or 401 |
| POST | `/auth/demo/{key}` | | same as login; 404 unless `DEMO_MODE=true` |
| GET | `/auth/demo` | | `[{"key": "ae", "display_name", "role"}]` (empty list unless demo mode) |
| GET | `/me` | | `User` |

`User = {"username", "display_name", "role", "departments": [...], "clearance", "accounts": [...] | "*",
"is_admin": bool, "key"}` (current assignments applied).

## Ask (server-sent events)
`POST /ask` body `{"question": "..."}` -> `Content-Type: text/event-stream`. Events, in order:

```
event: stage
data: {"trace_id": "t_20261104_153012_ab12", "stage": "filter", "ms": 1,
       "data": {"filter": {"$or": [...]}, "user": "ae"}}

event: stage
data: {"stage": "dense", "ms": 180, "data": {"count": 30, "top": [{"chunk_id": "...", "score": 0.71}, ...5]}}
... sparse, rrf, rerank (top 6 with rerank scores), gate ({"best": 3.2, "threshold": -2.0, "passed": true}),
    llm ({"model": "...", "prompt_chars": 7412}), checks ({"dropped_citations": [], "policy_violations": 0})

event: answer
data: {"trace_id", "answer": "...", "not_found": false,
       "warning": "Contains confidential information: ..." | null,
       "sources": [{"n": 1, "chunk_id", "doc_id", "title", "source", "access_level", "account", "timestamp",
                    "snippet"}],
       "timings": {"total_ms": 6120}}

event: done
data: {}
```
On an error mid-stream: `event: error`, `data: {"message": "..."}`.

## Traces
| GET | `/traces` | | last 50 traces of the user (admin: all users): `[{"trace_id", "user", "question", "time", "total_ms", "not_found"}]` |
| GET | `/traces/{trace_id}` | | the full trace (all stages + answer); 404 if not the user's (admin sees all) |

## Dataset
| GET | `/dataset/stats` | | `{"documents": 5000, "chunks": N, "by_source": {...}, "by_why": {...}, "by_level": {...}, "by_department_level": [{"department", "access_level", "chunks"}], "questions_by_type": {...}, "accounts": n}` |
| GET | `/dataset/sample?source=slack` | | 5 docs the user may see: `[{"doc_id", "title", "source", "department", "access_level", "account", "timestamp", "preview"}]` |

## Eval
| GET | `/eval` | | contents of `eval/results/latest.json` (404 if not run yet) |

`latest.json` shape:
```
{"run_at", "questions": 500, "retrieval": {"overall": {"hit@1", "hit@5", "hit@10", "recall@10", "mrr"},
   "by_type": {"basic": {...}, ...}, "before_rerank": {...}},
 "permissions": {"total_leaks": 0, "matrix": [{"user", "questions", "leaks", "answered", "refused",
   "matches_expected"}]},
 "answers": {"sample": 60, "fact_coverage": 0.71, "valid_citations": 1.0, "refusal_on_not_found": 0.9,
   "by_type": {...}},
 "latency_ms": {"p50": {...stages}, "p95": {...}},
 "no_answer_threshold": -2.0}
```

## Admin (admin only)
| GET | `/admin/accounts` | | `[{"account", "owner"}]` for accounts assigned to any persona |
| POST | `/admin/reassign` | `{"account", "to_user"}` | updated list; 400 for unknown account/user |
| POST | `/admin/reset` | | restore assignments from `users.json` |

## Deviations (backend build, M2, 2026-11-04)
- **Stage list in `/ask`.** FR-50 names `auth` and `done` stages, the SSE example above starts at `filter`. The stream
  sends all ten: `auth` (first; it carries `trace_id`; data: user key, role, departments, clearance, current
  accounts), `filter`, `dense`, `sparse`, `rrf`, `rerank`, `gate`, `llm`, `checks`, `done` (data: `total_ms`,
  `not_found`), then `event: answer`, then `event: done`. When the gate refuses, `llm` and `checks` are skipped
  (`gate` is followed by `done`).
- **Extra stage data.** `dense` and `sparse` also carry the `filter` they used (FR-20: "both searches show it").
  `rerank` adds `shortlist` (30) and `model`. `llm` adds `context_chunks` and `policy_violations` (the FR-23 second
  check runs inside this stage, right before the LLM call). `checks` adds `cited` (the model's raw ids),
  `removed_chunk_ids` (second check) and `warning` (bool).
- **Source numbers.** `sources[].n` is the chunk's number in the context (1-6), so cited sources can be e.g. `[1, 3]`;
  every `n` appears as an `[n]` marker in `answer` (markers out of range are removed, a cited id without a marker
  gets one appended).
- **`GET /traces/{id}`** returns `{trace_id, user, question, time, total_ms, not_found, stages, answer}` (the shape
  in `06_ui_spec.md`).
- **`/health` `chunks`** is the row count of `data/processed/chunks.parquet` (29,510), loaded at startup, so the
  health check makes no network call.
- **`/dataset/stats`:** `by_source` and `by_why` count documents; `by_level` and `by_department_level` count chunks;
  `accounts` = distinct non-empty document accounts. `/dataset/sample` with an unknown source returns `[]`.
- **`User`** also carries `title` (job title, from users.json). `POST /auth/demo/{unknown key}` returns 404.
- **`latest.json`** adds `retrieval.questions` (answerable as vp), `permissions.notes`, `answers.notes`,
  `answers.by_type` (`questions`, `refused`, `fact_coverage` or `refusal`), `threshold_choice` (score
  distributions + chosen threshold) and `runtime_s`. The permission matrix uses retrieval + gate only (no LLM, as
  planned), so `answered` = "passed the no-answer gate".
- **pytest:** `pytest.ini` deselects integration tests by default (`addopts = -m "not integration"`), so
  `pytest backend/tests` is the unit run and `pytest backend/tests -m integration` the integration run.
- **No-answer threshold (FR-34, M3).** The task said to choose it from "the rerank top-score distribution of
  info_not_found vs answerable". Measured as vp, those overlap (info_not_found median 2.57, answerable median 3.33):
  the 20 info_not_found questions are near-miss questions on real topics. The best balanced accuracy on those two
  groups is at 4.0, which would refuse 63% of the answerable questions. So `eval/run_eval.py` picks the threshold whose
  gate outcome agrees with golden `expected` on the most of all 2,500 (question, user) pairs: **-1.5** (1,975 / 2,500;
  vp keeps 91.9% of answerable questions). info_not_found refusals come from the LLM's `not_found` instead, measured in
  `answers.refusal_on_not_found`. Both distributions and every candidate are in `latest.json` `threshold_choice`.
- **`latest.json` from 2026-11-04 is partial.** It has `"status": "PARTIAL: ..."`; `answers.fact_coverage` and
  `answers.valid_citations` are `null`, `answers.completed` = 32 of 60, and `latency_ms` has only `total` (the
  Pinecone free-plan egress limit stopped the answer phase). The /eval page shows "-" for the null values.
  `run_eval.py` now writes the retrieval / permission part first and overwrites the file when the answers are done.
- **Model choice (2026-11-04).** `POST /ask` body takes an optional `"model": "gemini" | "llama"`
  (default `llama`, changed 2026-11-04; anything else is 422). `llama` = local Ollama `llama3.1:8b`; it cites chunk
  numbers that the code turns into `[n]` markers. When Gemini fails (free quota used up, overload, network, or no
  reply within 20 s) after 2 tries, the answer comes from `llama3.1:8b` instead;
  the `llm` stage then has `model: "llama3.1:8b"` and `fallback: "<error>"`, and the chat trace row says so.
  `eval/run_eval.py [llama|gemini]` (default llama) picks the answering model; `latest.json` `answers` records `llm_choice`,
  `models_used` and `judge`.
