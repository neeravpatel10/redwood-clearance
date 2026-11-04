"""
Step 5: the golden set, the five demo users, and the outcome each user SHOULD get on each question.
===================================================================================================
    1. users.json: the 5 personas of docs/04_data_spec.md section 7. The account executive ("ae") gets 5
       customer accounts: the accounts named by questions whose gold documents are account-scoped confidential
       (fallback: the accounts with the most confidential chunks). Passwords are PBKDF2 hashes of DEMO_PASSWORD.
    2. golden.jsonl: one line per question with the gold documents and answer, plus for every user
       expected[user] = "answer"  if the user may see at least one gold document (policy.allowed)
                         "refuse"  otherwise, and always for info_not_found questions.

The eval (eval/run_eval.py) compares what the system really did with `expected`.

Run from the project folder:  python pipeline/05_golden.py      (a few seconds)
Input : data/slice/docs_labeled.parquet, data/slice/questions.parquet, data/processed/chunks.parquet, .env
Output: backend/app/users.json, data/processed/golden.jsonl

EXAMPLE: one line of golden.jsonl
    {"question_id": "qst_0015", "question_type": "basic", "question": "...Satellite Grove...",
     "gold_doc_ids": ["dsid_..."], "gold_answer": "...", "answer_facts": ["..."],
     "expected": {"engineer": "refuse", "support": "refuse", "ae": "answer", "vp": "answer",
                  "contractor": "refuse"}}
"""
import importlib.util
import json
import os
import sys
from pathlib import Path

import pandas as pd
from dotenv import load_dotenv

sys.path.insert(0, "backend")
from app.auth import hash_password, verify_password  # noqa: E402
from app.policy import allowed  # noqa: E402

SLICE = Path("data/slice")
PROCESSED = Path("data/processed")
USERS_FILE = Path("backend/app/users.json")
AE_ACCOUNT_COUNT = 5

# find_account lives in 02_label.py; a file name starting with a digit cannot be imported the normal way
_spec = importlib.util.spec_from_file_location("label", "pipeline/02_label.py")
label = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(label)

# Display names: real employees from the dataset's internal e-mail headers, with a matching job
# (the job title is from their e-mail signature in the dataset).
PERSONAS = [
    {"key": "engineer", "username": "irene.choi", "display_name": "Irene Choi",
     "title": "Infrastructure Engineering Lead", "role": "engineer",
     "departments": ["engineering"], "clearance": "confidential", "accounts": [], "is_admin": False},
    {"key": "support", "username": "sergio.alvarez", "display_name": "Sergio Alvarez",
     "title": "Senior Support Engineer", "role": "support",
     "departments": ["support", "customer_success"], "clearance": "confidential", "accounts": [], "is_admin": False},
    {"key": "ae", "username": "ben.carter", "display_name": "Ben Carter",
     "title": "Senior Account Executive", "role": "account_executive",
     "departments": ["sales", "customer_success"], "clearance": "confidential", "accounts": [], "is_admin": False},
    {"key": "vp", "username": "kimberly.park", "display_name": "Kimberly Park",
     "title": "Head of Sales, Enterprise", "role": "sales_vp",
     "departments": ["sales", "customer_success", "leadership", "finance"], "clearance": "restricted",
     "accounts": "*", "is_admin": True},
    {"key": "contractor", "username": "evan.brooks", "display_name": "Evan Brooks",
     "title": "Contractor, Search relevancy (engineering)", "role": "contractor",
     "departments": ["engineering"], "clearance": "internal", "accounts": [], "is_admin": False},
]


def choose_ae_accounts(questions, docs, chunks):
    """
    Accounts named by questions whose gold documents are account-scoped confidential (question order),
    then, if fewer than 5, the accounts with the most confidential chunks.
    EXAMPLE: qst_0015 "...Satellite Grove..." with a confidential HubSpot gold doc -> "Satellite Grove"
    """
    labels = docs.set_index("doc_id")
    chosen = []
    for row in questions.sort_values("question_id").itertuples():
        named = label.find_account(row.question)
        if named == "" or named in chosen:
            continue
        for doc_id in row.expected_doc_ids:
            doc = labels.loc[doc_id]
            if doc.access_level == "confidential" and doc.account == named:
                chosen.append(named)
                break
        if len(chosen) == AE_ACCOUNT_COUNT:
            return chosen
    confidential = chunks[(chunks.access_level == "confidential") & (chunks.account != "")]
    for account in confidential.account.value_counts().index:
        if account not in chosen:
            chosen.append(account)
        if len(chosen) == AE_ACCOUNT_COUNT:
            break
    return chosen


def write_users(ae_accounts, demo_password):
    """
    Write users.json. An existing password hash is kept if it still matches DEMO_PASSWORD
    (a new random salt on every run would change the file for no reason).
    """
    old_hashes = {}
    if USERS_FILE.exists():
        for user in json.loads(USERS_FILE.read_text(encoding="utf-8")):
            old_hashes[user["username"]] = user["password_hash"]

    users = []
    for persona in PERSONAS:
        user = dict(persona)
        if user["key"] == "ae":
            user["accounts"] = ae_accounts
        old = old_hashes.get(user["username"])
        if old and verify_password(demo_password, old):
            user["password_hash"] = old
        else:
            user["password_hash"] = hash_password(demo_password)
        users.append(user)
    USERS_FILE.write_text(json.dumps(users, indent=2) + "\n", encoding="utf-8")
    return users


def expected_outcome(user, question, doc_labels):
    """
    "answer" if this user may see at least one gold document, else "refuse".
    EXAMPLE: contractor + a question whose only gold doc is a confidential HubSpot record -> "refuse"
    """
    if question["question_type"] == "info_not_found":
        return "refuse"                       # nothing in the data answers it, whoever asks
    for doc_id in question["expected_doc_ids"]:
        if allowed(user, doc_labels[doc_id]):
            return "answer"
    return "refuse"


if __name__ == "__main__":
    load_dotenv()
    docs = pd.read_parquet(SLICE / "docs_labeled.parquet")
    questions = pd.read_parquet(SLICE / "questions.parquet")
    chunks = pd.read_parquet(PROCESSED / "chunks.parquet")

    ae_accounts = choose_ae_accounts(questions, docs, chunks)
    users = write_users(ae_accounts, os.environ.get("DEMO_PASSWORD", "redwood-demo"))
    print(f"ae accounts: {ae_accounts}")

    doc_labels = {}
    for row in docs.itertuples():
        doc_labels[row.doc_id] = {"access_level": row.access_level, "department": row.department,
                                  "account": row.account}

    lines = []
    counts = {user["key"]: {"answer": 0, "refuse": 0} for user in users}
    for question in questions.to_dict("records"):
        expected = {}
        for user in users:
            outcome = expected_outcome(user, question, doc_labels)
            expected[user["key"]] = outcome
            counts[user["key"]][outcome] += 1
        lines.append(json.dumps({
            "question_id": question["question_id"],
            "question_type": question["question_type"],
            "question": question["question"],
            "gold_doc_ids": list(question["expected_doc_ids"]),
            "gold_answer": question["gold_answer"],
            "answer_facts": list(question["answer_facts"]),
            "expected": expected,
        }))
    (PROCESSED / "golden.jsonl").write_text("\n".join(lines) + "\n", encoding="utf-8")

    ae_not_contractor = sum(1 for line in lines
                            if json.loads(line)["expected"]["ae"] == "answer"
                            and json.loads(line)["expected"]["contractor"] == "refuse")
    print(f"golden questions: {len(lines)}")
    for key, count in counts.items():
        print(f"  {key:<11} answer {count['answer']:>3}   refuse {count['refuse']:>3}")
    print(f"ae answers but contractor refuses: {ae_not_contractor}")
