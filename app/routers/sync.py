"""Sinkronisasi dua-arah untuk aplikasi Android Catat.

A. /sync   -> 4 entitas inti; cursor = timestamp UTC detik (`since`); push idempoten via client_id.
B. /goals  -> target nabung; full-list pull (tanpa cursor); updated_at string verbatim (LWW).

Single-user (kolom user_id tidak ada) — dijaga auth `require_api_auth`. Balas 404 bila belum dipasang.
"""

from __future__ import annotations

from datetime import datetime
from typing import List

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import BaseModel, ConfigDict
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.db import get_db
from app.models import (Account, Budget, Category, ChatMessage, Goal, GoalDeposit,
                        Receivable, Transaction, category_color, sync_tombstones, utcnow)
from app.routers.api import require_api_auth
from app.services import cleanup, wallet
from app.services.dates import iso_wib, parse_to_utc_naive, to_local
from app.services.labels import SOURCE_ALLOWED
from app.services.receivables import normalize_tags, parse_tags, serialize_tags

router = APIRouter(prefix="/api/v1", tags=["sync"])

TX_KINDS = {"expense", "income", "transfer", "receivable", "repayment"}
RECEIVABLE_STATUSES = {"UNPAID", "PARTIAL", "PAID"}

# ---------------------------------------------------------------------------
# Helper
# ---------------------------------------------------------------------------

def _z(dt: datetime | None) -> str | None:
    """UTC naive dari DB -> 'YYYY-MM-DDTHH:MM:SS+07:00' (WIB presisi detik)."""
    return iso_wib(dt)


def _in_utc(value: str | None) -> datetime:
    """ISO klien (+07:00 / Z / naive) -> UTC naive untuk disimpan/dibandingkan."""
    return parse_to_utc_naive(value)


def _find(model, local_id: str, db: Session):
    return db.scalar(select(model).where(model.client_id == local_id).limit(1))


# ---------------------------------------------------------------------------
# A) Skema push (sesuai SyncModels.kt klien)
# ---------------------------------------------------------------------------

class AccountChange(BaseModel):
    model_config = ConfigDict(extra="ignore")
    local_id: str; name: str; kind: str
    opening_balance: int = 0; archived: bool = False
    updated_at: str; deleted: bool = False

class CategoryChange(BaseModel):
    model_config = ConfigDict(extra="ignore")
    local_id: str; name: str; kind: str
    color: str | None = None; sort_order: int = 0
    is_fixed: bool | None = None
    updated_at: str; deleted: bool = False

class TxChange(BaseModel):
    model_config = ConfigDict(extra="ignore")
    local_id: str; kind: str; amount: int
    account_local_id: str | None = None
    to_account_local_id: str | None = None
    category_local_id: str | None = None
    merchant: str | None = None; note: str | None = None
    occurred_at: str; status: str = "confirmed"
    source: str | None = None
    parent_local_id: str | None = None
    tags: list[str] | str | None = None
    is_fixed_override: bool | None = None
    updated_at: str; deleted: bool = False

class BudgetChange(BaseModel):
    model_config = ConfigDict(extra="ignore")
    local_id: str; category_local_id: str; period: str
    amount: int; updated_at: str; deleted: bool = False

class ChatChange(BaseModel):
    model_config = ConfigDict(extra="ignore")
    local_id: str
    session_id: str
    role: str
    content: str
    created_at: str | None = None
    updated_at: str
    deleted: bool = False

class ReceivableChange(BaseModel):
    model_config = ConfigDict(extra="ignore")
    local_id: str
    transaction_local_id: str
    debtor_name: str
    total_amount: int
    paid_amount: int = 0
    status: str = "UNPAID"
    note: str | None = None
    created_at: str | None = None
    updated_at: str
    deleted: bool = False

class SyncPushRequest(BaseModel):
    model_config = ConfigDict(extra="ignore")
    accounts: List[AccountChange] = []
    categories: List[CategoryChange] = []
    transactions: List[TxChange] = []
    budgets: List[BudgetChange] = []
    chats: List[ChatChange] = []
    receivables: List[ReceivableChange] = []


# ---------------------------------------------------------------------------
# A) POST /sync  (PUSH)  — urut FK-safe: akun/kategori -> transaksi -> budget -> hard-delete -> chat -> receivables
# ---------------------------------------------------------------------------

@router.post("/sync")
def sync_push(payload: SyncPushRequest, db: Session = Depends(get_db),
              _auth=Depends(require_api_auth)):
    res: dict = {
        "accounts": [],
        "categories": [],
        "transactions": [],
        "budgets": [],
        "chats": [],
        "receivables": [],
    }

    def echo(bucket: str, local_id: str, row=None, server_id: int | None = None):
        res[bucket].append({
            "local_id": local_id,
            "server_id": server_id if server_id is not None else (row.id if row else None),
            "updated_at": _z(row.updated_at) if row is not None else None,
        })

    # 1) DOMPET & KATEGORI (non-delete) lebih dulu -> referensi transaksi bisa resolve.
    del_accounts, del_categories, del_budgets = [], [], []

    for a in payload.accounts:
        if a.deleted:
            del_accounts.append(a); continue
        row = _find(Account, a.local_id, db)
        if row is None:                                   # nama sama -> reuse baris web/bot + adopsi id
            row = db.scalar(select(Account).where(func.lower(Account.name) == a.name.lower()).limit(1))
            if row is not None:
                row.client_id = a.local_id                # adopsi client_id (asumsi 1 perangkat)
        if row is None:
            row = Account(client_id=a.local_id); db.add(row)
        row.name = wallet.normalize_name(a.name)[:80]
        row.kind = a.kind or row.kind or "cash"
        row.opening_balance = int(a.opening_balance or 0)
        row.archived = bool(a.archived)
        db.flush()
        echo("accounts", a.local_id, row)

    for c in payload.categories:
        if c.deleted:
            del_categories.append(c); continue
        row = _find(Category, c.local_id, db)
        if row is None:
            row = db.scalar(select(Category).where(func.lower(Category.name) == c.name.lower()).limit(1))
            if row is not None:
                row.client_id = c.local_id
        if row is None:
            row = Category(
                client_id=c.local_id,
                name=c.name[:60],
                kind=c.kind,
                color=c.color or category_color(c.name),
                is_fixed=(bool(c.is_fixed) if (c.kind == "expense" and c.is_fixed is not None) else None),
            )
            db.add(row)
        else:
            row.name, row.kind = c.name[:60], c.kind
            if c.color:
                row.color = c.color
            row.sort_order = c.sort_order
            if row.kind != "expense":
                row.is_fixed = None
            elif c.is_fixed is not None:
                row.is_fixed = bool(c.is_fixed)
        db.flush()
        echo("categories", c.local_id, row)

    acc_pk = {x.client_id: x.id for x in db.scalars(select(Account)).all() if x.client_id}
    cat_pk = {x.client_id: x.id for x in db.scalars(select(Category)).all() if x.client_id}

    # 2) TRANSAKSI (soft-delete native; resolve FK lewat client_id).
    for t in payload.transactions:
        row = _find(Transaction, t.local_id, db)
        if t.deleted:
            if row is not None:
                row.deleted_at = utcnow(); row.status = "rejected"
                db.flush()
            echo("transactions", t.local_id, row)
            continue
        account_id = acc_pk.get(t.account_local_id)
        if account_id is None:                            # resolve sebelum db.add(row) agar flush default account aman
            account_id = wallet.ensure_default_account(db).id
        if row is None:
            row = Transaction(client_id=t.local_id); db.add(row)
        kind_val = (t.kind or "expense").strip().lower()
        row.kind = kind_val if kind_val in TX_KINDS else "expense"
        row.amount = int(t.amount)
        row.account_id = account_id
        row.to_account_id = acc_pk.get(t.to_account_local_id) if row.kind == "transfer" else None
        row.category_id = cat_pk.get(t.category_local_id) if row.kind != "transfer" else None
        row.merchant, row.note = t.merchant, t.note
        row.occurred_at = _in_utc(t.occurred_at)
        row.status = t.status or "confirmed"
        src = (t.source or "").strip().lower()
        row.source = src if src in SOURCE_ALLOWED else "app"
        row.parent_local_id = (t.parent_local_id or "").strip()[:64] or None
        row.tags = serialize_tags(normalize_tags(t.tags))
        if row.kind != "expense":
            row.is_fixed_override = None
        elif "is_fixed_override" in t.model_fields_set:
            row.is_fixed_override = t.is_fixed_override
        row.deleted_at = None
        db.flush()
        echo("transactions", t.local_id, row)

    # 3) BUDGET (unik kategori+periode).
    for b in payload.budgets:
        if b.deleted:
            del_budgets.append(b); continue
        row = _find(Budget, b.local_id, db)
        cat_id = cat_pk.get(b.category_local_id)
        if row is None and cat_id:
            row = db.scalar(select(Budget).where(Budget.category_id == cat_id,
                                                 Budget.period == b.period).limit(1))
        if row is None:
            row = Budget(client_id=b.local_id, category_id=cat_id, period=b.period,
                         amount=int(b.amount)); db.add(row)
        else:
            if not row.client_id:
                row.client_id = b.local_id
            row.category_id, row.period, row.amount = cat_id, b.period, int(b.amount)
        db.flush()
        echo("budgets", b.local_id, row)

    # 4) HARD-DELETE FK-safe (pakai service yang sudah ada; listener -> tombstone otomatis).
    for b in del_budgets:                                # budget dulu (anak dari kategori)
        row = _find(Budget, b.local_id, db)
        sid = row.id if row else None
        if row is not None:
            db.delete(row)
        echo("budgets", b.local_id, server_id=sid)
    for c in del_categories:
        row = _find(Category, c.local_id, db)
        sid = row.id if row else None
        if row is not None:
            cleanup.delete_category(db, row.id)          # detach transaksi mati + hapus budget + commit
        echo("categories", c.local_id, server_id=sid)
    for a in del_accounts:
        row = _find(Account, a.local_id, db)
        sid = row.id if row else None
        if row is not None:
            cleanup.delete_account(db, row.id, force=True)   # transaksi HP sudah di-soft-delete di (2)
        echo("accounts", a.local_id, server_id=sid)

    # 5) CHAT (upsert by client_id; soft delete native; updated_at distempel listener).
    for m in payload.chats:
        row = _find(ChatMessage, m.local_id, db)
        if m.deleted:
            if row is not None:
                row.deleted_at = utcnow()
                db.flush()
            echo("chats", m.local_id, row)
            continue
        if row is None:
            row = ChatMessage(client_id=m.local_id)
            row.created_at = _in_utc(m.created_at) if m.created_at else utcnow()
            db.add(row)
        row.session_id = m.session_id
        row.role = m.role if m.role in ("user", "assistant") else "user"
        row.content = m.content
        row.deleted_at = None
        db.flush()
        echo("chats", m.local_id, row)

    # 6) RECEIVABLES (Mode Talangan & Piutang; upsert by client_id; soft delete native).
    for r in payload.receivables:
        row = _find(Receivable, r.local_id, db)
        if r.deleted:
            if row is not None:
                row.deleted_at = utcnow()
                db.flush()
            echo("receivables", r.local_id, row)
            continue
        if row is None:
            row = Receivable(
                client_id=r.local_id,
                created_at=_in_utc(r.created_at) if r.created_at else utcnow(),
            )
            db.add(row)
        row.transaction_local_id = r.transaction_local_id
        row.debtor_name = (r.debtor_name or "").strip()[:120] or "Teman"
        row.total_amount = int(r.total_amount or 0)
        row.paid_amount = int(r.paid_amount or 0)
        st = (r.status or "").strip().upper()
        if st not in RECEIVABLE_STATUSES:
            if row.paid_amount >= row.total_amount and row.total_amount > 0:
                st = "PAID"
            elif row.paid_amount > 0:
                st = "PARTIAL"
            else:
                st = "UNPAID"
        row.status = st
        row.note = r.note
        row.deleted_at = None
        db.flush()
        echo("receivables", r.local_id, row)

    db.commit()
    wallet.sync_balances(db)                              # jaga cache saldo (sama seperti endpoint lain)
    res["cursor"] = _z(utcnow().replace(microsecond=0))   # posisi setelah batch ini
    return res


# ---------------------------------------------------------------------------
# A) GET /sync?since=  (PULL)  — baris `updated_at >= since` + tombstone
# ---------------------------------------------------------------------------

@router.get("/sync")
def sync_pull(since: str = Query(""), db: Session = Depends(get_db),
              _auth=Depends(require_api_auth)):
    start = _in_utc(since.strip()) if since.strip() else None
    acc_cid = {a.id: a.client_id for a in db.scalars(select(Account)).all()}
    cat_cid = {c.id: c.client_id for c in db.scalars(select(Category)).all()}

    def changed(model):
        q = select(model)
        if start is not None:
            q = q.where(model.updated_at >= start)       # `>=` = tak pernah melewatkan write sedetik
        return db.scalars(q.order_by(model.updated_at, model.id)).all()

    out: dict = {
        "accounts": [],
        "categories": [],
        "transactions": [],
        "budgets": [],
        "chats": [],
        "receivables": [],
    }
    stamps: list[datetime] = []

    for a in changed(Account):
        stamps.append(a.updated_at)
        out["accounts"].append(dict(local_id=a.client_id, server_id=a.id, name=a.name, kind=a.kind,
            opening_balance=a.opening_balance, archived=bool(a.archived),
            updated_at=_z(a.updated_at), deleted=False))
    for c in changed(Category):
        stamps.append(c.updated_at)
        out["categories"].append(dict(local_id=c.client_id, server_id=c.id, name=c.name, kind=c.kind,
            color=c.color, sort_order=c.sort_order, is_fixed=c.is_fixed, updated_at=_z(c.updated_at), deleted=False))
    for t in changed(Transaction):
        stamps.append(t.updated_at)
        out["transactions"].append(dict(local_id=t.client_id, server_id=t.id, kind=t.kind, amount=t.amount,
            account_local_id=acc_cid.get(t.account_id), to_account_local_id=acc_cid.get(t.to_account_id),
            category_local_id=cat_cid.get(t.category_id), merchant=t.merchant, note=t.note,
            occurred_at=_z(t.occurred_at),
            occurred_at_local=to_local(t.occurred_at).isoformat() if t.occurred_at else None,
            status=t.status, source=t.source,
            parent_local_id=t.parent_local_id,
            tags=parse_tags(t.tags),
            is_fixed_override=t.is_fixed_override,
            created_at=_z(t.created_at),
            updated_at=_z(t.updated_at), deleted=t.deleted_at is not None))
    for b in changed(Budget):
        stamps.append(b.updated_at)
        out["budgets"].append(dict(local_id=b.client_id, server_id=b.id,
            category_local_id=cat_cid.get(b.category_id), period=b.period, amount=b.amount,
            updated_at=_z(b.updated_at), deleted=False))
    for m in changed(ChatMessage):
        stamps.append(m.updated_at)
        out["chats"].append(dict(local_id=m.client_id, server_id=m.id, session_id=m.session_id,
            role=m.role, content=m.content, created_at=_z(m.created_at),
            updated_at=_z(m.updated_at), deleted=m.deleted_at is not None))
    for r in changed(Receivable):
        stamps.append(r.updated_at)
        out["receivables"].append(dict(local_id=r.client_id, server_id=r.id,
            transaction_local_id=r.transaction_local_id,
            debtor_name=r.debtor_name, total_amount=r.total_amount, paid_amount=r.paid_amount,
            status=r.status, note=r.note, created_at=_z(r.created_at),
            updated_at=_z(r.updated_at), deleted=r.deleted_at is not None))

    # tombstone: hard-delete dompet/kategori/budget/tx dirambatkan sebagai {local_id, deleted:true}.
    tomb_q = select(sync_tombstones.c.entity, sync_tombstones.c.client_id,
                    sync_tombstones.c.deleted_at)
    if start is not None:
        tomb_q = tomb_q.where(sync_tombstones.c.deleted_at >= start)  # select bertipe -> datetime sungguhan
    tomb = db.execute(tomb_q).all()
    for entity, cid, when in tomb:
        stamps.append(when)
        if entity in out:
            out[entity].append(dict(local_id=cid, server_id=None, updated_at=_z(when), deleted=True))

    out["cursor"] = _z(max(stamps)) if stamps else (since.strip() or None)
    out["has_more"] = False   # delta per-siklus kecil; cukup satu halaman. (lihat catatan paging §A.5)
    return out


# ---------------------------------------------------------------------------
# B) Goals — wire shape = GoalSyncModels.kt klien
# ---------------------------------------------------------------------------

class DepositPayload(BaseModel):
    model_config = ConfigDict(extra="ignore")
    local_id: str; amount: int; date: str; note: str | None = None

class GoalPayload(BaseModel):
    model_config = ConfigDict(extra="ignore")
    local_id: str; name: str; target_amount: int
    color: str | None = None; deadline: str | None = None
    account_local_id: str | None = None          # dompet target (B.0) — WAJIB disimpan & di-echo
    updated_at: str; deleted: bool = False
    deposits: List[DepositPayload] = []


def _goal_json(db: Session, goal: Goal) -> dict:
    deps = db.scalars(select(GoalDeposit).where(GoalDeposit.goal_id == goal.id)).all()
    return {
        "id": goal.id, "local_id": goal.local_id, "name": goal.name,
        "target_amount": goal.target_amount, "color": goal.color, "deadline": goal.deadline,
        "account_local_id": goal.account_local_id,
        "created_at": goal.created_at, "updated_at": goal.updated_at,
        "deleted": bool(goal.deleted),
        "deposits": [{"id": d.id, "local_id": d.local_id, "amount": d.amount,
                      "date": d.date, "note": d.note} for d in deps],
    }


def _replace_deposits(db: Session, goal: Goal, deposits: List[DepositPayload]) -> None:
    """Dokumen dikirim utuh -> samakan himpunan deposit (upsert by local_id, sisanya hapus)."""
    incoming = {d.local_id: d for d in deposits}
    existing = {d.local_id: d for d in
                db.scalars(select(GoalDeposit).where(GoalDeposit.goal_id == goal.id)).all()}
    for lid, dep in existing.items():
        if lid not in incoming:
            db.delete(dep)
    for lid, d in incoming.items():
        if lid in existing:
            row = existing[lid]
            row.amount, row.date, row.note = d.amount, d.date, d.note
        else:
            db.add(GoalDeposit(goal_id=goal.id, local_id=lid, amount=d.amount,
                               date=d.date, note=d.note))


@router.get("/goals")
def goals_list(db: Session = Depends(get_db), _auth=Depends(require_api_auth)):
    goals = db.scalars(select(Goal)).all()                # ikut sertakan tombstone (deleted=1)
    return {"goals": [_goal_json(db, g) for g in goals]}


@router.post("/goals", status_code=201)
def goals_create(payload: GoalPayload, db: Session = Depends(get_db),
                 _auth=Depends(require_api_auth)):
    goal = db.scalar(select(Goal).where(Goal.local_id == payload.local_id).limit(1))  # idempoten
    if goal is None:
        goal = Goal(local_id=payload.local_id, created_at=payload.updated_at)
        db.add(goal)
    goal.name = payload.name
    goal.target_amount = int(payload.target_amount)
    goal.color = payload.color
    goal.deadline = payload.deadline
    goal.account_local_id = payload.account_local_id      # tautkan dompet target (B.0)
    goal.updated_at = payload.updated_at                  # VERBATIM, jangan timpa utcnow()
    goal.deleted = 1 if payload.deleted else 0
    db.flush()
    _replace_deposits(db, goal, payload.deposits)
    db.commit(); db.refresh(goal)
    return _goal_json(db, goal)


@router.put("/goals/{goal_id}")
def goals_update(goal_id: int, payload: GoalPayload, db: Session = Depends(get_db),
                 _auth=Depends(require_api_auth)):
    goal = db.get(Goal, goal_id)                          # {id} = id server (integer)
    if goal is None:
        raise HTTPException(404)
    goal.name = payload.name
    goal.target_amount = int(payload.target_amount)
    goal.color = payload.color
    goal.deadline = payload.deadline
    goal.account_local_id = payload.account_local_id
    goal.updated_at = payload.updated_at                  # VERBATIM
    goal.deleted = 1 if payload.deleted else 0
    _replace_deposits(db, goal, payload.deposits)
    db.commit(); db.refresh(goal)
    return _goal_json(db, goal)


@router.delete("/goals/{goal_id}", status_code=204)
def goals_delete(goal_id: int, db: Session = Depends(get_db),
                 _auth=Depends(require_api_auth)):
    goal = db.get(Goal, goal_id)
    if goal is None:
        return Response(status_code=404)                  # HP tetap anggap bersih
    goal.deleted = 1                                      # soft delete (HP prune saat full-pull)
    db.commit()
    return Response(status_code=204)
