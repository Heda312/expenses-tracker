"""Stempel metadata sync (client_id, updated_at) otomatis pada SETIAP penulisan
4 entitas inti, dari jalur mana pun (web, bot, import, API, endpoint sync).
Delete keras (hard delete) dicatat sebagai tombstone agar perangkat lain ikut
menghapus.

Catatan desain:
- updated_at dibulatkan ke DETIK (UTC naive) karena cursor klien berbasis detik.
- Perubahan HANYA kolom cache saldo Account tidak menaikkan updated_at (kalau
  tidak, setiap wallet.sync_balances() akan meng-churn stream sync dengan data
  yang sebenarnya tidak berubah).
- Goals TIDAK ditangani di sini (punya protokol sendiri, timestamp verbatim
  dari klien).
"""

import uuid
from datetime import datetime, timezone

from sqlalchemy import event, inspect, text
from sqlalchemy.orm import Session

from app.models import (
    Account,
    ActivityLog,
    Budget,
    Category,
    ChatMessage,
    Installment,
    InstallmentSchedule,
    Receivable,
    Subscription,
    Transaction,
    TransactionPreset,
    WishlistItem,
)

_MODELS = (
    Account,
    Budget,
    Category,
    Transaction,
    ChatMessage,
    Receivable,
    TransactionPreset,
    Installment,
    InstallmentSchedule,
    Subscription,
    WishlistItem,
)
_TABLE = {
    Account: "accounts",
    Category: "categories",
    Transaction: "transactions",
    Budget: "budgets",
    ChatMessage: "chats",
    Receivable: "receivables",
    TransactionPreset: "presets",
    Installment: "installments",
    InstallmentSchedule: "installment_schedules",
    Subscription: "subscriptions",
    WishlistItem: "wishlist",
}
_ACCOUNT_BALANCE_ONLY = {"cached_balance", "balance_updated_at"}


def _utc_second() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None, microsecond=0)


def _changed_columns(obj) -> set:
    state = inspect(obj)
    return {a.key for a in state.mapper.column_attrs if state.attrs[a.key].history.has_changes()}


@event.listens_for(Session, "before_flush")
def _stamp_sync(session, flush_context, instances):
    now = _utc_second()

    for obj in session.new:
        if isinstance(obj, _MODELS):
            if not getattr(obj, "client_id", None):
                obj.client_id = str(uuid.uuid4())   # baris web/bot dapat UUID stabil
            obj.updated_at = now
        elif isinstance(obj, ActivityLog):
            if not getattr(obj, "client_id", None):
                obj.client_id = str(uuid.uuid4())

    for obj in session.dirty:
        if isinstance(obj, _MODELS):
            changed = _changed_columns(obj)
            if isinstance(obj, Account):
                changed -= _ACCOUNT_BALANCE_ONLY
            if changed:
                obj.updated_at = now

    for obj in session.deleted:
        if isinstance(obj, _MODELS):
            cid = getattr(obj, "client_id", None) or str(uuid.uuid4())
            obj.client_id = cid
            session.execute(
                text("INSERT INTO sync_tombstones (entity, client_id, deleted_at) "
                     "VALUES (:entity, :cid, :when)"),
                {"entity": _TABLE[type(obj)], "cid": cid, "when": now},
            )
