"""Format export CSV transaksi (round-trip, dwibahasa ID & EN)."""

from __future__ import annotations

import csv
from io import StringIO

from app.i18n import current_lang, normalize_lang

KIND_LABEL = {
    "expense": "Pengeluaran",
    "income": "Pemasukan",
    "transfer": "Transfer",
    "receivable": "Hutang / Talangan",
    "repayment": "Pelunasan",
}

KIND_LABEL_EN = {
    "expense": "Expense",
    "income": "Income",
    "transfer": "Transfer",
    "receivable": "Debt / Loan",
    "repayment": "Repayment",
}

# Urutan kolom: kolom yang dikenali importer lebih dulu, lalu kolom informasi.
TRANSACTION_HEADERS = [
    "Tanggal",
    "Waktu",
    "Jenis",
    "Nominal",
    "Kategori",
    "Merchant",
    "Dompet",
    "Jenis Dompet",
    "Dompet Tujuan",
    "Catatan",
    "Status",
    "Sumber",
    "Reference ID",
    "Tag",
]

TRANSACTION_HEADERS_EN = [
    "Date",
    "Time",
    "Type",
    "Amount",
    "Category",
    "Merchant",
    "Wallet",
    "Wallet Type",
    "To Wallet",
    "Note",
    "Status",
    "Source",
    "Reference ID",
    "Tags",
]


def _clean(value) -> str:
    """Siapkan teks untuk CSV.

    Hanya karakter pembuka formula yang benar-benar berbahaya yang di-escape.
    Tanda "-" sengaja tidak ikut karena sering dipakai sebagai teks biasa
    (mis. "-" untuk data kosong) dan akan merusak round-trip import.
    """
    if value is None:
        return ""
    text = str(value)
    if text.startswith(("=", "+", "@")):
        text = "'" + text
    return text


def build_transaction_csv(rows: list[dict], lang: str | None = None) -> StringIO:
    """CSV transaksi yang kompatibel dengan importer (termasuk jam)."""
    active_lang = (normalize_lang(lang) or current_lang()).lower()
    headers = TRANSACTION_HEADERS_EN if active_lang == "en" else TRANSACTION_HEADERS
    kinds = KIND_LABEL_EN if active_lang == "en" else KIND_LABEL

    output = StringIO(newline="")
    writer = csv.writer(output)
    writer.writerow(headers)

    for row in rows:
        writer.writerow(
            [
                row.get("date", ""),
                row.get("time", ""),
                kinds.get(row.get("kind", ""), row.get("kind", "")),
                row.get("amount", 0),
                _clean(row.get("category")),
                _clean(row.get("merchant")),
                _clean(row.get("account")),
                _clean(row.get("account_kind")),
                _clean(row.get("to_account")),
                _clean(row.get("note")),
                row.get("status", "confirmed"),
                row.get("source", ""),
                row.get("id", ""),
                _clean(row.get("tags")),
            ]
        )

    output.seek(0)
    return output
