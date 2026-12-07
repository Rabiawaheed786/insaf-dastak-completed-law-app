"""Admin aur super admin ke kaam: case queue, referral record, verified contacts, roles aur logs."""
import csv
import io
import json
import re
from datetime import date

from fastapi import APIRouter, Depends, Header, Query, Response
from pydantic import BaseModel
from sqlalchemy import String, cast, or_
from sqlalchemy.exc import IntegrityError
from sqlmodel import Session, func, select

from .auth import current_user
from .cases import PROVINCES, _labels, require_admin_staff
from .db import get_session, module_enabled, role_id_for
from .messages import fail, pick_lang
from .models import (Assignment, Attachment, AuditLog, AuthSession, AvailabilitySlot,
                     Case, CaseEvent, ChatMessage, FollowupSettings, KnowledgeBase,
                     KnowledgeChunk, LawyerProfile, LegalDocument, LoginLog, Module,
                     Notification, OfficialContact, Referral, Role, RolePermission,
                     TwoFactorRecoveryCode, User, utcnow)
from .rbac import (ADMIN_ROLES, BUILTIN_ROLES, SUPER_ADMIN,
                   require_admin_permission, require_super_admin)
from .revisions import permission_snapshot, record_revision

ROLE_KEY_RE = re.compile(r"^[a-z][a-z0-9_]{1,31}$")

router = APIRouter(prefix="/api", tags=["admin"])
STATUS_MAP = {"attempted": "pending", "delivered": "delivered", "failed": "failed"}


def require_admin(user: User = Depends(current_user), x_lang: str | None = Header(default=None)) -> User:
    if user.role not in ADMIN_ROLES:
        raise fail(403, "forbidden", x_lang or user.language)
    return user


class ReferralIn(BaseModel):
    target: str
    status: str
    ack_ref: str | None = None
    failed_reason: str | None = None


def _case_by_tracking(db: Session, tracking_no: str, lang) -> Case:
    c = db.exec(select(Case).where(Case.tracking_no == tracking_no.upper())).first()
    if not c:
        raise fail(404, "not_found", lang)
    return c


@router.get("/admin/requests/{tracking_no}")
def admin_case_view(tracking_no: str, admin: User = Depends(require_admin_staff),
                    db: Session = Depends(get_session), x_lang: str | None = Header(default=None)):
    lang = pick_lang(x_lang or admin.language)
    c = _case_by_tracking(db, tracking_no, lang)
    out = {"tracking_no": c.tracking_no, "category": c.category,
           "category_label": _labels(lang)[c.category], "city": c.city, "province": c.province,
           "status": c.status, "referral_status": c.referral_status,
           "lawyer_status": c.lawyer_status, "child_review": c.child_review_status,
           "referral_consent": c.referral_consent,
           "referrals": [{"target": r.target, "status": r.status, "ack_ref": r.ack_ref,
                          "failed_reason": r.failed_reason, "at": r.created_at.isoformat()}
                         for r in db.exec(select(Referral).where(Referral.request_id == c.id)
                                          .order_by(Referral.id)).all()]}
    act = db.exec(select(Assignment).where(Assignment.request_id == c.id,
                                           Assignment.status.in_(("offered", "accepted")))).first()
    out["assignment"] = {"id": act.id, "status": act.status, "expires_at": act.expires_at.isoformat()} if act else None
    if c.referral_consent:  # summary tabhi, jab user ne ijazat di; poora bayan kabhi nahi
        out["summary"] = c.summary
    db.add(AuditLog(actor_id=admin.id, action="case_viewed", detail=c.tracking_no))
    db.commit()
    return out


@router.post("/admin/requests/{tracking_no}/referrals")
def record_referral(tracking_no: str, data: ReferralIn, response: Response,
                    admin: User = Depends(require_admin_staff), db: Session = Depends(get_session),
                    idempotency_key: str | None = Header(default=None),
                    x_lang: str | None = Header(default=None)):
    lang = x_lang or admin.language
    if not idempotency_key or not (8 <= len(idempotency_key) <= 100):
        raise fail(422, "idempotency_required", lang)
    c = _case_by_tracking(db, tracking_no, lang)
    old = db.exec(select(Referral).where(Referral.request_id == c.id,
                                         Referral.idempotency_key == idempotency_key)).first()
    if old:  # retry: wahi referral, duplicate nahi
        return {"referral_id": old.id, "status": old.status, "case_referral_status": c.referral_status}
    target = data.target.strip()
    if not (1 <= len(target) <= 120) or data.status not in STATUS_MAP:
        raise fail(422, "referral_invalid", lang)
    if c.status == "closed":
        raise fail(409, "request_closed", lang)
    if c.child_review_status == "pending":
        raise fail(409, "child_review_pending", lang)
    if not c.referral_consent:  # user ki ijazat ke bagair koi referral record nahi hota
        raise fail(409, "referral_needs_consent", lang)
    ack = (data.ack_ref or "").strip()
    reason = (data.failed_reason or "").strip()
    if data.status == "delivered" and len(ack) < 3:
        raise fail(422, "referral_needs_ack", lang)
    if data.status == "failed" and not reason:
        raise fail(422, "referral_needs_reason", lang)
    r = Referral(request_id=c.id, target=target, status=data.status, ack_ref=ack[:120] or None,
                 failed_reason=reason[:300] or None, idempotency_key=idempotency_key,
                 created_by=admin.id)
    db.add(r)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        old = db.exec(select(Referral).where(Referral.request_id == c.id,
                                             Referral.idempotency_key == idempotency_key)).one()
        return {"referral_id": old.id, "status": old.status, "case_referral_status": c.referral_status}
    c.referral_status = STATUS_MAP[data.status]
    db.add(c)
    db.add(CaseEvent(request_id=c.id, event_type=f"referral_{data.status}"))
    db.add(AuditLog(actor_id=admin.id, action=f"referral_{data.status}", detail=c.tracking_no))
    db.commit()
    response.status_code = 201
    return {"referral_id": r.id, "status": r.status, "case_referral_status": c.referral_status}


class ContactIn(BaseModel):
    name: str
    phone: str
    scope: str = "national"
    source_url: str
    verified_on: str
    note_roman_urdu: str = ""
    note_en: str = ""
    emergency: bool = False


@router.post("/admin/contacts", status_code=201)
def add_contact(data: ContactIn, admin: User = Depends(require_admin),
                db: Session = Depends(get_session), x_lang: str | None = Header(default=None)):
    lang = x_lang or admin.language
    try:
        date.fromisoformat(data.verified_on)
        good_date = True
    except ValueError:
        good_date = False
    if (not data.name.strip() or not data.phone.strip() or not good_date
            or not data.source_url.startswith("https://")
            or data.scope not in ["national", *PROVINCES]):
        raise fail(422, "contact_invalid", lang)
    c = OfficialContact(name=data.name.strip(), phone=data.phone.strip(), scope=data.scope,
                        source_url=data.source_url, verified_on=data.verified_on, emergency=data.emergency,
                        note_roman_urdu=data.note_roman_urdu[:300], note_en=data.note_en[:300])
    db.add(c)
    db.add(AuditLog(actor_id=admin.id, action="contact_added", detail=c.phone))
    db.commit()
    db.refresh(c)
    return {"id": c.id, "name": c.name, "phone": c.phone, "scope": c.scope,
            "source_url": c.source_url, "verified_on": c.verified_on}


class RoleIn(BaseModel):
    email: str
    role: str


@router.put("/admin/users/role")
def set_role(data: RoleIn, admin: User = Depends(require_admin),
             db: Session = Depends(get_session), x_lang: str | None = Header(default=None)):
    lang = x_lang or admin.language
    # 'lawyer' abhi nahi: wakeel ko pehle verification ke raaste se guzarna hoga (Phase 5).
    if data.role not in ("user", "admin"):
        raise fail(422, "role_invalid", lang)
    u = db.exec(select(User).where(User.email == data.email.strip().lower())).first()
    if not u:
        raise fail(404, "user_not_found", lang)
    u.role = data.role
    u.role_id = role_id_for(db, data.role)
    db.add(u)
    db.add(AuditLog(actor_id=admin.id, action="role_assigned",
                    detail=json.dumps({"user_id": u.id, "role": u.role}, sort_keys=True)))
    db.commit()
    return {"email": u.email, "role": u.role, "role_id": u.role_id}


class SuperRoleIn(BaseModel):
    role: str


@router.get("/admin/users")
def list_users(_: User = Depends(require_admin_permission("users")),
               db: Session = Depends(get_session)):
    """Super admin panel: system-wide ginti aur har user ka role/status."""
    rows = db.exec(select(User).order_by(User.id)).all()
    kbs = db.exec(select(func.count()).select_from(KnowledgeBase)).one()
    queries = db.exec(select(func.count()).select_from(AuditLog)
                      .where(AuditLog.action.in_(("kb_chat", "rag_ask")))).one()
    return {"stats": {"users": len(rows), "knowledge_bases": kbs, "queries": queries},
            "users": [{"id": u.id, "display_name": u.display_name, "email": u.email, "role": u.role,
                       "role_id": role_id_for(db, u.role),
                       "status": "locked" if u.locked_until and u.locked_until > utcnow() else "active",
                       "created_at": u.created_at.isoformat()} for u in rows]}


@router.get("/admin/roles")
def list_roles(_: User = Depends(require_admin_permission("users")),
               db: Session = Depends(get_session)):
    """Role Management: role catalogue, status aur timestamps ke saath."""
    roles = db.exec(select(Role).order_by(Role.id)).all()
    counts = dict(db.exec(select(User.role, func.count()).group_by(User.role)).all())
    total_users = db.exec(select(func.count()).select_from(User)).one()
    return {"stats": {"users": total_users, "roles": len(roles)},
            "roles": [{"id": role.id, "role": role.role, "status": role.status,
                       "users": counts.get(role.role, 0),
                       "created_at": role.created_at.isoformat(),
                       "updated_at": role.updated_at.isoformat()} for role in roles]}


class RoleCreateIn(BaseModel):
    role: str


@router.post("/admin/roles", status_code=201)
def create_role(data: RoleCreateIn, admin: User = Depends(require_super_admin),
                db: Session = Depends(get_session), x_lang: str | None = Header(default=None)):
    lang = x_lang or admin.language
    key = data.role.strip().lower()
    if not ROLE_KEY_RE.match(key):
        raise fail(422, "role_key_invalid", lang)
    if db.exec(select(Role).where(Role.role == key)).first():
        raise fail(409, "role_exists", lang)
    role = Role(role=key)
    db.add(role)
    db.flush()
    # Naya role wahi resources dekhe jo abhi matrix mein hain; permissions sab false (edit se grant hongi).
    active = {row.key for row in db.exec(select(Module)).all() if row.is_enabled}
    stored = {row.module for row in db.exec(select(RolePermission)).all()}
    for module in sorted(stored & active):
        db.add(RolePermission(role_id=role.id, module=module))
    record_revision(db, admin.id, role.id, "created", {},
                    {"role": role.role, "status": role.status})
    db.add(AuditLog(actor_id=admin.id, action="role_created", detail=key))
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise fail(409, "role_exists", lang)
    db.refresh(role)
    return {"id": role.id, "role": role.role, "status": role.status, "users": 0,
            "created_at": role.created_at.isoformat(), "updated_at": role.updated_at.isoformat()}



class RoleUpdateIn(BaseModel):
    role: str | None = None
    status: str | None = None


@router.patch("/admin/roles/{role_id}")
def update_role(role_id: int, data: RoleUpdateIn, admin: User = Depends(require_super_admin),
                db: Session = Depends(get_session), x_lang: str | None = Header(default=None)):
    """Role ka name/status badlein. Built-in names rename nahi ho sakte; super_admin inactive nahi hota."""
    lang = x_lang or admin.language
    role = db.get(Role, role_id)
    if not role:
        raise fail(404, "role_not_found", lang)
    if data.status is not None and data.status not in ("active", "inactive"):
        raise fail(422, "role_status_invalid", lang)
    before = {"role": role.role, "status": role.status}
    if data.role is not None:
        new_name = data.role.strip().lower()
        if not ROLE_KEY_RE.match(new_name):
            raise fail(422, "role_key_invalid", lang)
        if new_name != role.role:
            if role.role in BUILTIN_ROLES:
                raise fail(409, "role_protected", lang)
            if db.exec(select(Role).where(Role.role == new_name)).first():
                raise fail(409, "role_exists", lang)
            old_name = role.role
            role.role = new_name
            for user in db.exec(select(User).where(User.role == old_name)).all():
                user.role = new_name  # role_id wahi rehta hai
                db.add(user)
    if data.status is not None:
        if role.role == SUPER_ADMIN and data.status != "active":
            raise fail(409, "role_protected", lang)
        role.status = data.status
    after = {"role": role.role, "status": role.status}
    if before != after:
        db.add(role)
        record_revision(db, admin.id, role.id, "updated", before, after)
        db.add(AuditLog(actor_id=admin.id, action="role_updated", detail=json.dumps(
            {"role_id": role.id, "before": before, "after": after}, sort_keys=True)))
        db.commit()
        db.refresh(role)
    return {"id": role.id, "role": role.role, "status": role.status,
            "created_at": role.created_at.isoformat(), "updated_at": role.updated_at.isoformat()}


@router.delete("/admin/roles/{role_id}")
def delete_role(role_id: int, admin: User = Depends(require_super_admin),
                db: Session = Depends(get_session), x_lang: str | None = Header(default=None)):
    lang = x_lang or admin.language
    role = db.get(Role, role_id)
    if not role:
        raise fail(404, "role_not_found", lang)
    if role.role in BUILTIN_ROLES:
        raise fail(409, "role_protected", lang)
    if db.exec(select(User).where(User.role == role.role)).first():
        raise fail(409, "role_in_use", lang)
    record_revision(db, admin.id, role.id, "deleted",
                    {"role": role.role, "status": role.status,
                     "permissions": permission_snapshot(db, role.id)}, {})
    for row in db.exec(select(RolePermission).where(RolePermission.role_id == role.id)).all():
        db.delete(row)
    db.delete(role)
    db.add(AuditLog(actor_id=admin.id, action="role_deleted", detail=str(role_id)))
    db.commit()
    return {"deleted": role_id}


@router.patch("/admin/users/{user_id}/role")
def set_user_role(user_id: int, data: SuperRoleIn,
                  admin: User = Depends(require_admin_permission("users", "edit")),
                  db: Session = Depends(get_session), x_lang: str | None = Header(default=None)):
    """Kisi bhi maujooda role par assign. Super admin role sirf super admin badal sakta hai."""
    lang = x_lang or admin.language
    u = db.get(User, user_id)
    if not u:
        raise fail(404, "user_not_found", lang)
    role = db.exec(select(Role).where(Role.role == data.role.strip().lower(),
                                      Role.status == "active")).first()
    if not role:
        raise fail(422, "role_invalid", lang)
    if admin.role != SUPER_ADMIN and (u.role == SUPER_ADMIN or role.role == SUPER_ADMIN):
        raise fail(403, "role_protected", lang)
    if u.id == admin.id and role.role != u.role:
        raise fail(409, "cannot_demote_self", lang)
    u.role, u.role_id = role.role, role.id
    db.add(u)
    db.add(AuditLog(actor_id=admin.id, action="role_assigned",
                    detail=json.dumps({"user_id": u.id, "role": u.role}, sort_keys=True)))
    db.commit()
    return {"id": u.id, "email": u.email, "role": u.role, "role_id": u.role_id}


@router.delete("/admin/users/{user_id}")
def delete_user(user_id: int, admin: User = Depends(require_admin_permission("users", "edit")),
                db: Session = Depends(get_session), x_lang: str | None = Header(default=None)):
    """Account delete. Legal requests/records waale accounts mehfooz rehte hain (409)."""
    lang = x_lang or admin.language
    u = db.get(User, user_id)
    if not u:
        raise fail(404, "user_not_found", lang)
    if u.id == admin.id:
        raise fail(409, "delete_self_forbidden", lang)
    if u.role == SUPER_ADMIN:
        raise fail(409, "role_protected", lang)
    uid = u.id
    if db.exec(select(Case).where(Case.user_id == uid)).first():
        raise fail(409, "user_has_requests", lang)
    profile = db.exec(select(LawyerProfile).where(LawyerProfile.user_id == uid)).first()
    if profile and db.exec(select(Assignment).where(Assignment.lawyer_profile_id == profile.id)).first():
        raise fail(409, "user_has_records", lang)
    for model, column in ((Referral, Referral.created_by), (Assignment, Assignment.offered_by),
                          (ChatMessage, ChatMessage.sender_id), (Attachment, Attachment.uploader_id)):
        if db.exec(select(model).where(column == uid)).first():
            raise fail(409, "user_has_records", lang)

    kb_ids = [row.id for row in db.exec(select(KnowledgeBase).where(KnowledgeBase.user_id == uid)).all()]
    for chunk in db.exec(select(KnowledgeChunk).where(
            or_(KnowledgeChunk.user_id == uid, KnowledgeChunk.kb_id.in_(kb_ids)))).all():
        db.delete(chunk)
    for row in db.exec(select(KnowledgeBase).where(KnowledgeBase.id.in_(kb_ids))).all():
        db.delete(row)
    for model, column in ((FollowupSettings, FollowupSettings.user_id),
                          (Notification, Notification.user_id),
                          (TwoFactorRecoveryCode, TwoFactorRecoveryCode.user_id),
                          (AuthSession, AuthSession.user_id)):
        for row in db.exec(select(model).where(column == uid)).all():
            db.delete(row)
    if profile:
        for slot in db.exec(select(AvailabilitySlot).where(
                AvailabilitySlot.lawyer_profile_id == profile.id)).all():
            db.delete(slot)
        db.delete(profile)
    for doc in db.exec(select(LegalDocument).where(LegalDocument.attested_by == uid)).all():
        doc.attested_by = None
        db.add(doc)
    for log in db.exec(select(LoginLog).where(LoginLog.user_id == uid)).all():
        log.user_id = None  # login history delete nahi hoti, sirf account link hat jata hai
        db.add(log)
    db.add(AuditLog(actor_id=admin.id, action="user_deleted", detail=str(uid)))
    db.delete(u)
    db.commit()
    return {"deleted": uid}


@router.get("/admin/requests")
def admin_requests(_: User = Depends(require_admin_permission("requests")),
                   db: Session = Depends(get_session)):
    """Admin/super admin: tamam legal requests (owner email ke saath). Private bayan yahan nahi."""
    rows = db.exec(select(Case).order_by(Case.id.desc())).all()
    owners = {u.id: u.email for u in db.exec(select(User)).all()}
    return {"requests": [{"id": c.id, "tracking_no": c.tracking_no, "owner": owners.get(c.user_id, ""),
                          "category": c.category, "city": c.city, "status": c.status,
                          "referral_status": c.referral_status, "lawyer_status": c.lawyer_status,
                          "child_review": c.child_review_status,
                          "created_at": c.created_at.isoformat()} for c in rows]}


@router.get("/admin/audit-logs")
def audit_logs(_: User = Depends(require_admin_permission("users")),
               db: Session = Depends(get_session), limit: int = 60):
    limit = max(1, min(limit, 200))
    rows = db.exec(select(AuditLog).order_by(AuditLog.id.desc()).limit(limit)).all()
    actors = {u.id: u.email for u in db.exec(select(User)).all()}
    return {"logs": [{"id": a.id, "actor": actors.get(a.actor_id, "system"), "action": a.action,
                      "at": a.at.isoformat()} for a in rows]}


def _login_log_query(search: str | None):
    """Email ya user id ke hisse par search; kuch na ho to poori history."""
    q = (search or "").strip()[:120]
    if not q:
        return select(LoginLog)
    like = f"%{q.lower()}%"
    return select(LoginLog).where(or_(func.lower(LoginLog.user_email).like(like),
                                      cast(LoginLog.user_id, String).like(f"%{q}%")))


@router.get("/admin/login-logs")
def login_logs(admin: User = Depends(require_admin_permission("login_logs")),
               db: Session = Depends(get_session), limit: int = 100, search: str | None = None,
               x_lang: str | None = Header(default=None)):
    """Admin/super admin: har login koshish. Module band ho to access bhi band."""
    x_lang = x_lang or admin.language
    if not module_enabled(db, "login_logs"):
        raise fail(403, "module_disabled", x_lang)
    limit = max(1, min(limit, 500))
    rows = db.exec(_login_log_query(search).order_by(LoginLog.id.desc()).limit(limit)).all()
    total = db.exec(select(func.count()).select_from(LoginLog)).one()
    success = db.exec(select(func.count()).select_from(LoginLog)
                      .where(LoginLog.status == "success")).one()
    return {"stats": {"total": total, "success": success},
            "logs": [{"id": r.id, "user_id": r.user_id, "user_name": r.user_name,
                      "user_email": r.user_email, "login_time": r.login_time.isoformat(),
                      "status": r.status, "ip_address": r.ip_address} for r in rows]}


@router.get("/admin/login-logs/export")
def export_login_logs(admin: User = Depends(require_admin_permission("login_logs")),
                      db: Session = Depends(get_session), search: str | None = None,
                      x_lang: str | None = Header(default=None)):
    """Login history CSV: Log ID, User ID, Email, Login Time, Status, IP Address."""
    x_lang = x_lang or admin.language
    if not module_enabled(db, "login_logs"):
        raise fail(403, "module_disabled", x_lang)
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(["Log ID", "User ID", "Email", "Login Time", "Status", "IP Address"])
    for row in db.exec(_login_log_query(search).order_by(LoginLog.id.desc())).all():
        writer.writerow([row.id, row.user_id if row.user_id is not None else "",
                         row.user_email, row.login_time.isoformat(), row.status,
                         row.ip_address or ""])
    return Response(content=buf.getvalue(), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": 'attachment; filename="login_logs.csv"'})


ACTIVITY_SECTIONS = ("user_detail", "knowledge_base", "role_management")
ROLE_ACTIONS = ("role_created", "role_updated", "role_deleted", "role_assigned",
                "role_permissions_updated")


def _activity_filter(section: str, query):
    if section == "user_detail":
        return query.where(AuditLog.action.in_(("profile_updated", "user_deleted")))
    if section == "knowledge_base":
        return query.where(AuditLog.action.like("kb_%"))
    return query.where(AuditLog.action.in_(ROLE_ACTIONS))


@router.get("/admin/activity-logs")
def activity_logs(section: str = Query("user_detail"), limit: int = 100,
                  _: User = Depends(require_admin_permission("login_logs")),
                  db: Session = Depends(get_session), x_lang: str | None = Header(default=None)):
    """Log Management ke teen activity sections; login section alag endpoint se aata hai."""
    if section not in ACTIVITY_SECTIONS:
        raise fail(422, "field_too_long", x_lang)
    limit = max(1, min(limit, 500))
    query = select(AuditLog).order_by(AuditLog.id.desc()).limit(limit)
    rows = db.exec(_activity_filter(section, query)).all()
    actors = {u.id: u.email for u in db.exec(select(User)).all()}
    return {"section": section, "logs": [
        {"id": row.id, "actor": actors.get(row.actor_id, "system"), "action": row.action,
         "detail": row.detail, "at": row.at.isoformat()} for row in rows]}


class ChildReviewIn(BaseModel):
    decision: str
    note: str


@router.post("/admin/requests/{tracking_no}/child-review")
def child_review(tracking_no: str, data: ChildReviewIn, admin: User = Depends(require_admin),
                 db: Session = Depends(get_session), x_lang: str | None = Header(default=None)):
    """Bachon ke masle ka review. Admin yahan darj karta hai ke tarbiyat yafta reviewer ne dekh liya (note zaroori)."""
    lang = x_lang or admin.language
    c = _case_by_tracking(db, tracking_no, lang)
    if c.category != "children" or data.decision not in ("cleared", "pending") or len(data.note.strip()) < 10:
        raise fail(422, "review_invalid", lang)
    c.child_review_status, c.child_review_note, c.child_review_by = data.decision, data.note.strip()[:300], admin.id
    db.add(c)
    db.add(CaseEvent(request_id=c.id, event_type=f"child_review_{data.decision}"))
    db.add(AuditLog(actor_id=admin.id, action=f"child_review_{data.decision}", detail=c.tracking_no))
    db.commit()
    return {"tracking_no": c.tracking_no, "child_review": c.child_review_status}
