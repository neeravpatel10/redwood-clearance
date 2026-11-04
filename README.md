# Redwood Clearance

A permission-aware company knowledge assistant. Five employees ask the same question about the same company
documents, and each gets an answer built only from the documents they are allowed to see.

- **Permission filter inside the search.** The engineer, support agent, account executive, sales VP and contractor
  each get their own Pinecone filter, applied inside both the dense search and the BM25 search. Filtering the
  results afterwards is not used.
- **Second check before the LLM.** The permission rule runs again on the chunks just before they are sent to the
  LLM. Then the citations are checked and a banner is added when the answer contains confidential information.
- **Live trace.** Every stage is streamed to the browser as it happens: filter, dense, sparse, RRF, rerank, gate,
  LLM, checks.
- **Eval.** The eval runs every one of the 500 benchmark questions as all 5 users and counts leaks. The target is 0.

## Stack

| Part | Tool |
|---|---|
| Embeddings | Ollama `nomic-embed-text` (local) |
| Vector DB | Pinecone, index `redwood` (dense and BM25 sparse) |
| Rerank | fastembed MiniLM cross-encoder |
| LLM | Ollama `llama3.1:8b` (local, default), or Gemini `gemini-flash-lite-latest` (chosen in the chat) |
| Backend | FastAPI (JWT login, server-sent events) |
| Frontend | Next.js |

How it fits together, which function does what, and the permission rule: [`docs/03_architecture.md`](docs/03_architecture.md)
(also shown on the app's `/architecture` page). The full specs are in [`docs/`](docs/), PRD to test plan.

## Dataset

[EnterpriseRAG-Bench](https://huggingface.co/datasets/onyx-dot-app/EnterpriseRAG-Bench) by Onyx and UC Berkeley,
MIT license ([paper](https://arxiv.org/abs/2605.05253)). It is the made-up internal data of a company called
"Redwood Inference": 511,962 Slack, Gmail, Jira, Linear, Confluence, Google Drive, HubSpot, GitHub and Fireflies
documents, plus 500 questions with their gold documents and answers. All of it is synthetic.

The pipeline builds the data used here:

- **Slice:** 5,000 documents. They are the 722 gold documents, 2,921 BM25 hard negatives (look-alike documents
  that are not the answer) and 1,357 random documents.
- **Labels:** each document gets a department, an access level (public, internal, confidential or restricted) and
  a customer account.
- **Chunks:** the documents are split into 29,510 chunks.

## Setup from zero

You need:
- Python 3.12
- Node 22
- [Ollama](https://ollama.com)
- a free [Pinecone](https://www.pinecone.io) key
- a [Gemini](https://aistudio.google.com) key (optional: only for the Gemini choice in the chat; the default model is local)

### 1. Python and keys

```bash
python -m venv .venv
.venv\Scripts\activate             # macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
pip install --no-deps pinecone-text==0.11.0
ollama pull nomic-embed-text
ollama pull llama3.1:8b            # local judge for the eval
copy .env.example .env             # macOS/Linux: cp .env.example .env
```

Fill in `PINECONE_API_KEY`, `GEMINI_API_KEY` and a long random `AUTH_SECRET` in `.env`. Never commit `.env`.

### 2. Build the data and the index

Run these once, from the project folder:

```bash
python pipeline/00_download.py     # 1.4 GB into data/raw/
python pipeline/01_slice.py        # 5,000 docs (BM25 hard negatives), ~2 min
python pipeline/02_label.py        # department, access level, account
python pipeline/03_chunk.py        # 29,510 chunks
python pipeline/04_index.py        # embeds with Ollama + upserts to Pinecone "redwood" (~7 min on a GPU)
python pipeline/05_golden.py       # expected answer/refuse per user per question
python pipeline/check_pipeline.py  # every check should say PASS
```

### 3. Run it

```bash
# terminal 1: backend on http://localhost:8000
cd backend
python -m uvicorn app.main:app --port 8000

# terminal 2: frontend on http://localhost:3000
cd frontend
npm install
npm run dev
```

Open http://localhost:3000. With `DEMO_MODE=true`, the login page has one-click demo links for the five personas.
The password for all of them is `DEMO_PASSWORD` from `.env`.

| Persona | Username | Sees |
|---|---|---|
| Engineer | `irene.choi` | everything public and internal, plus confidential engineering |
| Support agent | `sergio.alvarez` | everything public and internal, plus confidential support and customer success not tied to a customer account |
| Account executive | `ben.carter` | everything public and internal, plus confidential sales and customer success; customer-account documents only for their 5 accounts |
| Sales VP (admin) | `kimberly.park` | everything public and internal, plus confidential and restricted sales, customer success, leadership and finance, for all accounts; can reassign accounts on `/admin` |
| Contractor | `evan.brooks` | public + internal engineering only |

### 4. Test and evaluate

```bash
pytest backend/tests                  # unit tests
pytest backend/tests -m integration   # needs the backend's Pinecone index
python eval/run_eval.py               # needs Ollama llama3.1:8b (the judge); writes eval/results/latest.json
```

The `/eval` page shows `latest.json`: retrieval quality, the leak matrix and answer quality.

⚠️ Pinecone's free plan has a monthly read limit. A full eval run makes about 5,000 searches, so don't run it in a
loop.
