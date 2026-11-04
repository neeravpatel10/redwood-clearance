# Architecture

## 1. System overview

Colours: blue = frontend, grey = backend code, red = permission checks, amber cylinders = data stores (Pinecone, parquet, jsonl), violet hexagons = models, green = offline pipeline.

```mermaid
flowchart TD
  subgraph OFFLINE["Offline pipeline: run once, before class"]
    RAW[("data/raw: EnterpriseRAG-Bench, 511,962 docs, 500 questions")]
    SLICE["01_slice.py: 722 gold + 2,921 BM25 hard negatives + 1,357 fill = 5,000 docs"]
    LABEL["02_label.py: department, access_level, account"]
    CHUNK["03_chunk.py: 29,510 chunks with a header line"]
    CHUNKS[("chunks.parquet: text, title, source, labels")]
    EMB{{"Ollama nomic-embed-text: 768-dim dense vectors"}}
    BM25{{"pinecone-text BM25Encoder: sparse vectors"}}
    INDEX["04_index.py: upsert dense + sparse + labels"]
    GOLD["05_golden.py: answer or refuse, per user"]
    GOLDF[("golden.jsonl")]
    RAW --> SLICE --> LABEL --> CHUNK --> CHUNKS
    CHUNKS --> EMB --> INDEX
    CHUNKS --> BM25 --> INDEX
    CHUNKS --> GOLD --> GOLDF
  end
  PC[("Pinecone index redwood: 29,510 records")]
  INDEX --> PC
  subgraph FRONTEND["Next.js frontend, port 3000"]
    LOGIN["/login and demo links"] --> CHAT["/chat: question, model choice, live trace, answer"]
    CHAT --> PAGES["/traces, /dataset, /eval, /architecture, /admin"]
  end
  subgraph BACKEND["FastAPI backend, port 8000"]
    AUTH["auth.py: JWT login"] --> POL["policy.py: pinecone_filter(user)"]
    POL --> RET["retrieve.py: dense + sparse search, RRF"]
    RET --> RR{{"fastembed MiniLM-L-6 cross-encoder: rerank, keep 6"}}
    RR --> ANS["answer.py: gate, second check, citations, banner"]
    ANS <--> LLM{{"Ollama llama3.1:8b (default), or Gemini flash-lite"}}
    ANS --> TR[("traces.jsonl")]
  end
  CHAT <-->|"POST /ask with Bearer token, SSE stage events stream back"| AUTH
  PC -->|"ids, scores, labels"| RET
  CHUNKS -->|"text by chunk id"| RET
  GOLDF --> EVAL["eval/run_eval.py: judge llama3.1:8b"]
  EVAL --> RES[("eval/results/latest.json")]

  classDef ui fill:#DBEAFE,stroke:#2563EB,stroke-width:2px,color:#1E3A8A
  classDef code fill:#F1F5F9,stroke:#475569,stroke-width:1px,color:#0F172A
  classDef perm fill:#FEE2E2,stroke:#DC2626,stroke-width:2px,color:#7F1D1D
  classDef db fill:#FEF3C7,stroke:#D97706,stroke-width:2px,color:#78350F
  classDef model fill:#EDE9FE,stroke:#7C3AED,stroke-width:2px,color:#4C1D95
  classDef offline fill:#DCFCE7,stroke:#16A34A,stroke-width:1px,color:#14532D
  classDef out fill:#E0F2FE,stroke:#0284C7,stroke-width:1px,color:#0C4A6E
  classDef no fill:#E5E7EB,stroke:#6B7280,stroke-width:1px,color:#111827
  class RAW,CHUNKS,GOLDF,PC,TR,RES db
  class EMB,BM25,RR,LLM model
  class SLICE,LABEL,CHUNK,INDEX,GOLD offline
  class LOGIN,CHAT,PAGES ui
  class AUTH,RET,ANS,EVAL code
  class POL perm
  style OFFLINE fill:#F0FDF4,stroke:#16A34A,color:#14532D
  style FRONTEND fill:#EFF6FF,stroke:#2563EB,color:#1E3A8A
  style BACKEND fill:#F8FAFC,stroke:#475569,color:#0F172A
```

## 2. Request data flow (one question)

```mermaid
flowchart TD
  Q["question + JWT + model choice"] --> U["auth.current_user: decode token, load account assignments"]
  U --> F["policy.pinecone_filter(user): built BEFORE any search"]
  F --> E{{"Ollama nomic-embed-text: embed the question"}}
  E --> D["dense search: top 30, with the filter"]
  F --> B{{"BM25Encoder: encode the question"}}
  B --> S["sparse search: top 30, same filter"]
  PC[("Pinecone redwood: ids, scores, labels")] --> D
  PC --> S
  CP[("chunks.parquet: text by chunk id")] --> D
  CP --> S
  D --> M["RRF k=60: shortlist of 30"]
  S --> M
  M --> R{{"MiniLM-L-6 cross-encoder: rerank, keep top 6"}}
  R --> G{"best rerank score at least -1.5?"}
  G -->|"no"| NO["refusal: I don't know based on the documents you can access"]
  G -->|"yes"| C["second check: policy.allowed on every chunk"]
  C --> L{{"Ollama llama3.1:8b by default, or Gemini if chosen (falls back to llama)"}}
  L --> V["drop citations not in context, add confidential banner"]
  V --> A["answer + sources + warning"]
  NO --> A
  A --> T[("traces.jsonl")]

  classDef ui fill:#DBEAFE,stroke:#2563EB,stroke-width:2px,color:#1E3A8A
  classDef code fill:#F1F5F9,stroke:#475569,stroke-width:1px,color:#0F172A
  classDef perm fill:#FEE2E2,stroke:#DC2626,stroke-width:2px,color:#7F1D1D
  classDef db fill:#FEF3C7,stroke:#D97706,stroke-width:2px,color:#78350F
  classDef model fill:#EDE9FE,stroke:#7C3AED,stroke-width:2px,color:#4C1D95
  classDef offline fill:#DCFCE7,stroke:#16A34A,stroke-width:1px,color:#14532D
  classDef out fill:#E0F2FE,stroke:#0284C7,stroke-width:1px,color:#0C4A6E
  classDef no fill:#E5E7EB,stroke:#6B7280,stroke-width:1px,color:#111827
  class Q,A ui
  class U,D,S,M,V code
  class F,C perm
  class E,B,R,L model
  class PC,CP,T db
  class G perm
  class NO no
```

Every arrow above is one trace stage; the frontend shows them live (server-sent events).

## 3. Permission model

```mermaid
flowchart TD
  CH[("chunk labels: access_level, department, account")] --> PUB{"access_level is public?"}
  PUB -->|"yes"| YES["visible"]
  PUB -->|"no"| CON{"user is contractor?"}
  CON -->|"yes"| CE{"internal and department in user's departments (engineering)?"}
  CE -->|"yes"| YES
  CE -->|"no"| NOPE["hidden"]
  CON -->|"no"| P{"access_level"}
  P -->|"internal"| YES
  P -->|"confidential"| CD{"department in user's departments?"}
  CD -->|"no"| NOPE
  CD -->|"yes"| CA{"no account, or user has all accounts, or account is the user's?"}
  CA -->|"yes"| YES
  CA -->|"no"| NOPE
  P -->|"restricted"| RS{"user clearance restricted and department in user's departments?"}
  RS -->|"yes"| YES
  RS -->|"no"| NOPE
  classDef db fill:#FEF3C7,stroke:#D97706,stroke-width:2px,color:#78350F
  classDef ask fill:#FFF7ED,stroke:#EA580C,stroke-width:1px,color:#7C2D12
  classDef yes fill:#DCFCE7,stroke:#16A34A,stroke-width:2px,color:#14532D
  classDef hide fill:#FEE2E2,stroke:#DC2626,stroke-width:2px,color:#7F1D1D
  class CH db
  class PUB,CON,CE,P,CD,CA,RS ask
  class YES yes
  class NOPE hide
```

## 4. Function map (what lives where)

| File | Function | Does |
|---|---|---|
| `pipeline/01_slice.py` | `bm25_scores` | Okapi BM25 over the full corpus to find hard negatives |
| `pipeline/02_label.py` | `label_slack`, `label_gmail`, `label_hubspot`, `label_fireflies`, `label_other`, `find_account` | the labelling rules |
| `pipeline/03_chunk.py` | `chunk_document` + one splitter per source | structure-aware chunks with a header line |
| `pipeline/04_index.py` | `embed_nomic`, `build_schema`, `upsert_chunks` | vectors + Pinecone index `redwood` |
| `pipeline/05_golden.py` | `expected_outcome` | answer / refuse per user per question |
| `backend/app/config.py` | settings | `.env`, model names, thresholds |
| `backend/app/auth.py` | `hash_password`, `verify_password`, `create_token`, `current_user` | login + JWT |
| `backend/app/policy.py` | `allowed`, `pinecone_filter`, `load_assignments`, `reassign` | the permission rule, one place |
| `backend/app/retrieve.py` | `embed_query`, `search_dense`, `search_sparse`, `rrf`, `rerank` | hybrid retrieval |
| `backend/app/answer.py` | `no_answer_gate`, `build_prompt`, `ask_gemini`, `ask_llama`, `ask_llm`, `check_citations`, `confidential_warning` | the answer step (local Llama by default, or Gemini with fallback) |
| `backend/app/pipeline.py` | `run_question` (generator of stage events) | glues the stages, emits trace events |
| `backend/app/trace.py` | `Trace.stage`, `Trace.save` | timings + numbers + `traces.jsonl` |
| `backend/app/main.py` | FastAPI routes | `/auth`, `/ask`, `/traces`, `/dataset`, `/eval`, `/admin`, `/health` |
| `eval/run_eval.py` | `retrieval_metrics`, `leak_matrix`, `answer_metrics` | `eval/results/latest.json` |
| `frontend/src/app/chat/page.tsx` | `ChatPage` | question, live trace, answer |
| `frontend/src/lib/askStream.ts` | `askStream`, `useAskStream` | reads the `/ask` SSE stream, one stage at a time |

## 5. Tech stack (pinned)

| Layer | Choice | Version |
|---|---|---|
| Embeddings | Ollama `nomic-embed-text` (768 dims, local GPU) | ollama 0.6.3 (Python client) |
| Vector DB | Pinecone serverless, documents API, index `redwood` | pinecone 10.1.0 |
| Sparse | pinecone-text `BM25Encoder` | 0.11.0 (`--no-deps`) |
| Reranker | fastembed `TextCrossEncoder`, `Xenova/ms-marco-MiniLM-L-6-v2` (ONNX, CPU) | fastembed 0.9.1 |
| LLM | Ollama `llama3.1:8b` (default; also the eval judge), or Gemini `gemini-flash-lite-latest` (chosen per question; falls back to llama on error or after 20 s) | google-genai 2.32.0, ollama 0.6.3 |
| API | FastAPI + uvicorn | 0.162.0 / 0.54.0 |
| Auth | PyJWT HS256, PBKDF2 password hashes (stdlib) | PyJWT pinned in requirements |
| Frontend | Next.js App Router + React + Tailwind | 16.4.5 / 19.3.1 / 4.3.4 |
| Python / Node | | 3.12 / 22 |

## 6. Folder layout

```
redwood-clearance/
  README.md  PLAN.md  STATUS.md  CLAUDE.md  requirements.txt  .env.example  .gitignore
  docs/            00-07 specs (this file is 03)
  pipeline/        00_download.py ... 05_golden.py
  data/            raw/ slice/ processed/ (gitignored, rebuilt by the pipeline)
  backend/app/     main.py config.py auth.py policy.py retrieve.py answer.py pipeline.py trace.py users.json
  backend/tests/   pytest
  backend/state/   assignments.json (gitignored)
  backend/traces/  traces.jsonl (gitignored)
  eval/            run_eval.py  results/latest.json (committed: readers see real numbers)
  frontend/        Next.js app
  .claude/agents/  developer.md  tester.md
```
