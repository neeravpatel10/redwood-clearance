"""
Who is asking? Passwords, login tokens (JWT) and the `current_user` dependency of every protected endpoint.
=========================================================================================================
1. Passwords are never stored: users.json keeps a PBKDF2-SHA256 hash (Python's hashlib, no extra package).
       stored format:  pbkdf2_sha256$<iterations>$<salt hex>$<hash hex>
2. A successful login returns a JWT signed with AUTH_SECRET (HS256, valid 8 hours). It carries only the persona
   key; the permissions are looked up again on EVERY request, so an account reassignment takes effect at once.
3. `current_user` (a FastAPI dependency) reads "Authorization: Bearer <token>", checks it and returns the user
   profile with the current account assignments applied (policy.apply_assignments).

EXAMPLE:
    hash_password("redwood-demo")  -> "pbkdf2_sha256$600000$9f2c...$4b1e..."
    verify_password("redwood-demo", that_string) -> True
    token = create_token("ae")     -> "eyJhbGciOiJIUzI1NiIs..."
    decode_token(token)            -> "ae"
    profile(find_user("ae"))       -> {"key": "ae", "username": "ben.carter", "accounts": ["Satellite Grove", ...], ...}
"""
import hashlib
import hmac
import json
import secrets
from datetime import datetime, timedelta, timezone

import jwt
from fastapi import Depends, HTTPException
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from app import config
from app.policy import apply_assignments

ITERATIONS = 600_000         # OWASP 2023+ recommendation for PBKDF2-SHA256


def hash_password(password):
    salt = secrets.token_bytes(16)       # a new random salt per user: equal passwords get different hashes
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, ITERATIONS)
    return f"pbkdf2_sha256${ITERATIONS}${salt.hex()}${digest.hex()}"


def verify_password(password, stored):
    algorithm, iterations, salt_hex, hash_hex = stored.split("$")
    if algorithm != "pbkdf2_sha256":
        return False
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), bytes.fromhex(salt_hex), int(iterations))
    # ⚠️ compare_digest takes the same time whether the first or the last byte differs (no timing leak)
    return hmac.compare_digest(digest.hex(), hash_hex)


# ---------------------------------------------------------------- users

def load_users():
    """The 5 personas from users.json (with password hashes: never send these to the browser)."""
    return json.loads(config.USERS_FILE.read_text(encoding="utf-8"))


def find_user(key=None, username=None):
    """One persona by key ("ae") or by username ("ben.carter"); None if there is no such user."""
    for user in load_users():
        if key is not None and user["key"] == key:
            return user
        if username is not None and user["username"] == username:
            return user
    return None


def profile(user):
    """
    The user as the API returns it: no password hash, current account assignments applied.
    EXAMPLE: {"key": "ae", "username": "ben.carter", "display_name": "Ben Carter", "role": "account_executive",
              "departments": ["sales", "customer_success"], "clearance": "confidential",
              "accounts": ["Satellite Grove", ...], "is_admin": false, "title": "Senior Account Executive"}
    """
    public = {}
    for field, value in user.items():
        if field != "password_hash":
            public[field] = value
    return apply_assignments(public)


# ---------------------------------------------------------------- tokens

def create_token(key, hours=config.TOKEN_HOURS):
    """A signed JWT for one persona key. `hours` can be negative in tests (an already expired token)."""
    expires = datetime.now(timezone.utc) + timedelta(hours=hours)
    payload = {"sub": key, "exp": expires}
    return jwt.encode(payload, config.AUTH_SECRET, algorithm="HS256")


def decode_token(token):
    """
    The persona key inside a valid token, or None (bad signature, expired, garbage).
    ⚠️ always pass algorithms=[...]: never let the token itself choose how it is checked ("alg": "none" attack)
    """
    try:
        payload = jwt.decode(token, config.AUTH_SECRET, algorithms=["HS256"], options={"require": ["exp"]})
    except jwt.InvalidTokenError:            # also covers ExpiredSignatureError
        return None
    return payload.get("sub")


bearer = HTTPBearer(auto_error=False)        # auto_error=False: we answer 401 ourselves (FastAPI would say 403)


def current_user(credentials: HTTPAuthorizationCredentials = Depends(bearer)):
    """FastAPI dependency: the signed-in user (profile with current assignments) or 401."""
    if credentials is None:
        raise HTTPException(status_code=401, detail="Not authenticated")
    key = decode_token(credentials.credentials)
    user = None
    if key is not None:
        user = find_user(key=key)
    if user is None:
        raise HTTPException(status_code=401, detail="Invalid or expired token")
    return profile(user)


def admin_user(user=Depends(current_user)):
    """FastAPI dependency for /admin/*: signed in AND admin, else 403."""
    if not user["is_admin"]:
        raise HTTPException(status_code=403, detail="Admin only")
    return user
