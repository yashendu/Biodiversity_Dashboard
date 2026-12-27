"""Role-based access control with local PBKDF2 hashed accounts (no DB write path).

Phase 1 personas:
  - administrator : full access (current public access + declared admin capabilities)
  - site_moderator: public access + data-validation capability
  - general_user  : public read-only access (unauthenticated landing page)

The accounts file is gitignored and never committed; secrets are provisioned with
`python -m app.auth` (PBKDF2-HMAC-SHA256, per-user random salt).
"""
from __future__ import annotations

import argparse
import base64
import getpass
import hashlib
import hmac
import json
import logging
import os
import secrets
import sys
import time
from datetime import timedelta
from pathlib import Path

from flask import g, session
from flask.sessions import SecureCookieSessionInterface

from .config import ROOT

log = logging.getLogger(__name__)

PBKDF2_ITERATIONS = 600_000
SCHEME = "pbkdf2_sha256"
ROLES = {
    "administrator": "Administrator — Full access",
    "site_moderator": "Site-Moderator — Validate data over general access",
    "general_user": "General user — View data",
}
CAPABILITIES = {
    "view_data": ("View dashboard, map, species cards and exports",
                  ("administrator", "site_moderator", "general_user")),
    "validate_data": ("Validate / moderate source data and DQ flags",
                      ("administrator", "site_moderator")),
    "manage_users": ("Provision and rotate portal accounts",
                     ("administrator",)),
    "manage_config": ("Manage mappings, DQ rules and deployment config",
                      ("administrator",)),
    "view_audit": ("Inspect provenance and audit events",
                   ("administrator",)),
}
_DUMMY_HASH = f"{SCHEME}${PBKDF2_ITERATIONS}$AAAAAAAAAAAAAAAAAAAAAA$" + "A" * 44


def resolve_path(value: str | None, default: str) -> Path:
    p = Path(value or default)
    return p if p.is_absolute() else ROOT / p


def accounts_path(cfg: dict | None = None) -> Path:
    sec = (cfg or {}).get("security", {})
    override = os.environ.get("BIODIV_ACCOUNTS_FILE")
    return resolve_path(override or sec.get("accounts_file"), "data/accounts.json")


def session_key_path(cfg: dict | None = None) -> Path:
    sec = (cfg or {}).get("security", {})
    override = os.environ.get("BIODIV_SESSION_KEY_FILE")
    return resolve_path(override or sec.get("session_key_file"), "data/session.key")


def hash_password(password: str, iterations: int = PBKDF2_ITERATIONS) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, iterations)
    return f"{SCHEME}${iterations}${base64.b64encode(salt).decode()}${base64.b64encode(digest).decode()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        scheme, iters, salt_b64, digest_b64 = stored.split("$")
        if scheme != SCHEME:
            return False
        expected = base64.b64decode(digest_b64)
        actual = hashlib.pbkdf2_hmac(
            "sha256", password.encode("utf-8"), base64.b64decode(salt_b64), int(iters))
        return hmac.compare_digest(actual, expected)
    except (ValueError, TypeError):
        return False


def load_accounts(path: Path | None = None) -> dict:
    p = path or accounts_path()
    if not p.exists():
        return {}
    try:
        doc = json.loads(p.read_text(encoding="utf-8"))
        return doc if isinstance(doc, dict) else {}
    except (OSError, ValueError) as exc:
        log.error("Could not read accounts file %s: %s", p, exc)
        return {}


def save_accounts(accounts: dict, path: Path | None = None) -> None:
    p = path or accounts_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(str(p), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        json.dump(accounts, fh, indent=2, sort_keys=True)
        fh.write("\n")


def capabilities_for(role: str) -> list[str]:
    return [name for name, (_, roles) in CAPABILITIES.items() if role in roles]


class BiodivSessionInterface(SecureCookieSessionInterface):
    """Mark session cookies Secure whenever the request arrived over HTTPS (proxy-aware)."""

    def get_cookie_secure(self, app):
        if getattr(g, "biodiv_https", False):
            return True
        return bool(app.config.get("SESSION_COOKIE_SECURE"))


def init_session(app, cfg: dict) -> None:
    """Configure signed session cookies with a locally persisted or env secret."""
    env_secret = os.environ.get("BIODIV_SECRET_KEY", "").strip()
    if env_secret:
        secret = env_secret
    else:
        p = session_key_path(cfg)
        p.parent.mkdir(parents=True, exist_ok=True)
        if p.exists():
            secret = p.read_text(encoding="utf-8").strip()
        else:
            secret = secrets.token_hex(32)
            fd = os.open(str(p), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(secret + "\n")
    app.secret_key = secret
    app.session_interface = BiodivSessionInterface()
    sec = cfg.get("security", {})
    app.config["PERMANENT_SESSION_LIFETIME"] = timedelta(
        hours=int(sec.get("session_lifetime_hours", 8)))
    app.config["SESSION_COOKIE_HTTPONLY"] = True
    app.config["SESSION_COOKIE_SAMESITE"] = "Lax"
    app.config["SESSION_COOKIE_SECURE"] = os.environ.get("BIODIV_COOKIE_SECURE", "").lower() in ("1", "true")


def csrf_token() -> str:
    if "csrf_token" not in session:
        session["csrf_token"] = secrets.token_urlsafe(32)
    return session["csrf_token"]


def valid_csrf(token: str | None) -> bool:
    expected = session.get("csrf_token")
    return bool(expected and token and hmac.compare_digest(str(expected), str(token)))


def authenticate(username: str, password: str, path: Path | None = None) -> dict | None:
    accounts = load_accounts(path)
    rec = accounts.get(username)
    if not isinstance(rec, dict) or rec.get("role") not in ROLES or not rec.get("active", True):
        verify_password(password, _DUMMY_HASH)
        return None
    if not verify_password(password, rec.get("password_hash", "")):
        return None
    return {"username": username, "role": rec["role"],
            "verifier": rec["password_hash"][:64]}


def current_user(cfg: dict | None = None) -> dict | None:
    auth = session.get("auth")
    if not isinstance(auth, dict):
        return None
    username, role, verifier = auth.get("username"), auth.get("role"), auth.get("verifier")
    if role not in ROLES or not isinstance(username, str):
        return None
    rec = load_accounts(accounts_path(cfg)).get(username)
    if not isinstance(rec, dict) or not rec.get("active", True) or rec.get("role") != role:
        return None
    if not hmac.compare_digest(str(rec.get("password_hash", ""))[:64], str(verifier)):
        return None
    return {"username": username, "role": role, "capabilities": capabilities_for(role)}


def has_capability(user: dict | None, capability: str) -> bool:
    return bool(user and capability in user.get("capabilities", []))


class LoginThrottle:
    """In-memory per-(ip, username) throttle; resets on process restart."""

    def __init__(self, max_attempts: int = 5, window_s: int = 900):
        self.max_attempts = max_attempts
        self.window_s = window_s
        self._attempts: dict[tuple[str, str], list[float]] = {}

    def blocked(self, ip: str, username: str) -> bool:
        now = time.monotonic()
        key = (ip, username.strip().lower())
        recent = [t for t in self._attempts.get(key, []) if now - t < self.window_s]
        self._attempts[key] = recent
        return len(recent) >= self.max_attempts

    def record(self, ip: str, username: str) -> None:
        key = (ip, username.strip().lower())
        self._attempts.setdefault(key, []).append(time.monotonic())

    def clear(self, ip: str, username: str) -> None:
        self._attempts.pop((ip, username.strip().lower()), None)


def _prompt_password() -> str:
    return getpass.getpass("Password: ")


def _main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Manage local hashed Admin Portal accounts")
    sub = parser.add_subparsers(dest="cmd", required=True)

    sub.add_parser("init", help="Create an empty accounts file if missing")

    p_add = sub.add_parser("add-user", help="Create or replace a user with a hashed password")
    p_add.add_argument("username")
    p_add.add_argument("--role", choices=sorted(ROLES), required=True)
    p_add.add_argument("--generate", action="store_true", help="Generate and print a strong password once")

    p_rot = sub.add_parser("rotate-password", help="Replace a user's password hash")
    p_rot.add_argument("username")
    p_rot.add_argument("--generate", action="store_true")

    p_del = sub.add_parser("remove-user", help="Remove a user")
    p_del.add_argument("username")

    sub.add_parser("list", help="List usernames and roles (never hashes)")

    args = parser.parse_args(argv)
    path = accounts_path()
    accounts = load_accounts(path)

    if args.cmd == "init":
        if not path.exists():
            save_accounts(accounts, path)
            print(f"Created {path}")
        else:
            print(f"Already exists: {path}")
        return 0

    if args.cmd == "list":
        for name, rec in sorted(accounts.items()):
            print(f"{name}\t{rec.get('role')}\tactive={rec.get('active', True)}")
        return 0

    if args.cmd == "remove-user":
        if args.username not in accounts:
            print(f"Unknown user: {args.username}", file=sys.stderr)
            return 1
        del accounts[args.username]
        save_accounts(accounts, path)
        print(f"Removed {args.username}")
        return 0

    if args.cmd in ("add-user", "rotate-password"):
        if args.cmd == "add-user":
            if not args.username.isidentifier() or len(args.username) > 40:
                print("Username must be <=40 chars and alphanumeric/underscore", file=sys.stderr)
                return 1
            if args.username in accounts:
                print(f"User already exists: {args.username} (use rotate-password)", file=sys.stderr)
                return 1
        elif args.username not in accounts:
            print(f"Unknown user: {args.username}", file=sys.stderr)
            return 1

        if args.generate:
            password = secrets.token_urlsafe(18)
        else:
            password = _prompt_password()
            if len(password) < 12:
                print("Password must be at least 12 characters", file=sys.stderr)
                return 1

        role = args.role if args.cmd == "add-user" else accounts[args.username]["role"]
        accounts[args.username] = {"role": role, "password_hash": hash_password(password), "active": True}
        save_accounts(accounts, path)
        print(f"Saved {args.username} ({role}) in {path}")
        if args.generate:
            print(f"ONE-TIME PASSWORD for {args.username}: {password}")
        return 0

    return 1


if __name__ == "__main__":
    raise SystemExit(_main())
