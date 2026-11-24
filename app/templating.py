"""Konfigurasi Jinja2 dan helper yang dipakai semua template."""

from pathlib import Path

from fastapi.templating import Jinja2Templates

from app.config import settings
from app.services.dates import (
    MONTH_LABELS,
    current_period,
    format_date,
    format_dt,
    now_local,
    period_label,
)
from app.services.money import format_idr, format_idr_compact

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
    if src == "ai":
        return "AI"
    if src == "web":
        return "Web"
    if src in ("bot", "telegram", "hermes"):
        return "Bot"
    if src in ("import", "web_import", "hermes_import"):
        return "Import"
    return None

TEMPLATE_DIR = Path(__file__).resolve().parent / "templates"

templates = Jinja2Templates(directory=str(TEMPLATE_DIR))

# Pesan singkat yang dikirim lewat query string ?flash=...
FLASH_MESSAGES = {
    "saved": ("ok", "Data tersimpan."),
    "updated": ("ok", "Perubahan disimpan."),
    "deleted": ("ok", "Data dihapus."),
    "archived": ("ok", "Dompet diarsipkan."),
    "restored": ("ok", "Dompet diaktifkan kembali."),
    "synced": ("ok", "Saldo dompet disinkronkan dengan transaksi."),
    "has_transactions": (
        "err",
        "Dompet masih punya transaksi aktif. Hapus transaksinya dulu, "
        "atau pakai tombol hapus di dalam panel dompet untuk menghapus sekaligus.",
    ),
    "password": ("ok", "Password diganti. Silakan login ulang."),
    "invalid": ("err", "Data tidak valid. Periksa kembali isian Anda."),
    "notfound": ("err", "Data tidak ditemukan."),
    "no-select": ("err", "Pilih minimal satu transaksi."),
    "wrong": ("err", "Username atau password salah."),
    "setup-invalid": ("err", "Username minimal 3 karakter dan password minimal 12 karakter."),
    "setup-success": ("ok", "Akun berhasil dibuat. Silakan masuk."),
    "locked": ("err", "Terlalu banyak percobaan. Coba lagi beberapa menit lagi."),
    "invalidlink": ("err", "Tautan tidak valid."),
}

templates.env.globals.update(
    app_name=settings.app_name,
    app_version=settings.app_version,
    format_idr=format_idr,
    format_idr_compact=format_idr_compact,
    format_dt=format_dt,
    format_date=format_date,
    period_label=period_label,
    current_period=current_period,
    now_local=now_local,
    month_labels=MONTH_LABELS,
    flash_messages=FLASH_MESSAGES,
    source_badge=source_badge,
    CATEGORY_PALETTE=CATEGORY_PALETTE,
)
