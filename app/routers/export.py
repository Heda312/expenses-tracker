"""Export transaksi ke Excel (.xlsx) multi-sheet & CSV UTF-8 BOM."""

from __future__ import annotations

import json
import uuid
from datetime import date, datetime

from fastapi import APIRouter, Depends, File, HTTPException, Query, Request, UploadFile
from fastapi.responses import JSONResponse, Response
from sqlalchemy import or_, select
from sqlalchemy.orm import Session, joinedload

from app.db import get_db
from app.models import (
    Account,
    Budget,
    Category,
    Goal,
    GoalDeposit,
    Installment,
    InstallmentSchedule,
    Receivable,
    Subscription,
    Transaction,
    TransactionPreset,
    WishlistItem,
    category_color,
    utcnow,
)
from app.routers.api import require_api_auth
from app.security import check_origin, require_user
from app.services import (
    installments as installments_service,
    ledger,
    receivables as receivables_service,
    settings_service,
    wallet,
)
from app.services.dates import TZ, iso_wib, month_bounds, now_local, parse_to_utc_naive, to_local, to_utc, valid_period
from app.services.export_formats import build_transaction_csv
from app.services.labels import SOURCE_ALLOWED
from app.services.periods import Period, resolve_period
from app.services.xlsx import build_workbook

router = APIRouter()

MEDIA_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
CSV_MEDIA_TYPE = "text/csv; charset=utf-8"


def _transaction_rows(transactions: list[Transaction], balances: dict[int, int]) -> list[dict]:
    """Ubah transaksi menjadi baris siap export."""
    rows = []
    for item in transactions:
        local_dt = to_local(item.occurred_at)
        rows.append(
            {
                "id": item.id,
                "local_id": item.client_id or str(item.id),
                "date": local_dt.strftime("%Y-%m-%d"),
                "time": local_dt.strftime("%H:%M:%S"),
                "kind": item.kind,
                "amount": item.amount,
                "category": item.category.name if item.category else "",
                "account": item.account.name if item.account else "",
                "account_kind": item.account.kind if item.account else "",
                "to_account": item.to_account.name if item.to_account else "",
                "merchant": item.merchant or "",
                "tags": ", ".join(item.tag_list),
                "note": item.note or "",
                "status": item.status,
                "source": item.source,
                "balance": balances.get(item.account_id, 0),
            }
        )
    return rows


def _fetch(db: Session, period: str) -> list[Transaction]:
    start, end = month_bounds(period)
    return list(
        db.scalars(
            select(Transaction)
            .options(
                joinedload(Transaction.category),
                joinedload(Transaction.account),
                joinedload(Transaction.to_account),
            )
            .where(
                Transaction.deleted_at.is_(None),
                Transaction.status == "confirmed",
                Transaction.occurred_at >= start,
                Transaction.occurred_at < end,
            )
            .order_by(Transaction.occurred_at.asc(), Transaction.id.asc())
        ).all()
    )


def _fetch_filtered(
    db: Session,
    selected: Period,
    *,
    account_id: str = "",
    category_id: str = "",
    kind: str = "",
    tag: str = "",
    q: str = "",
) -> list[Transaction]:
    conditions = [Transaction.deleted_at.is_(None), Transaction.status == "confirmed"]
    if not selected.is_all and selected.has_range:
        conditions.append(Transaction.occurred_at >= selected.start)
        conditions.append(Transaction.occurred_at < selected.end)
    if account_id.isdigit():
        acc_id = int(account_id)
        conditions.append(or_(Transaction.account_id == acc_id, Transaction.to_account_id == acc_id))
    if category_id.isdigit():
        conditions.append(Transaction.category_id == int(category_id))
    kind_val = (kind or "").strip().lower()
    if kind_val == "talangan":
        conditions.append(Transaction.kind.in_(("receivable", "repayment")))
    elif kind_val in ("expense", "income", "transfer", "receivable", "repayment"):
        conditions.append(Transaction.kind == kind_val)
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
    return list(
        db.scalars(
            select(Transaction)
            .options(
                joinedload(Transaction.category),
                joinedload(Transaction.account),
                joinedload(Transaction.to_account),
            )
            .where(*conditions)
            .order_by(Transaction.occurred_at.desc(), Transaction.id.desc())
        ).all()
    )


def _receivable_export_rows(db: Session) -> list[dict]:
    items = receivables_service.list_receivables(db)
    out = []
    for rec in items:
        occ = rec.get("occurred_at")
        out.append(
            {
                "debtor_name": rec["debtor_name"],
                "total_amount": rec["total_amount"],
                "paid_amount": rec["paid_amount"],
                "remaining": rec["remaining"],
                "status": rec["status"],
                "wallet_name": rec["wallet_name"],
                "date": to_local(occ).strftime("%Y-%m-%d") if occ else "",
                "note": rec.get("note") or "",
            }
        )
    return out


def _csv_response(content: str, filename: str) -> Response:
    return Response(
        content=content.encode("utf-8-sig"),
        media_type=CSV_MEDIA_TYPE,
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


def _xlsx_for_period_and_rows(
    db: Session,
    selected: Period,
    transactions: list[Transaction],
    filename: str,
) -> Response:
    wallet_list = wallet.balances(db, include_archived=False)
    bal_map = {w["id"]: w["balance"] for w in wallet_list}
    rows = _transaction_rows(transactions, bal_map)

    if selected.has_range:
        summary = ledger.range_summary(db, selected.start, selected.end)
        summary["label"] = selected.label
        by_category = ledger.category_totals_range(db, selected.start, selected.end, kind="expense", limit=50)
    else:
        inc = sum(t.amount for t in transactions if t.kind == "income")
        exp = sum(t.amount for t in transactions if t.kind == "expense")
        summary = {
            "label": selected.label,
            "income": inc,
            "expense": exp,
            "net": inc - exp,
            "count": sum(1 for t in transactions if t.kind in ("income", "expense")),
        }
        cat_totals: dict[str, int] = {}
        for t in transactions:
            if t.kind == "expense":
                cname = t.category.name if t.category else "Tanpa kategori"
                cat_totals[cname] = cat_totals.get(cname, 0) + int(t.amount or 0)
        grand = sum(cat_totals.values()) or 1
        by_category = [
            {"name": k, "total": v, "pct": round(v / grand * 100)}
            for k, v in sorted(cat_totals.items(), key=lambda kv: -kv[1])
        ]

    day = settings_service.get_cycle_start_day(db)
    budget_rows = ledger.budget_progress(db, selected.month_key, cycle_start_day=day)
    for b in budget_rows:
        b["period"] = selected.month_key
    summary["budgets"] = budget_rows
    summary["period"] = selected.month_key

    rec_rows = _receivable_export_rows(db)
    inst_rows = installments_service.installments_overview(db)["items"]
    gen_str = now_local().strftime("%d %b %Y, %H.%M WIB")
    buffer = build_workbook(
        rows,
        summary,
        by_category,
        wallet_balances=wallet_list,
        receivables=rec_rows,
        installments=inst_rows,
        generated_at=gen_str,
    )
    return Response(
        content=buffer.getvalue(),
        media_type=MEDIA_TYPE,
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.get("/export.xlsx")
def export_excel(
    period: str = Query(""),
    db: Session = Depends(get_db),
    _user=Depends(require_user),
):
    period = valid_period(period or None)
    selected = resolve_period("month", period)
    transactions = _fetch(db, period)
    return _xlsx_for_period_and_rows(db, selected, transactions, f"catat-{period}.xlsx")


@router.get("/export/transaksi.csv")
def export_transactions_csv(
    period: str = Query(""),
    db: Session = Depends(get_db),
    _user=Depends(require_user),
):
    """CSV transaksi saja — dompet & kategori terbentuk otomatis saat import."""
    period = valid_period(period or None)
    transactions = _fetch(db, period)
    rows = _transaction_rows(transactions, wallet.balances_map(db))
    content = build_transaction_csv(rows).getvalue()
    return _csv_response(content, f"catat-transaksi-{period}.csv")


@router.get("/transactions/export.xlsx")
def export_filtered_excel(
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
    )
    transactions = _fetch_filtered(
        db,
        selected,
        account_id=account_id,
        category_id=category_id,
        kind=kind,
        tag=tag,
        q=q,
    )
    slug = selected.key or "semua"
    return _xlsx_for_period_and_rows(db, selected, transactions, f"catat-{slug}.xlsx")


@router.get("/transactions/export.csv")
def export_filtered_csv(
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
    )
    transactions = _fetch_filtered(
        db,
        selected,
        account_id=account_id,
        category_id=category_id,
        kind=kind,
        tag=tag,
        q=q,
    )
    rows = _transaction_rows(transactions, wallet.balances_map(db))
    content = build_transaction_csv(rows).getvalue()
    slug = selected.key or "semua"
    return _csv_response(content, f"catat-transaksi-{slug}.csv")


# ---------------------------------------------------------------------------
# Backup & Restore JSON v20 (kompatibel v15 Android ExportEngine.kt)
# ---------------------------------------------------------------------------


def _build_backup_v20(db: Session) -> dict:
    accs = db.scalars(select(Account).order_by(Account.id)).all()
    cats = db.scalars(select(Category).order_by(Category.id)).all()
    txs = db.scalars(select(Transaction).order_by(Transaction.id)).all()
    buds = db.scalars(select(Budget).order_by(Budget.id)).all()
    recs = db.scalars(select(Receivable).order_by(Receivable.id)).all()
    goals = db.scalars(select(Goal).options(joinedload(Goal.deposits)).order_by(Goal.id)).unique().all()
    presets = db.scalars(select(TransactionPreset).order_by(TransactionPreset.sort_order)).all()
    subs = db.scalars(select(Subscription).order_by(Subscription.id)).all()
    insts = db.scalars(select(Installment).order_by(Installment.id)).all()
    scheds = db.scalars(select(InstallmentSchedule).order_by(InstallmentSchedule.id)).all()
    wishes = db.scalars(select(WishlistItem).order_by(WishlistItem.id)).all()

    acc_cid = {a.id: (a.client_id or str(a.id)) for a in accs}
    cat_cid = {c.id: (c.client_id or str(c.id)) for c in cats}
    inst_cid = {i.id: i.client_id for i in insts}

    return {
        "version": 20,
        "exportedAt": iso_wib(utcnow()),
        "cycleStartDay": settings_service.get_cycle_start_day(db),
        "language": settings_service.get_language(db),
        "currencyCode": settings_service.get_currency_code(db),
        "accounts": [
            {
                "local_id": a.client_id or str(a.id),
                "name": a.name,
                "kind": a.kind,
                "opening_balance": a.opening_balance,
                "archived": bool(a.archived),
                "updated_at": iso_wib(a.updated_at),
            }
            for a in accs
        ],
        "categories": [
            {
                "local_id": c.client_id or str(c.id),
                "name": c.name,
                "kind": c.kind,
                "color": c.color,
                "sort_order": c.sort_order,
                "is_fixed": c.is_fixed,
                "updated_at": iso_wib(c.updated_at),
            }
            for c in cats
        ],
        "transactions": [
            {
                "local_id": t.client_id or str(t.id),
                "kind": t.kind,
                "amount": t.amount,
                "account_local_id": acc_cid.get(t.account_id),
                "to_account_local_id": acc_cid.get(t.to_account_id),
                "category_local_id": cat_cid.get(t.category_id),
                "merchant": t.merchant,
                "note": t.note,
                "tags": t.tag_list,
                "parent_local_id": t.parent_local_id,
                "is_fixed_override": t.is_fixed_override,
                "occurred_at": iso_wib(t.occurred_at),
                "status": t.status,
                "source": t.source,
                "deleted": t.deleted_at is not None,
            }
            for t in txs
        ],
        "budgets": [
            {
                "local_id": b.client_id or str(b.id),
                "category_local_id": cat_cid.get(b.category_id),
                "period": b.period,
                "amount": b.amount,
            }
            for b in buds
        ],
        "receivables": [
            {
                "local_id": r.client_id,
                "transaction_local_id": r.transaction_local_id,
                "debtor_name": r.debtor_name,
                "total_amount": r.total_amount,
                "paid_amount": r.paid_amount,
                "status": r.status,
                "note": r.note,
                "deleted": r.deleted_at is not None,
            }
            for r in recs
        ],
        "goals": [
            {
                "local_id": g.local_id,
                "name": g.name,
                "target_amount": g.target_amount,
                "color": g.color,
                "deadline": g.deadline,
                "account_local_id": g.account_local_id,
                "created_at": g.created_at,
                "updated_at": g.updated_at,
                "deleted": bool(g.deleted),
                "deposits": [
                    {"local_id": d.local_id, "amount": d.amount, "date": d.date, "note": d.note}
                    for d in g.deposits
                ],
            }
            for g in goals
        ],
        "favorites": [
            {
                "local_id": p.client_id,
                "label": p.label,
                "kind": p.kind,
                "amount": p.amount,
                "account_local_id": acc_cid.get(p.account_id),
                "to_account_local_id": acc_cid.get(p.to_account_id),
                "category_local_id": cat_cid.get(p.category_id),
                "merchant": p.merchant,
                "note": p.note,
                "tags": p.tag_list,
                "icon": p.icon,
                "sort_order": p.sort_order,
                "pinned": bool(p.pinned),
                "deleted": p.deleted_at is not None,
            }
            for p in presets
        ],
        "recurring": [
            {
                "local_id": s.client_id,
                "title": s.title,
                "kind": s.kind,
                "amount": s.amount,
                "account_local_id": acc_cid.get(s.account_id),
                "to_account_local_id": acc_cid.get(s.to_account_id),
                "category_local_id": cat_cid.get(s.category_id),
                "merchant": s.merchant,
                "note": s.note,
                "billing_cycle": s.billing_cycle,
                "day_of_month": s.day_of_month,
                "next_billing_date": s.next_billing_date,
                "reminder_days_before": s.reminder_days_before,
                "active": bool(s.active),
                "deleted": s.deleted_at is not None,
            }
            for s in subs
        ],
        "installments": [
            {
                "local_id": i.client_id,
                "title": i.title,
                "account_local_id": acc_cid.get(i.account_id),
                "category_local_id": cat_cid.get(i.category_id),
                "total_principal": i.total_principal,
                "monthly_interest_rate": i.monthly_interest_rate,
                "monthly_admin_fee": i.monthly_admin_fee,
                "tenor_months": i.tenor_months,
                "start_date": i.start_date,
                "status": i.status,
                "deleted": i.deleted_at is not None,
            }
            for i in insts
        ],
        "installmentSchedules": [
            {
                "local_id": s.client_id,
                "installment_local_id": inst_cid.get(s.installment_id),
                "installment_number": s.installment_number,
                "due_date": s.due_date,
                "principal_amount": s.principal_amount,
                "interest_amount": s.interest_amount,
                "is_paid": bool(s.is_paid),
                "transaction_local_id": s.transaction_local_id,
            }
            for s in scheds
        ],
        "wishlist": [
            {
                "local_id": w.client_id,
                "name": w.name,
                "estimated_price": w.estimated_price,
                "account_local_id": acc_cid.get(w.account_id),
                "category_local_id": cat_cid.get(w.category_id),
                "cooldown_hours": w.cooldown_hours,
                "unlock_at": iso_wib(w.unlock_at),
                "status": w.status,
                "note": w.note,
                "deleted": w.deleted_at is not None,
            }
            for w in wishes
        ],
    }


def _restore_backup_payload(db: Session, payload: dict) -> dict:
    """Restore JSON backup v15 maupun v20 secara idempoten dalam 1 transaksi."""
    version = int(payload.get("version") or 15)
    cycle_day = int(payload.get("cycleStartDay") or 1) if version >= 16 else int(payload.get("cycleStartDay") or 1)
    cycle_day = max(1, min(31, cycle_day))
    settings_service.set_cycle_start_day(db, cycle_day)
    if payload.get("language") in ("id", "en"):
        settings_service.set_language(db, payload["language"])
    if payload.get("currencyCode"):
        try:
            settings_service.set_currency_code(db, payload["currencyCode"])
        except ValueError:
            pass

    counts = {"accounts": 0, "categories": 0, "transactions": 0, "budgets": 0, "presets": 0, "installments": 0}
    now = utcnow()

    for a in payload.get("accounts") or []:
        lid = str(a.get("local_id") or a.get("localId") or uuid.uuid4())
        row = db.scalar(select(Account).where(Account.client_id == lid).limit(1))
        if row is None and a.get("name"):
            row = db.scalar(select(Account).where(Account.name == a["name"]).limit(1))
            if row is not None:
                row.client_id = lid
        if row is None:
            row = Account(client_id=lid)
            db.add(row)
        row.name = wallet.normalize_name(a.get("name") or "Dompet")[:80]
        row.kind = a.get("kind") or "cash"
        row.opening_balance = int(a.get("opening_balance", a.get("openingBalance", 0)) or 0)
        row.archived = bool(a.get("archived", False))
        db.flush()
        counts["accounts"] += 1

    for c in payload.get("categories") or []:
        lid = str(c.get("local_id") or c.get("localId") or uuid.uuid4())
        row = db.scalar(select(Category).where(Category.client_id == lid).limit(1))
        if row is None and c.get("name"):
            row = db.scalar(select(Category).where(Category.name == c["name"]).limit(1))
            if row is not None:
                row.client_id = lid
        if row is None:
            cname = str(c.get("name") or "Lainnya")[:60]
            ckind = c.get("kind") or "expense"
            raw_fixed = c.get("is_fixed", c.get("isFixed"))
            row = Category(
                client_id=lid,
                name=cname,
                kind=ckind,
                color=c.get("color") or category_color(cname),
                sort_order=int(c.get("sort_order", c.get("sortOrder", 0)) or 0),
                is_fixed=(bool(raw_fixed) if (ckind == "expense" and raw_fixed is not None) else None),
            )
            db.add(row)
        else:
            raw_fixed = c.get("is_fixed", c.get("isFixed"))
            if raw_fixed is not None and row.kind == "expense":
                row.is_fixed = bool(raw_fixed)
        db.flush()
        counts["categories"] += 1

    acc_pk = {x.client_id: x.id for x in db.scalars(select(Account)).all() if x.client_id}
    cat_pk = {x.client_id: x.id for x in db.scalars(select(Category)).all() if x.client_id}

    for t in payload.get("transactions") or []:
        lid = str(t.get("local_id") or t.get("localId") or uuid.uuid4())
        row = db.scalar(select(Transaction).where(Transaction.client_id == lid).limit(1))
        if row is None:
            row = Transaction(client_id=lid)
            db.add(row)
        row.kind = str(t.get("kind") or "expense").lower()
        row.amount = int(t.get("amount") or 0)
        acc_lid = t.get("account_local_id") or t.get("accountLocalId")
        row.account_id = acc_pk.get(acc_lid) or wallet.ensure_default_account(db).id
        to_lid = t.get("to_account_local_id") or t.get("toAccountLocalId")
        row.to_account_id = acc_pk.get(to_lid) if row.kind == "transfer" else None
        cat_lid = t.get("category_local_id") or t.get("categoryLocalId")
        row.category_id = cat_pk.get(cat_lid) if row.kind != "transfer" else None
        row.merchant = t.get("merchant")
        row.note = t.get("note")
        row.parent_local_id = t.get("parent_local_id") or t.get("parentLocalId")
        row.tags = receivables_service.serialize_tags(receivables_service.normalize_tags(t.get("tags")))
        if row.kind != "expense":
            row.is_fixed_override = None
        elif "is_fixed_override" in t or "isFixedOverride" in t:
            raw_ovr = t.get("is_fixed_override", t.get("isFixedOverride"))
            row.is_fixed_override = bool(raw_ovr) if raw_ovr is not None else None
        row.occurred_at = parse_to_utc_naive(t.get("occurred_at") or t.get("occurredAt"))
        row.status = t.get("status") or "confirmed"
        src = str(t.get("source") or "import").strip().lower()
        row.source = src if src in SOURCE_ALLOWED else "import"
        row.deleted_at = now if t.get("deleted") else None
        db.flush()
        counts["transactions"] += 1

    for b in payload.get("budgets") or []:
        lid = str(b.get("local_id") or b.get("localId") or uuid.uuid4())
        cat_id = cat_pk.get(b.get("category_local_id") or b.get("categoryLocalId"))
        if not cat_id:
            continue
        period_str = str(b.get("period") or "")[:7]
        row = db.scalar(select(Budget).where(Budget.client_id == lid).limit(1))
        if row is None:
            row = db.scalar(select(Budget).where(Budget.category_id == cat_id, Budget.period == period_str).limit(1))
        if row is None:
            row = Budget(client_id=lid, category_id=cat_id, period=period_str, amount=int(b.get("amount") or 0))
            db.add(row)
        else:
            row.amount = int(b.get("amount") or 0)
        db.flush()
        counts["budgets"] += 1

    for p in payload.get("favorites") or []:
        lid = str(p.get("local_id") or p.get("localId") or uuid.uuid4())
        row = db.scalar(select(TransactionPreset).where(TransactionPreset.client_id == lid).limit(1))
        if row is None:
            row = TransactionPreset(client_id=lid, created_at=now, updated_at=now)
            db.add(row)
        row.label = str(p.get("label") or p.get("name") or "Preset")[:80]
        row.kind = str(p.get("kind") or "expense").lower()
        row.amount = int(p.get("amount") or 0)
        row.account_id = acc_pk.get(p.get("account_local_id") or p.get("accountLocalId"))
        row.to_account_id = acc_pk.get(p.get("to_account_local_id") or p.get("toAccountLocalId"))
        row.category_id = cat_pk.get(p.get("category_local_id") or p.get("categoryLocalId"))
        row.merchant = p.get("merchant")
        row.note = p.get("note")
        row.tags = receivables_service.serialize_tags(receivables_service.normalize_tags(p.get("tags")))
        row.icon = str(p.get("icon") or "other")[:32]
        row.sort_order = int(p.get("sort_order", p.get("sortOrder", 0)) or 0)
        row.pinned = bool(p.get("pinned", True))
        row.deleted_at = now if p.get("deleted") else None
        db.flush()
        counts["presets"] += 1

    for inst in payload.get("installments") or []:
        lid = str(inst.get("local_id") or inst.get("localId") or uuid.uuid4())
        row = db.scalar(select(Installment).where(Installment.client_id == lid).limit(1))
        if row is None:
            row = Installment(client_id=lid, created_at=now, updated_at=now)
            db.add(row)
        row.title = str(inst.get("title") or "Cicilan")[:120]
        row.account_id = acc_pk.get(inst.get("account_local_id") or inst.get("accountLocalId"))
        row.category_id = cat_pk.get(inst.get("category_local_id") or inst.get("categoryLocalId"))
        row.total_principal = int(inst.get("total_principal", inst.get("totalPrincipal", 0)) or 0)
        row.monthly_interest_rate = float(inst.get("monthly_interest_rate", inst.get("monthlyInterestRate", 0.0)) or 0.0)
        row.monthly_admin_fee = int(inst.get("monthly_admin_fee", inst.get("monthlyAdminFee", 0)) or 0)
        row.tenor_months = int(inst.get("tenor_months", inst.get("tenorMonths", 1)) or 1)
        row.start_date = str(inst.get("start_date") or inst.get("startDate") or now_local().date().isoformat())[:10]
        row.status = str(inst.get("status") or "ACTIVE")[:16]
        row.deleted_at = now if inst.get("deleted") else None
        db.flush()
        counts["installments"] += 1

    inst_pk = {x.client_id: x.id for x in db.scalars(select(Installment)).all()}
    for sched in payload.get("installmentSchedules") or []:
        lid = str(sched.get("local_id") or sched.get("localId") or uuid.uuid4())
        parent_id = inst_pk.get(sched.get("installment_local_id") or sched.get("installmentLocalId"))
        if not parent_id:
            continue
        row = db.scalar(select(InstallmentSchedule).where(InstallmentSchedule.client_id == lid).limit(1))
        if row is None:
            row = InstallmentSchedule(client_id=lid, installment_id=parent_id, updated_at=now)
            db.add(row)
        row.installment_number = int(sched.get("installment_number", sched.get("installmentNumber", 1)) or 1)
        row.due_date = str(sched.get("due_date") or sched.get("dueDate") or now_local().date().isoformat())[:10]
        row.principal_amount = int(sched.get("principal_amount", sched.get("principalAmount", 0)) or 0)
        row.interest_amount = int(sched.get("interest_amount", sched.get("interestAmount", 0)) or 0)
        row.is_paid = bool(sched.get("is_paid", sched.get("isPaid", False)))
        row.transaction_local_id = sched.get("transaction_local_id") or sched.get("transactionLocalId")
        db.flush()

    db.commit()
    wallet.sync_balances(db)
    return counts


@router.get("/export/backup.json")
def export_backup_json(db: Session = Depends(get_db), _user=Depends(require_user)):
    data = _build_backup_v20(db)
    return Response(
        content=json.dumps(data, ensure_ascii=False, indent=2),
        media_type="application/json; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="catat-backup-v20.json"'},
    )


@router.get("/api/v1/backup.json")
def api_export_backup_json(db: Session = Depends(get_db), _auth=Depends(require_api_auth)):
    return JSONResponse(_build_backup_v20(db))


@router.post("/api/import-backup")
async def web_import_backup_json(
    request: Request,
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    _user=Depends(require_user),
):
    check_origin(request)
    raw = await file.read()
    try:
        payload = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as exc:
        raise HTTPException(status_code=400, detail="File JSON backup tidak valid") from exc
    counts = _restore_backup_payload(db, payload)
    return {"ok": True, "counts": counts}


@router.post("/api/v1/backup/restore")
def api_restore_backup_json(
    payload: dict,
    db: Session = Depends(get_db),
    _auth=Depends(require_api_auth),
):
    counts = _restore_backup_payload(db, payload)
    return {"ok": True, "counts": counts}
