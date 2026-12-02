"""Model database.

Aturan penting yang dipakai di seluruh aplikasi:
- Semua nominal disimpan sebagai INTEGER rupiah (bukan float).
- Semua waktu disimpan dalam UTC (naive), dikonversi ke zona lokal saat ditampilkan.
- Transfer disimpan sebagai SATU baris: account_id (dari) + to_account_id (ke),
  dan tidak dihitung sebagai pemasukan/pengeluaran.
"""

from datetime import datetime, timezone
import json

from sqlalchemy import (
    BigInteger,
    Boolean,
    Column,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Table,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


def utcnow() -> datetime:
    """Waktu sekarang dalam UTC, tanpa timezone info (konsisten untuk SQLite)."""
    return datetime.now(timezone.utc).replace(tzinfo=None)


class Base(DeclarativeBase):
    pass


class Account(Base):
    """Dompet / sumber dana: cash, rekening bank, atau e-wallet."""

    __tablename__ = "accounts"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(80))
    kind: Mapped[str] = mapped_column(String(20), default="cash")  # cash | bank | ewallet
    opening_balance: Mapped[int] = mapped_column(Integer, default=0)
    archived: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)

    # Cache saldo terakhir yang sudah dihitung dari transaksi.
    # Sumber kebenaran tetap tabel transactions (lihat app/services/wallet.py);
    # kolom ini hanya supaya saldo dompet ikut tersimpan dan bisa dibaca
    # cepat oleh API/bot tanpa agregasi ulang.
    cached_balance: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    balance_updated_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    # Metadata sinkronisasi mobile (lihat app/sync_hooks.py).
    client_id: Mapped[str | None] = mapped_column(String(36), nullable=True, unique=True)
    updated_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


import hashlib


def category_color(name: str) -> str:
    """Warna stabil per nama kategori, dipilih dari palet earthy.

    Palet curated supaya donut/legend tetap harmonis dengan tema
    beige × green, bukan RGB acak yang sering bertabrakan.
    """
    palette = [
        "#3e7a4e",  # sage deep
        "#6f9a6b",  # sage
        "#a3a857",  # olive
        "#c99a3f",  # amber
        "#c26a4a",  # terracotta
        "#b76e79",  # rose
        "#8a6a8f",  # plum
        "#6a7fa3",  # slate blue
        "#4f8a8b",  # teal
        "#2f6b45",  # pine
        "#7d8f69",  # moss
        "#c9b48a",  # sand
    ]
    h = hashlib.md5(name.encode()).hexdigest()
    return palette[int(h[:8], 16) % len(palette)]


class Category(Base):
    __tablename__ = "categories"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(60), unique=True)
    kind: Mapped[str] = mapped_column(String(10), default="expense")  # expense | income
    color: Mapped[str] = mapped_column(String(9), default="#34d399")
    sort_order: Mapped[int] = mapped_column(Integer, default=0)
    is_fixed: Mapped[bool | None] = mapped_column(Boolean, nullable=True, default=None)

    client_id: Mapped[str | None] = mapped_column(String(36), nullable=True, unique=True)
    updated_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class Transaction(Base):
    __tablename__ = "transactions"

    id: Mapped[int] = mapped_column(primary_key=True)
    kind: Mapped[str] = mapped_column(String(16))  # expense | income | transfer | receivable | repayment
    amount: Mapped[int] = mapped_column(Integer)

    account_id: Mapped[int] = mapped_column(ForeignKey("accounts.id"))
    to_account_id: Mapped[int | None] = mapped_column(ForeignKey("accounts.id"), nullable=True)
    category_id: Mapped[int | None] = mapped_column(ForeignKey("categories.id"), nullable=True)

    merchant: Mapped[str | None] = mapped_column(String(120), nullable=True)
    note: Mapped[str | None] = mapped_column(String(500), nullable=True)
    occurred_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)

    source: Mapped[str] = mapped_column(String(20), default="web")  # web | telegram | ai | notif | recurring
    status: Mapped[str] = mapped_column(String(20), default="confirmed")  # pending | confirmed | rejected

    # Hasil ekstraksi otomatis, dipakai untuk audit dan debugging.
    confidence: Mapped[float | None] = mapped_column(Float, nullable=True)
    raw_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    image_path: Mapped[str | None] = mapped_column(String(255), nullable=True)
    category_source: Mapped[str | None] = mapped_column(String(20), nullable=True)

    # Untuk mencegah duplikat saat Telegram mengirim update yang sama dua kali.
    telegram_update_id: Mapped[int | None] = mapped_column(BigInteger, unique=True, nullable=True)
    telegram_chat_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    telegram_message_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)

    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    client_id: Mapped[str | None] = mapped_column(String(36), nullable=True, unique=True)
    parent_local_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    tags: Mapped[str | None] = mapped_column(Text, nullable=True)
    is_fixed_override: Mapped[bool | None] = mapped_column(Boolean, nullable=True, default=None)

    account: Mapped["Account"] = relationship(foreign_keys=[account_id])
    to_account: Mapped["Account | None"] = relationship(foreign_keys=[to_account_id])
    category: Mapped["Category | None"] = relationship()

    @property
    def tag_list(self) -> list[str]:
        if not self.tags:
            return []
        try:
            parsed = json.loads(self.tags)
            if isinstance(parsed, list):
                return [str(x).strip() for x in parsed if str(x).strip()]
        except (ValueError, TypeError):
            pass
        return []

    __table_args__ = (
        Index("ix_transactions_occurred_at", "occurred_at"),
        Index("ix_transactions_status", "status"),
        Index("ix_tx_deleted_occurred", "deleted_at", "occurred_at"),
        Index("ix_tx_deleted_kind_occurred", "deleted_at", "kind", "occurred_at"),
        Index("ix_tx_account_deleted", "account_id", "deleted_at"),
        Index("ix_tx_category_deleted", "category_id", "deleted_at"),
    )


class Receivable(Base):
    """Piutang talangan / split bill yang tertambat ke transaksi receivable."""

    __tablename__ = "receivables"

    id: Mapped[int] = mapped_column(primary_key=True)
    client_id: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    transaction_local_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    debtor_name: Mapped[str] = mapped_column(String(120), nullable=False)
    total_amount: Mapped[int] = mapped_column(BigInteger, nullable=False)
    paid_amount: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0, server_default="0")
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="UNPAID", server_default="UNPAID")
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utcnow, index=True)
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class AppSetting(Base):
    """Pengaturan aplikasi global (misal cycle_start_day)."""

    __tablename__ = "app_settings"

    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    value: Mapped[str] = mapped_column(Text, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utcnow)


class TransactionPreset(Base):
    """Preset transaksi 1-tap (pinned ke Dashboard)."""

    __tablename__ = "transaction_presets"

    id: Mapped[int] = mapped_column(primary_key=True)
    client_id: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    label: Mapped[str] = mapped_column(String(80), nullable=False)
    kind: Mapped[str] = mapped_column(String(16), nullable=False, default="expense", server_default="expense")
    amount: Mapped[int] = mapped_column(BigInteger, nullable=False)
    account_id: Mapped[int | None] = mapped_column(ForeignKey("accounts.id", ondelete="SET NULL"), nullable=True)
    to_account_id: Mapped[int | None] = mapped_column(ForeignKey("accounts.id", ondelete="SET NULL"), nullable=True)
    category_id: Mapped[int | None] = mapped_column(ForeignKey("categories.id", ondelete="SET NULL"), nullable=True)
    merchant: Mapped[str | None] = mapped_column(String(120), nullable=True)
    note: Mapped[str | None] = mapped_column(String(500), nullable=True)
    tags: Mapped[str | None] = mapped_column(Text, nullable=True)
    icon: Mapped[str] = mapped_column(String(32), nullable=False, default="other", server_default="other")
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    pinned: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default="1")
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utcnow)
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    account: Mapped["Account | None"] = relationship(foreign_keys=[account_id])
    to_account: Mapped["Account | None"] = relationship(foreign_keys=[to_account_id])
    category: Mapped["Category | None"] = relationship()

    @property
    def tag_list(self) -> list[str]:
        if not self.tags:
            return []
        try:
            parsed = json.loads(self.tags)
            if isinstance(parsed, list):
                return [str(x).strip() for x in parsed if str(x).strip()]
        except (ValueError, TypeError):
            pass
        return []

    __table_args__ = (Index("ix_presets_sort", "pinned", "sort_order"),)


class Installment(Base):
    """Header rencana cicilan / angsuran."""

    __tablename__ = "installments"

    id: Mapped[int] = mapped_column(primary_key=True)
    client_id: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    title: Mapped[str] = mapped_column(String(120), nullable=False)
    account_id: Mapped[int | None] = mapped_column(ForeignKey("accounts.id", ondelete="SET NULL"), nullable=True)
    category_id: Mapped[int | None] = mapped_column(ForeignKey("categories.id", ondelete="SET NULL"), nullable=True)
    total_principal: Mapped[int] = mapped_column(BigInteger, nullable=False)
    monthly_interest_rate: Mapped[float] = mapped_column(Float, nullable=False, default=0.0, server_default="0")
    monthly_admin_fee: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0, server_default="0")
    tenor_months: Mapped[int] = mapped_column(Integer, nullable=False)
    start_date: Mapped[str] = mapped_column(String(10), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="ACTIVE", server_default="ACTIVE")
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utcnow)
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    account: Mapped["Account | None"] = relationship()
    category: Mapped["Category | None"] = relationship()
    schedules: Mapped[list["InstallmentSchedule"]] = relationship(
        back_populates="installment",
        cascade="all, delete-orphan",
        order_by="InstallmentSchedule.installment_number",
    )

    __table_args__ = (Index("ix_installments_status", "status"),)


class InstallmentSchedule(Base):
    """Jadwal angsuran bulanan untuk satu rencana cicilan."""

    __tablename__ = "installment_schedules"

    id: Mapped[int] = mapped_column(primary_key=True)
    client_id: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    installment_id: Mapped[int] = mapped_column(ForeignKey("installments.id", ondelete="CASCADE"), nullable=False)
    installment_number: Mapped[int] = mapped_column(Integer, nullable=False)
    due_date: Mapped[str] = mapped_column(String(10), nullable=False)
    principal_amount: Mapped[int] = mapped_column(BigInteger, nullable=False)
    interest_amount: Mapped[int] = mapped_column(BigInteger, nullable=False)
    is_paid: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default="0")
    transaction_id: Mapped[int | None] = mapped_column(ForeignKey("transactions.id", ondelete="SET NULL"), nullable=True)
    transaction_local_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utcnow)

    installment: Mapped["Installment"] = relationship(back_populates="schedules")

    __table_args__ = (
        Index("ix_inst_sched_parent", "installment_id", "installment_number"),
        Index("ix_inst_sched_due", "is_paid", "due_date"),
    )


class Subscription(Base):
    """Langganan, tagihan rutin, & pengingat trial."""

    __tablename__ = "subscriptions"

    id: Mapped[int] = mapped_column(primary_key=True)
    client_id: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    title: Mapped[str] = mapped_column(String(120), nullable=False)
    kind: Mapped[str] = mapped_column(String(16), nullable=False, default="expense", server_default="expense")
    amount: Mapped[int] = mapped_column(BigInteger, nullable=False)
    account_id: Mapped[int | None] = mapped_column(ForeignKey("accounts.id", ondelete="SET NULL"), nullable=True)
    to_account_id: Mapped[int | None] = mapped_column(ForeignKey("accounts.id", ondelete="SET NULL"), nullable=True)
    category_id: Mapped[int | None] = mapped_column(ForeignKey("categories.id", ondelete="SET NULL"), nullable=True)
    merchant: Mapped[str | None] = mapped_column(String(120), nullable=True)
    note: Mapped[str | None] = mapped_column(String(500), nullable=True)
    billing_cycle: Mapped[str] = mapped_column(String(16), nullable=False, default="MONTHLY", server_default="MONTHLY")
    day_of_month: Mapped[int] = mapped_column(Integer, nullable=False, default=1, server_default="1")
    next_billing_date: Mapped[str] = mapped_column(String(10), nullable=False)
    reminder_days_before: Mapped[int] = mapped_column(Integer, nullable=False, default=2, server_default="2")
    last_recorded_date: Mapped[str | None] = mapped_column(String(10), nullable=True)
    last_notified_date: Mapped[str | None] = mapped_column(String(10), nullable=True)
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default="1")
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utcnow)
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    account: Mapped["Account | None"] = relationship(foreign_keys=[account_id])
    to_account: Mapped["Account | None"] = relationship(foreign_keys=[to_account_id])
    category: Mapped["Category | None"] = relationship()

    __table_args__ = (Index("ix_subscriptions_due", "active", "next_billing_date"),)


class WishlistItem(Base):
    """Wishlist belanja & cooling-off timer."""

    __tablename__ = "wishlist_items"

    id: Mapped[int] = mapped_column(primary_key=True)
    client_id: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    estimated_price: Mapped[int] = mapped_column(BigInteger, nullable=False)
    category_id: Mapped[int | None] = mapped_column(ForeignKey("categories.id", ondelete="SET NULL"), nullable=True)
    account_id: Mapped[int | None] = mapped_column(ForeignKey("accounts.id", ondelete="SET NULL"), nullable=True)
    cooldown_hours: Mapped[int] = mapped_column(Integer, nullable=False, default=24, server_default="24")
    unlock_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="COOLING", server_default="COOLING")
    note: Mapped[str | None] = mapped_column(String(500), nullable=True)
    notified_unlocked: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default="0")
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utcnow)
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    account: Mapped["Account | None"] = relationship()
    category: Mapped["Category | None"] = relationship()

    __table_args__ = (Index("ix_wishlist_status", "status", "unlock_at"),)


class ActivityLog(Base):
    """Pusat Notifikasi & Log Aktivitas (TX | REMINDER | BANK | SYSTEM)."""

    __tablename__ = "activity_logs"

    id: Mapped[int] = mapped_column(primary_key=True)
    client_id: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    category: Mapped[str] = mapped_column(String(16), nullable=False, default="TX", server_default="TX")
    severity: Mapped[str] = mapped_column(String(16), nullable=False, default="INFO", server_default="INFO")
    title: Mapped[str] = mapped_column(String(120), nullable=False)
    message: Mapped[str] = mapped_column(String(500), nullable=False)
    amount: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    route: Mapped[str | None] = mapped_column(String(120), nullable=True)
    is_read: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default="0")
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utcnow)
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    __table_args__ = (Index("ix_activity_logs_created", "is_read", "created_at"),)


class AlertDedup(Base):
    """Deduplikasi pengingat terjadwal (budget, cicilan, langganan)."""

    __tablename__ = "alert_dedups"

    dedup_key: Mapped[str] = mapped_column(String(160), primary_key=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utcnow)


class Merchant(Base):
    """Ingatan merchant: hasil normalisasi OCR -> kategori.

    Deprecated: LLM removed. OCR/parser only.
    """

    __tablename__ = "merchants"

    id: Mapped[int] = mapped_column(primary_key=True)
    alias: Mapped[str] = mapped_column(String(80), unique=True)  # hasil normalize_merchant()
    canonical: Mapped[str] = mapped_column(String(120))
    category_id: Mapped[int | None] = mapped_column(ForeignKey("categories.id"), nullable=True)
    hits: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)

    category: Mapped["Category | None"] = relationship()


class Budget(Base):
    __tablename__ = "budgets"

    id: Mapped[int] = mapped_column(primary_key=True)
    category_id: Mapped[int] = mapped_column(ForeignKey("categories.id"))
    period: Mapped[str] = mapped_column(String(7))  # format YYYY-MM
    amount: Mapped[int] = mapped_column(Integer)
    alert_70_sent: Mapped[bool] = mapped_column(Boolean, default=False)
    alert_90_sent: Mapped[bool] = mapped_column(Boolean, default=False)

    category: Mapped["Category"] = relationship()

    client_id: Mapped[str | None] = mapped_column(String(36), nullable=True, unique=True)
    updated_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    __table_args__ = (UniqueConstraint("category_id", "period", name="uq_budget_category_period"),)


class Goal(Base):
    """Target nabungan dari aplikasi Android.

    Timestamp disimpan VERBATIM sebagai string dari klien (bukan waktu server)
    karena klien membandingkannya sebagai string untuk last-write-wins.
    """

    __tablename__ = "goals"

    id: Mapped[int] = mapped_column(primary_key=True)
    local_id: Mapped[str] = mapped_column(String(36), unique=True)
    name: Mapped[str] = mapped_column(String(120))
    target_amount: Mapped[int] = mapped_column(Integer, default=0)
    color: Mapped[str | None] = mapped_column(String(9), nullable=True)
    deadline: Mapped[str | None] = mapped_column(String(10), nullable=True)
    account_local_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    created_at: Mapped[str | None] = mapped_column(String(40), nullable=True)
    updated_at: Mapped[str | None] = mapped_column(String(40), nullable=True)
    deleted: Mapped[int] = mapped_column(Integer, default=0)

    deposits: Mapped[list["GoalDeposit"]] = relationship(
        back_populates="goal", cascade="all, delete-orphan", order_by="GoalDeposit.date")


class GoalDeposit(Base):
    __tablename__ = "goal_deposits"

    id: Mapped[int] = mapped_column(primary_key=True)
    goal_id: Mapped[int] = mapped_column(ForeignKey("goals.id", ondelete="CASCADE"))
    local_id: Mapped[str] = mapped_column(String(36))
    amount: Mapped[int] = mapped_column(Integer, default=0)
    date: Mapped[str] = mapped_column(String(10))
    note: Mapped[str | None] = mapped_column(String(200), nullable=True)

    goal: Mapped["Goal"] = relationship(back_populates="deposits")

    __table_args__ = (UniqueConstraint("goal_id", "local_id", name="uq_goal_deposit"),)


class ChatMessage(Base):
    """Riwayat percakapan asisten chatbot (disinkronkan dua-arah dengan HP).

    client_id  : UUID pesan (kunci upsert idempoten), distempel sync_hooks bila kosong.
    session_id : UUID sesi; satu sesi = banyak pesan.
    updated_at : waktu SERVER (detik, UTC naive) — dipakai klien untuk last-writer-wins.
    deleted_at : soft delete; baris tetap ada supaya perangkat lain ikut menghapus.
    """

    __tablename__ = "chat_messages"

    id: Mapped[int] = mapped_column(primary_key=True)
    client_id: Mapped[str | None] = mapped_column(String(36), nullable=True, unique=True)
    session_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    role: Mapped[str] = mapped_column(String(16), nullable=False, default="user")
    content: Mapped[str] = mapped_column(Text, nullable=False, default="")
    created_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    updated_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True, index=True)
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


# Bukan model ORM — hanya perlu ada di metadata supaya create_all (test/fallback)
# ikut membuatkannya; jalur produksi membuatnya lewat migrasi b5_sync.
sync_tombstones = Table(
    "sync_tombstones",
    Base.metadata,
    Column("id", Integer, primary_key=True),
    Column("entity", String(20)),
    Column("client_id", String(36)),
    Column("deleted_at", DateTime),
    Index("ix_tomb_deleted_at", "deleted_at"),
)


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(primary_key=True)
    username: Mapped[str] = mapped_column(String(190), unique=True)
    password_hash: Mapped[str] = mapped_column(String(255))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class UserSession(Base):
    __tablename__ = "user_sessions"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)  # token acak
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    expires_at: Mapped[datetime] = mapped_column(DateTime)
    ip: Mapped[str | None] = mapped_column(String(64), nullable=True)
    user_agent: Mapped[str | None] = mapped_column(String(255), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)

    user: Mapped["User"] = relationship()


class LoginAttempt(Base):
    __tablename__ = "login_attempts"

    id: Mapped[int] = mapped_column(primary_key=True)
    identifier: Mapped[str] = mapped_column(String(190))  # email atau ip
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)

    __table_args__ = (Index("ix_login_attempts_identifier", "identifier"),)


class AuditLog(Base):
    """Riwayat perubahan transaksi supaya angka yang berubah bisa ditelusuri."""

    __tablename__ = "audit_logs"

    id: Mapped[int] = mapped_column(primary_key=True)
    entity: Mapped[str] = mapped_column(String(40))
    entity_id: Mapped[int] = mapped_column(Integer)
    action: Mapped[str] = mapped_column(String(20))  # create | update | delete
    before_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    after_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
