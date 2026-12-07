import base64
import io
import re
import secrets

import pyotp
import qrcode
import qrcode.image.svg
from fastapi import APIRouter, Depends, Header, Request, Response
from pydantic import BaseModel
from sqlmodel import Session, select

from .config import settings
from .db import get_session, permissions_for, role_id_for, sync_role_id
from .messages import fail
from .ratelimit import ip_limit
from .models import AuditLog, AuthSession, LoginLog, TwoFactorRecoveryCode, User, utcnow
from .security import (hash_password, minutes_from_now, new_token, session_expiry,
                       token_hash, verify_password)

router = APIRouter(prefix="/api/auth", tags=["auth"])
COOKIE = "insaf_session"
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
LANGS = ("roman_urdu", "en")
RECOVERY_CODE_COUNT = 10
_RECOVERY_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"  # 0/O aur 1/I jaan bujh kar nahi


class SignupIn(BaseModel):
    email: str
    password: str
    display_name: str = ""
    language: str = "roman_urdu"


class LoginIn(BaseModel):
    email: str
    password: str


class LangIn(BaseModel):
    language: str


def public_user(db: Session, u: User) -> dict:
    # Password hash ya lock ki tafseel kabhi bahar nahi jati.
    return {"id": u.id, "email": u.email, "display_name": u.display_name,
            "role": u.role, "role_id": role_id_for(db, u.role),
            "permissions": permissions_for(db, u.role),
            "language": u.language, "timezone": u.timezone}


def _start_session(db: Session, response: Response, user: User, pending: bool = False):
    token = new_token()
    db.add(AuthSession(token_hash=token_hash(token), user_id=user.id, pending_2fa=pending,
                       expires_at=session_expiry()))
    response.set_cookie(COOKIE, token, httponly=True, samesite="lax",
                        secure=settings.cookie_secure,
                        max_age=settings.session_days * 86400, path="/")


def _session_of(db: Session, request: Request) -> AuthSession | None:
    token = request.cookies.get(COOKIE)
    if not token:
        return None
    s = db.exec(select(AuthSession).where(AuthSession.token_hash == token_hash(token))).first()
    return s if s and s.expires_at > utcnow() else None


def current_user(request: Request, db: Session = Depends(get_session),
                 x_lang: str | None = Header(default=None)) -> User:
    s = _session_of(db, request)
    if s and not s.pending_2fa:  # 2FA adhoora ho to session kuch bhi access nahi kar sakti
        user = db.get(User, s.user_id)
        if user:
            return user
    raise fail(401, "not_logged_in", x_lang)


def pending_user(request: Request, db: Session = Depends(get_session),
                 x_lang: str | None = Header(default=None)) -> User:
    """2FA setup/verify ke liye: pending ya active dono session chal jati hai."""
    s = _session_of(db, request)
    if s:
        user = db.get(User, s.user_id)
        if user:
            return user
    raise fail(401, "2fa_not_started", x_lang)


def _log_login(db: Session, user: User | None, status: str, request: Request,
               email: str = "") -> None:
    db.add(LoginLog(user_id=user.id if user else None,
                    user_name=user.display_name if user else "",
                    user_email=user.email if user else email,
                    status=status,
                    ip_address=request.client.host if request.client else ""))


def _totp(user: User, secret: str) -> pyotp.TOTP:
    return pyotp.TOTP(secret)


def _new_recovery_codes(db: Session, user: User) -> list[str]:
    """Har setup par naye 10 one-time backup codes. DB mein sirf hash; plaintext ek hi baar milta hai."""
    for old in db.exec(select(TwoFactorRecoveryCode)
                       .where(TwoFactorRecoveryCode.user_id == user.id)).all():
        db.delete(old)
    codes = []
    for _ in range(RECOVERY_CODE_COUNT):
        raw = "".join(secrets.choice(_RECOVERY_ALPHABET) for _ in range(8))
        codes.append(f"{raw[:4]}-{raw[4:]}")
        db.add(TwoFactorRecoveryCode(user_id=user.id, code_hash=token_hash(raw)))
    return codes


def _normalize_recovery(code: str) -> str:
    return re.sub(r"[^A-Z0-9]", "", (code or "").upper())


def _setup_payload(db: Session, user: User, secret: str) -> dict:
    uri = _totp(user, secret).provisioning_uri(name=user.email, issuer_name=settings.totp_issuer)
    img = qrcode.make(uri, image_factory=qrcode.image.svg.SvgPathImage)
    buf = io.BytesIO()
    img.save(buf)
    qr = "data:image/svg+xml;base64," + base64.b64encode(buf.getvalue()).decode("ascii")
    codes = _new_recovery_codes(db, user)
    db.commit()  # codes turant mehfooz hon; plaintext sirf isi jawab mein jata hai
    return {"status": "2fa_setup", "otp_required": True, "secret": secret,
            "otpauth_url": uri, "qr_svg": qr, "recovery_codes": codes}


@router.post("/signup", status_code=201, dependencies=[Depends(ip_limit("signup", "signup_per_hour_ip", 3600))])
def signup(data: SignupIn, response: Response, db: Session = Depends(get_session)):
    lang = data.language if data.language in LANGS else "roman_urdu"
    email = data.email.strip().lower()
    if not EMAIL_RE.match(email):
        raise fail(422, "email_invalid", lang)
    if len(data.password) < 8:
        raise fail(422, "password_short", lang)
    if db.exec(select(User).where(User.email == email)).first():
        raise fail(409, "email_taken", lang)
    user = User(email=email, password_hash=hash_password(data.password),
                display_name=data.display_name.strip()[:80], language=lang)
    user.totp_secret = pyotp.random_base32() if settings.mfa_required else ""
    sync_role_id(db, user)  # naya signup hamesha 'user' role se juda
    db.add(user)
    db.commit()
    db.refresh(user)
    db.add(AuditLog(actor_id=user.id, action="signup"))
    if settings.mfa_required:  # account bana par 2FA setup ke baghair koi access nahi
        _start_session(db, response, user, pending=True)
        db.commit()
        return _setup_payload(db, user, user.totp_secret)
    _start_session(db, response, user)
    db.commit()
    return public_user(db, user)


@router.post("/login", dependencies=[Depends(ip_limit("login", "login_per_minute_ip", 60))])
def login(data: LoginIn, response: Response, request: Request, db: Session = Depends(get_session),
          x_lang: str | None = Header(default=None)):
    email = data.email.strip().lower()
    user = db.exec(select(User).where(User.email == email)).first()
    if user and user.locked_until and user.locked_until > utcnow():
        _log_login(db, user, "locked", request)
        db.commit()
        raise fail(429, "account_locked", x_lang or user.language)
    if not verify_password(data.password, user.password_hash if user else None):
        _log_login(db, user, "failed", request, email)
        if user:
            user.failed_logins += 1
            if user.failed_logins >= settings.max_failed_logins:
                user.locked_until = minutes_from_now(settings.lock_minutes)
                user.failed_logins = 0
                db.add(AuditLog(actor_id=user.id, action="account_locked"))
            db.add(user)
            db.commit()
        else:
            db.commit()
        raise fail(401, "login_failed", x_lang or (user.language if user else None))
    user.failed_logins = 0
    user.locked_until = None
    db.add(user)
    if settings.mfa_required:
        if not user.totp_secret:
            user.totp_secret = pyotp.random_base32()
        _start_session(db, response, user, pending=True)
        _log_login(db, user, "2fa_pending", request)
        db.add(AuditLog(actor_id=user.id, action="2fa_pending"))
        db.commit()
        if not user.is_2fa_enabled:
            return _setup_payload(db, user, user.totp_secret)
        return {"status": "2fa_required", "otp_required": True}
    db.add(AuditLog(actor_id=user.id, action="login"))
    _start_session(db, response, user)
    _log_login(db, user, "success", request)
    db.commit()
    return public_user(db, user)


class OtpIn(BaseModel):
    code: str


@router.post("/2fa/setup")
def setup_2fa(user: User = Depends(pending_user), db: Session = Depends(get_session),
              x_lang: str | None = Header(default=None)):
    lang = x_lang or user.language
    if user.is_2fa_enabled:
        raise fail(409, "2fa_already_enabled", lang)
    if not user.totp_secret:
        user.totp_secret = pyotp.random_base32()
        db.add(user)
        db.commit()
        db.refresh(user)
    return _setup_payload(db, user, user.totp_secret)


@router.post("/2fa/verify")
def verify_2fa(data: OtpIn, request: Request, user: User = Depends(pending_user),
               db: Session = Depends(get_session), x_lang: str | None = Header(default=None)):
    lang = x_lang or user.language
    code = re.sub(r"\D", "", data.code or "")
    if not user.totp_secret:
        raise fail(409, "2fa_not_started", lang)
    if len(code) != 6 or not _totp(user, user.totp_secret).verify(code, valid_window=1):
        _log_login(db, user, "2fa_failed", request)
        db.commit()
        raise fail(401, "otp_invalid", lang)
    first_time = not user.is_2fa_enabled
    user.is_2fa_enabled = True
    db.add(user)
    s = _session_of(db, request)
    s.pending_2fa = False  # ab yeh session poora access deti hai
    db.add(s)
    db.add(AuditLog(actor_id=user.id, action="2fa_enabled" if first_time else "login"))
    _log_login(db, user, "success", request)
    db.commit()
    db.refresh(user)
    return public_user(db, user)


@router.post("/2fa/recovery")
def verify_recovery_code(data: OtpIn, request: Request, user: User = Depends(pending_user),
                         db: Session = Depends(get_session),
                         x_lang: str | None = Header(default=None)):
    """Authenticator kho jaye to saved backup code se login; har code sirf ek baar chalta hai."""
    lang = x_lang or user.language
    if not user.is_2fa_enabled:
        raise fail(409, "2fa_not_started", lang)
    normalized = _normalize_recovery(data.code)
    row = None
    if len(normalized) == 8:
        row = db.exec(select(TwoFactorRecoveryCode).where(
            TwoFactorRecoveryCode.user_id == user.id,
            TwoFactorRecoveryCode.code_hash == token_hash(normalized),
            TwoFactorRecoveryCode.used_at.is_(None),
        )).first()
    if not row:
        _log_login(db, user, "2fa_failed", request)
        db.commit()
        raise fail(401, "recovery_invalid", lang)
    row.used_at = utcnow()  # dobara istemal nahi ho sakta
    db.add(row)
    s = _session_of(db, request)
    s.pending_2fa = False
    db.add(s)
    db.add(AuditLog(actor_id=user.id, action="2fa_recovery_used"))
    _log_login(db, user, "success", request)
    db.commit()
    db.refresh(user)
    return public_user(db, user)


@router.get("/2fa/status")
def twofa_status(user: User = Depends(current_user), db: Session = Depends(get_session)):
    remaining = len(db.exec(select(TwoFactorRecoveryCode).where(
        TwoFactorRecoveryCode.user_id == user.id,
        TwoFactorRecoveryCode.used_at.is_(None))).all())
    return {"enabled": user.is_2fa_enabled, "remaining_codes": remaining}


class PasswordIn(BaseModel):
    password: str


@router.post("/2fa/reset")
def reset_2fa(data: PasswordIn, user: User = Depends(current_user),
              db: Session = Depends(get_session), x_lang: str | None = Header(default=None)):
    """Naya QR/secret aur naye backup codes. Purane codes yun hi expire ho jate hain."""
    lang = x_lang or user.language
    if not verify_password(data.password, user.password_hash):
        raise fail(401, "password_wrong", lang)
    user.is_2fa_enabled = False
    user.totp_secret = pyotp.random_base32()
    db.add(user)
    db.add(AuditLog(actor_id=user.id, action="2fa_reset"))
    db.commit()
    db.refresh(user)
    return _setup_payload(db, user, user.totp_secret)


@router.post("/logout")
def logout(request: Request, response: Response, db: Session = Depends(get_session)):
    token = request.cookies.get(COOKIE)
    if token:
        s = db.exec(select(AuthSession).where(AuthSession.token_hash == token_hash(token))).first()
        if s:
            db.delete(s)
            db.commit()
    response.delete_cookie(COOKIE, path="/")
    return {"ok": True}


@router.get("/me")
def me(user: User = Depends(current_user), db: Session = Depends(get_session)):
    return public_user(db, user)


class ProfileIn(BaseModel):
    display_name: str | None = None
    email: str | None = None


@router.put("/me")
def update_profile(data: ProfileIn, user: User = Depends(current_user), db: Session = Depends(get_session),
                   x_lang: str | None = Header(default=None)):
    """Dashboard se apni tafseel badalna. Sirf apna record; email badle to naya unique hona chahiye."""
    lang = x_lang or user.language
    if data.display_name is not None:
        name = data.display_name.strip()
        if len(name) > 80:
            raise fail(422, "field_too_long", lang)
        user.display_name = name
    if data.email is not None:
        email = data.email.strip().lower()
        if not EMAIL_RE.match(email):
            raise fail(422, "email_invalid", lang)
        if email != user.email and db.exec(select(User).where(User.email == email)).first():
            raise fail(409, "email_taken", lang)
        user.email = email
    db.add(user)
    db.add(AuditLog(actor_id=user.id, action="profile_updated"))
    db.commit()
    db.refresh(user)
    return public_user(db, user)



@router.put("/me/language")
def set_language(data: LangIn, user: User = Depends(current_user), db: Session = Depends(get_session)):
    if data.language not in LANGS:
        raise fail(422, "language_invalid", user.language)
    user.language = data.language
    db.add(user)
    db.commit()
    return public_user(db, user)


class ChangePasswordIn(BaseModel):
    old_password: str
    new_password: str


@router.post("/change-password")
def change_password(data: ChangePasswordIn, request: Request, user: User = Depends(current_user),
                    db: Session = Depends(get_session), x_lang: str | None = Header(default=None)):
    lang = x_lang or user.language
    if not verify_password(data.old_password, user.password_hash):
        raise fail(401, "password_wrong", lang)
    if len(data.new_password) < 8:
        raise fail(422, "password_short", lang)
    user.password_hash = hash_password(data.new_password)
    db.add(user)
    keep = token_hash(request.cookies.get(COOKIE, ""))
    for s in db.exec(select(AuthSession).where(AuthSession.user_id == user.id)).all():
        if s.token_hash != keep:  # baqi sab jagah se logout (chori hui session bhi)
            db.delete(s)
    db.add(AuditLog(actor_id=user.id, action="password_changed"))
    db.commit()
    return {"ok": True}
