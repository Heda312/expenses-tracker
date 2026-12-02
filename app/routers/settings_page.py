"""Halaman pengaturan: ganti password, hapus akun, dan info sistem."""

import logging

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import JSONResponse, RedirectResponse
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.config import settings
from app.db import get_db
from app.i18n import current_currency, current_lang, tr
from app.routers.api import require_api_auth
from app.services import activity_log, settings_service
from app.services.dates import get_cycle_range, today_local
from app.services.money import CURRENCIES
from app.services.periods import _range_label
from app.models import (
    Account,
    ActivityLog,
    AlertDedup,
    AppSetting,
    AuditLog,
    Budget,
    Category,
    ChatMessage,
    Goal,
    GoalDeposit,
    Installment,
    InstallmentSchedule,
    LoginAttempt,
    Merchant,
    Receivable,
    Subscription,
    Transaction,
    TransactionPreset,
    User,
    UserSession,
    WishlistItem,
    sync_tombstones,
)
from app.schemas import PasswordInput
from app.security import (
    COOKIE_NAME,
    check_origin,
    hash_password,
    is_https_request,
    require_user,
    verify_password,
)
from app.templating import templates

logger = logging.getLogger(__name__)

router = APIRouter()


@router.get("/settings")
def settings_page(
    request: Request,
    db: Session = Depends(get_db),
    user=Depends(require_user),
):
    source_rows = db.execute(
        select(Transaction.category_source, func.count(Transaction.id))
        .where(Transaction.deleted_at.is_(None))
        .group_by(Transaction.category_source)
    ).all()

    sources = {row[0] or "manual": int(row[1]) for row in source_rows}
    total = sum(sources.values()) or 1

    cycle_start_day = settings_service.get_cycle_start_day(db)
    c_start, c_end = get_cycle_range(today_local(), cycle_start_day)
    base_url = str(request.base_url).rstrip("/")

    return templates.TemplateResponse(
        request,
        "settings.html",
        {
            "page_name": "settings",
            "user": user,
            "cycle_start_day": cycle_start_day,
            "cycle_preview": _range_label(c_start, c_end),
            "active_language": current_lang(),
            "active_currency": current_currency(),
            "currencies": list(CURRENCIES.values()),
            "sync_endpoint_url": f"{base_url}/api/v1/sync",
            "sources": [
                {"name": key, "count": value, "pct": round(value / total * 100)}
                for key, value in sorted(sources.items(), key=lambda item: -item[1])
            ],
            "transaction_count": total,
            "merchant_count": int(db.scalar(select(func.count(Merchant.id))) or 0),
            "telegram_active": bool(settings.telegram_bot_token),
            "timezone": settings.timezone,
        },
    )


@router.post("/settings/appearance")
def update_appearance(
    request: Request,
    language: str = Form("id"),
    currency_code: str = Form("IDR"),
    db: Session = Depends(get_db),
    _user=Depends(require_user),
):
    check_origin(request)
    try:
        prefs = settings_service.update_preferences(
            db,
            language=language,
            currency_code=currency_code,
        )
    except ValueError:
        return RedirectResponse("/settings?flash=invalid", status_code=303)

    activity_log.log_activity(
        db,
        category="SYSTEM",
        severity="INFO",
        title=tr("Preferensi tampilan diperbarui", "Appearance preferences updated"),
        message=tr(
            f"Bahasa: {prefs['language'].upper()}, Mata uang: {prefs['currency_code']}.",
            f"Language: {prefs['language'].upper()}, Currency: {prefs['currency_code']}.",
        ),
        route="/settings",
        commit=True,
    )
    response = RedirectResponse("/settings?flash=appearance_saved", status_code=303)
    response.set_cookie(
        "catat_lang",
        prefs["language"],
        max_age=365 * 24 * 3600,
        httponly=False,
        samesite="lax",
        secure=is_https_request(request),
        path="/",
    )
    return response


@router.post("/settings/cycle")
def update_cycle_start_day(
    request: Request,
    cycle_start_day: int = Form(1),
    db: Session = Depends(get_db),
    _user=Depends(require_user),
):
    check_origin(request)
    if not (1 <= int(cycle_start_day) <= 31):
        return RedirectResponse("/settings?flash=invalid", status_code=303)
    settings_service.set_cycle_start_day(db, int(cycle_start_day))
    activity_log.log_activity(
        db,
        category="SYSTEM",
        severity="INFO",
        title=tr("Siklus gajian diperbarui", "Monthly cycle updated"),
        message=tr(
            f"Tanggal mulai siklus bulanan diubah ke tanggal {int(cycle_start_day)}.",
            f"Monthly cycle start day changed to day {int(cycle_start_day)}.",
        ),
        route="/settings",
        commit=True,
    )
    return RedirectResponse("/settings?flash=cycle_saved", status_code=303)


class PreferencesIn(BaseModel):
    model_config = ConfigDict(extra="ignore")
    cycle_start_day: int | None = Field(default=None, ge=1, le=31)
    language: str | None = None
    currency_code: str | None = None


@router.get("/api/v1/preferences")
def api_get_preferences(
    db: Session = Depends(get_db),
    _auth=Depends(require_api_auth),
):
    return settings_service.get_preferences(db)


@router.put("/api/v1/preferences")
def api_put_preferences(
    request: Request,
    payload: PreferencesIn,
    db: Session = Depends(get_db),
    _auth=Depends(require_api_auth),
):
    try:
        prefs = settings_service.update_preferences(
            db,
            cycle_start_day=payload.cycle_start_day,
            language=payload.language,
            currency_code=payload.currency_code,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    response = JSONResponse(prefs)
    if payload.language is not None:
        response.set_cookie(
            "catat_lang",
            prefs["language"],
            max_age=365 * 24 * 3600,
            httponly=False,
            samesite="lax",
            secure=is_https_request(request),
            path="/",
        )
    return response


@router.post("/settings/password")
def change_password(
    request: Request,
    current_password: str = Form(""),
    new_password: str = Form(""),
    db: Session = Depends(get_db),
    user=Depends(require_user),
):
    check_origin(request)

    try:
        data = PasswordInput(current_password=current_password, new_password=new_password)
    except (ValidationError, ValueError):
        return RedirectResponse("/settings?flash=invalid", status_code=303)

    if not verify_password(data.current_password, user.password_hash):
        return RedirectResponse("/settings?flash=wrong", status_code=303)

    user.password_hash = hash_password(data.new_password)
    db.execute(delete(UserSession).where(UserSession.user_id == user.id))
    db.commit()

    response = RedirectResponse("/login?flash=password", status_code=303)
    response.delete_cookie(COOKIE_NAME, path="/")
    return response


@router.post("/settings/delete-account")
def delete_account(
    request: Request,
    password: str = Form(""),
    confirm_password: str = Form(""),
    db: Session = Depends(get_db),
    user=Depends(require_user),
):
    check_origin(request)

    if not password or not confirm_password:
        return RedirectResponse("/settings?flash=missing_fields", status_code=303)

    if password != confirm_password:
        return RedirectResponse("/settings?flash=password_mismatch", status_code=303)

    if not verify_password(password, user.password_hash):
        return RedirectResponse("/settings?flash=wrong_password", status_code=303)

    # Hapus seluruh data aplikasi, lalu arahkan ke halaman daftar.
    # Urutannya penting: tabel yang mereferensikan tabel lain dihapus lebih dulu
    # supaya tidak kena FOREIGN KEY constraint.
    try:
        db.execute(delete(AuditLog))
        db.execute(delete(ActivityLog))
        db.execute(delete(AlertDedup))
        db.execute(delete(InstallmentSchedule))
        db.execute(delete(Installment))
        db.execute(delete(Subscription))
        db.execute(delete(WishlistItem))
        db.execute(delete(TransactionPreset))
        db.execute(delete(GoalDeposit))
        db.execute(delete(Goal))
        db.execute(delete(ChatMessage))
        db.execute(delete(Receivable))
        db.execute(delete(Budget))
        db.execute(delete(Transaction))
        db.execute(delete(Merchant))
        db.execute(delete(Account))
        db.execute(delete(Category))
        db.execute(delete(AppSetting))
        db.execute(delete(sync_tombstones))
        db.execute(delete(UserSession))
        db.execute(delete(LoginAttempt))
        db.execute(delete(User))
        db.commit()
    except Exception:
        db.rollback()
        logger.exception("Gagal menghapus data akun")
        return RedirectResponse("/settings?flash=error", status_code=303)

    response = RedirectResponse("/register?flash=deleted", status_code=303)
    response.delete_cookie(COOKIE_NAME, path="/")
    return response
