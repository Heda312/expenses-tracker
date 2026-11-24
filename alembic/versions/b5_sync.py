"""sync metadata + tombstones + goals

Revision ID: b5_sync
Revises: b4_wallet_balance
Create Date: 2026-11-23 00:00:00.000000
"""
from alembic import op
import sqlalchemy as sa

revision = "b5_sync"
down_revision = "b4_wallet_balance"
branch_labels = None
depends_on = None

_UUID = ("lower(hex(randomblob(4))||'-'||hex(randomblob(2))||'-4'||substr(hex(randomblob(2)),2)"
         "||'-'||substr(hex(randomblob(2)),1,1)||'8'||substr(hex(randomblob(2)),2)||'-'||hex(randomblob(6)))")

_TABLES = (
    ("accounts", "client_id", "created_at"),
    ("categories", "client_id", None),        # categories tidak punya created_at
    ("budgets", "client_id", None),           # budgets tidak punya created_at
    ("transactions", "client_id", "created_at"),
)


def _has(table, col):
    insp = sa.inspect(op.get_bind())
    return col in {c["name"] for c in insp.get_columns(table)}


def upgrade() -> None:
    conn = op.get_bind()

    # 1) Kolom sync (idempoten).
    for table, col, ts in _TABLES:
        with op.batch_alter_table(table, schema=None) as b:
            if not _has(table, col):
                b.add_column(sa.Column(col, sa.String(36), nullable=True))
            if table != "transactions" and not _has(table, "updated_at"):
                b.add_column(sa.Column("updated_at", sa.DateTime, nullable=True))

    # 2) Backfill client_id (UUID stabil per baris).
    for table, col, _ in _TABLES:
        conn.exec_driver_sql(f"UPDATE {table} SET {col} = {_UUID} WHERE {col} IS NULL")

    # 3) Backfill updated_at = created_at (dibulatkan detik) supaya baris lama ikut ter-seed sekali.
    conn.exec_driver_sql(
        "UPDATE accounts SET updated_at = strftime('%Y-%m-%d %H:%M:%S', COALESCE(created_at,'now')) "
        "WHERE updated_at IS NULL")
    conn.exec_driver_sql(
        "UPDATE categories SET updated_at = strftime('%Y-%m-%d %H:%M:%S','now') WHERE updated_at IS NULL")
    conn.exec_driver_sql(
        "UPDATE budgets SET updated_at = strftime('%Y-%m-%d %H:%M:%S','now') WHERE updated_at IS NULL")
    conn.exec_driver_sql(
        "UPDATE transactions SET updated_at = strftime('%Y-%m-%d %H:%M:%S', "
        "COALESCE(updated_at, created_at, 'now')) WHERE updated_at IS NULL")

    # 4) Indeks cursor (pull query `updated_at >= since`).
    conn.exec_driver_sql("CREATE INDEX IF NOT EXISTS ix_accounts_updated_at ON accounts(updated_at)")
    conn.exec_driver_sql("CREATE INDEX IF NOT EXISTS ix_categories_updated_at ON categories(updated_at)")
    conn.exec_driver_sql("CREATE INDEX IF NOT EXISTS ix_budgets_updated_at ON budgets(updated_at)")
    conn.exec_driver_sql("CREATE INDEX IF NOT EXISTS ix_tx_updated_at ON transactions(updated_at)")

    # 5) Tabel tombstone (rambat hard-delete ke perangkat lain).
    conn.exec_driver_sql(
        "CREATE TABLE IF NOT EXISTS sync_tombstones ("
        " id INTEGER PRIMARY KEY, entity VARCHAR(20) NOT NULL, client_id VARCHAR(36) NOT NULL,"
        " deleted_at DATETIME NOT NULL)")
    conn.exec_driver_sql(
        "CREATE INDEX IF NOT EXISTS ix_tomb_deleted_at ON sync_tombstones(deleted_at)")

    # 6) Tabel goals + deposits (Bagian B; timestamps disimpan sebagai TEXT verbatim dari klien).
    conn.exec_driver_sql(
        "CREATE TABLE IF NOT EXISTS goals ("
        " id INTEGER PRIMARY KEY, local_id VARCHAR(36) NOT NULL UNIQUE, name VARCHAR(120) NOT NULL,"
        " target_amount INTEGER NOT NULL DEFAULT 0, color VARCHAR(9), deadline VARCHAR(10),"
        " account_local_id VARCHAR(36),"
        " created_at VARCHAR(40), updated_at VARCHAR(40), deleted INTEGER NOT NULL DEFAULT 0)")
    conn.exec_driver_sql(
        "CREATE TABLE IF NOT EXISTS goal_deposits ("
        " id INTEGER PRIMARY KEY, goal_id INTEGER NOT NULL REFERENCES goals(id) ON DELETE CASCADE,"
        " local_id VARCHAR(36) NOT NULL, amount INTEGER NOT NULL DEFAULT 0, date VARCHAR(10) NOT NULL,"
        " note VARCHAR(200), UNIQUE (goal_id, local_id))")


def downgrade() -> None:
    pass  # SQLite tidak drop kolom; biarkan.