# UI spec (Next.js 16 App Router, TypeScript, Tailwind 4, `http://localhost:3000`)

API base from `NEXT_PUBLIC_API_URL` (default `http://localhost:8000`). Client components where state is needed.
Token in memory + `sessionStorage` (never `localStorage`, never the password). Mermaid diagrams via the `mermaid`
npm package (client-side render). No other UI kit required; small hand-written components with Tailwind.

## Look
Clean product UI, light theme by default with a dark mode via `prefers-color-scheme`. Accent: redwood
`#B4432F`. Access-level badge colours: public green, internal slate, confidential amber, restricted red. Font: the
Next.js default (Geist) is fine. Desktop first, but no horizontal scroll at 390 px.

## Layout
Top bar: product name "Redwood Clearance", nav (Chat, Traces, Dataset, Eval, Architecture, Admin only for admin),
signed-in user chip (display name, role, clearance) with Sign out.

## Pages
**`/login`**: username + password form, error message on 401. Below it, in demo mode, "Demo links": five buttons
(Engineer, Support agent, Account executive, Sales VP, Contractor) linking to `/demo/<key>`.

**`/demo/[key]`**: calls `POST /auth/demo/{key}`, stores the token, redirects to `/chat`. Shows an error if demo mode
is off.

**`/chat`** (the main demo page): two columns on desktop, stacked on mobile.
- Left: question box + 4 example question chips (one answerable as the current user, one conflicting-info, one
  info-not-found, one account-scoped). Below: the answer card:
  - the confidential **warning banner** (amber) when present;
  - answer text with inline `[1]`, `[2]` markers;
  - numbered **source cards**: title, source icon/label (slack, gmail, ...), access-level badge, department,
    account, date, snippet; click to expand the snippet;
  - refusal state: grey card "I don't know based on the documents you can access."
- Right: **Live trace** panel: one row per stage (filter, dense, sparse, rrf, rerank, gate, llm, checks) that
  appears and ticks as SSE events arrive, each with ms and its key numbers; expandable to show the filter JSON and
  the top ids with scores. A "Open full trace" link to `/traces/[id]`.
- Uses `fetch` + `ReadableStream` to read the SSE stream (EventSource cannot POST with headers).

**`/traces`**: table of recent traces (time, user, question, total ms, answered/refused); click opens
**`/traces/[id]`**: all stages in a vertical timeline with full data.

**`/dataset`**: stat cards (documents, chunks, questions, accounts); bar chart (plain divs, no chart library needed)
of documents per source; table department x access level (chunk counts); question types table; "Sample documents"
with a source dropdown (results are permission-filtered for the current user).

**`/eval`**: retrieval cards (hit@1/5/10, MRR, recall@10) with before/after rerank; per-type table; the **leak matrix**
(users x questions with leaks, answered, refused, matches expected), total leaks shown big (green when 0); answer
metrics; latency per stage.

**`/architecture`**: the three Mermaid diagrams from `docs/03_architecture.md` (system, request flow, permission
model) and the function-map table, each row naming its file.

**`/admin`** (vp only; others redirected to /chat): table of accounts and owners, a "Reassign" control (select
account, select user, Save), and "Reset to defaults".

## States
Loading skeletons for stats/eval; clear error toasts for 401 (redirect to /login), 403, network errors.

## Deviations (frontend build, 2026-11-04)
- **Tailwind plugin:** `create-next-app@16.4.5` wires Tailwind through `@tailwindcss/turbopack` 4.3.4 (a Turbopack
  CSS loader in `next.config.ts`), not `@tailwindcss/postcss`. Kept the scaffold's integration; same Tailwind 4.3.4.
- **Cache Components off:** the scaffold enables `cacheComponents` + `partialPrefetching`. Every page here is
  client-rendered behind a token in `sessionStorage`, so there is nothing to cache on the server, and the dev-only
  "instant navigation" check flagged every page. Set `cacheComponents: false` in `next.config.ts`.
- **Mermaid version:** `mermaid` 11.17.2 (stable v11 render API, 2026-08-25), not the newer 12.x line.
- **Error "toasts":** errors (403, 404, network) show as an inline red alert at the top of the page section, not a
  floating toast. 401 clears the token and redirects to /login, as specified.
- **File paths:** the app uses the `src/` directory: the chat page is `frontend/src/app/chat/page.tsx`, and
  `useAskStream` lives in `frontend/src/lib/askStream.ts` (not inside the page as `03_architecture.md` section 4 says).
- **Trace rows:** rows appear as their events arrive (no pre-drawn pending rows), with a "waiting for the next stage"
  placeholder while streaming. Any stage name the backend sends is shown (including `auth` and `done` from FR-50).
- **Example chips:** placeholder questions in `frontend/src/lib/exampleQuestions.ts` (one constant, per persona key);
  the backend developer replaces them with real ones from `golden.jsonl`.
- **Mock mode:** `NEXT_PUBLIC_MOCK=1` serves fixtures from `frontend/src/lib/mock.ts` (not in the spec; dev only,
  default off).

### What the frontend assumes from the backend (not fully pinned by `05_api_spec.md`)
- `GET /traces/{id}` returns `{trace_id, user, question, time, total_ms, not_found, stages: [<stage event>...],
  answer: <answer event> | null}`, where each stage is the same object as in the SSE `stage` frame.
- The `answer` text contains inline `[n]` markers matching `sources[].n`; on a refusal, `not_found` is true.
- Stage `data` keys used for the one-line summaries: `filter`/`user` (filter), `count` + `top: [{chunk_id, score}]`
  (dense, sparse, rrf, rerank), `best`/`threshold`/`passed` (gate), `model`/`prompt_chars` (llm),
  `dropped_citations`/`policy_violations` (checks). Unknown keys are still shown in the expanded JSON.
- Admin `owner` and `to_user` are persona keys (`engineer`, `support`, `ae`, `vp`, `contractor`).
- `GET /dataset/stats.by_source` counts documents (shown as "Documents per source").
- `GET /eval` returns 404 until `eval/run_eval.py` has run (the page then says how to run it).
- CORS allows `http://localhost:3000` with the `Authorization` and `Content-Type` headers, and `/ask` streams
  without buffering (`text/event-stream`; `\r\n` or `\n` line endings both work).
