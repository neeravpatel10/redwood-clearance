"""
Step 1: cut a class-sized slice out of EnterpriseRAG-Bench, using BM25 to find hard negatives.
==============================================================================================
The full corpus has 511,962 documents (2.46 billion characters): too big to embed on a laptop for a class.
We keep ALL 500 questions and build a slice of exactly 5,000 documents that still behaves like the real thing:

    1. gold documents   : every document a question's answer comes from (722 documents)
    2. hard negatives   : for each question, the 6 non-gold documents that LOOK most like an answer,
                          ranked by Okapi BM25 over title + first 2,000 characters of EVERY document
    3. random fill      : random documents (seed 42, at least 300 characters) up to 5,000

Without hard negatives the slice would be too easy: the gold document would be the only one on its topic.

BM25 (Okapi, k1 = 1.2, b = 0.75), written out below so you can see every piece:
    idf(t)  = ln(1 + (N - df(t) + 0.5) / (df(t) + 0.5))
    w(d, t) = idf(t) * tf * (k1 + 1) / (tf + k1 * (1 - b + b * len(d) / avg_len))
    score(question, d) = sum of w(d, t) over the question's distinct terms t
CountVectorizer only COUNTS words (tf); the weighting is ours. (No TF-IDF anywhere.)

Run from the project folder:  python pipeline/01_slice.py      (a few minutes, about 12 GB of RAM)
Input : data/raw/documents.parquet, data/raw/questions.parquet
Output: data/slice/docs.parquet       (doc_id, source_type, title, content, why = gold / hard_negative / fill)
        data/slice/questions.parquet  (the 500 questions, unchanged)

EXAMPLE: what the slice looks like afterwards
    why            docs
    hard_negative  2,921  (6 per question; questions on the same topic share some)
    fill           1,357
    gold             722
"""
from pathlib import Path

import numpy as np
import pandas as pd
import pyarrow.parquet as pq
from sklearn.feature_extraction.text import CountVectorizer

RAW = Path("data/raw")
OUT = Path("data/slice")
TARGET_DOCS = 5000
HARD_PER_QUESTION = 6
PREVIEW_CHARS = 2000          # BM25 only needs the start of each document to find look-alikes
MIN_FILL_CHARS = 300          # random fill skips near-empty documents
SEED = 42                     # same seed = same slice on every machine
K1 = 1.2                      # BM25 term-frequency saturation
B = 0.75                      # BM25 document-length normalisation


def bm25_weights(counts):
    """
    Turn a (documents x terms) matrix of raw counts into a matrix of BM25 weights w(d, t).

    Only the non-zero cells are touched, so the matrix stays sparse (a dense one would be 511,962 x 600,000).
    EXAMPLE: a term seen 3 times in a short document (len 100, avg_len 200) with df = 50 in N = 511,962 documents
        idf = ln(1 + (511962 - 50 + 0.5) / 50.5)                    = 9.22
        w   = 9.22 * 3 * 2.2 / (3 + 1.2 * (1 - 0.75 + 0.75 * 100 / 200)) = 16.2
    """
    counts = counts.tocsr().astype(np.float32)
    n_docs = counts.shape[0]

    # df(t): in how many documents does term t appear?  (count the non-zero cells per column)
    df = np.bincount(counts.indices, minlength=counts.shape[1]).astype(np.float32)
    idf = np.log(1.0 + (n_docs - df + 0.5) / (df + 0.5))

    # len(d): number of (counted) words in document d; avg_len over the whole corpus
    doc_len = np.asarray(counts.sum(axis=1)).ravel()
    avg_len = doc_len.mean()

    # For every non-zero cell we need its row (document) and its column (term).
    # ⚠️ In CSR format, counts.data[i] belongs to column counts.indices[i]; the row comes from indptr.
    cells_per_row = np.diff(counts.indptr)
    row_of_cell = np.repeat(np.arange(n_docs), cells_per_row)
    tf = counts.data
    length_norm = 1.0 - B + B * doc_len[row_of_cell] / avg_len
    counts.data = idf[counts.indices] * tf * (K1 + 1.0) / (tf + K1 * length_norm)
    return counts


def bm25_scores(question_texts, vectorizer, weights):
    """
    Score every document for every question: the sum of the BM25 weights of the question's distinct terms.

    Returns a (questions x documents) float32 array.
    EXAMPLE: "default size limits for file uploads" -> terms {default, size, limits, file, uploads}
             score(d) = w(d, default) + w(d, size) + w(d, limits) + w(d, file) + w(d, uploads)
    """
    # binary=True: a term counts once per question, even if the question repeats it
    question_vectorizer = CountVectorizer(vocabulary=vectorizer.vocabulary_, binary=True,
                                          lowercase=True, stop_words="english")
    question_terms = question_vectorizer.transform(question_texts).astype(np.float32)
    # (questions x terms) @ (terms x documents) = (questions x documents)
    return (question_terms @ weights.T).toarray()


# ---------------------------------------------------------------------------------------------
# 1. Load the questions and every document's start (title + first 2,000 characters)
# ---------------------------------------------------------------------------------------------
questions = pd.read_parquet(RAW / "questions.parquet")
gold_ids = set()
for ids in questions.expected_doc_ids:
    gold_ids.update(ids)
print(f"questions: {len(questions)}, gold documents: {len(gold_ids)}")

doc_ids, previews, lengths = [], [], []
parquet = pq.ParquetFile(RAW / "documents.parquet")
for batch in parquet.iter_batches(batch_size=50_000, columns=["doc_id", "title", "content"]):
    rows = batch.to_pydict()
    for doc_id, title, content in zip(rows["doc_id"], rows["title"], rows["content"]):
        doc_ids.append(doc_id)
        previews.append(f"{title}\n{content[:PREVIEW_CHARS]}")
        lengths.append(len(content))
print(f"documents read: {len(doc_ids):,}")

# ---------------------------------------------------------------------------------------------
# 2. Hard negatives: BM25 over the full corpus, top 6 non-gold documents per question
# ---------------------------------------------------------------------------------------------
# ⚠️ The vocabulary and the BM25 statistics (df, avg_len) come from the DOCUMENTS, not from the questions.
vectorizer = CountVectorizer(lowercase=True, stop_words="english", min_df=2, dtype=np.int32)
counts = vectorizer.fit_transform(previews)
del previews                                   # about 1 GB of strings we no longer need
print(f"vocabulary: {len(vectorizer.vocabulary_):,} terms, {counts.nnz:,} non-zero counts")
weights = bm25_weights(counts)
del counts
scores = bm25_scores(questions.question.tolist(), vectorizer, weights)   # 500 x 511,962

hard_ids = set()
for row in scores:
    # ⚠️ kind="stable" breaks ties by corpus order, so two runs always pick the same documents
    best_first = np.argsort(-row, kind="stable")
    picked = 0
    for position in best_first:
        if doc_ids[position] in gold_ids:
            continue
        hard_ids.add(doc_ids[position])
        picked += 1
        if picked == HARD_PER_QUESTION:
            break
print(f"hard negatives: {len(hard_ids)}")

# ---------------------------------------------------------------------------------------------
# 3. Random fill (skip near-empty documents)
# ---------------------------------------------------------------------------------------------
everything = pd.DataFrame({"doc_id": doc_ids, "chars": lengths})
# ⚠️ 4 doc_ids appear twice in the raw corpus; drop repeats or the sample could pick one id twice
everything = everything.drop_duplicates("doc_id")
taken = gold_ids | hard_ids
pool = everything[~everything.doc_id.isin(taken) & (everything.chars >= MIN_FILL_CHARS)]
fill_count = TARGET_DOCS - len(taken)
fill_ids = set(pool.sample(n=fill_count, random_state=SEED).doc_id)
print(f"random fill: {len(fill_ids)}")

# ---------------------------------------------------------------------------------------------
# 4. Read the full text of the chosen documents and save the slice
# ---------------------------------------------------------------------------------------------
chosen = gold_ids | hard_ids | fill_ids
table = pq.read_table(RAW / "documents.parquet", filters=[("doc_id", "in", sorted(chosen))])
docs = table.to_pandas().drop_duplicates("doc_id").sort_values("doc_id").reset_index(drop=True)


def why(doc_id):
    if doc_id in gold_ids:
        return "gold"
    if doc_id in hard_ids:
        return "hard_negative"
    return "fill"


docs["why"] = docs.doc_id.map(why)
assert len(docs) == TARGET_DOCS, f"expected {TARGET_DOCS} documents, got {len(docs)}"
OUT.mkdir(parents=True, exist_ok=True)
docs.to_parquet(OUT / "docs.parquet", index=False)
questions.to_parquet(OUT / "questions.parquet", index=False)

print(f"\nslice: {len(docs)} documents, {docs.content.str.len().sum() / 1e6:.1f} M characters")
print(docs.why.value_counts().to_string())
print(docs.source_type.value_counts().to_string())
