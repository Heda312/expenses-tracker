"""Halaman & API Asisten Bot AI Web (terintegrasi sync chat_messages & proxy router).

Catatan keamanan & desain:
- API key, URL endpoint, dan konfigurasi model TIDAK pernah disimpan di database
  server atau ditulis ke log server; semuanya disimpan lokal di browser user.
- Endpoint proxy `/api/ai-proxy/*` hanya bisa diakses oleh user yang sudah login
  (cookie sesi `sid` + validasi Origin) dan hanya menerima skema `http://`/`https://`.
"""

from __future__ import annotations

import json
import re
import uuid
from datetime import date, datetime, time
from typing import Any, Literal
from urllib.parse import urlparse

import httpx
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session, joinedload

from app.db import get_db
from app.models import (
    Account,
    AuditLog,
    Budget,
    Category,
    ChatMessage,
    Goal,
    Transaction,
    User,
    category_color,
    utcnow,
)
from app.security import COOKIE_NAME, check_origin, require_user, resolve_session
from app.services import goals as goals_service
from app.services import ledger, receivables as receivables_service, wallet
from app.services.dates import TZ, current_period, now_local, to_local, to_utc, today_local
from app.services.money import format_idr, parse_amount
from app.templating import templates

router = APIRouter()


def require_web_api_user(request: Request, db: Session = Depends(get_db)) -> User:
    user = resolve_session(db, request.cookies.get(COOKIE_NAME))
    if user is None:
        raise HTTPException(status_code=401, detail="Sesi tidak valid, silakan login ulang")
    return user


def _validate_base_url(raw: str) -> str:
    cleaned = (raw or "").strip().rstrip("/")
    if not cleaned:
        raise HTTPException(status_code=400, detail="URL endpoint wajib diisi")
    if "://" not in cleaned:
        if re.match(r"^(localhost|127\.0\.0\.1|\d{1,3}(?:\.\d{1,3}){3})(:\d+)?(\/|$)", cleaned, re.I):
            cleaned = f"http://{cleaned}"
        else:
            cleaned = f"https://{cleaned}"
    parsed = urlparse(cleaned)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise HTTPException(status_code=400, detail="URL endpoint harus memakai http:// atau https://")
    return cleaned


def _parse_iso_dt_utc(value: str | None) -> datetime:
    if not value:
        return utcnow()
    raw = value.strip().replace("Z", "+00:00")
    try:
        dt = datetime.fromisoformat(raw)
    except ValueError:
        return utcnow()
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=TZ)
    return to_utc(dt)


def _parse_action_dt_utc(date_str: str | None) -> datetime:
    today = today_local()
    if date_str and date_str.strip():
        raw = date_str.strip()
        try:
            if len(raw) == 10:
                parsed_date = date.fromisoformat(raw)
                at_time = (
                    now_local().time().replace(microsecond=0)
                    if parsed_date == today
                    else time(12, 0)
                )
                return to_utc(datetime.combine(parsed_date, at_time, tzinfo=TZ))
            dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=TZ)
            return to_utc(dt)
        except ValueError:
            pass
    return to_utc(now_local().replace(microsecond=0))


def _resolve_account(db: Session, name_or_id: str | int | None, create_missing: bool = True) -> Account | None:
    if name_or_id is None or (isinstance(name_or_id, str) and not name_or_id.strip()):
        return None
    if isinstance(name_or_id, int) or (isinstance(name_or_id, str) and name_or_id.strip().isdigit()):
        acc = db.get(Account, int(name_or_id))
        if acc is not None:
            return acc
    if isinstance(name_or_id, str):
        by_cid = db.scalar(select(Account).where(Account.client_id == name_or_id.strip()).limit(1))
        if by_cid is not None:
            return by_cid
        clean = wallet.normalize_name(name_or_id)
        existing = db.scalar(select(Account).where(func.lower(Account.name) == clean.lower()).limit(1))
        if existing is not None:
            return existing
        if create_missing and clean:
            acc, _ = wallet.get_or_create_account(db, clean)
            return acc
    return None


def _resolve_category(db: Session, name_or_id: str | int | None, kind: str, create_missing: bool = True) -> Category | None:
    if name_or_id is None or (isinstance(name_or_id, str) and not name_or_id.strip()):
        return None
    if isinstance(name_or_id, int) or (isinstance(name_or_id, str) and name_or_id.strip().isdigit()):
        cat = db.get(Category, int(name_or_id))
        if cat is not None:
            return cat
    if isinstance(name_or_id, str):
        by_cid = db.scalar(select(Category).where(Category.client_id == name_or_id.strip()).limit(1))
        if by_cid is not None:
            return by_cid
        clean = " ".join(name_or_id.split())[:60]
        existing = db.scalar(select(Category).where(func.lower(Category.name) == clean.lower()).limit(1))
        if existing is not None:
            return existing
        if create_missing and clean:
            max_order = db.scalar(select(func.max(Category.sort_order))) or 0
            cat = Category(
                name=clean,
                kind="income" if kind == "income" else "expense",
                color=category_color(clean),
                sort_order=int(max_order) + 1,
            )
            db.add(cat)
            db.flush()
            return cat
    return None


def _audit_tx(db: Session, tx: Transaction, action: str, before: dict | None) -> None:
    after = {
        "kind": tx.kind,
        "amount": tx.amount,
        "account_id": tx.account_id,
        "to_account_id": tx.to_account_id,
        "category_id": tx.category_id,
        "merchant": tx.merchant,
        "note": tx.note,
        "occurred_at": tx.occurred_at.isoformat() if tx.occurred_at else None,
        "status": tx.status,
    }
    db.add(
        AuditLog(
            entity="transaction",
            entity_id=tx.id,
            action=action,
            before_json=json.dumps(before, ensure_ascii=False) if before is not None else None,
            after_json=json.dumps(after, ensure_ascii=False),
        )
    )


def _session_rows(db: Session, limit: int = 50) -> list[dict]:
    msgs = db.scalars(
        select(ChatMessage)
        .where(ChatMessage.deleted_at.is_(None))
        .order_by(ChatMessage.created_at.asc(), ChatMessage.id.asc())
    ).all()

    grouped: dict[str, dict] = {}
    for m in msgs:
        item = grouped.get(m.session_id)
        if item is None:
            item = {
                "session_id": m.session_id,
                "started_at": m.created_at or m.updated_at,
                "updated_at": m.updated_at or m.created_at,
                "count": 0,
                "preview": "",
            }
            grouped[m.session_id] = item
        item["count"] += 1
        if m.updated_at and (item["updated_at"] is None or m.updated_at > item["updated_at"]):
            item["updated_at"] = m.updated_at
        if not item["preview"] and m.role == "user" and m.content.strip():
            item["preview"] = m.content.strip().splitlines()[0][:80]

    sessions = sorted(
        grouped.values(),
        key=lambda s: s["updated_at"] or datetime(1970, 1, 1),
        reverse=True,
    )[:limit]

    for s in sessions:
        if not s["preview"]:
            s["preview"] = f"Sesi {s['session_id'][:8]}"
    return sessions


def _build_financial_snapshot(db: Session) -> dict:
    today = today_local()
    period = current_period()
    month_summary = ledger.summary(db, period)
    balances = wallet.balances(db, include_archived=False)
    total_bal = sum(item["balance"] for item in balances)

    acc_rows = {
        a.id: a
        for a in db.scalars(select(Account).where(Account.archived.is_(False))).all()
    }
    cats_all = db.scalars(select(Category).order_by(Category.kind, Category.sort_order, Category.name)).all()
    top_expense_cats = ledger.category_totals(db, period, kind="expense", limit=12)
    budgets = ledger.budget_progress(db, period)
    goals = goals_service.goal_progress_list(db)
    rec_sum = receivables_service.outstanding_summary(db)

    recent = db.scalars(
        select(Transaction)
        .options(joinedload(Transaction.category), joinedload(Transaction.account), joinedload(Transaction.to_account))
        .where(Transaction.status == "confirmed", Transaction.deleted_at.is_(None))
        .order_by(Transaction.occurred_at.desc(), Transaction.id.desc())
        .limit(15)
    ).all()

    lines = [
        "KONDISI SEKARANG:",
        f"- Tanggal hari ini: {today.isoformat()}",
        f"- Periode aktif: {period}",
        f"- Total saldo aktif: {format_idr(total_bal)}",
        (
            f"- Bulan aktif ({period}): masuk {format_idr(month_summary['income'])}, "
            f"keluar {format_idr(month_summary['expense'])}, "
            f"selisih {format_idr(month_summary['net'])}"
        ),
        "",
        "DOMPET AKTIF:",
    ]
    for item in balances:
        acc = acc_rows.get(item["id"])
        cid = acc.client_id if acc and acc.client_id else str(item["id"])
        lines.append(f"- [id={cid}] {item['name']} ({item['kind']}): {format_idr(item['balance'])}")
    if not balances:
        lines.append("- (belum ada dompet)")

    lines.append("")
    lines.append("TOP 12 KATEGORI PENGELUARAN BULAN INI:")
    for item in top_expense_cats:
        lines.append(f"- {item['name']}: {format_idr(item['total'])} ({item['pct']}%)")
    if not top_expense_cats:
        lines.append("- (belum ada pengeluaran bulan ini)")

    exp_names = [c.name for c in cats_all if c.kind == "expense"]
    inc_names = [c.name for c in cats_all if c.kind == "income"]
    lines.append("")
    lines.append(f"KATEGORI EXPENSE: {', '.join(exp_names) if exp_names else '-'}")
    lines.append(f"KATEGORI INCOME: {', '.join(inc_names) if inc_names else '-'}")

    lines.append("")
    lines.append(f"BUDGET PERIODE {period}:")
    for b in budgets:
        lines.append(f"- {b['name']}: {format_idr(b['spent'])} / {format_idr(b['amount'])} ({b['pct']}%)")
    if not budgets:
        lines.append("- (belum ada budget)")

    lines.append("")
    lines.append("TARGET TABUNGAN:")
    for g in goals:
        lines.append(
            f"- [id={g['local_id']}] {g['name']}: {format_idr(g['saved'])} / "
            f"{format_idr(g['target_amount'])} ({g['pct']}%)"
        )
    if not goals:
        lines.append("- (belum ada target tabungan)")

    lines.append("")
    lines.append(
        f"HUTANG / TALANGAN AKTIF: {rec_sum['unpaid_receivables_count']} orang · "
        f"total sisa {format_idr(rec_sum['outstanding_receivables'])}"
    )

    lines.append("")
    lines.append("15 TRANSAKSI TERAKHIR:")
    for tx in recent:
        tx_id = tx.client_id or str(tx.id)
        local_dt = to_local(tx.occurred_at).date().isoformat() if tx.occurred_at else "-"
        cat_name = tx.category.name if tx.category else "-"
        acc_name = tx.account.name if tx.account else "-"
        if tx.kind == "transfer" and tx.to_account:
            acc_name = f"{acc_name} -> {tx.to_account.name}"
        merchant = tx.merchant or tx.note or "-"
        lines.append(
            f"- [id={tx_id}] {local_dt} | {tx.kind} | {format_idr(tx.amount)} | "
            f"kat={cat_name} | dompet={acc_name} | {merchant} | src={tx.source}"
        )
    if not recent:
        lines.append("- (belum ada transaksi)")

    return {
        "snapshot_text": "\n".join(lines),
        "today": today.isoformat(),
        "period": period,
        "accounts": [
            {
                "id": item["id"],
                "local_id": acc_rows[item["id"]].client_id if item["id"] in acc_rows else None,
                "name": item["name"],
                "kind": item["kind"],
                "balance": item["balance"],
            }
            for item in balances
        ],
        "categories": [
            {
                "id": c.id,
                "local_id": c.client_id,
                "name": c.name,
                "kind": c.kind,
                "color": c.color,
            }
            for c in cats_all
        ],
        "goals": [
            {
                "id": g["id"],
                "local_id": g["local_id"],
                "name": g["name"],
                "saved": g["saved"],
                "target_amount": g["target_amount"],
            }
            for g in goals
        ],
    }


# ---------------------------------------------------------------------------
# Halaman Web /chats
# ---------------------------------------------------------------------------


@router.get("/chats")
def chats_page(
    request: Request,
    session: str = Query(""),
    db: Session = Depends(get_db),
    _user=Depends(require_user),
):
    sessions = _session_rows(db)
    active_session_id = session.strip()
    if not active_session_id and sessions:
        active_session_id = sessions[0]["session_id"]

    messages = []
    if active_session_id:
        messages = db.scalars(
            select(ChatMessage)
            .where(
                ChatMessage.session_id == active_session_id,
                ChatMessage.deleted_at.is_(None),
            )
            .order_by(ChatMessage.created_at.asc(), ChatMessage.id.asc())
        ).all()

    return templates.TemplateResponse(
        request,
        "chats.html",
        {
            "page_name": "chats",
            "sessions": sessions,
            "active_session_id": active_session_id,
            "messages": messages,
        },
    )


# ---------------------------------------------------------------------------
# API Web Chat & Sinkronisasi Sesi
# ---------------------------------------------------------------------------


class WebChatMessageIn(BaseModel):
    model_config = ConfigDict(extra="ignore")
    local_id: str | None = None
    session_id: str
    role: str = "user"
    content: str
    created_at: str | None = None


class SaveMessagesRequest(BaseModel):
    model_config = ConfigDict(extra="ignore")
    messages: list[WebChatMessageIn] = []


class ProposalActionIn(BaseModel):
    model_config = ConfigDict(extra="ignore")
    type: Literal["transaction", "budget", "goal_deposit", "edit_transaction"]
    kind: str | None = None
    amount: Any = None
    account: str | None = None
    toAccount: str | None = None
    to_account: str | None = None
    category: str | None = None
    merchant: str | None = None
    note: str | None = None
    date: str | None = None
    period: str | None = None
    goal: str | None = None
    goalId: str | None = None
    targetId: str | int | None = None
    target_id: str | int | None = None


class ApplyActionsRequest(BaseModel):
    model_config = ConfigDict(extra="ignore")
    actions: list[ProposalActionIn] = []


@router.get("/api/web-chat/context")
def web_chat_context(
    db: Session = Depends(get_db),
    _user=Depends(require_web_api_user),
):
    return _build_financial_snapshot(db)


@router.get("/api/web-chat/sessions")
def web_chat_sessions(
    db: Session = Depends(get_db),
    _user=Depends(require_web_api_user),
):
    rows = _session_rows(db)
    return {
        "sessions": [
            {
                "session_id": s["session_id"],
                "started_at": s["started_at"].isoformat() if s["started_at"] else None,
                "updated_at": s["updated_at"].isoformat() if s["updated_at"] else None,
                "count": s["count"],
                "preview": s["preview"],
            }
            for s in rows
        ]
    }


@router.get("/api/web-chat/sessions/{session_id}")
def web_chat_session_messages(
    session_id: str,
    db: Session = Depends(get_db),
    _user=Depends(require_web_api_user),
):
    msgs = db.scalars(
        select(ChatMessage)
        .where(
            ChatMessage.session_id == session_id,
            ChatMessage.deleted_at.is_(None),
        )
        .order_by(ChatMessage.created_at.asc(), ChatMessage.id.asc())
    ).all()
    return {
        "session_id": session_id,
        "messages": [
            {
                "local_id": m.client_id,
                "session_id": m.session_id,
                "role": m.role,
                "content": m.content,
                "created_at": m.created_at.isoformat() if m.created_at else None,
                "updated_at": m.updated_at.isoformat() if m.updated_at else None,
            }
            for m in msgs
        ],
    }


@router.post("/api/web-chat/messages")
def web_chat_save_messages(
    request: Request,
    payload: SaveMessagesRequest,
    db: Session = Depends(get_db),
    _user=Depends(require_web_api_user),
):
    check_origin(request)
    saved = []
    for item in payload.messages:
        cid = (item.local_id or "").strip() or str(uuid.uuid4())
        row = db.scalar(select(ChatMessage).where(ChatMessage.client_id == cid).limit(1))
        if row is None:
            row = ChatMessage(
                client_id=cid,
                created_at=_parse_iso_dt_utc(item.created_at),
            )
            db.add(row)
        row.session_id = item.session_id
        row.role = item.role if item.role in ("user", "assistant") else "user"
        row.content = item.content
        row.deleted_at = None
        db.flush()
        saved.append({"local_id": row.client_id, "server_id": row.id})
    db.commit()
    return {"saved": saved}


@router.delete("/api/web-chat/sessions/{session_id}")
def web_chat_delete_session(
    session_id: str,
    request: Request,
    db: Session = Depends(get_db),
    _user=Depends(require_web_api_user),
):
    check_origin(request)
    msgs = db.scalars(
        select(ChatMessage).where(
            ChatMessage.session_id == session_id,
            ChatMessage.deleted_at.is_(None),
        )
    ).all()
    now = utcnow()
    for m in msgs:
        m.deleted_at = now
    db.commit()
    return {"deleted": len(msgs)}


@router.delete("/api/web-chat/sessions")
def web_chat_delete_all_sessions(
    request: Request,
    db: Session = Depends(get_db),
    _user=Depends(require_web_api_user),
):
    check_origin(request)
    msgs = db.scalars(
        select(ChatMessage).where(ChatMessage.deleted_at.is_(None))
    ).all()
    now = utcnow()
    for m in msgs:
        m.deleted_at = now
    db.commit()
    return {"deleted": len(msgs)}


@router.post("/api/web-chat/apply-actions")
def web_chat_apply_actions(
    request: Request,
    payload: ApplyActionsRequest,
    db: Session = Depends(get_db),
    _user=Depends(require_web_api_user),
):
    check_origin(request)
    applied: list[dict] = []
    errors: list[str] = []

    for idx, act in enumerate(payload.actions):
        try:
            if act.type == "transaction":
                amt = parse_amount(act.amount)
                if not amt or amt <= 0:
                    raise ValueError("Nominal transaksi tidak valid")
                kind = act.kind if act.kind in ("expense", "income", "transfer") else "expense"
                acc = _resolve_account(db, act.account, create_missing=True) or wallet.ensure_default_account(db)
                to_acc = None
                cat = None
                if kind == "transfer":
                    to_name = act.toAccount or act.to_account
                    to_acc = _resolve_account(db, to_name, create_missing=True)
                    if to_acc is None or to_acc.id == acc.id:
                        raise ValueError("Transfer membutuhkan dompet tujuan yang berbeda")
                else:
                    cat = _resolve_category(db, act.category, kind, create_missing=True)

                tx = Transaction(
                    kind=kind,
                    amount=int(amt),
                    account_id=acc.id,
                    to_account_id=to_acc.id if to_acc else None,
                    category_id=cat.id if cat else None,
                    merchant=(act.merchant or "").strip()[:120] or None,
                    note=(act.note or "").strip()[:500] or None,
                    occurred_at=_parse_action_dt_utc(act.date),
                    source="ai",
                    status="confirmed",
                    category_source="ai" if cat else None,
                )
                db.add(tx)
                db.flush()
                _audit_tx(db, tx, "create", None)
                applied.append({"index": idx, "type": "transaction", "id": tx.id, "client_id": tx.client_id})

            elif act.type == "budget":
                amt = parse_amount(act.amount)
                if not amt or amt <= 0:
                    raise ValueError("Nominal budget tidak valid")
                cat = _resolve_category(db, act.category, "expense", create_missing=True)
                if cat is None:
                    raise ValueError("Kategori budget wajib diisi")
                period_str = (act.period or "").strip() or current_period()
                if len(period_str) != 7 or period_str[4] != "-":
                    period_str = current_period()
                existing = db.scalar(
                    select(Budget).where(
                        Budget.category_id == cat.id,
                        Budget.period == period_str,
                    ).limit(1)
                )
                if existing is not None:
                    existing.amount = int(amt)
                    budget_row = existing
                else:
                    budget_row = Budget(category_id=cat.id, period=period_str, amount=int(amt))
                    db.add(budget_row)
                db.flush()
                applied.append({"index": idx, "type": "budget", "id": budget_row.id})

            elif act.type == "goal_deposit":
                amt = parse_amount(act.amount)
                if not amt or amt <= 0:
                    raise ValueError("Nominal setoran target tidak valid")
                goal = None
                if act.goalId:
                    goal = db.scalar(
                        select(Goal).where(Goal.local_id == act.goalId, Goal.deleted == 0).limit(1)
                    )
                if goal is None and act.goal:
                    g_name = act.goal.strip().lower()
                    all_goals = db.scalars(select(Goal).where(Goal.deleted == 0)).all()
                    goal = next((g for g in all_goals if g.name.lower() == g_name), None)
                    if goal is None:
                        goal = next((g for g in all_goals if g_name in g.name.lower()), None)
                if goal is None:
                    raise ValueError(f"Target tabungan '{act.goal or act.goalId or ''}' tidak ditemukan")

                dep_date = today_local()
                if act.date and act.date.strip():
                    try:
                        dep_date = date.fromisoformat(act.date.strip()[:10])
                    except ValueError:
                        pass
                dep = goals_service.add_goal_deposit(
                    db, goal=goal, amount=int(amt), dep_date=dep_date, note=act.note, source="ai"
                )
                applied.append({"index": idx, "type": "goal_deposit", "id": dep.id, "goal": goal.name})

            elif act.type == "edit_transaction":
                raw_target = act.targetId if act.targetId is not None else act.target_id
                if raw_target is None or str(raw_target).strip() == "":
                    raise ValueError("targetId wajib diisi untuk edit transaksi")
                target_str = str(raw_target).strip()
                tx = db.scalar(
                    select(Transaction).where(
                        Transaction.client_id == target_str,
                        Transaction.deleted_at.is_(None),
                    ).limit(1)
                )
                if tx is None and target_str.isdigit():
                    tx = db.scalar(
                        select(Transaction).where(
                            Transaction.id == int(target_str),
                            Transaction.deleted_at.is_(None),
                        ).limit(1)
                    )
                if tx is None:
                    raise ValueError(f"Transaksi {target_str} tidak ditemukan")

                before = {
                    "kind": tx.kind,
                    "amount": tx.amount,
                    "account_id": tx.account_id,
                    "to_account_id": tx.to_account_id,
                    "category_id": tx.category_id,
                    "merchant": tx.merchant,
                    "note": tx.note,
                    "occurred_at": tx.occurred_at.isoformat() if tx.occurred_at else None,
                    "status": tx.status,
                }
                if act.kind in ("expense", "income", "transfer"):
                    tx.kind = act.kind
                if act.amount is not None:
                    amt = parse_amount(act.amount)
                    if not amt or amt <= 0:
                        raise ValueError("Nominal ubahan tidak valid")
                    tx.amount = int(amt)
                if act.account:
                    acc = _resolve_account(db, act.account, create_missing=True)
                    if acc is not None:
                        tx.account_id = acc.id
                if tx.kind == "transfer":
                    to_name = act.toAccount or act.to_account
                    if to_name:
                        to_acc = _resolve_account(db, to_name, create_missing=True)
                        if to_acc is not None and to_acc.id != tx.account_id:
                            tx.to_account_id = to_acc.id
                    tx.category_id = None
                else:
                    tx.to_account_id = None
                    if act.category:
                        cat = _resolve_category(db, act.category, tx.kind, create_missing=True)
                        if cat is not None:
                            tx.category_id = cat.id
                if act.merchant is not None:
                    tx.merchant = act.merchant.strip()[:120] or None
                if act.note is not None:
                    tx.note = act.note.strip()[:500] or None
                if act.date:
                    tx.occurred_at = _parse_action_dt_utc(act.date)
                db.flush()
                _audit_tx(db, tx, "update", before)
                applied.append({"index": idx, "type": "edit_transaction", "id": tx.id})

        except Exception as exc:
            errors.append(f"Aksi #{idx + 1}: {exc}")

    if applied:
        db.commit()
        wallet.sync_balances(db)
    else:
        db.rollback()

    return {"applied": applied, "errors": errors}


# ---------------------------------------------------------------------------
# Proxy Terautentikasi ke Custom AI Router (bebas CORS / Mixed Content)
# ---------------------------------------------------------------------------


class ProxyModelsRequest(BaseModel):
    base_url: str
    api_key: str = ""


class ProxyChatRequest(BaseModel):
    base_url: str
    api_key: str = ""
    payload: dict[str, Any] = Field(default_factory=dict)


@router.post("/api/ai-proxy/models")
async def ai_proxy_models(
    request: Request,
    body: ProxyModelsRequest,
    _user=Depends(require_web_api_user),
):
    check_origin(request)
    base_url = _validate_base_url(body.base_url)
    target = base_url if base_url.endswith("/models") else f"{base_url}/models"
    headers = {"Accept": "application/json"}
    if body.api_key.strip():
        headers["Authorization"] = f"Bearer {body.api_key.strip()}"

    try:
        async with httpx.AsyncClient(timeout=15.0, follow_redirects=True) as client:
            resp = await client.get(target, headers=headers)
    except httpx.RequestError as exc:
        raise HTTPException(status_code=502, detail=f"Gagal menghubungi router AI: {exc}") from None

    if resp.status_code >= 400:
        detail = resp.text[:300] if resp.text else f"HTTP {resp.status_code}"
        raise HTTPException(status_code=resp.status_code, detail=detail)

    try:
        data = resp.json()
    except ValueError as exc:
        raise HTTPException(status_code=502, detail="Respons /models bukan JSON yang valid") from exc

    raw_items = data.get("data") or data.get("models") or []
    models: list[str] = []
    if isinstance(raw_items, list):
        for item in raw_items:
            if isinstance(item, str):
                models.append(item)
            elif isinstance(item, dict):
                mid = item.get("id") or item.get("name") or item.get("model")
                if mid:
                    models.append(str(mid))

    unique_sorted = sorted({m.strip() for m in models if m and m.strip()})
    return {"models": unique_sorted}


@router.post("/api/ai-proxy/chat")
async def ai_proxy_chat(
    request: Request,
    body: ProxyChatRequest,
    _user=Depends(require_web_api_user),
):
    check_origin(request)
    base_url = _validate_base_url(body.base_url)
    target = (
        base_url
        if base_url.endswith("/chat/completions")
        else f"{base_url}/chat/completions"
    )
    headers = {
        "Content-Type": "application/json",
        "Accept": "text/event-stream, application/json",
    }
    if body.api_key.strip():
        headers["Authorization"] = f"Bearer {body.api_key.strip()}"

    is_stream = bool(body.payload.get("stream"))
    if not is_stream:
        try:
            async with httpx.AsyncClient(timeout=90.0, follow_redirects=True) as client:
                resp = await client.post(target, headers=headers, json=body.payload)
        except httpx.RequestError as exc:
            raise HTTPException(status_code=502, detail=f"Gagal menghubungi router AI: {exc}") from None

        try:
            data = resp.json()
        except ValueError:
            data = {"error": resp.text[:400]}
        return JSONResponse(data, status_code=resp.status_code)

    client = httpx.AsyncClient(timeout=httpx.Timeout(connect=20.0, read=180.0, write=30.0, pool=10.0), follow_redirects=True)
    req = client.build_request("POST", target, headers=headers, json=body.payload)
    try:
        upstream = await client.send(req, stream=True)
    except httpx.RequestError as exc:
        await client.aclose()
        raise HTTPException(status_code=502, detail=f"Gagal menghubungi router AI: {exc}") from None

    if upstream.status_code >= 400:
        err_bytes = await upstream.aread()
        await upstream.aclose()
        await client.aclose()
        try:
            err_json = json.loads(err_bytes.decode("utf-8", errors="replace"))
        except ValueError:
            err_json = {"error": err_bytes.decode("utf-8", errors="replace")[:400]}
        return JSONResponse(err_json, status_code=upstream.status_code)

    async def event_stream():
        try:
            async for chunk in upstream.aiter_bytes():
                if await request.is_disconnected():
                    break
                if chunk:
                    yield chunk
        finally:
            await upstream.aclose()
            await client.aclose()

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )
