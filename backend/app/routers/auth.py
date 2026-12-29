from __future__ import annotations

import hmac
import ipaddress
import json
import secrets
import time
from datetime import datetime, timezone
from urllib.parse import urlparse

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel
from sqlalchemy.orm import Session

from ..config import settings
from ..database import get_db
from ..models import WebAuthnCredential
from ..services.auth import (
    clear_session_cookie,
    get_current_admin,
    is_auth_enabled,
    require_admin,
    set_session_cookie,
)

router = APIRouter(prefix="/api/auth", tags=["auth"])

# Ephemeral in-memory WebAuthn challenges: challenge_id -> (challenge_bytes, rp_id, origin, expires_ts)
_CHALLENGES: dict[str, tuple[bytes, str, str, float]] = {}


def _cleanup_challenges() -> None:
    now = time.time()
    for k in [k for k, v in _CHALLENGES.items() if v[3] < now]:
        _CHALLENGES.pop(k, None)


def _extract_rp_and_origin(request: Request) -> tuple[str, str]:
    origin = request.headers.get("origin") or ""
    if origin:
        parsed = urlparse(origin)
        host = parsed.hostname or "localhost"
        clean_origin = f"{parsed.scheme}://{parsed.netloc}"
    else:
        host = request.url.hostname or "localhost"
        port = request.url.port
        scheme = request.url.scheme or "http"
        netloc = f"{host}:{port}" if port and port not in (80, 443) else host
        clean_origin = f"{scheme}://{netloc}"

    # WebAuthn RP ID cannot be a raw IP address; localhost / 127.0.0.1 maps to localhost when accessed locally
    rp_id = host
    try:
        ip = ipaddress.ip_address(host)
        if ip.is_loopback:
            rp_id = "localhost"
        else:
            raise HTTPException(
                400,
                f"浏览器的 Windows Hello (WebAuthn) 规范不支持纯局域网 IP ({host})，请通过 localhost 或局域网域名 + HTTPS 访问，或在浏览器中使用账号密码登录。",
            )
    except ValueError:
        pass
    return rp_id, clean_origin


class PasswordLoginRequest(BaseModel):
    username: str
    password: str


class WebAuthnRegisterVerifyRequest(BaseModel):
    challenge_id: str
    device_name: str = "Windows Hello"
    credential: dict


class WebAuthnLoginVerifyRequest(BaseModel):
    challenge_id: str
    credential: dict


@router.get("/status")
def auth_status(request: Request, db: Session = Depends(get_db)):
    user = get_current_admin(request)
    creds = db.query(WebAuthnCredential).order_by(WebAuthnCredential.created_at.desc()).all()
    return {
        "auth_enabled": is_auth_enabled(),
        "authenticated": user is not None,
        "username": user or "",
        "has_passkeys": len(creds) > 0,
        "passkeys": [
            {
                "id": c.id,
                "device_name": c.device_name,
                "rp_id": c.rp_id,
                "created_at": c.created_at.isoformat() if c.created_at else "",
                "last_used_at": c.last_used_at.isoformat() if c.last_used_at else "",
            }
            for c in creds
        ],
    }


@router.post("/login")
def password_login(req: PasswordLoginRequest, response: Response):
    if not is_auth_enabled():
        return {"ok": True, "username": settings.admin_username}
    user_ok = hmac.compare_digest(req.username.strip(), settings.admin_username.strip())
    pass_ok = hmac.compare_digest(req.password, settings.admin_password)
    if not (user_ok and pass_ok):
        raise HTTPException(401, "用户名或密码错误")
    set_session_cookie(response, settings.admin_username)
    return {"ok": True, "username": settings.admin_username}


@router.post("/logout")
def logout(response: Response):
    clear_session_cookie(response)
    return {"ok": True}


@router.post("/webauthn/register/options")
def webauthn_register_options(
    request: Request,
    _admin: str = Depends(require_admin),
    db: Session = Depends(get_db),
):
    from webauthn import generate_registration_options, options_to_json
    from webauthn.helpers import base64url_to_bytes
    from webauthn.helpers.structs import (
        AuthenticatorAttachment,
        AuthenticatorSelectionCriteria,
        PublicKeyCredentialDescriptor,
        ResidentKeyRequirement,
        UserVerificationRequirement,
    )

    _cleanup_challenges()
    rp_id, origin = _extract_rp_and_origin(request)
    existing = db.query(WebAuthnCredential).filter(WebAuthnCredential.rp_id == rp_id).all()
    exclude = [
        PublicKeyCredentialDescriptor(id=base64url_to_bytes(c.credential_id))
        for c in existing
    ]

    opts = generate_registration_options(
        rp_id=rp_id,
        rp_name="AnimeMediaTagger",
        user_id=settings.admin_username.encode("utf-8"),
        user_name=settings.admin_username,
        user_display_name=f"{settings.admin_username} (管理员)",
        exclude_credentials=exclude,
        authenticator_selection=AuthenticatorSelectionCriteria(
            authenticator_attachment=AuthenticatorAttachment.PLATFORM,
            resident_key=ResidentKeyRequirement.PREFERRED,
            user_verification=UserVerificationRequirement.REQUIRED,
        ),
    )

    cid = secrets.token_urlsafe(16)
    _CHALLENGES[cid] = (opts.challenge, rp_id, origin, time.time() + 180)
    return {"challenge_id": cid, "options": json.loads(options_to_json(opts))}


@router.post("/webauthn/register/verify")
def webauthn_register_verify(
    req: WebAuthnRegisterVerifyRequest,
    _admin: str = Depends(require_admin),
    db: Session = Depends(get_db),
):
    from webauthn import verify_registration_response
    from webauthn.helpers import bytes_to_base64url

    _cleanup_challenges()
    entry = _CHALLENGES.pop(req.challenge_id, None)
    if not entry:
        raise HTTPException(400, "验证已过期，请重试")
    challenge, rp_id, origin, _exp = entry

    try:
        verified = verify_registration_response(
            credential=req.credential,
            expected_challenge=challenge,
            expected_rp_id=rp_id,
            expected_origin=origin,
            require_user_verification=True,
        )
    except Exception as exc:
        raise HTTPException(400, f"Windows Hello 绑定校验失败: {exc}") from exc

    cred_b64 = bytes_to_base64url(verified.credential_id)
    row = WebAuthnCredential(
        credential_id=cred_b64,
        public_key=verified.credential_public_key,
        sign_count=verified.sign_count,
        device_name=req.device_name.strip() or "Windows Hello",
        rp_id=rp_id,
    )
    db.add(row)
    db.commit()
    return {"ok": True, "id": row.id, "device_name": row.device_name}


@router.post("/webauthn/login/options")
def webauthn_login_options(request: Request, db: Session = Depends(get_db)):
    from webauthn import generate_authentication_options, options_to_json
    from webauthn.helpers import base64url_to_bytes
    from webauthn.helpers.structs import PublicKeyCredentialDescriptor, UserVerificationRequirement

    _cleanup_challenges()
    rp_id, origin = _extract_rp_and_origin(request)
    creds = db.query(WebAuthnCredential).filter(WebAuthnCredential.rp_id == rp_id).all()
    if not creds:
        raise HTTPException(404, f"当前域名 ({rp_id}) 尚未绑定 Windows Hello，请先用账号密码登录后绑定。")

    opts = generate_authentication_options(
        rp_id=rp_id,
        allow_credentials=[PublicKeyCredentialDescriptor(id=base64url_to_bytes(c.credential_id)) for c in creds],
        user_verification=UserVerificationRequirement.REQUIRED,
    )
    cid = secrets.token_urlsafe(16)
    _CHALLENGES[cid] = (opts.challenge, rp_id, origin, time.time() + 180)
    return {"challenge_id": cid, "options": json.loads(options_to_json(opts))}


@router.post("/webauthn/login/verify")
def webauthn_login_verify(
    req: WebAuthnLoginVerifyRequest,
    response: Response,
    db: Session = Depends(get_db),
):
    from webauthn import verify_authentication_response

    _cleanup_challenges()
    entry = _CHALLENGES.pop(req.challenge_id, None)
    if not entry:
        raise HTTPException(400, "验证已过期，请重试")
    challenge, rp_id, origin, _exp = entry

    cred_id = str(req.credential.get("id") or req.credential.get("rawId") or "")
    row = db.query(WebAuthnCredential).filter(WebAuthnCredential.credential_id == cred_id).first()
    if not row:
        raise HTTPException(404, "未找到对应的 Windows Hello 凭据")

    try:
        verified = verify_authentication_response(
            credential=req.credential,
            expected_challenge=challenge,
            expected_rp_id=rp_id,
            expected_origin=origin,
            credential_public_key=row.public_key,
            credential_current_sign_count=row.sign_count,
            require_user_verification=True,
        )
    except Exception as exc:
        raise HTTPException(401, f"Windows Hello 验证失败: {exc}") from exc

    row.sign_count = verified.new_sign_count
    row.last_used_at = datetime.now(timezone.utc)
    db.commit()

    set_session_cookie(response, settings.admin_username)
    return {"ok": True, "username": settings.admin_username, "device_name": row.device_name}


@router.delete("/webauthn/{cred_id}")
def delete_webauthn_credential(
    cred_id: int,
    _admin: str = Depends(require_admin),
    db: Session = Depends(get_db),
):
    row = db.get(WebAuthnCredential, cred_id)
    if row:
        db.delete(row)
        db.commit()
    return {"ok": True}
