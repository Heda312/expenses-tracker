"""Layanan Target Tabungan (Goals) terintegrasi dompet (Spec B.0).

Aturan sinkronisasi dengan aplikasi Android:
- Setiap target memiliki dompet sendiri yang ditambat lewat ``account_local_id``.
- Progres target selalu dihitung dari SALDO dompet tertambat (bukan ``sum(deposits)``),
  sehingga pengeluaran/transfer keluar dari dompet target langsung memengaruhi progres.
- Setoran target membuat baris log ``GoalDeposit`` sekaligus transaksi ``income``
  dengan ``client_id`` yang sama pada dompet target.
- ``Goal.created_at`` dan ``Goal.updated_at`` disimpan sebagai ISO string lokal verbatim
  untuk konsistensi last-write-wins (LWW) dengan klien Android.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime, time

from sqlalchemy import func, select
from sqlalchemy.orm import Session, joinedload

from app.models import Account, Goal, GoalDeposit, Transaction
from app.services import cleanup, wallet
from app.services.dates import TZ, now_local, to_utc


def goal_timestamp_now() -> str:
    """ISO string lokal presisi detik untuk LWW string comparison klien."""
    return now_local().replace(microsecond=0).isoformat()


def _unique_target_wallet_name(db: Session, goal_name: str) -> str:
    base = f"{goal_name.strip()} (Target)"[:72]
    candidate = base
    suffix = 2
    while (
        db.scalar(
            select(Account.id).where(func.lower(Account.name) == candidate.lower()).limit(1)
        )
        is not None
    ):
        suffix_str = f" {suffix}"
        candidate = f"{base[: 80 - len(suffix_str)]}{suffix_str}"
        suffix += 1
    return candidate


def _ensure_goal_wallet(db: Session, goal: Goal) -> Account:
    if goal.account_local_id:
        existing = db.scalar(
            select(Account).where(Account.client_id == goal.account_local_id).limit(1)
        )
        if existing is not None:
            return existing

    acc = Account(
        name=_unique_target_wallet_name(db, goal.name),
        kind="cash",
        opening_balance=0,
    )
    db.add(acc)
    db.flush()  # sync_hooks mengisi acc.client_id
    goal.account_local_id = acc.client_id
    return acc


def goal_progress_list(db: Session) -> list[dict]:
    """Ambil semua target aktif beserta progres dari saldo dompet tertambat."""
    goals = db.scalars(
        select(Goal)
        .options(joinedload(Goal.deposits))
        .where(Goal.deleted == 0)
        .order_by(Goal.id.desc())
    ).unique().all()

    snapshot = wallet.balances(db, include_archived=True)
    acc_rows = {
        a.client_id: a
        for a in db.scalars(select(Account)).all()
        if a.client_id
    }
    bal_by_id = {item["id"]: item for item in snapshot}

    items: list[dict] = []
    for goal in goals:
        linked_acc = acc_rows.get(goal.account_local_id) if goal.account_local_id else None
        bal_info = bal_by_id.get(linked_acc.id) if linked_acc else None

        deposits = sorted(goal.deposits, key=lambda d: (d.date, d.id), reverse=True)
        deposit_sum = sum(int(d.amount or 0) for d in deposits)

        if bal_info is not None:
            saved = int(bal_info["balance"])
        else:
            saved = deposit_sum

        target = int(goal.target_amount or 0)
        pct = max(0, min(999, round(saved / target * 100))) if target > 0 else 0
        remaining = max(target - saved, 0)

        items.append(
            {
                "id": goal.id,
                "local_id": goal.local_id,
                "name": goal.name,
                "target_amount": target,
                "saved": saved,
                "remaining": remaining,
                "pct": pct,
                "bar_pct": min(pct, 100),
                "completed": target > 0 and saved >= target,
                "color": goal.color or "#4f8a6b",
                "deadline": goal.deadline,
                "account_local_id": goal.account_local_id,
                "wallet_id": linked_acc.id if linked_acc else None,
                "wallet_name": linked_acc.name if linked_acc else None,
                "updated_at": goal.updated_at,
                "deposits": deposits,
                "deposit_count": len(deposits),
            }
        )

    return items


def create_goal_with_wallet(
    db: Session,
    name: str,
    target_amount: int,
    color: str | None = None,
    deadline: str | None = None,
    initial_amount: int = 0,
    source: str = "web",
) -> Goal:
    clean_name = " ".join(name.split())[:120]
    ts = goal_timestamp_now()

    acc = Account(
        name=_unique_target_wallet_name(db, clean_name),
        kind="cash",
        opening_balance=0,
    )
    db.add(acc)
    db.flush()

    goal = Goal(
        local_id=str(uuid.uuid4()),
        name=clean_name,
        target_amount=int(target_amount),
        color=color or "#4f8a6b",
        deadline=deadline or None,
        account_local_id=acc.client_id,
        created_at=ts,
        updated_at=ts,
        deleted=0,
    )
    db.add(goal)
    db.flush()

    if initial_amount and initial_amount > 0:
        add_goal_deposit(
            db,
            goal,
            int(initial_amount),
            now_local().date(),
            note="Setoran awal",
            source=source,
        )

    db.commit()
    wallet.sync_balances(db)
    db.refresh(goal)
    return goal


def add_goal_deposit(
    db: Session,
    goal: Goal,
    amount: int,
    dep_date: date,
    note: str | None = None,
    source: str = "web",
) -> GoalDeposit:
    acc = _ensure_goal_wallet(db, goal)
    dep_local_id = str(uuid.uuid4())
    clean_note = " ".join(note.split())[:200] if note and note.strip() else None

    dep = GoalDeposit(
        goal_id=goal.id,
        local_id=dep_local_id,
        amount=int(amount),
        date=dep_date.isoformat(),
        note=clean_note,
    )
    db.add(dep)

    tx = Transaction(
        client_id=dep_local_id,
        kind="income",
        amount=int(amount),
        account_id=acc.id,
        merchant=f"Setoran {goal.name}"[:120],
        note=clean_note,
        occurred_at=to_utc(datetime.combine(dep_date, time(12, 0), tzinfo=TZ)),
        source=source,
        status="confirmed",
    )
    db.add(tx)

    goal.updated_at = goal_timestamp_now()
    db.flush()
    return dep


def delete_goal_deposit(db: Session, goal: Goal, deposit_id: int) -> bool:
    dep = db.scalar(
        select(GoalDeposit).where(
            GoalDeposit.id == deposit_id,
            GoalDeposit.goal_id == goal.id,
        )
    )
    if dep is None:
        return False

    tx = db.scalar(
        select(Transaction).where(
            Transaction.client_id == dep.local_id,
            Transaction.deleted_at.is_(None),
        )
    )
    if tx is not None:
        from app.models import utcnow

        tx.deleted_at = utcnow()
        tx.status = "rejected"

    db.delete(dep)
    goal.updated_at = goal_timestamp_now()
    db.commit()
    wallet.sync_balances(db)
    return True


def soft_delete_goal(db: Session, goal: Goal) -> None:
    goal.deleted = 1
    goal.updated_at = goal_timestamp_now()

    acc = None
    if goal.account_local_id:
        acc = db.scalar(
            select(Account).where(Account.client_id == goal.account_local_id).limit(1)
        )

    if acc is not None:
        # Hapus via ORM dulu supaya sync_hooks mencatat tombstone transaksi ke HP
        txs = db.scalars(select(Transaction).where(Transaction.account_id == acc.id)).all()
        for tx in txs:
            db.delete(tx)
        db.flush()
        cleanup.delete_account(db, acc.id, force=True)
    else:
        db.commit()

    wallet.sync_balances(db)
