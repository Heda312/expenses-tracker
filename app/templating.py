"""Konfigurasi Jinja2 dan helper yang dipakai semua template."""

from pathlib import Path

from fastapi.templating import Jinja2Templates

from app.config import settings
from app.i18n import current_currency, current_lang, tr
from app.services.dates import (
    MONTH_LABELS,
    current_period,
    format_date,
    format_dt,
    month_labels_active,
    now_local,
    period_label,
)
from app.services.icons import PRESET_ICONS, preset_icon_svg, ui_icon
from app.services.labels import SOURCE_BADGE_LABELS, source_label
from app.services.ledger import effective_category_is_fixed
from app.services.money import (
    CURRENCIES,
    format_currency,
    format_currency_compact,
    format_idr,
    format_idr_compact,
    get_currency_spec,
)

CATEGORY_PALETTE = [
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


def source_badge(source: str | None) -> str | None:
    """Label ringkas asal transaksi untuk pill Complementary Mix."""
    src = (source or "").strip().lower()
    return SOURCE_BADGE_LABELS.get(src)


def unread_notifications_count() -> int:
    """Jumlah log aktivitas yang belum dibaca untuk ikon lonceng topbar."""
    try:
        from sqlalchemy import func, select
        from app.db import SessionLocal
        from app.models import ActivityLog

        with SessionLocal() as db:
            val = db.scalar(
                select(func.count(ActivityLog.id)).where(
                    ActivityLog.deleted_at.is_(None),
                    ActivityLog.is_read.is_(False),
                )
            )
            return int(val or 0)
    except Exception:
        return 0


TEMPLATE_DIR = Path(__file__).resolve().parent / "templates"

templates = Jinja2Templates(directory=str(TEMPLATE_DIR))

# Pesan singkat dwibahasa yang dikirim lewat query string ?flash=...
FLASH_MESSAGES: dict[str, tuple[str, str, str]] = {
    "saved": ("ok", "Data tersimpan.", "Data saved."),
    "updated": ("ok", "Perubahan disimpan.", "Changes saved."),
    "deleted": ("ok", "Data dihapus.", "Data deleted."),
    "archived": ("ok", "Dompet diarsipkan.", "Wallet archived."),
    "restored": ("ok", "Dompet diaktifkan kembali.", "Wallet restored."),
    "synced": ("ok", "Saldo dompet disinkronkan dengan transaksi.", "Wallet balances synced with transactions."),
    "repaid": ("ok", "Pelunasan berhasil dicatat.", "Repayment recorded."),
    "split_saved": ("ok", "Hutang / talangan berhasil dicatat.", "Debt / loan recorded."),
    "overpay": ("err", "Nominal pelunasan melebihi sisa hutang / talangan.", "Repayment exceeds remaining debt / loan."),
    "duplicated": ("ok", "Transaksi berhasil diduplikasi.", "Transaction duplicated."),
    "undone": ("ok", "Transaksi dibatalkan (undo).", "Transaction undone."),
    "cycle_saved": ("ok", "Siklus bulanan diperbarui.", "Monthly cycle updated."),
    "appearance_saved": ("ok", "Preferensi bahasa & mata uang disimpan.", "Language & currency preferences saved."),
    "preset_saved": ("ok", "Preset tersimpan.", "Preset saved."),
    "installment_paid": ("ok", "Angsuran cicilan dicatat.", "Installment payment recorded."),
    "subscription_paid": ("ok", "Tagihan langganan dicatat & dimajukan.", "Subscription billed & advanced."),
    "wishlist_purchased": ("ok", "Wishlist berhasil dicatat sebagai pengeluaran.", "Wishlist item recorded as expense."),
    "wishlist_cooling": ("err", "Masa tunggu cooling-off belum selesai.", "Cooling-off period is not over yet."),
    "backup_restored": ("ok", "Backup JSON berhasil dipulihkan.", "JSON backup restored."),
    "has_transactions": (
        "err",
        "Dompet masih punya transaksi aktif. Hapus transaksinya dulu, "
        "atau pakai tombol hapus di dalam panel dompet untuk menghapus sekaligus.",
        "Wallet still has active transactions. Delete them first or use force delete in the wallet panel.",
    ),
    "password": ("ok", "Password diganti. Silakan login ulang.", "Password updated. Please sign in again."),
    "invalid": ("err", "Data tidak valid. Periksa kembali isian Anda.", "Invalid input. Please check your entries."),
    "notfound": ("err", "Data tidak ditemukan.", "Data not found."),
    "no-select": ("err", "Pilih minimal satu transaksi.", "Select at least one transaction."),
    "wrong": ("err", "Username atau password salah.", "Invalid username or password."),
    "setup-invalid": (
        "err",
        "Username minimal 3 karakter dan password minimal 12 karakter.",
        "Username must be at least 3 chars and password at least 12 chars.",
    ),
    "setup-success": ("ok", "Akun berhasil dibuat. Silakan masuk.", "Account created. Please sign in."),
    "locked": ("err", "Terlalu banyak percobaan. Coba lagi beberapa menit lagi.", "Too many attempts. Try again later."),
    "invalidlink": ("err", "Tautan tidak valid.", "Invalid link."),
}


def resolve_flash(key: str | None) -> tuple[str, str] | None:
    if not key or key not in FLASH_MESSAGES:
        return None
    kind, msg_id, msg_en = FLASH_MESSAGES[key]
    return kind, tr(msg_id, msg_en)


templates.env.filters["idr_compact"] = format_idr_compact
templates.env.filters["currency_compact"] = format_currency_compact

templates.env.globals.update(
    app_name=settings.app_name,
    app_version=settings.app_version,
    tr=tr,
    current_lang=current_lang,
    current_currency=current_currency,
    CURRENCIES=CURRENCIES,
    currency_spec=get_currency_spec,
    format_currency=format_currency,
    format_currency_compact=format_currency_compact,
    format_idr=format_idr,
    format_idr_compact=format_idr_compact,
    format_dt=format_dt,
    format_date=format_date,
    period_label=period_label,
    current_period=current_period,
    now_local=now_local,
    month_labels=MONTH_LABELS,
    month_labels_active=month_labels_active,
    flash_messages=FLASH_MESSAGES,
    resolve_flash=resolve_flash,
    source_badge=source_badge,
    source_label=source_label,
    unread_notifications_count=unread_notifications_count,
    ui_icon=ui_icon,
    preset_icon_svg=preset_icon_svg,
    PRESET_ICONS=PRESET_ICONS,
    effective_category_is_fixed=effective_category_is_fixed,
    CATEGORY_PALETTE=CATEGORY_PALETTE,
)
