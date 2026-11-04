"""
Integration tests: the real FastAPI app with the real Pinecone index, Ollama and Gemini.
Run from the project folder:  pytest backend/tests -m integration      (about 1-2 minutes)

    auth        login, demo links (and 404 when DEMO_MODE is off), 401 without / with a bad token, 403 for non-admins
    /ask        the server-sent events arrive in pipeline order; the SAME filter is in the dense and sparse stages;
                [n] markers match the sources; the stored trace has the frontend's shape and is private
    FR-22       300 random chunks: a live filtered Pinecone search returns a chunk exactly when policy.allowed is True
    FR-61       a contractor's dataset sample has only public or internal-engineering documents
    FR-80       reassigning one of the ae's accounts flips the ae's answer to a refusal, and back

The account assignments and traces are written to a temporary folder, never to backend/state or backend/traces.
"""
import json
import os

import pandas as pd
import pytest
from fastapi.testclient import TestClient

from app import config, main, policy
from app.policy import allowed, pinecone_filter
from app.retrieve import load

pytestmark = pytest.mark.integration

STAGE_ORDER = ["auth", "filter", "dense", "sparse", "rrf", "rerank", "gate", "llm", "checks", "done"]
GOLDEN = {row["question_id"]: row for row in
          (json.loads(line) for line in config.GOLDEN_FILE.read_text(encoding="utf-8").splitlines() if line)}
USERS = {user["key"]: user for user in json.loads(config.USERS_FILE.read_text(encoding="utf-8"))}


@pytest.fixture(scope="module")
def client(tmp_path_factory):
    folder = tmp_path_factory.mktemp("state")
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(policy, "ASSIGNMENTS_FILE", folder / "assignments.json")
        patch.setattr(config, "TRACES_FILE", folder / "traces.jsonl")
        with TestClient(main.app) as test_client:
            yield test_client


def token_for(client, key):
    return client.post(f"/auth/demo/{key}").json()["token"]


def headers_for(client, key):
    return {"Authorization": f"Bearer {token_for(client, key)}"}


def parse_sse(text):
    """'event: stage\\ndata: {...}\\n\\n...' -> [("stage", {...}), ...]"""
    events = []
    for frame in text.replace("\r\n", "\n").split("\n\n"):
        if not frame.strip():
            continue
        event = None
        data = None
        for line in frame.split("\n"):
            if line.startswith("event: "):
                event = line[len("event: "):]
            if line.startswith("data: "):
                data = json.loads(line[len("data: "):])
        events.append((event, data))
    return events


def ask(client, key, question):
    response = client.post("/ask", json={"question": question}, headers=headers_for(client, key))
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/event-stream")
    return parse_sse(response.text)


# ---------------------------------------------------------------- auth

def test_health(client):
    body = client.get("/health").json()
    assert body["status"] == "ok" and body["index"] == "redwood" and body["chunks"] > 15_000


def test_login(client):
    password = os.environ["DEMO_PASSWORD"]
    good = client.post("/auth/login", json={"username": USERS["ae"]["username"], "password": password})
    assert good.status_code == 200
    assert good.json()["user"]["key"] == "ae"
    assert "password_hash" not in good.json()["user"]
    wrong = client.post("/auth/login", json={"username": USERS["ae"]["username"], "password": "nope"})
    unknown = client.post("/auth/login", json={"username": "no.body", "password": password})
    assert wrong.status_code == 401 and unknown.status_code == 401
    assert wrong.json() == unknown.json()               # same message: does not reveal which part was wrong


def test_demo_links(client, monkeypatch):
    assert len(client.get("/auth/demo").json()) == 5
    assert client.post("/auth/demo/vp").status_code == 200
    assert client.post("/auth/demo/nobody").status_code == 404
    monkeypatch.setattr(config, "DEMO_MODE", False)
    assert client.post("/auth/demo/vp").status_code == 404
    assert client.get("/auth/demo").json() == []


def test_401_and_403(client):
    assert client.get("/me").status_code == 401
    assert client.get("/me", headers={"Authorization": "Bearer garbage"}).status_code == 401
    assert client.post("/ask", json={"question": "hi"}).status_code == 401
    assert client.get("/admin/accounts", headers=headers_for(client, "engineer")).status_code == 403
    assert client.get("/admin/accounts", headers=headers_for(client, "vp")).status_code == 200


# ---------------------------------------------------------------- /ask

def test_ask_streams_stages_in_order(client):
    events = ask(client, "vp", GOLDEN["qst_0001"]["question"])
    kinds = [kind for kind, _data in events]
    stages = [data["stage"] for kind, data in events if kind == "stage"]
    assert stages == STAGE_ORDER
    assert kinds[-2:] == ["answer", "done"]

    by_stage = {data["stage"]: data for kind, data in events if kind == "stage"}
    assert "trace_id" in by_stage["auth"]
    # FR-20: the filter is built first and BOTH searches used it
    permission_filter = by_stage["filter"]["data"]["filter"]
    assert permission_filter == pinecone_filter(USERS["vp"])
    assert by_stage["dense"]["data"]["filter"] == permission_filter
    assert by_stage["sparse"]["data"]["filter"] == permission_filter
    assert by_stage["rerank"]["data"]["count"] <= 6

    answer = events[-2][1]
    assert answer["not_found"] is False
    assert len(answer["sources"]) > 0
    for source in answer["sources"]:
        assert f"[{source['n']}]" in answer["answer"]

    # the stored trace has the shape the frontend expects; another (non-admin) user cannot read it
    trace = client.get(f"/traces/{answer['trace_id']}", headers=headers_for(client, "vp")).json()
    assert [stage["stage"] for stage in trace["stages"]] == STAGE_ORDER
    assert trace["answer"]["trace_id"] == answer["trace_id"]
    for field in ["trace_id", "user", "question", "time", "total_ms", "not_found"]:
        assert field in trace
    assert client.get(f"/traces/{answer['trace_id']}", headers=headers_for(client, "engineer")).status_code == 404
    listed = client.get("/traces", headers=headers_for(client, "vp")).json()
    assert listed[0]["trace_id"] == answer["trace_id"]


# ---------------------------------------------------------------- FR-22 live filter check

def test_filter_equals_rule_live_on_300_chunks():
    """For 300 random chunks (and every other chunk of their documents) and every user, a filtered Pinecone search
    returns a chunk exactly when allowed() is True."""
    chunks = pd.read_parquet(config.CHUNKS_FILE, columns=["chunk_id", "doc_id", "access_level", "department",
                                                          "account"])
    sample = chunks.sample(300, random_state=7)
    doc_ids = sample.doc_id.unique().tolist()
    index = load()["index"]
    vector = [0.0] * 768
    vector[0] = 1.0
    checked = 0
    for start in range(0, len(doc_ids), 50):
        batch_docs = doc_ids[start:start + 50]
        batch_chunks = chunks[chunks.doc_id.isin(batch_docs)].to_dict("records")
        assert len(batch_chunks) < 1000                 # top_k below must be able to return all of them
        for key, user in USERS.items():
            should_see = {c["chunk_id"] for c in batch_chunks if allowed(user, c)}
            results = index.documents.search(
                namespace=config.NAMESPACE, top_k=1000, include_fields=["doc_id"],
                score_by=[{"type": "dense_vector", "field": "embedding", "values": vector}],
                filter={"$and": [pinecone_filter(user), {"doc_id": {"$in": batch_docs}}]})
            returned = {match.id for match in results.matches}
            assert returned == should_see, f"{key}: filter and rule disagree on {returned ^ should_see}"
            checked += len(batch_chunks)
    assert checked >= 300 * 5


# ---------------------------------------------------------------- FR-61

def test_contractor_sample_is_permission_filtered(client):
    headers = headers_for(client, "contractor")
    for source in ["slack", "gmail", "hubspot", "google_drive", "confluence", "linear"]:
        for doc in client.get(f"/dataset/sample?source={source}", headers=headers).json():
            assert doc["access_level"] == "public" or (doc["access_level"] == "internal"
                                                       and doc["department"] == "engineering")


# ---------------------------------------------------------------- FR-80

def test_reassign_flips_the_ae_answer(client):
    question = GOLDEN["qst_0015"]["question"]          # names Satellite Grove, one of the ae's accounts
    account = "Satellite Grove"
    vp = headers_for(client, "vp")
    assert account in client.get("/me", headers=headers_for(client, "ae")).json()["accounts"]

    before = ask(client, "ae", question)[-2][1]
    assert before["not_found"] is False
    assert account in [source["account"] for source in before["sources"]]

    moved = client.post("/admin/reassign", json={"account": account, "to_user": "vp"}, headers=vp).json()
    assert {"account": account, "owner": "vp"} in moved
    assert account not in client.get("/me", headers=headers_for(client, "ae")).json()["accounts"]
    during = ask(client, "ae", question)[-2][1]
    assert during["not_found"] is True
    assert account not in [source["account"] for source in during["sources"]]

    client.post("/admin/reassign", json={"account": account, "to_user": "ae"}, headers=vp)
    after = ask(client, "ae", question)[-2][1]
    assert after["not_found"] is False

    assert client.post("/admin/reassign", json={"account": "Nope Inc", "to_user": "vp"}, headers=vp).status_code == 400
    assert client.post("/admin/reassign", json={"account": account, "to_user": "ceo"}, headers=vp).status_code == 400
    reset = client.post("/admin/reset", headers=vp).json()
    assert {"account": account, "owner": "ae"} in reset
