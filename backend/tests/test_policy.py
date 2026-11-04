"""
The permission rule (backend/app/policy.py), tested two ways:
  1. a truth table written out by hand from FRD FR-21 (level x department x account x each of the 5 users)
  2. filter == rule: on EVERY chunk in data/processed/chunks.parquet and for every user, the Pinecone filter
     (evaluated locally) lets a chunk through exactly when allowed() says True (FR-22)

Run from the project folder:  pytest backend/tests/test_policy.py
"""
import json
from pathlib import Path

import pandas as pd
import pytest

from app.policy import allowed, matches_filter, pinecone_filter

USERS = {user["key"]: user for user in json.loads(Path("backend/app/users.json").read_text(encoding="utf-8"))}
OWN = USERS["ae"]["accounts"][0]          # one of the ae's own customer accounts
OTHER = "Proxima Bank"                     # a customer that is NOT the ae's
CHUNKS_FILE = Path("data/processed/chunks.parquet")

# (access_level, department, account) -> who may see it, in the order engineer, support, ae, vp, contractor
TRUTH_TABLE = [
    (("public", "company", ""),                  [1, 1, 1, 1, 1]),
    (("public", "sales", ""),                    [1, 1, 1, 1, 1]),
    (("internal", "engineering", ""),            [1, 1, 1, 1, 1]),
    (("internal", "sales", ""),                  [1, 1, 1, 1, 0]),
    (("internal", "support", OTHER),             [1, 1, 1, 1, 0]),
    (("confidential", "engineering", ""),        [1, 0, 0, 0, 0]),   # never the contractor, even in engineering
    (("confidential", "sales", ""),              [0, 0, 1, 1, 0]),
    (("confidential", "sales", OWN),             [0, 0, 1, 1, 0]),
    (("confidential", "sales", OTHER),           [0, 0, 0, 1, 0]),   # someone else's customer
    (("confidential", "customer_success", ""),   [0, 1, 1, 1, 0]),
    (("confidential", "customer_success", OWN),  [0, 0, 1, 1, 0]),   # support needs the account too
    (("confidential", "customer_success", OTHER), [0, 0, 0, 1, 0]),
    (("restricted", "finance", ""),              [0, 0, 0, 1, 0]),
    (("restricted", "leadership", ""),           [0, 0, 0, 1, 0]),
    (("restricted", "people", ""),               [0, 0, 0, 0, 0]),   # nobody has people + restricted
    (("restricted", "engineering", ""),          [0, 0, 0, 0, 0]),   # engineer clearance is only confidential
    (("secret", "sales", ""),                    [0, 0, 0, 0, 0]),   # unknown level: deny
]
ORDER = ["engineer", "support", "ae", "vp", "contractor"]


def test_personas_are_set_up_as_the_spec_says():
    assert OTHER not in USERS["ae"]["accounts"]
    assert len(USERS["ae"]["accounts"]) == 5
    assert USERS["vp"]["accounts"] == "*"
    assert USERS["contractor"]["role"] == "contractor"


@pytest.mark.parametrize("labels, expected", TRUTH_TABLE)
def test_truth_table(labels, expected):
    level, department, account = labels
    chunk = {"access_level": level, "department": department, "account": account}
    for key, should_see in zip(ORDER, expected):
        assert allowed(USERS[key], chunk) == bool(should_see), f"{key} on {labels}"
        if level in ("public", "internal", "confidential", "restricted"):
            assert matches_filter(pinecone_filter(USERS[key]), chunk) == bool(should_see), f"filter {key} {labels}"


def test_filter_equals_rule_on_every_chunk():
    if not CHUNKS_FILE.exists():
        pytest.skip("run the pipeline first (data/processed/chunks.parquet)")
    chunks = pd.read_parquet(CHUNKS_FILE, columns=["chunk_id", "access_level", "department", "account"])
    rows = chunks.to_dict("records")
    for key, user in USERS.items():
        user_filter = pinecone_filter(user)
        mismatches = [row["chunk_id"] for row in rows if matches_filter(user_filter, row) != allowed(user, row)]
        assert mismatches == [], f"{key}: {len(mismatches)} chunks where filter != rule, e.g. {mismatches[:3]}"
    assert len(rows) > 15_000
