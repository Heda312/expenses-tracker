"""Daftar transaksi: filter, tambah, ubah, hapus.

Semua perubahan dicatat di audit_logs supaya angka yang berubah
bisa ditelusuri kapan dan dari mana.
"""

import asyncio
import json
import uuid
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, Form, HTTPException, Query, Request
from fastapi.responses import JSONResponse, RedirectResponse
from pydantic import ValidationError
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.db import get_db
from app.models import Account, AuditLog, Category, Transaction, utcnow
from app.schemas import TransactionInput
from app.security import check_origin, require_user
from app.services.dates import current_period, now_local, to_local, to_utc
from app.services.periods import build_period_context, resolve_period
from app.services import activity_log, budget_alerts, classify, ledger, receivables as receivables_service, settings_service, wallet
from app.services.money import format_idr
from app.templating import templates

router = APIRouter()
PER_PAGE = 50


def _snapshot(transaction: Transaction) -> str:
    return json.dumps(
        {
            "kind": transaction.kind,
            "amount": transaction.amount,
            "account_id": transaction.account_id,
            "to_account_id": transaction.to_account_id,
            "category_id": transaction.category_id,
            "merchant": transaction.merchant,
            "note": transaction.note,
            "tags": transaction.tag_list,
            "is_fixed_override": transaction.is_fixed_override,
            "occurred_at": transaction.occurred_at.isoformat(),
            "status": transaction.status,
        },
        ensure_ascii=False,
    )


def _audit(db: Session, transaction: Transaction, action: str, before: str | None) -> None:
    db.add(
        AuditLog(
            entity="transaction",
            entity_id=transaction.id,
            action=action,
            before_json=before,
            after_json=_snapshot(transaction),
        )
    )


def _back(period, flash: str) -> RedirectResponse:
    params = period.params()
    params["flash"] = flash
    return RedirectResponse(f"/transactions?{urlencode(params)}", status_code=303)


def _form_json(transaction: Transaction) -> dict:
    return {
        "id": transaction.id,
        "kind": transaction.kind,
        "amount": transaction.amount,
        "account_id": transaction.account_id,
        "to_account_id": transaction.to_account_id or "",
        "category_id": transaction.category_id or "",
        "merchant": transaction.merchant or "",
        "note": transaction.note or "",
        "tags": ", ".join(transaction.tag_list),
        "is_fixed_override": transaction.is_fixed_override,
        "effective_is_fixed": ledger.effective_tx_is_fixed(transaction),
        "occurred_at": to_local(transaction.occurred_at).strftime("%Y-%m-%dT%H:%M"),
    }


def _resolve_tx_fixed_override(
    db: Session,
    kind: str,
    category_id: int | None,
    raw_flag: str | None,
) -> bool | None:
    if (kind or "").strip().lower() != "expense":
        return None
    if raw_flag is None or not str(raw_flag).strip():
        return None
    val = str(raw_flag).strip().lower()
    if val in ("1", "true", "on", "yes"):
        desired = True
    elif val in ("0", "false", "off", "no"):
        desired = False
    else:
        return None
    cat = db.get(Category, category_id) if category_id else None
    cat_default = ledger.effective_category_is_fixed(cat)
    return None if desired == cat_default else desired


@router.get("/transactions/new")
def new_transaction_shortcut(
    kind: str = Query("expense"),
    _user=Depends(require_user),
):
    allowed = {"expense", "income", "transfer"}
    k = (kind or "expense").strip().lower()
    if k not in allowed:
        k = "expense"
    return RedirectResponse(f"/transactions?action=new&kind={k}", status_code=303)


@router.get("/transactions")
def list_transactions(
    request: Request,
    period_type: str = Query(""),
    period: str = Query(""),
    start: str = Query(""),
    end: str = Query(""),
    range_param: str = Query("", alias="range"),
    anchor: str = Query(""),
    account_id: str = Query(""),
    category_id: str = Query(""),
    kind: str = Query(""),
    tag: str = Query(""),
    q: str = Query(""),
    page: int = Query(1, ge=1),
    limit: int = Query(PER_PAGE, ge=10, le=100),
    db: Session = Depends(get_db),
    _user=Depends(require_user),
):
    selected = resolve_period(
        period_type,
        period,
        start,
        end,
        range_param=range_param,
        anchor=anchor,
        default_type="all",
        cycle_start_day=settings_service.get_cycle_start_day(db),
    )

    conditions = [Transaction.status == "confirmed", Transaction.deleted_at.is_(None)]

    if not selected.is_all:
        conditions.append(Transaction.occurred_at >= selected.start)
        conditions.append(Transaction.occurred_at < selected.end)

    account_filter = int(account_id) if account_id.isdigit() else None
    if account_filter:
        conditions.append(
            or_(Transaction.account_id == account_filter, Transaction.to_account_id == account_filter)
        )

    category_filter = int(category_id) if category_id.isdigit() else None
    if category_filter:
        conditions.append(Transaction.category_id == category_filter)

    kind_filter = (kind or "").strip().lower()
    if kind_filter == "talangan":
        conditions.append(Transaction.kind.in_(("receivable", "repayment")))
    elif kind_filter in ("expense", "income", "transfer", "receivable", "repayment"):
        conditions.append(Transaction.kind == kind_filter)
    else:
        kind_filter = ""

    clean_tag = tag.strip().lstrip("#").strip()
    if clean_tag:
        conditions.append(Transaction.tags.ilike(f'%"{clean_tag}"%'))

    keyword = q.strip()
    if keyword:
        like = f"%{keyword}%"
        conditions.append(
            or_(
                Transaction.merchant.ilike(like),
                Transaction.note.ilike(like),
                Transaction.tags.ilike(like),
            )
        )

    total = int(db.scalar(select(func.count(Transaction.id)).where(*conditions)) or 0)
    per_page = int(limit or PER_PAGE)
    pages = max(1, (total + per_page - 1) // per_page)
    page = min(page, pages)

    items = db.scalars(
        select(Transaction)
        .where(*conditions)
        .order_by(Transaction.occurred_at.desc(), Transaction.id.desc())
        .offset((page - 1) * per_page)
        .limit(per_page)
    ).all()

    extra_filter = {
        "account_id": str(account_filter) if account_filter else "",
        "category_id": str(category_filter) if category_filter else "",
        "kind": kind_filter,
        "tag": clean_tag,
        "q": keyword,
    }
    cycle_start_day = settings_service.get_cycle_start_day(db)
    context = build_period_context(selected, "/transactions", extra_filter, cycle_start_day=cycle_start_day)

    pagination_params = dict(selected.params())
    pagination_params.update({key: value for key, value in extra_filter.items() if value})
    if per_page != PER_PAGE:
        pagination_params["limit"] = str(per_page)

    range_start = ((page - 1) * per_page + 1) if total > 0 else 0
    range_end = min(page * per_page, total)

    return templates.TemplateResponse(
        request,
        "transactions.html",
        {
            "page_name": "transactions",
            **context,
            "account_id": account_id,
            "category_id": category_id,
            "kind": kind_filter,
            "tag": clean_tag,
            "q": keyword,
            "items": items,
            "rows": [{"tx": item, "form": _form_json(item)} for item in items],
            "total": total,
            "page": page,
            "pages": pages,
            "limit": per_page,
            "range_start": range_start,
            "range_end": range_end,
            "pagination_query": urlencode(pagination_params),
            "export_query": urlencode(pagination_params),
            "accounts": db.scalars(select(Account).order_by(Account.archived, Account.name)).all(),
            "categories": db.scalars(select(Category).order_by(Category.sort_order, Category.name)).all(),
            "default_occurred": to_local(utcnow()).strftime("%Y-%m-%dT%H:%M"),
        },
    )


@router.get("/transactions/preview/{transaction_id}")
def preview_receipt(
    request: Request,
    transaction_id: int,
    period: str = Query(""),
    db: Session = Depends(get_db),
    _user=Depends(require_user),
):
    transaction = db.get(Transaction, transaction_id)
    if transaction is None or transaction.deleted_at is not None:
        return RedirectResponse(f"/transactions?period={period or current_period()}&flash=notfound", status_code=303)

    period = period or current_period()
    return templates.TemplateResponse(
        request,
        "ocr_preview.html",
        {
            "page_name": "transactions",
            "item": transaction,
            "period": period,
            "accounts": db.scalars(select(Account).order_by(Account.archived, Account.name)).all(),
            "categories": db.scalars(select(Category).order_by(Category.sort_order, Category.name)).all(),
            "occurred_at_local": to_local(transaction.occurred_at).strftime("%Y-%m-%dT%H:%M"),
        },
    )


@router.post("/transactions/create")
def create_transaction(
    request: Request,
    kind: str = Form("expense"),
    amount: str = Form(""),
    account_id: str = Form(""),
    to_account_id: str = Form(""),
    category_id: str = Form(""),
    merchant: str = Form(""),
    note: str = Form(""),
    tags: str = Form(""),
    is_fixed_override: str | None = Form(None),
    occurred_at: str = Form(""),
    period_type: str = Form(""),
    period: str = Form(""),
    start: str = Form(""),
    end: str = Form(""),
    db: Session = Depends(get_db),
    _user=Depends(require_user),
):
    check_origin(request)
    selected = resolve_period(period_type, period, start, end)

    try:
        data = TransactionInput(
            kind=kind,
            amount=amount,
            account_id=account_id,
            to_account_id=to_account_id,
            category_id=category_id,
            merchant=merchant,
            note=note,
            tags=tags,
            occurred_at=occurred_at,
        )
    except (ValidationError, ValueError):
        return _back(selected, "invalid")

    if data.kind == "transfer":
        if not data.to_account_id or data.to_account_id == data.account_id:
            return _back(selected, "invalid")
        data.category_id = None
    elif data.kind in ("expense", "income") and data.category_id is None:
        data.category_id, _ = asyncio.run(classify.classify_category(db, data.merchant, f"{data.merchant or ''} {data.note or ''}", kind=data.kind))

    payload_dict = data.model_dump()
    payload_dict["tags"] = receivables_service.serialize_tags(receivables_service.normalize_tags(data.tags))

    transaction = Transaction(
        **payload_dict,
        is_fixed_override=_resolve_tx_fixed_override(db, data.kind, data.category_id, is_fixed_override),
        source="web",
        status="confirmed",
        category_source="manual",
    )
    db.add(transaction)
    db.flush()
    _audit(db, transaction, "create", None)
    db.commit()
    wallet.sync_balances(db)
    db.refresh(transaction)
    
    # Check budget alerts for expense
    if transaction.kind == "expense" and transaction.category_id:
        budget_alerts.check_and_log_budget_alerts(db)
        from app.config import settings
        if settings.telegram_bot_token and settings.telegram_allowed_chat_id:
            budget_alerts.send_alert_if_needed(db, settings.telegram_bot_token, settings.telegram_allowed_chat_id, current_period())

    return _back(selected, "saved")


@router.post("/transactions/{transaction_id}/update")
def update_transaction(
    transaction_id: int,
    request: Request,
    kind: str = Form("expense"),
    amount: str = Form(""),
    account_id: str = Form(""),
    to_account_id: str = Form(""),
    category_id: str = Form(""),
    merchant: str = Form(""),
    note: str = Form(""),
    tags: str = Form(""),
    is_fixed_override: str | None = Form(None),
    occurred_at: str = Form(""),
    period_type: str = Form(""),
    period: str = Form(""),
    start: str = Form(""),
    end: str = Form(""),
    db: Session = Depends(get_db),
    _user=Depends(require_user),
):
    check_origin(request)
    selected = resolve_period(period_type, period, start, end)

    transaction = db.get(Transaction, transaction_id)
    if transaction is None or transaction.deleted_at is not None:
        return _back(selected, "notfound")

    try:
        data = TransactionInput(
            kind=kind,
            amount=amount,
            account_id=account_id,
            to_account_id=to_account_id,
            category_id=category_id,
            merchant=merchant,
            note=note,
            tags=tags,
            occurred_at=occurred_at,
        )
    except (ValidationError, ValueError):
        return _back(selected, "invalid")

    if data.kind == "transfer" and (not data.to_account_id or data.to_account_id == data.account_id):
        return _back(selected, "invalid")
    if data.kind in ("expense", "income") and data.category_id is None:
        data.category_id, _ = asyncio.run(classify.classify_category(db, data.merchant, f"{data.merchant or ''} {data.note or ''}", kind=data.kind))

    before = _snapshot(transaction)

    for field, value in data.model_dump().items():
        if field == "tags":
            setattr(transaction, "tags", receivables_service.serialize_tags(receivables_service.normalize_tags(value)))
        else:
            setattr(transaction, field, value)
    if transaction.kind == "transfer":
        transaction.category_id = None
    if transaction.kind != "expense":
        transaction.is_fixed_override = None
    elif is_fixed_override is not None:
        transaction.is_fixed_override = _resolve_tx_fixed_override(
            db, transaction.kind, transaction.category_id, is_fixed_override
        )
    transaction.category_source = "manual"

    # Saldo dompet selalu dihitung ulang dari transaksi setelah perubahan
    # (lihat app/services/wallet.py), jadi cache saldo ikut diperbarui.

    _audit(db, transaction, "update", before)
    db.commit()
    wallet.sync_balances(db)
    if transaction.kind == "expense" and transaction.category_id:
        budget_alerts.check_and_log_budget_alerts(db)

    return _back(selected, "updated")


@router.post("/transactions/{transaction_id}/confirm")
def confirm_transaction(
    transaction_id: int,
    request: Request,
    period_type: str = Form(""),
    period: str = Form(""),
    start: str = Form(""),
    end: str = Form(""),
    db: Session = Depends(get_db),
    _user=Depends(require_user),
):
    check_origin(request)
    selected = resolve_period(period_type, period, start, end)

    transaction = db.get(Transaction, transaction_id)
    if transaction is None or transaction.deleted_at is not None:
        return _back(selected, "notfound")
    if transaction.amount <= 0:
        return _back(selected, "invalid")

    before = _snapshot(transaction)
    transaction.status = "confirmed"
    _audit(db, transaction, "update", before)
    db.commit()
    wallet.sync_balances(db)
    
    # Check budget alerts after edit (if expense category changed or amount changed)
    if transaction.kind == "expense" and transaction.category_id:
        from app.services.budget_alerts import send_alert_if_needed
        from app.services.dates import current_period
        from app.config import settings
        if settings.telegram_bot_token and settings.telegram_allowed_chat_id:
            send_alert_if_needed(db, settings.telegram_bot_token, settings.telegram_allowed_chat_id, current_period())

    return _back(selected, "updated")


@router.post("/transactions/{transaction_id}/delete")
def delete_transaction(
    transaction_id: int,
    request: Request,
    period_type: str = Form(""),
    period: str = Form(""),
    start: str = Form(""),
    end: str = Form(""),
    db: Session = Depends(get_db),
    _user=Depends(require_user),
):
    check_origin(request)
    selected = resolve_period(period_type, period, start, end)

    transaction = db.get(Transaction, transaction_id)
    if transaction is None or transaction.deleted_at is not None:
        return _back(selected, "notfound")

    before = _snapshot(transaction)
    transaction.deleted_at = utcnow()
    _audit(db, transaction, "delete", before)
    db.commit()
    wallet.sync_balances(db)
    
    # Check budget alerts after delete (if was expense)
    if transaction.kind == "expense" and transaction.category_id:
        from app.services.budget_alerts import send_alert_if_needed
        from app.services.dates import current_period
        from app.config import settings
        if settings.telegram_bot_token and settings.telegram_allowed_chat_id:
            send_alert_if_needed(db, settings.telegram_bot_token, settings.telegram_allowed_chat_id, current_period())

    return _back(selected, "deleted")


@router.post("/transactions/bulk-delete")
def bulk_delete_transactions(
    request: Request,
    tx_ids: list[int] = Form([]),
    period_type: str = Form(""),
    period: str = Form(""),
    start: str = Form(""),
    end: str = Form(""),
    db: Session = Depends(get_db),
    _user=Depends(require_user),
):
    check_origin(request)
    selected = resolve_period(period_type, period, start, end)

    if not tx_ids:
        return _back(selected, "no-select")

    transactions = db.scalars(
        select(Transaction).where(
            Transaction.id.in_(tx_ids),
            Transaction.deleted_at.is_(None),
        )
    ).all()
    if not transactions:
        return _back(selected, "notfound")

    # Soft delete. Saldo dompet dihitung ulang dari transaksi (exclude deleted_at)
    now = utcnow()
    for tx in transactions:
        before = _snapshot(tx)
        tx.deleted_at = now
        _audit(db, tx, "delete", before)
    db.commit()
    wallet.sync_balances(db)
    
    # Verify deletion by reloading
    remaining = db.scalars(
        select(Transaction).where(Transaction.id.in_(tx_ids))
    ).all()
    if any(t.deleted_at is None for t in remaining):
        return _back(selected, "delete-error")

    return _back(selected, "deleted")


def _wants_json(request: Request) -> bool:
    accept = (request.headers.get("accept") or "").lower()
    xreq = (request.headers.get("x-requested-with") or "").lower()
    return "application/json" in accept or xreq == "fetch"


@router.post("/transactions/{transaction_id}/undo")
def undo_transaction(
    transaction_id: int,
    request: Request,
    db: Session = Depends(get_db),
    _user=Depends(require_user),
):
    check_origin(request)
    tx = db.get(Transaction, transaction_id)
    if tx is None or tx.deleted_at is not None:
        if _wants_json(request):
            raise HTTPException(status_code=404, detail="Transaksi tidak ditemukan")
        return RedirectResponse("/transactions?flash=notfound", status_code=303)

    elapsed = (utcnow() - (tx.created_at or utcnow())).total_seconds()
    if elapsed > 120:
        if _wants_json(request):
            raise HTTPException(status_code=400, detail="Batas waktu undo (120 detik) telah lewat")
        return RedirectResponse("/transactions?flash=invalid", status_code=303)

    before = _snapshot(tx)
    tx.deleted_at = utcnow()
    tx.status = "rejected"
    _audit(db, tx, "delete", before)
    activity_log.log_activity(
        db,
        category="TX",
        severity="INFO",
        title="Transaksi dibatalkan (Undo)",
        message=f"{tx.merchant or 'Transaksi'} {format_idr(tx.amount)} dibatalkan.",
        amount=int(tx.amount),
        route="/transactions",
    )
    db.commit()
    wallet.sync_balances(db)

    if _wants_json(request):
        return JSONResponse({"ok": True, "transaction_id": tx.id})
    return RedirectResponse("/?flash=undone", status_code=303)


@router.post("/transactions/{transaction_id}/duplicate")
def duplicate_transaction(
    transaction_id: int,
    request: Request,
    period_type: str = Form(""),
    period: str = Form(""),
    start: str = Form(""),
    end: str = Form(""),
    db: Session = Depends(get_db),
    _user=Depends(require_user),
):
    check_origin(request)
    selected = resolve_period(period_type, period, start, end, default_type="all")
    tx = db.get(Transaction, transaction_id)
    if tx is None or tx.deleted_at is not None:
        if _wants_json(request):
            raise HTTPException(status_code=404, detail="Transaksi tidak ditemukan")
        return _back(selected, "notfound")

    if tx.kind in ("receivable", "repayment"):
        if _wants_json(request):
            raise HTTPException(status_code=400, detail="Transaksi talangan/pelunasan tidak dapat diduplikasi")
        return _back(selected, "invalid")

    clone = Transaction(
        client_id=str(uuid.uuid4()),
        kind=tx.kind,
        amount=int(tx.amount),
        account_id=tx.account_id,
        to_account_id=tx.to_account_id if tx.kind == "transfer" else None,
        category_id=tx.category_id if tx.kind != "transfer" else None,
        merchant=tx.merchant,
        note=tx.note,
        tags=tx.tags,
        occurred_at=to_utc(now_local().replace(microsecond=0)),
        source="web",
        status="confirmed",
        category_source=tx.category_source,
        parent_local_id=None,
        is_fixed_override=tx.is_fixed_override if tx.kind == "expense" else None,
    )
    db.add(clone)
    db.flush()
    _audit(db, clone, "create", None)
    activity_log.log_activity(
        db,
        category="TX",
        severity="SUCCESS",
        title="Catet lagi berhasil",
        message=f"{clone.merchant or 'Transaksi'} {format_idr(clone.amount)} dicatat ulang.",
        amount=int(clone.amount),
        route="/transactions",
    )
    db.commit()
    wallet.sync_balances(db)
    budget_alerts.check_and_log_budget_alerts(db)
    db.refresh(clone)

    if _wants_json(request):
        return JSONResponse(
            {
                "ok": True,
                "transaction_id": clone.id,
                "undo_url": f"/transactions/{clone.id}/undo",
                "form": _form_json(clone),
            }
        )
    return _back(selected, "duplicated")
