"""
Password hashing (backend/app/auth.py): the hash verifies, a wrong password does not, nothing is stored in plain text.
Run: pytest backend/tests/test_auth.py
"""
import json
from pathlib import Path

from app.auth import hash_password, verify_password


def test_hash_and_verify():
    stored = hash_password("redwood-demo")
    assert stored.startswith("pbkdf2_sha256$")
    assert "redwood-demo" not in stored
    assert verify_password("redwood-demo", stored)
    assert not verify_password("redwood-dem0", stored)


def test_same_password_gets_different_salts():
    assert hash_password("redwood-demo") != hash_password("redwood-demo")


def test_users_json_has_no_plain_passwords():
    users = json.loads(Path("backend/app/users.json").read_text(encoding="utf-8"))
    assert len(users) == 5
    for user in users:
        assert "password" not in user
        assert user["password_hash"].startswith("pbkdf2_sha256$")


# ---------------------------------------------------------------- JWT (FR-11, FR-13)
from app.auth import create_token, decode_token  # noqa: E402


def test_token_round_trip():
    assert decode_token(create_token("ae")) == "ae"


def test_expired_token_is_rejected():
    assert decode_token(create_token("ae", hours=-1)) is None


def test_invalid_tokens_are_rejected():
    assert decode_token("not-a-token") is None
    # the ae's signature glued onto a payload that says "vp": the signature no longer matches
    vp_header, vp_payload, _ = create_token("vp").split(".")
    ae_signature = create_token("ae").split(".")[2]
    assert decode_token(f"{vp_header}.{vp_payload}.{ae_signature}") is None
    import jwt
    forged = jwt.encode({"sub": "vp"}, "a-different-secret-of-at-least-32-bytes!", algorithm="HS256")
    assert decode_token(forged) is None


def test_token_without_exp_is_rejected():
    import jwt
    from app import auth, config
    no_expiry = jwt.encode({"sub": "engineer"}, config.AUTH_SECRET, algorithm="HS256")
    assert auth.decode_token(no_expiry) is None
    assert auth.decode_token(auth.create_token("engineer")) == "engineer"
