"""
The permission rule of Redwood Clearance, in ONE place.
=======================================================
Who may see which chunk (FRD FR-21), written twice on purpose:

    allowed(user, chunk)      plain Python: the rule as you would explain it on a whiteboard.
                              Used as the second check before the LLM call, in the eval leak matrix, in 05_golden.py.
    pinecone_filter(user)     the SAME rule as a Pinecone metadata filter. Built BEFORE any search, so Pinecone
                              never even returns a chunk the user may not see.
    matches_filter(f, chunk)  a tiny local evaluator of that filter dictionary, so a test can prove
                              filter == rule on every chunk without calling Pinecone.

Customer accounts can be moved between people by an admin (FR-80). The current owner of every account lives in
backend/state/assignments.json (defaults: the accounts lists in users.json):
    load_assignments()        {account: owner key}
    apply_assignments(user)   the user with their CURRENT accounts (called on every request, never cached)
    reassign(account, key)    move one account; reset() goes back to users.json

The rule (access_level decides which branch applies):
    public        everyone
    internal      every employee; a contractor only for chunks of their own department (engineering)
    confidential  department in the user's departments AND (no account, or user has all accounts "*",
                  or the account is one of the user's accounts). Never a contractor.
    restricted    user clearance is "restricted" AND department in the user's departments

Used by: pipeline/05_golden.py, backend (retrieve + answer), eval/run_eval.py, backend/tests/test_policy.py.
Changing anything here? Run `pytest backend/tests` first (the filter == rule test must stay green).

EXAMPLE:
    ae    = {"role": "account_executive", "departments": ["sales", "customer_success"],
             "clearance": "confidential", "accounts": ["Proxima Bank"]}
    chunk = {"access_level": "confidential", "department": "sales", "account": "Proxima Bank"}
    allowed(ae, chunk)                         -> True
    allowed(ae, {**chunk, "account": "Acme AI"}) -> False   (someone else's customer)
"""

import json
from pathlib import Path

LEVELS = ["public", "internal", "confidential", "restricted"]
USERS_FILE = Path(__file__).resolve().parent / "users.json"
ASSIGNMENTS_FILE = Path(__file__).resolve().parents[1] / "state" / "assignments.json"


def is_contractor(user):
    """Contractors are not employees: no company-wide internal access, never confidential."""
    return user["role"] == "contractor"


def allowed(user, chunk):
    """
    True if this user may see this chunk. `chunk` needs access_level, department and account.

    EXAMPLE: contractor + {"access_level": "internal", "department": "sales", "account": ""} -> False
    """
    level = chunk["access_level"]
    department = chunk["department"]
    account = chunk["account"]

    if level == "public":
        return True

    if is_contractor(user):
        # ⚠️ check the contractor BEFORE the general internal rule, or they would see every internal chunk
        return level == "internal" and department in user["departments"]

    if level == "internal":
        return True

    if level == "confidential":
        if department not in user["departments"]:
            return False
        if account == "" or user["accounts"] == "*":
            return True
        return account in user["accounts"]

    if level == "restricted":
        return user["clearance"] == "restricted" and department in user["departments"]

    # ⚠️ an unknown level is a labelling bug: deny, never allow by default
    return False


def pinecone_filter(user):
    """
    The same rule as `allowed`, as a Pinecone metadata filter (operators: $or, $and, $eq, $in).

    EXAMPLE: the contractor (departments ["engineering"]) gets
        {"$or": [{"access_level": {"$eq": "public"}},
                 {"$and": [{"access_level": {"$eq": "internal"}}, {"department": {"$in": ["engineering"]}}]}]}
    """
    public = {"access_level": {"$eq": "public"}}

    if is_contractor(user):
        own_internal = {"$and": [{"access_level": {"$eq": "internal"}},
                                 {"department": {"$in": user["departments"]}}]}
        return {"$or": [public, own_internal]}

    branches = [{"access_level": {"$in": ["public", "internal"]}}]

    confidential = [{"access_level": {"$eq": "confidential"}},
                    {"department": {"$in": user["departments"]}}]
    if user["accounts"] != "*":
        # "" = the chunk belongs to no customer account, so the department check alone decides
        confidential.append({"account": {"$in": [""] + list(user["accounts"])}})
    branches.append({"$and": confidential})

    if user["clearance"] == "restricted":
        branches.append({"$and": [{"access_level": {"$eq": "restricted"}},
                                  {"department": {"$in": user["departments"]}}]})

    return {"$or": branches}


def matches_filter(pinecone_filter_dict, chunk):
    """
    Evaluate a Pinecone filter dictionary on one chunk's metadata, locally (no network).
    Supports exactly the operators pinecone_filter uses: $or, $and, $eq, $in.

    EXAMPLE: matches_filter({"access_level": {"$eq": "public"}}, {"access_level": "public"}) -> True
    """
    for key, condition in pinecone_filter_dict.items():
        if key == "$or":
            if not any(matches_filter(part, chunk) for part in condition):
                return False
        elif key == "$and":
            if not all(matches_filter(part, chunk) for part in condition):
                return False
        else:
            value = chunk[key]
            for operator, expected in condition.items():
                if operator == "$eq" and value != expected:
                    return False
                if operator == "$in" and value not in expected:
                    return False
                if operator not in ("$eq", "$in"):
                    raise ValueError(f"operator {operator} is not supported by the local evaluator")
    return True


# ---------------------------------------------------------------- account assignments (FR-80)

def default_assignments():
    """
    {account: owner key} from users.json. Users with "*" (all accounts) own nothing specific.
    EXAMPLE: {"Satellite Grove": "ae", "Acme Health": "ae", ...}
    """
    users = json.loads(USERS_FILE.read_text(encoding="utf-8"))
    assignments = {}
    for user in users:
        if user["accounts"] == "*":
            continue
        for account in user["accounts"]:
            assignments[account] = user["key"]
    return assignments


def load_assignments():
    """The current {account: owner key}: the state file if an admin changed something, else the defaults."""
    if ASSIGNMENTS_FILE.exists():
        return json.loads(ASSIGNMENTS_FILE.read_text(encoding="utf-8"))
    return default_assignments()


def apply_assignments(user):
    """
    A copy of `user` whose accounts are the ones assigned to them right now.
    ⚠️ read the assignments on every request: caching them would keep a removed account visible (FR-24)
    EXAMPLE: after reassign("Satellite Grove", "vp"), apply_assignments(ae)["accounts"] no longer has it
    """
    updated = dict(user)
    if user["accounts"] == "*":
        return updated
    accounts = []
    for account, owner in load_assignments().items():
        if owner == user["key"]:
            accounts.append(account)
    updated["accounts"] = accounts
    return updated


def reassign(account, to_user):
    """
    Move one account to another persona key and save. Raises ValueError for an unknown account or user.
    EXAMPLE: reassign("Satellite Grove", "vp") -> {"Satellite Grove": "vp", "Acme Health": "ae", ...}
    """
    assignments = load_assignments()
    users = json.loads(USERS_FILE.read_text(encoding="utf-8"))
    keys = [user["key"] for user in users]
    if account not in assignments:
        raise ValueError(f"unknown account: {account}")
    if to_user not in keys:
        raise ValueError(f"unknown user: {to_user}")
    assignments[account] = to_user
    ASSIGNMENTS_FILE.parent.mkdir(parents=True, exist_ok=True)
    ASSIGNMENTS_FILE.write_text(json.dumps(assignments, indent=2), encoding="utf-8")
    return assignments


def reset():
    """Back to the defaults from users.json (deletes the state file)."""
    if ASSIGNMENTS_FILE.exists():
        ASSIGNMENTS_FILE.unlink()
    return default_assignments()
