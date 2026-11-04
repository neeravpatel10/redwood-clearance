# PRD: Redwood Clearance, a permission-aware enterprise knowledge assistant

| | |
|---|---|
| Version | 1.0 (v1 scope agreed on 2026-11-04) |
| Owner | Project author |
| Status | Approved, in development |

## 1. Problem
Employees at Redwood Inference need answers that live across 9 internal systems. A plain RAG chatbot over all of it
would leak confidential material (customer emails, CRM deals, finance, HR) to people who must not see it, and would
confidently answer from stale or conflicting documents. See `00_discovery_brief.md`.

## 2. Goal
A web app where an employee signs in and asks a question in plain English, and gets an answer that is
**grounded** (only from retrieved chunks), **cited** (every claim links to its source), **limited to what that
person may see** (permission filter before search), **flagged** when a source is confidential, and **honest**
("I don't know" when the data does not contain the answer).

Secondary goal: the app is also a **teaching tool**. Its trace, dataset, eval and architecture pages make every step
of the pipeline visible, so it can be explained step by step.

## 3. Personas (5 demo users)
| Key | Role | Sees |
|---|---|---|
| `engineer` | Engineer | Public, all internal, engineering confidential |
| `support` | Support agent | Public, all internal, support + customer-success confidential |
| `ae` | Account executive | Public, all internal, sales confidential **for their own accounts only** |
| `vp` | Sales VP (admin) | Public, all internal, sales + customer-success confidential for all accounts, finance + leadership restricted |
| `contractor` | Contractor | Public and engineering internal only |

Display names are real employee names from the dataset. Exact rules: `02_FRD.md` FR-20 to FR-26.

## 4. Scope (v1)
1. Sign in with username + password; one-click **demo links** per persona (demo mode only).
2. Ask a question; get a cited answer, a confidential banner, or a refusal.
3. **Live trace** of every stage (permission filter, dense search, BM25 search, RRF, rerank, answer) with real numbers.
4. **Dataset explorer**: sources, slice, labels, sample documents with their labels.
5. **Eval dashboard**: retrieval metrics, answer metrics, and the permission **leak matrix**.
6. **Architecture page**: diagrams and a map of which function does what.
7. **Admin**: the VP can reassign a customer account from one user to another; access changes on the next question.

## 5. Non-goals (v1)
Real SSO or user management; document upload or live connectors; cloud deployment; multi-turn chat
memory; editing documents; mobile app.

## 6. Success metrics
| Metric | Target |
|---|---|
| Permission leaks (chunks sent to the model that the user may not see), 5 users x 500 questions | **0** |
| Retrieval: gold document in top 10 (answerable questions, as the VP) | reported per question type; no fixed bar (benchmark is hard; paper's best agentic system scored 33) |
| Info-not-found questions answered with "I don't know" | at least 80% |
| Cited chunk ids that were not in the context | 0 (dropped in code) |
| Time to answer (p50, demo laptop) | under 10 s |

## 7. Constraints and decisions
- Dataset: EnterpriseRAG-Bench (MIT), a 5,000-document slice with all 500 questions.
- Stack: Ollama `nomic-embed-text`, Pinecone (documents API, dense +
  BM25 sparse fields), RRF, fastembed MiniLM cross-encoder reranker, Ollama `llama3.1:8b` (default) or Gemini `gemini-flash-lite-latest`.
- Backend FastAPI; frontend Next.js 16 + Tailwind 4. Local run; public GitHub repo; no secrets in the repo.
- Policy lives in code, not in the prompt: filters, the confidential banner, citation checks, the no-answer gate.

## 8. Release
Public GitHub repo .
