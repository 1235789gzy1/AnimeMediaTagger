from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
import time
from pathlib import Path
from typing import Any

from fastapi import HTTPException, Request, Response

from ..config import settings

SESSION_COOKIE = "amt_session"
_CACHED_SECRET: bytes | None = None


def is_auth_enabled() -> bool:
    return bool(settings.admin_password and settings.admin_password.strip())


def _get_secret() -> bytes:
    global _CACHED_SECRET
    if _CACHED_SECRET is not None:
        return _CACHED_SECRET
    if settings.auth_secret:
        _CACHED_SECRET = settings.auth_secret.encode("utf-8")
        return _CACHED_SECRET
    secret_file = Path(settings.data_dir) / ".auth_secret"
    secret_file.parent.mkdir(parents=True, exist_ok=True)
    if secret_file.exists():
        raw = secret_file.read_text(encoding="utf-8").strip()
        if raw:
            _CACHED_SECRET = raw.encode("utf-8")
            return _CACHED_SECRET
    gen = secrets.token_hex(32)
    secret_file.write_text(gen, encoding="utf-8")
    _CACHED_SECRET = gen.encode("utf-8")
    return _CACHED_SECRET


def create_session_token(username: str) -> str:
    exp = int(time.time()) + max(1, settings.session_expire_hours) * 3600
    payload = {"u": username, "exp": exp, "n": secrets.token_hex(8)}
    raw = base64.urlsafe_b64encode(json.dumps(payload, separators=(",", ":")).encode("utf-8")).decode("ascii")
    sig = hmac.new(_get_secret(), raw.encode("ascii"), hashlib.sha256).hexdigest()
    return f"{raw}.{sig}"


def verify_session_token(token: str) -> dict[str, Any] | None:
    if not token or "." not in token:
        return None
    raw, sig = token.rsplit(".", 1)
    expected = hmac.new(_get_secret(), raw.encode("ascii"), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(sig, expected):
        return None
    try:
        payload = json.loads(base64.urlsafe_b64decode(raw.encode("ascii")).decode("utf-8"))
        if int(payload.get("exp", 0)) < int(time.time()):
            return None
        return payload
    except Exception:
        return None


def set_session_cookie(response: Response, username: str) -> str:
    token = create_session_token(username)
    # No max_age/expires -> true browser session cookie (automatically cleared when browser closes!)
    response.set_cookie(
        key=SESSION_COOKIE,
        value=token,
        httponly=True,
        samesite="lax",
        path="/",
    )
    return token


def clear_session_cookie(response: Response) -> None:
    response.delete_cookie(key=SESSION_COOKIE, path="/")


def get_current_admin(request: Request) -> str | None:
    if not is_auth_enabled():
        return settings.admin_username or "admin"

    # 1. Static API Token (Bearer) for Telegram Bot / external scripts
    auth_header = request.headers.get("authorization", "")
    if auth_header.lower().startswith("bearer "):
        bearer = auth_header[7:].strip()
        if settings.api_token and hmac.compare_digest(bearer, settings.api_token):
            return settings.admin_username
        payload = verify_session_token(bearer)
        if payload:
            return str(payload.get("u", settings.admin_username))

    # 2. HttpOnly Session Cookie
    cookie_tok = request.cookies.get(SESSION_COOKIE, "")
    payload = verify_session_token(cookie_tok)
    if payload:
        return str(payload.get("u", settings.admin_username))
    return None


def require_admin(request: Request) -> str:
    user = get_current_admin(request)
    if not user:
        raise HTTPException(
            status_code=401,
            detail="此操作需要管理员登录（可使用账号密码或 Windows Hello 解锁）",
        )
    return user
