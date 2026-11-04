"""
Step 4: put every chunk into the Pinecone index "redwood" with a dense AND a sparse (BM25) vector.
=================================================================================================
    1. fit a BM25Encoder (pinecone-text) on all chunk texts  -> data/processed/bm25_encoder.json
       (the backend loads the SAME encoder to turn a question into a sparse query vector)
    2. embed every chunk with Ollama nomic-embed-text (768 numbers, local GPU), "search_document: " prefix
    3. create the index "redwood" if it does not exist (SchemaBuilder: embedding, sparse, text)
    4. upsert every chunk to namespace "chunks" with documents.batch_upsert

The permission labels (access_level, department, account) travel with every record as metadata. Pinecone
indexes metadata for filtering automatically, so the backend can filter BEFORE it searches.

Run from the project folder:  python pipeline/04_index.py      (about 10 minutes: embedding is the slow part)
Needs : .env with PINECONE_API_KEY; Ollama running with nomic-embed-text (ollama pull nomic-embed-text)
Input : data/processed/chunks.parquet
Output: data/processed/bm25_encoder.json, Pinecone index "redwood" (namespace "chunks")

EXAMPLE: one record as it is upserted
    {"_id": "dsid_0018...::01", "text": "eng-infra | messages 6-15\narun: From pricing/finance: ...",
     "access_level": "internal", "department": "engineering", "account": "", "source": "slack",
     "doc_id": "dsid_0018...", "title": "eng-infra", "timestamp": "",
     "embedding": [0.012, -0.044, ... 768 numbers], "sparse": {"indices": [3042473135, ...], "values": [0.52, ...]}}
"""
import os
import time
from pathlib import Path

import ollama
import pandas as pd
from dotenv import load_dotenv
from pinecone import Pinecone
from pinecone.schema_builder import SchemaBuilder
from pinecone_text.sparse import BM25Encoder

PROCESSED = Path("data/processed")
INDEX_NAME = "redwood"
NAMESPACE = "chunks"
EMBED_MODEL = "nomic-embed-text"
EMBED_BATCH = 64
# ⚠️ nomic-embed-text was trained with task prefixes: documents get "search_document: ",
#    questions get "search_query: " (in the backend). Mixing them up quietly lowers retrieval quality.
DOC_PREFIX = "search_document: "
METADATA_FIELDS = ["text", "access_level", "department", "account", "source", "doc_id", "title", "timestamp"]


def embed_nomic(texts):
    """
    Embed a list of chunk texts in batches of 64. Returns a list of 768-number lists.
    EXAMPLE: embed_nomic(["eng-infra | messages 1-5\n..."]) -> [[0.012, -0.044, ...]]
    """
    vectors = []
    started = time.time()
    for start in range(0, len(texts), EMBED_BATCH):
        batch = [DOC_PREFIX + text for text in texts[start:start + EMBED_BATCH]]
        response = ollama.embed(model=EMBED_MODEL, input=batch)
        vectors.extend(response.embeddings)
        if (start // EMBED_BATCH) % 50 == 0:
            print(f"  embedded {len(vectors):,} / {len(texts):,}  ({time.time() - started:.0f} s)")
    return vectors


def build_schema():
    """
    The fields Pinecone SEARCHES: one dense vector, one sparse vector, and the text (full-text search).
    ⚠️ Do not declare metadata fields (access_level, department, ...): Pinecone rejects metadata-only
       declarations on create and indexes every other upserted field for filtering automatically.
    """
    return (
        SchemaBuilder()
        .add_dense_vector_field("embedding", dimension=768, metric="cosine")
        .add_sparse_vector_field("sparse")
        .add_string_field("text", full_text_search={"language": "en"})
        .build()
    )


def create_index_if_missing(pc):
    if pc.indexes.exists(INDEX_NAME):
        print(f"index {INDEX_NAME}: already there")
        return
    print(f"index {INDEX_NAME}: creating ...")
    pc.indexes.create(name=INDEX_NAME, schema=build_schema(),
                      deployment={"deployment_type": "managed", "cloud": "aws", "region": "us-east-1"})
    while not pc.indexes.describe(INDEX_NAME).status.ready:      # status is an object (ready=True, state="Ready"), not a string
        time.sleep(5)


def upsert_chunks(index, chunks, vectors, sparse_vectors):
    """
    One record per chunk; `_id` = chunk_id, so re-running overwrites instead of duplicating.
    """
    documents = []
    for row, vector, sparse in zip(chunks.to_dict("records"), vectors, sparse_vectors):
        record = {"_id": row["chunk_id"], "embedding": vector}
        for field in METADATA_FIELDS:
            record[field] = row[field]
        # a chunk made only of stop words has an empty BM25 vector; the sparse field is optional, so leave it out
        if len(sparse["indices"]) > 0:
            record["sparse"] = sparse
        documents.append(record)
    result = index.documents.batch_upsert(namespace=NAMESPACE, documents=documents, batch_size=50)
    print(f"upserted: {result.successful_item_count:,} ok, {result.failed_item_count} failed")
    if result.failed_item_count > 0:
        print(result.errors[:3])
        raise SystemExit("some batches failed: re-run the script (upsert is safe to repeat)")


if __name__ == "__main__":
    load_dotenv()
    chunks = pd.read_parquet(PROCESSED / "chunks.parquet")
    texts = chunks.text.tolist()
    print(f"chunks: {len(chunks):,}")

    # 1. BM25: learn the corpus statistics (document frequencies, average length) from OUR chunks
    bm25 = BM25Encoder()
    bm25.fit(texts)
    bm25.dump(str(PROCESSED / "bm25_encoder.json"))
    sparse_vectors = bm25.encode_documents(texts)
    print(f"bm25: fitted and saved to {PROCESSED / 'bm25_encoder.json'}")

    # 2. dense vectors (the slow part: about 30,000 chunks on the local GPU)
    started = time.time()
    vectors = embed_nomic(texts)
    print(f"embedding: {len(vectors):,} vectors in {time.time() - started:.0f} s")

    # 3. + 4. index and upsert
    pc = Pinecone(api_key=os.environ["PINECONE_API_KEY"])
    create_index_if_missing(pc)
    index = pc.index(name=INDEX_NAME)
    upsert_chunks(index, chunks, vectors, sparse_vectors)
