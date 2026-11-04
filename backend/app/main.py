"""
The FastAPI app: every route in docs/05_api_spec.md.
====================================================
Run (from the backend/ folder):   uvicorn app.main:app --reload --port 8000
Then open http://localhost:8000/docs for the interactive API, or the Next.js frontend on http://localhost:3000.

    GET  /health                      no token
    POST /auth/login, /auth/demo/{key}, GET /auth/demo    no token
    GET  /me                          the signed-in user (current account assignments applied)
    POST /ask                         server-sent events: one "stage" event per pipeline stage, then "answer", "done"
    GET  /traces, /traces/{id}        the user's traces (admin: everyone's)
    GET  /dataset/stats, /dataset/sample?source=slack     (samples are permission-filtered)
    GET  /eval                        eval/results/latest.json
    GET  /admin/accounts, POST /admin/reassign, POST /admin/reset          (admin only)

Heavy objects (Pinecone, BM25 encoder, reranker, Gemini client, the dataset tables) are loaded ONCE at startup.

EXAMPLE:
    curl -X POST localhost:8000/auth/demo/ae                      -> {"token": "eyJ...", "user": {...}}
    curl -N -X POST localhost:8000/ask -H "Authorization: Bearer eyJ..." -H "Content-Type: application/json" \\
         -d '{"question": "What did Satellite Grove ask for?"}'
    event: stage
    data: {"trace_id": "t_20261104_153012_ab12", "stage": "auth", "ms": 0, "data": {...}}
    ...
"""
import json
from typing import Literal
from contextlib import asynccontextmanager

import pandas as pd
from fastapi import Depends, FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from app import config, policy, retrieve
from app.answer import gemini
from app.auth import admin_user, create_token, current_user, find_user, load_users, profile, verify_password
from app.pipeline import run_question
from app.trace import load_traces

tables = {}          # "docs", "chunks", "stats": loaded once at startup


def load_tables():
    """The labelled documents (for /dataset/sample) and the dataset statistics (for /dataset/stats)."""
    docs = pd.read_parquet(config.DOCS_FILE)
    chunks = pd.read_parquet(config.CHUNKS_FILE, columns=["chunk_id", "department", "access_level"])
    golden = [json.loads(line) for line in config.GOLDEN_FILE.read_text(encoding="utf-8").splitlines() if line]

    by_department_level = []
    counts = chunks.groupby(["department", "access_level"]).size()
    for (department, level), count in counts.items():
        by_department_level.append({"department": department, "access_level": level, "chunks": int(count)})

    questions_by_type = {}
    for row in golden:
        questions_by_type[row["question_type"]] = questions_by_type.get(row["question_type"], 0) + 1

    tables["stats"] = {
        "documents": len(docs),
        "chunks": len(chunks),
        "by_source": {source: int(n) for source, n in docs.source_type.value_counts().items()},
        "by_why": {why: int(n) for why, n in docs.why.value_counts().items()},
        "by_level": {level: int(n) for level, n in chunks.access_level.value_counts().items()},
        "by_department_level": by_department_level,
        "questions_by_type": questions_by_type,
        "accounts": int(docs.loc[docs.account != "", "account"].nunique()),
    }
    # a fixed shuffle, so /dataset/sample shows a mix (not the first 5 rows) and the same mix every time
    tables["docs"] = docs.sample(frac=1, random_state=42)


@asynccontextmanager
async def lifespan(app):
    load_tables()
    retrieve.load()
    if config.GEMINI_API_KEY:      # Gemini is optional: without a key, a Gemini choice falls back to llama3.1:8b
        gemini()
    yield


app = FastAPI(title="Redwood Clearance API", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=[config.FRONTEND_ORIGIN],
    allow_methods=["GET", "POST"],
    allow_headers=["Authorization", "Content-Type"],
)


# ---------------------------------------------------------------- health + auth

@app.get("/health")
def health():
    return {"status": "ok", "index": config.INDEX_NAME, "chunks": tables["stats"]["chunks"]}


class LoginBody(BaseModel):
    username: str
    password: str


@app.post("/auth/login")
def login(body: LoginBody):
    user = find_user(username=body.username)
    # ⚠️ the same message for "no such user" and "wrong password": never tell an attacker which one it was
    if user is None or not verify_password(body.password, user["password_hash"]):
        raise HTTPException(status_code=401, detail="Invalid username or password")
    return {"token": create_token(user["key"]), "user": profile(user)}


@app.get("/auth/demo")
def demo_personas():
    if not config.DEMO_MODE:
        return []
    personas = []
    for user in load_users():
        personas.append({"key": user["key"], "display_name": user["display_name"], "role": user["role"]})
    return personas


@app.post("/auth/demo/{key}")
def demo_login(key: str):
    # ⚠️ demo links log in WITHOUT a password: they must not exist unless DEMO_MODE=true
    user = find_user(key=key)
    if not config.DEMO_MODE or user is None:
        raise HTTPException(status_code=404, detail="Not found")
    return {"token": create_token(user["key"]), "user": profile(user)}


@app.get("/me")
def me(user=Depends(current_user)):
    return user


# ---------------------------------------------------------------- ask (server-sent events)

class AskBody(BaseModel):
    question: str
    model: Literal["gemini", "llama"] = "llama"     # anything else is rejected with 422


def sse(event, data):
    """One server-sent event frame. EXAMPLE: sse("done", {}) -> 'event: done\\ndata: {}\\n\\n'"""
    return f"event: {event}\ndata: {json.dumps(data)}\n\n"


@app.post("/ask")
def ask(body: AskBody, user=Depends(current_user)):
    question = body.question.strip()
    if question == "":
        raise HTTPException(status_code=400, detail="Empty question")

    def events():
        # a plain (sync) generator: Starlette runs it in a worker thread and sends every yielded frame at once
        try:
            for kind, data in run_question(question, user, model=body.model):
                yield sse(kind, data)
        except Exception as error:
            yield sse("error", {"message": f"{type(error).__name__}: {error}"})
        yield sse("done", {})

    # ⚠️ no-cache + X-Accel-Buffering: no, so no proxy holds the stream back until the end
    headers = {"Cache-Control": "no-cache", "X-Accel-Buffering": "no"}
    return StreamingResponse(events(), media_type="text/event-stream", headers=headers)


# ---------------------------------------------------------------- traces

@app.get("/traces")
def list_traces(user=Depends(current_user)):
    summaries = []
    for trace in reversed(load_traces()):
        if user["is_admin"] or trace["user"] == user["key"]:
            summaries.append({field: trace[field]
                              for field in ["trace_id", "user", "question", "time", "total_ms", "not_found"]})
        if len(summaries) == 50:
            break
    return summaries


@app.get("/traces/{trace_id}")
def get_trace(trace_id: str, user=Depends(current_user)):
    for trace in load_traces():
        if trace["trace_id"] == trace_id and (user["is_admin"] or trace["user"] == user["key"]):
            return trace
    # ⚠️ 404 (not 403) for someone else's trace: do not confirm that it exists
    raise HTTPException(status_code=404, detail="Trace not found")


# ---------------------------------------------------------------- dataset

@app.get("/dataset/stats")
def dataset_stats(user=Depends(current_user)):
    return tables["stats"]


@app.get("/dataset/sample")
def dataset_sample(source: str, user=Depends(current_user)):
    """5 documents of one source that this user may see (FR-61), first 800 characters each."""
    sample = []
    for doc in tables["docs"][tables["docs"].source_type == source].to_dict("records"):
        if not policy.allowed(user, doc):
            continue
        sample.append({
            "doc_id": doc["doc_id"], "title": doc["title"], "source": doc["source_type"],
            "department": doc["department"], "access_level": doc["access_level"], "account": doc["account"],
            "timestamp": doc["timestamp"], "preview": doc["content"][:800],
        })
        if len(sample) == 5:
            break
    return sample


# ---------------------------------------------------------------- eval

@app.get("/eval")
def eval_results(user=Depends(current_user)):
    if not config.EVAL_FILE.exists():
        raise HTTPException(status_code=404, detail="No eval results yet: run python eval/run_eval.py")
    return json.loads(config.EVAL_FILE.read_text(encoding="utf-8"))


# ---------------------------------------------------------------- admin

def account_list():
    return [{"account": account, "owner": owner} for account, owner in policy.load_assignments().items()]


@app.get("/admin/accounts")
def admin_accounts(user=Depends(admin_user)):
    return account_list()


class ReassignBody(BaseModel):
    account: str
    to_user: str


@app.post("/admin/reassign")
def admin_reassign(body: ReassignBody, user=Depends(admin_user)):
    try:
        policy.reassign(body.account, body.to_user)
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error))
    return account_list()


@app.post("/admin/reset")
def admin_reset(user=Depends(admin_user)):
    policy.reset()
    return account_list()
