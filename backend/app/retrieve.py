"""
Hybrid retrieval: dense search + BM25 search (both permission-filtered), RRF merge, cross-encoder rerank.
=======================================================================================================
    embed_query(question)              Ollama nomic-embed-text, "search_query: " prefix -> 768 numbers
    search_dense(vector, filter)       Pinecone, field "embedding", top 30, WITH the permission filter
    search_sparse(question, filter)    BM25Encoder.encode_queries -> Pinecone, field "sparse", top 30, same filter
    rrf(dense, sparse)                 Reciprocal Rank Fusion, k = 60 -> shortlist of 30
    rerank(question, chunks)           fastembed MiniLM cross-encoder: every chunk scored against the question

The heavy objects (Pinecone index, BM25 encoder, reranker) are created once, on first use (`load()`), and then
shared by every request. main.py calls load() at startup so the first question is not slow.

A chunk travels through these functions as a plain dict:
    {"chunk_id": "dsid_ae06...::05", "score": 0.82, "text": "...", "access_level": "internal",
     "department": "engineering", "account": "", "source": "linear", "doc_id": "dsid_ae06...",
     "title": "Multipart upload support", "timestamp": "2025-03-02"}

EXAMPLE:
    vector = embed_query("default file upload size limit?")
    dense  = search_dense(vector, pinecone_filter(user))        -> 30 chunks, best first
    sparse = search_sparse("default file upload size limit?", pinecone_filter(user))
    short  = rrf(dense, sparse)                                  -> 30 chunks with "rrf_score"
    ranked = rerank("default file upload size limit?", short)    -> 30 chunks with "rerank_score", best first
"""
import time

import ollama
import pandas as pd
from fastembed.rerank.cross_encoder import TextCrossEncoder
from pinecone import Pinecone
from pinecone.errors.exceptions import (PineconeConnectionError, PineconeTimeoutError, RateLimitError,
                                        ServiceError)
from pinecone_text.sparse import BM25Encoder

from app import config

# ⚠️ nomic-embed-text was trained with task prefixes: the chunks were embedded with "search_document: ",
#    so questions MUST get "search_query: ". Forgetting it quietly lowers retrieval quality.
QUERY_PREFIX = "search_query: "

_loaded = {}       # "index", "bm25", "reranker": created once by load()


def load():
    """Create the Pinecone index handle, the BM25 encoder and the reranker once; later calls reuse them."""
    if "index" not in _loaded:
        _loaded["index"] = Pinecone(api_key=config.PINECONE_API_KEY).index(name=config.INDEX_NAME)
        _loaded["bm25"] = BM25Encoder().load(str(config.BM25_FILE))
        _loaded["reranker"] = TextCrossEncoder(config.RERANK_MODEL)
        chunks = pd.read_parquet(config.CHUNKS_FILE, columns=["chunk_id"] + config.LOCAL_FIELDS)
        _loaded["local"] = chunks.set_index("chunk_id").to_dict("index")
    return _loaded


def embed_query(question):
    """EXAMPLE: embed_query("How do I roll back?") -> [0.013, -0.051, ...] (768 numbers)"""
    try:
        response = ollama.embed(model=config.EMBED_MODEL, input=[QUERY_PREFIX + question])
    except ollama.ResponseError:
        # ⚠️ seen when Ollama swaps models (llama in, nomic out): the runner drops the connection once. Retry once.
        time.sleep(2)
        response = ollama.embed(model=config.EMBED_MODEL, input=[QUERY_PREFIX + question])
    return response.embeddings[0]


def _search(**arguments):
    """
    index.documents.search with up to 5 tries: a slow response (the client gives up after 30 s), a dropped
    connection or a rate limit should not fail the question. Seen in practice during the eval's parallel searches.
    """
    retryable = (PineconeTimeoutError, PineconeConnectionError, RateLimitError, ServiceError)
    for attempt in range(5):
        try:
            return load()["index"].documents.search(namespace=config.NAMESPACE, **arguments)
        except retryable:
            if attempt == 4:
                raise
            time.sleep(2 * (attempt + 1))


def _to_chunks(results):
    """
    Pinecone matches -> plain dicts. The permission labels come from Pinecone; the text and the other display
    fields come from chunks.parquet (Pinecone only sends ids, scores and labels, to keep the download small).
    """
    local = load()["local"]
    chunks = []
    for match in results.matches:
        chunk = {"chunk_id": match.id, "score": match.score}
        for field in config.SEARCH_FIELDS:
            chunk[field] = match.get(field)
        for field in config.LOCAL_FIELDS:
            chunk[field] = local[match.id][field]
        chunks.append(chunk)
    return chunks


def search_dense(vector, permission_filter, top_k=config.SEARCH_TOP_K):
    """
    Meaning-based search. ⚠️ the filter goes INTO the search: filtering the 30 results afterwards would leave
    a user with few or no chunks, and the hidden ones would already have left Pinecone.
    """
    results = _search(
        top_k=top_k,
        include_fields=config.SEARCH_FIELDS,
        score_by=[{"type": "dense_vector", "field": "embedding", "values": vector}],
        filter=permission_filter,
    )
    return _to_chunks(results)


def search_sparse(question, permission_filter, top_k=config.SEARCH_TOP_K):
    """Keyword (BM25) search with the SAME permission filter as the dense search."""
    loaded = load()
    sparse_vector = loaded["bm25"].encode_queries(question)
    if len(sparse_vector["indices"]) == 0:
        return []          # only stop words in the question: nothing to match on
    results = _search(
        top_k=top_k,
        include_fields=config.SEARCH_FIELDS,
        score_by=[{"type": "sparse_vector", "field": "sparse", "sparse_values": sparse_vector}],
        filter=permission_filter,
    )
    return _to_chunks(results)


def rrf(dense, sparse, k=config.RRF_K, keep=config.SHORTLIST_SIZE):
    """
    Reciprocal Rank Fusion: score = sum over both lists of 1 / (k + rank). Ranks, not raw scores, are merged,
    because a cosine similarity (0..1) and a BM25 score (0..30) are not on the same scale.

    EXAMPLE: chunk A is 1st in dense and 3rd in sparse -> 1/61 + 1/63 = 0.0323
             chunk B is 2nd in dense only               -> 1/62        = 0.0161
    """
    merged = {}
    for ranking in (dense, sparse):
        for rank, chunk in enumerate(ranking, start=1):
            if chunk["chunk_id"] not in merged:
                merged[chunk["chunk_id"]] = dict(chunk, rrf_score=0.0)
            merged[chunk["chunk_id"]]["rrf_score"] += 1.0 / (k + rank)
    shortlist = sorted(merged.values(), key=lambda chunk: chunk["rrf_score"], reverse=True)
    return shortlist[:keep]


def rerank(question, chunks):
    """
    Score every (question, chunk text) pair with the cross-encoder; return the chunks best first with
    "rerank_score" (a logit: above 0 = likely relevant, very negative = unrelated). The caller keeps the top 6.
    """
    if len(chunks) == 0:
        return []
    texts = [chunk["text"] for chunk in chunks]
    scores = list(load()["reranker"].rerank(question, texts))
    ranked = []
    for chunk, score in zip(chunks, scores):
        ranked.append(dict(chunk, rerank_score=float(score)))
    ranked.sort(key=lambda chunk: chunk["rerank_score"], reverse=True)
    return ranked
