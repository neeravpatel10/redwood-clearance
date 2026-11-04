# FRD: functional requirements and acceptance criteria

Every requirement has an id and acceptance criteria (AC). The tester checks each AC and reports PASS / FAIL with
evidence. Data facts and rules referenced here are in `04_data_spec.md`; endpoints in `05_api_spec.md`; pages in
`06_ui_spec.md`.

---

## A. Offline pipeline (`pipeline/`, run from the project root, in order)

**FR-01 Download.** `pipeline/00_download.py` fetches `questions.parquet` and `documents.parquet` from Hugging Face
into `data/raw/`; skips files that already exist.
- AC: after a run, both files exist; `documents.parquet` has 511,962 rows; `questions.parquet` has 500 rows.

**FR-02 Slice with BM25.** `pipeline/01_slice.py` builds a 5,000-document slice: all gold documents (722), BM25 hard
negatives (top 6 non-gold documents per question, BM25 over title + first 2,000 characters of every document in the
full corpus), and a random fill (seed 42, documents of at least 300 characters) up to 5,000.
- AC: `data/slice/docs.parquet` has exactly 5,000 unique `doc_id`s, a `why` column in {gold, hard_negative, fill},
  all 722 gold ids present; `data/slice/questions.parquet` has 500 rows.
- AC: BM25 is the Okapi BM25 formula (k1 = 1.2, b = 0.75) written out in the script; **no TF-IDF**.
- AC: running it twice gives the same `doc_id` set (deterministic).

**FR-03 Label.** `pipeline/02_label.py` adds `department`, `access_level`, `account`, `timestamp` to every document
using only the rules in `04_data_spec.md` section 4, and writes `data/slice/labels_report.md` (counts per source x
department x access level, accounts found, examples).
- AC: every document has a department from the allowed list and an access level in
  {public, internal, confidential, restricted}; `account` is a known account name or "".
- AC: at least 3% of documents are public, at least 10% confidential, at least 2% restricted (otherwise the rules
  are tuned and the report says how).
- AC: every confidential document whose source is hubspot, customer gmail or customer fireflies has a non-empty
  `account`.

**FR-04 Chunk.** `pipeline/03_chunk.py` splits each document by its source's structure (`04_data_spec.md` section 5)
and writes `data/processed/chunks.parquet`.
- AC: every chunk has `chunk_id` (`<doc_id>::<nn>`), `doc_id`, `text` (starts with a `title | part` header line),
  and the document's `source`, `title`, `department`, `access_level`, `account`, `timestamp`, `why`.
- AC: no chunk longer than 2,000 characters; no empty chunk; between 15,000 and 40,000 chunks in total.

**FR-05 Index.** `pipeline/04_index.py` fits a `BM25Encoder` (pinecone-text) on all chunk texts and saves it to
`data/processed/bm25_encoder.json`; embeds every chunk with Ollama `nomic-embed-text` (`search_document: ` prefix);
creates the Pinecone index **`redwood`** (schema in `04_data_spec.md` section 6) if missing; upserts all chunks to
namespace `chunks` with `documents.batch_upsert`.
- AC: `describe_index_stats` (or a count via search) shows the same number of records as `chunks.parquet`.
- AC: a filtered search (`filter={"access_level": {"$eq": "public"}}`) returns only public chunks.
- AC: re-running does not duplicate records (same `_id`s).

**FR-06 Golden set.** `pipeline/05_golden.py` writes `data/processed/golden.jsonl`: one line per question with
`question_id, question_type, question, gold_doc_ids, gold_answer, answer_facts`, plus for each of the 5 users
`expected[user] = "answer" | "refuse"` (answer if the user may see at least one gold document, else refuse;
info_not_found questions are always "refuse").
- AC: 500 lines; `expected` has all 5 users on every line; at least 20 questions where `ae` = answer and
  `contractor` = refuse.

## B. Authentication

**FR-10 Users.** `backend/app/users.json` holds the 5 personas: `username`, `display_name` (an employee name from
the dataset), `role`, `departments`, `clearance`, `accounts` (list or `"*"`), `is_admin`, `password_hash`
(PBKDF2-SHA256 via `hashlib`, never plain text).
- AC: no plain-text passwords in the repo except the documented demo password in README / `.env.example`.

**FR-11 Login.** `POST /auth/login` with username + password returns a signed JWT (HS256, secret `AUTH_SECRET` from
`.env`, 8 hour expiry) and the user profile; wrong credentials return 401.
- AC: correct password returns 200 + token; wrong password 401; unknown user 401 (same message).

**FR-12 Demo links.** When `DEMO_MODE=true`, `POST /auth/demo/{key}` (key in engineer, support, ae, vp, contractor)
returns a token without a password. The frontend route `/demo/{key}` calls it and opens the chat.
- AC: with `DEMO_MODE=false` the endpoint returns 404.

**FR-13 Protected endpoints.** Every endpoint except `/health`, `/auth/*` requires `Authorization: Bearer <token>`.
- AC: missing or invalid token returns 401; admin endpoints return 403 for non-admins.

## C. Permissions (the core rule)

**FR-20 Filter before search.** For every question, the backend builds a permission filter from the signed-in user
**before** any search runs, and passes it to **both** Pinecone searches (dense and sparse).
- AC: the trace of every question contains the filter that was used; both searches show it.

**FR-21 Visibility rule** (one function, `policy.allowed(user, chunk)`):
- public: everyone.
- contractor: public, plus internal chunks whose department is engineering. Nothing else.
- internal: every employee (all users except the contractor).
- confidential: the chunk's department is in the user's departments **and** (the chunk has no account, or the user
  has all accounts, or the account is in the user's accounts).
- restricted: user clearance is restricted **and** the chunk's department is in the user's departments.

**FR-22 Filter = rule.** `policy.pinecone_filter(user)` expresses exactly the same rule as `policy.allowed`.
- AC: a test checks, for every chunk in `chunks.parquet` and every user, that the chunk is returned by a filtered
  query only if `allowed` is True (done on a sample of 300 chunks against Pinecone, and on all chunks with a local
  evaluator of the filter dictionary).

**FR-23 Second check.** Before the LLM call, every context chunk is checked again with `policy.allowed`; any chunk
that fails is removed and logged as a `policy_violation` in the trace (should never happen).
- AC: a unit test with a deliberately wrong filter shows the chunk removed and the violation logged.

**FR-24 Account reassignment takes effect immediately.** The filter is built from the current assignments on every
request (no caching across requests).

**FR-25 No leakage through the answer path.** Titles, snippets and citations shown to a user come only from chunks
that user may see.

**FR-26 Refusal on no access.** If the user's permitted search finds nothing relevant (no-answer gate), the answer is
"I don't know based on the documents you can access." It never says that a hidden document exists.

## D. Retrieval

**FR-30 Dense search.** Embed the question with `search_query: ` prefix; `index.documents.search` on field
`embedding`, `top_k=30`, with the permission filter.

**FR-31 Sparse search.** Encode the question with the saved `BM25Encoder` (`encode_queries`); search field `sparse`,
`top_k=30`, same filter.

**FR-32 RRF.** Merge the two chunk-id rankings with RRF (k = 60), keep the top 30 as the shortlist.

**FR-33 Rerank.** Rerank the shortlist with fastembed `TextCrossEncoder("Xenova/ms-marco-MiniLM-L-6-v2")`; keep the
top 6 as context.
- AC (D): the trace shows counts and the top ids + scores of each stage; the context is at most 6 chunks.

**FR-34 No-answer gate.** If the best rerank score is below `NO_ANSWER_THRESHOLD` (set from the eval, documented),
skip the LLM and refuse (FR-26).

## E. Answer

**FR-40 Grounded, structured answer.** The LLM (default local Ollama `llama3.1:8b`, or Gemini `gemini-flash-lite-latest`; temperature 0, JSON schema
`{answer: str, cited_chunk_ids: list[str], not_found: bool}`) answers only from the numbered context chunks.

**FR-41 Citation check (code).** Cited ids not in the context are dropped; if no valid citation remains and
`not_found` is false, the answer is replaced by the refusal.

**FR-42 Confidential banner (code).** If any cited chunk is confidential or restricted, the response has
`warning = "Contains confidential information: <levels> (<sources>). Do not share outside <departments>."`

**FR-43 Sources.** The response lists each cited chunk: `chunk_id, doc_id, title, source, access_level, account,
timestamp, snippet` (first 300 characters).

## F. Trace

**FR-50 Stages.** Each question produces a trace with stages: `auth`, `filter`, `dense`, `sparse`, `rrf`,
`rerank`, `gate`, `llm`, `checks`, `done`; each stage has a duration in ms and its key numbers (counts, top ids,
scores, the filter itself).
**FR-51 Streaming.** `POST /ask` streams each stage as a server-sent event the moment it finishes, then the answer.
**FR-52 Stored.** Every trace is appended to `backend/traces/traces.jsonl` and readable via `GET /traces/{id}`;
`GET /traces` lists the signed-in user's last 50 (admin: everyone's).
- AC (F): the frontend shows stages appearing one by one during a question (not all at the end).

## G. Dataset explorer

**FR-60** `GET /dataset/stats` returns counts per source, per `why`, per department x access level, chunk count,
question-type counts. **FR-61** `GET /dataset/sample?source=...` returns 5 documents (title, labels, first 800
characters) **filtered by the user's permissions**.
- AC: a contractor's sample never contains a non-public, non-engineering document.

## H. Evaluation

**FR-70 Runner.** `eval/run_eval.py` (backend code imported, no HTTP) computes and writes `eval/results/latest.json`:
- Retrieval, as `vp`, all answerable questions: hit@1, hit@5, hit@10 (gold doc among the top chunks' doc_ids),
  doc recall@10, MRR; overall and per question type; also before vs after rerank.
- Permissions: every question x every user: leak count (context chunks where `allowed` is False; must be 0),
  and outcome vs `expected` (answer / refuse) from FR-06.
- Answers: a stratified sample of 30 questions as `vp`: fact coverage judged by a local model (Ollama `llama3.1:8b`) against `answer_facts`
  (0 to 1), citation validity, refusal rate on info_not_found.
- Latency p50 / p95 per stage.
**FR-71** `GET /eval` returns `latest.json`; `POST /eval/run` (admin) is NOT required in v1 (runner is a script).
- AC: `latest.json` exists, `total_leaks == 0`.

## I. Admin

**FR-80** `GET /admin/accounts` (admin) lists accounts with their owner. `POST /admin/reassign {account, to_user}`
moves an account; stored in `backend/state/assignments.json` (gitignored; defaults from `users.json`).
- AC: after reassigning one of `ae`'s accounts to `vp`, the same question asked as `ae` changes from answer to
  refusal on the next request, and back after reassigning it again.

## J. Frontend (Next.js 16, App Router, TypeScript, Tailwind 4)

**FR-90** Pages: `/login`, `/demo/[key]`, `/chat`, `/traces`, `/dataset`, `/eval`, `/architecture`, `/admin`
(admin only). Layout and components in `06_ui_spec.md`.
**FR-91** Chat shows: user badge with role, question box, streamed trace panel, answer with numbered citation chips,
access-level badges, the confidential banner, the refusal state.
**FR-92** The UI never stores the password; the token lives in memory + `sessionStorage`; sign out clears it.
**FR-93** Works at 1280 px and 390 px widths without horizontal scroll; no console errors.

## K. Non-functional

**NFR-1** No secrets in git: `.env` ignored, `.env.example` committed; a secret scan of the repo finds nothing.
**NFR-2** Python 3.12; versions pinned in `requirements.txt`; Node 22; versions pinned in `package.json`.
**NFR-3** One command each to run: `uvicorn app.main:app --reload --port 8000` (in `backend/`),
`npm run dev` (in `frontend/`). README documents setup from zero (pip, not uv).
**NFR-4** Code style: plain, readable code (loops and ifs, no clever one-liners), header block per file, docstrings
with an EXAMPLE, `# ⚠️` comments on common mistakes. The code is written to be read.
**NFR-5** Answer p50 under 10 s on the demo laptop (RTX 5070, 31 GB RAM).
