"""Export transaksi ke file Excel (.xlsx) multi-sheet berdesain rapi."""

from __future__ import annotations

from io import BytesIO

from openpyxl import Workbook
from openpyxl.chart import BarChart, Reference
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

from app.i18n import tr
from app.services.labels import source_label
from app.services.money import get_currency_spec

KIND_LABEL = {
    "expense": "Pengeluaran",
    "income": "Pemasukan",
    "transfer": "Transfer",
    "receivable": "Hutang / Talangan",
    "repayment": "Pelunasan",
}

KIND_LABEL_ACCOUNT = {
    "cash": "Tunai",
    "bank": "Bank",
    "ewallet": "E-wallet",
}

RECEIVABLE_STATUS_LABEL = {
    "UNPAID": "Belum Lunas",
    "PARTIAL": "Cicilan",
    "PAID": "Lunas",
}

HEADER_FILL = PatternFill("solid", fgColor="1B4D3E")
ALT_ROW_FILL = PatternFill("solid", fgColor="F8FAFC")
HEADER_FONT = Font(color="FFFFFF", bold=True, size=11)
TITLE_FONT = Font(bold=True, size=14, color="1B4D3E")
SECTION_FONT = Font(bold=True, size=11, color="1C241E")
THIN_BORDER = Border(bottom=Side(style="thin", color="E2DDD2"))
RIGHT = Alignment(horizontal="right", vertical="center")
LEFT = Alignment(horizontal="left", vertical="center")


def _style_header(sheet, columns: int, row: int = 1) -> None:
    sheet.row_dimensions[row].height = 24
    for column in range(1, columns + 1):
        cell = sheet.cell(row=row, column=column)
        cell.fill = HEADER_FILL
        cell.font = HEADER_FONT
        cell.alignment = Alignment(horizontal="center", vertical="center")


def _auto_fit_columns(sheet, min_width: int = 10, max_width: int = 40) -> None:
    for col in sheet.columns:
        col_letter = get_column_letter(col[0].column)
        longest = 0
        for cell in col:
            val = "" if cell.value is None else str(cell.value)
            longest = max(longest, len(val))
        sheet.column_dimensions[col_letter].width = max(min_width, min(max_width, longest + 4))


def _style_table_rows(sheet, start_row: int, cols: int, numeric_cols: tuple[int, ...] = ()) -> None:
    for r in range(start_row, sheet.max_row + 1):
        is_alt = (r - start_row) % 2 == 1
        for c in range(1, cols + 1):
            cell = sheet.cell(row=r, column=c)
            cell.border = THIN_BORDER
            if is_alt:
                cell.fill = ALT_ROW_FILL
            if c in numeric_cols:
                cell.number_format = "#,##0"
                cell.alignment = RIGHT
            else:
                cell.alignment = LEFT


def build_workbook(
    rows: list[dict],
    summary: dict,
    by_category: list[dict],
    *,
    wallet_balances: list[dict] | None = None,
    receivables: list[dict] | None = None,
    installments: list[dict] | None = None,
    generated_at: str = "",
) -> BytesIO:
    workbook = Workbook()

    # --- Sheet 1: Ringkasan -------------------------------------------------
    recap = workbook.active
    recap.title = "Ringkasan"
    recap["A1"] = f"Laporan Keuangan Catat · {summary.get('label', 'Semua Waktu')}"
    recap["A1"].font = TITLE_FONT
    if generated_at:
        recap["A2"] = f"Dibuat: {generated_at}"
        recap["A2"].font = Font(size=10, color="5C665E")

    recap.cell(row=4, column=1, value="Metrik Utama").font = SECTION_FONT
    recap.cell(row=4, column=2, value="Nilai").font = SECTION_FONT
    _style_header(recap, 2, row=4)

    total_bal = sum(int(w.get("balance", 0)) for w in (wallet_balances or []))
    rec_outstanding = sum(
        max(int(r.get("total_amount", 0)) - int(r.get("paid_amount", 0)), 0)
        for r in (receivables or [])
        if r.get("status") != "PAID"
    )
    spec = get_currency_spec()
    kpi_lines = [
        (tr("Total Saldo Semua Dompet", "Total Wallet Balance"), total_bal),
        (tr("Pemasukan Periode", "Period Income"), int(summary.get("income", 0))),
        (tr("Pengeluaran Periode", "Period Expense"), int(summary.get("expense", 0))),
        (tr("Arus Kas Bersih", "Net Cashflow"), int(summary.get("net", 0))),
        (tr("Hutang / Talangan Aktif", "Active Debts / Loans"), rec_outstanding),
        (tr("Jumlah Transaksi", "Transaction Count"), int(summary.get("count", 0))),
    ]
    for offset, (label, value) in enumerate(kpi_lines, start=5):
        c1 = recap.cell(row=offset, column=1, value=label)
        c2 = recap.cell(row=offset, column=2, value=value)
        c1.border = THIN_BORDER
        c2.border = THIN_BORDER
        if label not in ("Jumlah Transaksi", "Transaction Count"):
            c2.number_format = "#,##0"
            c2.alignment = RIGHT

    row_cursor = 5 + len(kpi_lines) + 2

    if wallet_balances:
        recap.cell(row=row_cursor, column=1, value="Dompet").font = SECTION_FONT
        recap.cell(row=row_cursor, column=2, value="Jenis").font = SECTION_FONT
        recap.cell(row=row_cursor, column=3, value=f"Saldo ({spec.symbol})").font = SECTION_FONT
        _style_header(recap, 3, row=row_cursor)
        for idx, w in enumerate(wallet_balances, start=row_cursor + 1):
            recap.cell(row=idx, column=1, value=w.get("name", ""))
            recap.cell(row=idx, column=2, value=KIND_LABEL_ACCOUNT.get(w.get("kind"), w.get("kind", "")))
            bal_cell = recap.cell(row=idx, column=3, value=int(w.get("balance", 0)))
            bal_cell.number_format = "#,##0"
            bal_cell.alignment = RIGHT
            for col_i in (1, 2, 3):
                recap.cell(row=idx, column=col_i).border = THIN_BORDER
        row_cursor += len(wallet_balances) + 3

    cat_header_row = row_cursor
    recap.cell(row=cat_header_row, column=1, value="Kategori Pengeluaran")
    recap.cell(row=cat_header_row, column=2, value=f"Total ({spec.symbol})")
    recap.cell(row=cat_header_row, column=3, value="Porsi (%)")
    _style_header(recap, 3, row=cat_header_row)

    for offset, item in enumerate(by_category, start=cat_header_row + 1):
        recap.cell(row=offset, column=1, value=item["name"])
        c_tot = recap.cell(row=offset, column=2, value=int(item["total"]))
        c_tot.number_format = "#,##0"
        c_tot.alignment = RIGHT
        c_pct = recap.cell(row=offset, column=3, value=int(item.get("pct", 0)))
        c_pct.alignment = RIGHT
        for col_i in (1, 2, 3):
            recap.cell(row=offset, column=col_i).border = THIN_BORDER

    if by_category:
        chart = BarChart()
        chart.title = "Pengeluaran per Kategori"
        chart.y_axis.title = "Rupiah"
        chart.x_axis.title = "Kategori"
        chart.add_data(
            Reference(
                recap,
                min_col=2,
                min_row=cat_header_row,
                max_row=cat_header_row + len(by_category),
            ),
            titles_from_data=True,
        )
        chart.set_categories(
            Reference(
                recap,
                min_col=1,
                min_row=cat_header_row + 1,
                max_row=cat_header_row + len(by_category),
            )
        )
        chart.height = 8
        chart.width = 15
        recap.add_chart(chart, "E4")

    recap.column_dimensions["A"].width = 30
    recap.column_dimensions["B"].width = 20
    recap.column_dimensions["C"].width = 14

    # --- Sheet 2: Transaksi -------------------------------------------------
    sheet = workbook.create_sheet("Transaksi")
    headers = [
        "Tanggal (WIB)",
        "Jam",
        "Jenis",
        f"Nominal ({spec.symbol})",
        "Kategori",
        "Dompet",
        "Tujuan",
        "Merchant",
        "Tag",
        "Catatan",
        "Sumber",
        "ID Lokal",
    ]
    sheet.append(headers)

    for row in rows:
        sheet.append(
            [
                row.get("date", ""),
                row.get("time", ""),
                KIND_LABEL.get(row["kind"], row["kind"]),
                int(row.get("amount", 0)),
                row.get("category") or "",
                row.get("account") or "",
                row.get("to_account") or "",
                row.get("merchant") or "",
                row.get("tags") or "",
                row.get("note") or "",
                source_label(row.get("source")),
                row.get("local_id") or str(row.get("id", "")),
            ]
        )

    _style_header(sheet, len(headers))
    sheet.freeze_panes = "A2"
    sheet.auto_filter.ref = f"A1:{get_column_letter(len(headers))}{max(sheet.max_row, 1)}"
    _style_table_rows(sheet, 2, len(headers), numeric_cols=(4,))
    _auto_fit_columns(sheet)

    # --- Sheet 3: Budget (jika ada) ----------------------------------------
    if summary.get("budgets"):
        budget_sheet = workbook.create_sheet("Budget")
        b_headers = ["Periode", "Kategori", "Batas Budget", "Terpakai", "Sisa", "Persentase (%)", "Status"]
        budget_sheet.append(b_headers)
        for item in summary["budgets"]:
            status_lbl = "Melebihi" if item.get("over") else ("Waspada" if item.get("pct", 0) >= 80 else "Aman")
            budget_sheet.append(
                [
                    item.get("period") or summary.get("period", ""),
                    item["name"],
                    int(item["amount"]),
                    int(item["spent"]),
                    int(item["remaining"]),
                    int(item["pct"]),
                    status_lbl,
                ]
            )
        _style_header(budget_sheet, len(b_headers))
        budget_sheet.freeze_panes = "A2"
        budget_sheet.auto_filter.ref = f"A1:{get_column_letter(len(b_headers))}{max(budget_sheet.max_row, 1)}"
        _style_table_rows(budget_sheet, 2, len(b_headers), numeric_cols=(3, 4, 5, 6))
        _auto_fit_columns(budget_sheet)

    # --- Sheet 4: Talangan (jika ada) --------------------------------------
    if receivables:
        rec_sheet = workbook.create_sheet("Talangan")
        r_headers = [
            "Debitur",
            "Total Hutang / Talangan",
            "Sudah Dibayar",
            "Sisa Hutang / Talangan",
            "Status",
            "Dompet",
            "Tanggal",
            "Catatan",
        ]
        rec_sheet.append(r_headers)
        for rec in receivables:
            rec_sheet.append(
                [
                    rec.get("debtor_name", ""),
                    int(rec.get("total_amount", 0)),
                    int(rec.get("paid_amount", 0)),
                    int(rec.get("remaining", 0)),
                    RECEIVABLE_STATUS_LABEL.get(rec.get("status", ""), rec.get("status", "")),
                    rec.get("wallet_name", ""),
                    rec.get("date", ""),
                    rec.get("note") or "",
                ]
            )
        _style_header(rec_sheet, len(r_headers))
        rec_sheet.freeze_panes = "A2"
        rec_sheet.auto_filter.ref = f"A1:{get_column_letter(len(r_headers))}{max(rec_sheet.max_row, 1)}"
        _style_table_rows(rec_sheet, 2, len(r_headers), numeric_cols=(2, 3, 4))
        _auto_fit_columns(rec_sheet)

    # --- Sheet 5: Cicilan (jika ada) ---------------------------------------
    if installments:
        inst_sheet = workbook.create_sheet("Cicilan")
        i_headers = [
            "Judul",
            "Total Pokok",
            "Bunga/Bln (%)",
            "Admin/Bln",
            "Tenor",
            "Terbayar",
            "Pokok Terbayar",
            "Bunga Terbayar",
            "Sisa Kewajiban",
            "Status",
        ]
        inst_sheet.append(i_headers)
        for inst in installments:
            inst_sheet.append(
                [
                    inst.get("title", ""),
                    int(inst.get("total_principal", 0)),
                    float(inst.get("monthly_interest_rate", 0.0)),
                    int(inst.get("monthly_admin_fee", 0)),
                    int(inst.get("tenor_months", 0)),
                    int(inst.get("paid_count", 0)),
                    int(inst.get("principal_paid", 0)),
                    int(inst.get("interest_paid", 0)),
                    int(inst.get("remaining_liability", 0)),
                    "Lunas" if inst.get("status") == "COMPLETED" else "Aktif",
                ]
            )
        _style_header(inst_sheet, len(i_headers))
        inst_sheet.freeze_panes = "A2"
        inst_sheet.auto_filter.ref = f"A1:{get_column_letter(len(i_headers))}{max(inst_sheet.max_row, 1)}"
        _style_table_rows(inst_sheet, 2, len(i_headers), numeric_cols=(2, 4, 5, 6, 7, 8, 9))
        _auto_fit_columns(inst_sheet)

    buffer = BytesIO()
    workbook.save(buffer)
    buffer.seek(0)
    return buffer
