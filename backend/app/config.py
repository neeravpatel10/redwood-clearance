"""
Settings for the backend and the eval, in one place.
====================================================
Reads secrets from the project's `.env` (never hard-coded) and defines model names, sizes and thresholds.
Paths are built from this file's location, so the backend works whether you start it from `backend/`
(`uvicorn app.main:app`) or import it from the project folder (pytest, eval/run_eval.py).

EXAMPLE:
    from app import config
    config.REPO_ROOT                 -> D:/redwood-clearance
    config.LLM_MODEL                 -> "gemini-flash-lite-latest"
    config.NO_ANSWER_THRESHOLD       -> -1.5   (chosen from the eval data, see below)
"""
import os
from pathlib import Path

from dotenv import load_dotenv

APP_DIR = Path(__file__).resolve().parent          # backend/app
BACKEND_DIR = APP_DIR.parent                        # backend
REPO_ROOT = BACKEND_DIR.parent                      # the project folder
# ⚠️ load_dotenv() without a path searches upwards from the CALLER's folder; give it the exact file instead
load_dotenv(REPO_ROOT / ".env")

# ----- secrets and switches (.env) -----
PINECONE_API_KEY = os.environ.get("PINECONE_API_KEY", "")
GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY", "")
AUTH_SECRET = os.environ.get("AUTH_SECRET", "")
DEMO_MODE = os.environ.get("DEMO_MODE", "false").lower() == "true"

# ----- files -----
USERS_FILE = APP_DIR / "users.json"
CHUNKS_FILE = REPO_ROOT / "data/processed/chunks.parquet"
DOCS_FILE = REPO_ROOT / "data/slice/docs_labeled.parquet"
GOLDEN_FILE = REPO_ROOT / "data/processed/golden.jsonl"
BM25_FILE = REPO_ROOT / "data/processed/bm25_encoder.json"
TRACES_FILE = BACKEND_DIR / "traces/traces.jsonl"
EVAL_FILE = REPO_ROOT / "eval/results/latest.json"

# ----- auth -----
TOKEN_HOURS = 8
FRONTEND_ORIGIN = "http://localhost:3000"

# ----- retrieval -----
INDEX_NAME = "redwood"
NAMESPACE = "chunks"
EMBED_MODEL = "nomic-embed-text"
RERANK_MODEL = "Xenova/ms-marco-MiniLM-L-6-v2"
SEARCH_TOP_K = 30          # dense and sparse each return 30 chunks
RRF_K = 60                 # the usual RRF constant: 1 / (60 + rank)
SHORTLIST_SIZE = 30        # chunks kept after RRF, sent to the reranker
CONTEXT_SIZE = 6           # chunks kept after the rerank, sent to the LLM
# Pinecone returns only the permission labels; text, title, source, doc_id and timestamp are read from
# chunks.parquet (same values that were upserted). A 30-chunk search drops from ~40 KB to ~2 KB of egress.
SEARCH_FIELDS = ["access_level", "department", "account"]
LOCAL_FIELDS = ["text", "source", "doc_id", "title", "timestamp"]

# ----- answer -----
LLM_MODEL = "gemini-flash-lite-latest"
LOCAL_LLM_MODEL = "llama3.1:8b"   # Ollama, local GPU: used when chosen, or when Gemini fails (e.g. free quota used up)
LLM_CHOICES = ["gemini", "llama"]
REFUSAL = "I don't know based on the documents you can access."
SNIPPET_CHARS = 300

# No-answer gate (FR-34): if the best rerank score (MiniLM cross-encoder logit) is below this, refuse without
# calling the LLM. Chosen from the data by eval/run_eval.py (2026-11-04): of the thresholds -8..+4 (step 0.5), -1.5
# makes the gate's answer/refuse outcome agree with golden "expected" on the most (question, user) pairs
# (1,975 of 2,500) while vp still gets 91.9% of answerable questions through. The 20 info_not_found questions
# cannot be refused by the gate (their best scores, median 2.6, overlap the answerable ones, median 3.3): the LLM's
# not_found handles them. Details: eval/results/latest.json "threshold_choice", STATUS.md.
NO_ANSWER_THRESHOLD = -1.5
