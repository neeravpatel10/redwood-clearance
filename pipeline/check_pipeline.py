"""
Check every acceptance criterion of the offline pipeline (FRD FR-01 to FR-06) on the files and the live index.
==============================================================================================================
Prints one PASS / FAIL line per criterion with the numbers behind it, and exits with code 1 if anything failed.

Run from the project folder, after 00 to 05:
    python pipeline/check_pipeline.py            (about 30 seconds)
    python pipeline/check_pipeline.py --rerun    (also re-runs 01_slice.py and 04_index.py to prove that
                                                  re-running is deterministic / does not duplicate: +5 minutes)

EXAMPLE output:
    PASS  FR-01 documents.parquet has 511,962 rows, questions.parquet has 500
    PASS  FR-02 slice: 5,000 unique doc_ids, why in {gold, hard_negative, fill}, 722/722 gold present
    ...
"""
import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pandas as pd
import pyarrow.parquet as pq
from dotenv import load_dotenv

sys.path.insert(0, "backend")
from app.policy import allowed  # noqa: E402

RAW = Path("data/raw")
SLICE = Path("data/slice")
PROCESSED = Path("data/processed")
DEPARTMENTS = {"engineering", "support", "customer_success", "sales", "product", "marketing", "finance", "people",
               "leadership", "company"}
LEVELS = {"public", "internal", "confidential", "restricted"}
USER_KEYS = ["engineer", "support", "ae", "vp", "contractor"]

results = []


def check(ac, passed, evidence):
    results.append(passed)
    print(f"{'PASS' if passed else 'FAIL'}  {ac} {evidence}")


def slice_ids():
    return set(pd.read_parquet(SLICE / "docs.parquet", columns=["doc_id"]).doc_id)


def run(script):
    subprocess.run([sys.executable, script], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


# ---------------------------------------------------------------------------------------------
def check_fr01():
    docs_rows = pq.ParquetFile(RAW / "documents.parquet").metadata.num_rows
    question_rows = pq.ParquetFile(RAW / "questions.parquet").metadata.num_rows
    check("FR-01", docs_rows == 511_962 and question_rows == 500,
          f"documents.parquet has {docs_rows:,} rows, questions.parquet has {question_rows}")


def check_fr02(rerun):
    docs = pd.read_parquet(SLICE / "docs.parquet", columns=["doc_id", "why"])
    questions = pd.read_parquet(SLICE / "questions.parquet")
    gold = set()
    for ids in questions.expected_doc_ids:
        gold.update(ids)
    gold_present = len(gold & set(docs.doc_id))
    ok = (len(docs) == 5000 and docs.doc_id.nunique() == 5000 and set(docs.why) == {"gold", "hard_negative", "fill"}
          and gold_present == 722 and len(gold) == 722 and len(questions) == 500)
    check("FR-02", ok, f"slice: {docs.doc_id.nunique():,} unique doc_ids, why = {docs.why.value_counts().to_dict()}, "
                       f"{gold_present}/722 gold present, {len(questions)} questions")

    code = Path("pipeline/01_slice.py").read_text(encoding="utf-8")
    code_lines = [line for line in code.split("\n") if not line.strip().startswith("#")]
    code_only = "\n".join(code_lines)
    has_bm25 = ("K1 = 1.2" in code and "B = 0.75" in code and "np.log(1.0 + (n_docs - df + 0.5) / (df + 0.5))" in code
                and "tf * (K1 + 1.0) / (tf + K1 * length_norm)" in code)
    no_tfidf = re.search(r"tfidf", code_only, flags=re.IGNORECASE) is None
    check("FR-02", has_bm25 and no_tfidf, f"Okapi BM25 written out (k1=1.2, b=0.75, idf + weight formulas): "
                                          f"{has_bm25}; no TfidfVectorizer/TfidfTransformer: {no_tfidf}")

    if rerun:
        before = slice_ids()
        run("pipeline/01_slice.py")
        after = slice_ids()
        check("FR-02", before == after, f"re-ran 01_slice.py: same doc_id set = {before == after} ({len(after):,} ids)")
    else:
        print("SKIP  FR-02 determinism (run with --rerun)")


def check_fr03():
    docs = pd.read_parquet(SLICE / "docs_labeled.parquet")
    hubspot = set(pq.read_table(RAW / "documents.parquet", columns=["title"],
                                filters=[("source_type", "=", "hubspot")]).column("title").to_pylist())
    bad_department = int((~docs.department.isin(DEPARTMENTS)).sum())
    bad_level = int((~docs.access_level.isin(LEVELS)).sum())
    # a known account = a HubSpot name, or the spec's fallback for customer e-mails / customer meetings
    unknown = 0
    for row in docs.itertuples():
        if row.account != "" and row.account not in hubspot and row.source_type not in ("gmail", "fireflies"):
            unknown += 1
    check("FR-03", bad_department == 0 and bad_level == 0 and unknown == 0,
          f"departments outside the list: {bad_department}, levels outside the 4: {bad_level}, "
          f"accounts that are not a known name: {unknown}")

    share = docs.access_level.value_counts(normalize=True)
    public, confidential, restricted = share.get("public", 0), share.get("confidential", 0), share.get("restricted", 0)
    report = (SLICE / "labels_report.md").exists()
    check("FR-03", public >= 0.03 and confidential >= 0.10 and restricted >= 0.02 and report,
          f"public {public:.1%} (>= 3%), confidential {confidential:.1%} (>= 10%), restricted {restricted:.1%} "
          f"(>= 2%), labels_report.md exists: {report}")

    customer = docs[(docs.access_level == "confidential") & docs.source_type.isin(["hubspot", "gmail", "fireflies"])]
    missing = int((customer.account == "").sum())
    check("FR-03", missing == 0, f"{len(customer):,} confidential hubspot / customer gmail / customer fireflies "
                                 f"documents, {missing} without an account")


def check_fr04():
    chunks = pd.read_parquet(PROCESSED / "chunks.parquet")
    docs = pd.read_parquet(SLICE / "docs_labeled.parquet").set_index("doc_id")
    needed = ["chunk_id", "doc_id", "text", "source", "title", "department", "access_level", "account", "timestamp",
              "why"]
    missing_columns = [column for column in needed if column not in chunks.columns]

    bad_id = 0
    bad_header = 0
    bad_labels = 0
    for row in chunks.itertuples():
        if not re.fullmatch(re.escape(row.doc_id) + r"::\d{2,}", row.chunk_id):
            bad_id += 1
        header = row.text.split("\n")[0]
        short_title = " ".join(row.title.split())[:150]
        if not header.startswith(short_title + " | ") or len(header) <= len(short_title) + 3:
            bad_header += 1
        doc = docs.loc[row.doc_id]
        if (row.source, row.department, row.access_level, row.account, row.timestamp, row.why) != \
                (doc.source_type, doc.department, doc.access_level, doc.account, doc.timestamp, doc.why):
            bad_labels += 1
    check("FR-04", not missing_columns and bad_id == 0 and bad_header == 0 and bad_labels == 0
          and chunks.chunk_id.is_unique,
          f"missing columns: {missing_columns}, bad chunk_id: {bad_id}, text without 'title | part' header: "
          f"{bad_header}, labels different from the document: {bad_labels}, ids unique: {chunks.chunk_id.is_unique}")

    lengths = chunks.text.str.len()
    empty = int((chunks.text.str.split("\n", n=1).str[1].fillna("").str.strip() == "").sum())
    check("FR-04", lengths.max() <= 2000 and empty == 0 and 15_000 <= len(chunks) <= 40_000,
          f"{len(chunks):,} chunks (15,000-40,000), longest {lengths.max()} characters (<= 2,000), empty: {empty}")
    return chunks


def check_fr05(chunks, rerun):
    from pinecone import Pinecone
    from pinecone_text.sparse import BM25Encoder

    encoder_file = PROCESSED / "bm25_encoder.json"
    encoder_ok = False
    if encoder_file.exists():
        encoder = BM25Encoder().load(str(encoder_file))
        encoder_ok = len(encoder.encode_queries("gpu latency")["indices"]) > 0
    check("FR-05", encoder_ok, f"bm25_encoder.json exists and encodes a query: {encoder_ok}")

    pc = Pinecone(api_key=os.environ["PINECONE_API_KEY"])
    index = pc.index(name="redwood")

    def record_count():
        stats = index.describe_index_stats()
        return stats.namespaces["chunks"].vector_count if "chunks" in stats.namespaces else 0

    count = record_count()
    check("FR-05", count == len(chunks), f"index redwood / namespace chunks has {count:,} records, "
                                         f"chunks.parquet has {len(chunks):,}")

    query = [0.0] * 768
    query[0] = 1.0
    response = index.documents.search(namespace="chunks", top_k=200, include_fields=["access_level"],
                                      score_by=[{"type": "dense_vector", "field": "embedding", "values": query}],
                                      filter={"access_level": {"$eq": "public"}})
    levels = {match.get("access_level") for match in response.matches}
    check("FR-05", len(response.matches) > 0 and levels == {"public"},
          f"filtered search (access_level = public, top_k 200) returned {len(response.matches)} chunks, "
          f"levels {levels}")

    if rerun:
        run("pipeline/04_index.py")
        again = record_count()
        check("FR-05", again == len(chunks), f"re-ran 04_index.py: {again:,} records (no duplicates)")
    else:
        print("SKIP  FR-05 re-run (run with --rerun)")


def check_fr06():
    lines = (PROCESSED / "golden.jsonl").read_text(encoding="utf-8").strip().split("\n")
    rows = [json.loads(line) for line in lines]
    fields = ["question_id", "question_type", "question", "gold_doc_ids", "gold_answer", "answer_facts", "expected"]
    complete = all(all(field in row for field in fields) and sorted(row["expected"]) == sorted(USER_KEYS)
                   for row in rows)
    ae_only = sum(1 for row in rows if row["expected"]["ae"] == "answer" and row["expected"]["contractor"] == "refuse")
    not_found_ok = all(set(row["expected"].values()) == {"refuse"} for row in rows
                       if row["question_type"] == "info_not_found")
    check("FR-06", len(rows) == 500 and complete and not_found_ok and ae_only >= 20,
          f"{len(rows)} lines, all fields + 5 users on every line: {complete}, info_not_found all refuse: "
          f"{not_found_ok}, ae answers + contractor refuses: {ae_only} (>= 20)")

    # recompute expected with policy.allowed on the document labels
    users = {user["key"]: user for user in json.loads(Path("backend/app/users.json").read_text(encoding="utf-8"))}
    labels = pd.read_parquet(SLICE / "docs_labeled.parquet").set_index("doc_id")
    wrong = 0
    for row in rows:
        for key, user in users.items():
            should = "refuse"
            if row["question_type"] != "info_not_found":
                for doc_id in row["gold_doc_ids"]:
                    doc = labels.loc[doc_id]
                    chunk = {"access_level": doc.access_level, "department": doc.department, "account": doc.account}
                    if allowed(user, chunk):
                        should = "answer"
            if row["expected"][key] != should:
                wrong += 1
    check("FR-06", wrong == 0, f"expected matches policy.allowed on the gold documents: {wrong} mismatches")


if __name__ == "__main__":
    load_dotenv()
    rerun = "--rerun" in sys.argv
    check_fr01()
    check_fr02(rerun)
    check_fr03()
    chunks = check_fr04()
    check_fr05(chunks, rerun)
    check_fr06()
    print(f"\n{sum(results)} / {len(results)} checks passed")
    sys.exit(0 if all(results) else 1)
