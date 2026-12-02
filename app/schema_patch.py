"""Penambal skema ringan untuk kolom, tabel, dan indeks baru.

Alembic adalah jalur utama, tapi kalau migrasi gagal (misalnya database lama
dibuka dengan AUTO_MIGRATE=false) aplikasi tetap harus jalan. Fungsi di sini
bersifat aditif dan idempoten tanpa mengubah/menghapus data yang sudah ada.
"""

import logging

from sqlalchemy import inspect, text

from app.db import engine

logger = logging.getLogger(__name__)

# (tabel, kolom, DDL tipe + default)
COLUMNS = (
    ("accounts", "cached_balance", "INTEGER NOT NULL DEFAULT 0"),
    ("accounts", "balance_updated_at", "DATETIME"),
    # --- sync metadata (aplikasi Android) ---
    ("accounts", "client_id", "VARCHAR(36)"),
    ("accounts", "updated_at", "DATETIME"),
    ("categories", "client_id", "VARCHAR(36)"),
    ("categories", "updated_at", "DATETIME"),
    ("budgets", "client_id", "VARCHAR(36)"),
    ("budgets", "updated_at", "DATETIME"),
    ("transactions", "client_id", "VARCHAR(36)"),  # updated_at & deleted_at sudah ada
    ("transactions", "parent_local_id", "VARCHAR(64)"),
    ("transactions", "tags", "TEXT"),
    ("transactions", "is_fixed_override", "BOOLEAN NULL"),
    ("categories", "is_fixed", "BOOLEAN NULL"),
    ("goals", "account_local_id", "VARCHAR(36)"),  # penambat dompet target (spec B.0)
)

_TX_INDEXES = (
    "CREATE INDEX IF NOT EXISTS ix_tx_deleted_occurred ON transactions (deleted_at, occurred_at DESC)",
    "CREATE INDEX IF NOT EXISTS ix_tx_deleted_kind_occurred ON transactions (deleted_at, kind, occurred_at DESC)",
    "CREATE INDEX IF NOT EXISTS ix_tx_account_deleted ON transactions (account_id, deleted_at)",
    "CREATE INDEX IF NOT EXISTS ix_tx_category_deleted ON transactions (category_id, deleted_at)",
)


def ensure_tables_and_indexes() -> None:
    """Pastikan tabel log v2.0, seed preferensi default v2.2, dan indeks performa tersedia."""
    try:
        from app.models import ActivityLog, AlertDedup, Base

        Base.metadata.create_all(
            engine,
            tables=[ActivityLog.__table__, AlertDedup.__table__],
            checkfirst=True,
        )
    except Exception:
        logger.warning("Gagal memastikan tabel activity_logs/alert_dedups.", exc_info=True)

    try:
        inspector = inspect(engine)
        tables = set(inspector.get_table_names())
        with engine.begin() as conn:
            if "app_settings" in tables:
                for key, val in (("cycle_start_day", "1"), ("language", "id"), ("currency_code", "IDR")):
                    conn.execute(
                        text(
                            "INSERT INTO app_settings (key, value, updated_at) "
                            "SELECT :k, :v, CURRENT_TIMESTAMP "
                            "WHERE NOT EXISTS (SELECT 1 FROM app_settings WHERE key = :k)"
                        ),
                        {"k": key, "v": val},
                    )
            if "transactions" in tables:
                for ddl in _TX_INDEXES:
                    conn.execute(text(ddl))
    except Exception:
        logger.warning("Gagal memastikan default app_settings/indeks transactions.", exc_info=True)


def ensure_columns() -> None:
    """Tambah kolom yang hilang di database yang belum dimigrasi."""
    try:
        inspector = inspect(engine)
        tables = set(inspector.get_table_names())
    except Exception:
        logger.warning("Tidak bisa membaca skema database, penambal dilewati.", exc_info=True)
        return

    for table, column, ddl in COLUMNS:
        if table not in tables:
            continue
        existing = {item["name"] for item in inspector.get_columns(table)}
        if column in existing:
            continue
        try:
            with engine.begin() as conn:
                conn.execute(text(f"ALTER TABLE {table} ADD COLUMN {column} {ddl}"))
            logger.info("Kolom %s.%s ditambahkan otomatis.", table, column)
        except Exception:
            logger.warning("Gagal menambah kolom %s.%s.", table, column, exc_info=True)

    ensure_tables_and_indexes()
