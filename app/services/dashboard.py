"""Agregasi data dashboard untuk periode minggu/bulan/tahun/rentang.

Modul ini tidak menyimpan data apa pun. Semua angka dihitung dari tabel
transaksi, budget, dan target tabungan supaya saldo selalu konsisten.
"""

from __future__ import annotations

import calendar
from collections import defaultdict
from datetime import date, datetime, time, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session, joinedload

from app.i18n import current_lang, tr
from app.models import (
    Account,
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
from app.services import goals as goals_service
from app.services import (
    installments as installments_service,
    ledger,
    receivables as receivables_service,
    settings_service,
    subscriptions as subscriptions_service,
)
from app.services.dates import (
    MONTH_LABELS,
    TZ,
    current_period,
    cycle_bounds_for_period,
    cycle_period_key,
    cycle_utc_bounds,
    month_bounds,
    month_labels_active,
    now_local,
    period_label,
    shift_period,
    to_local,
    to_utc,
    today_local,
)
from app.services.money import format_idr, format_idr_compact
from app.services.periods import Period, previous_period

ACTIVE = (Transaction.status == "confirmed", Transaction.deleted_at.is_(None))


def _sum(db: Session, *conditions) -> int:
    value = db.scalar(select(func.coalesce(func.sum(Transaction.amount), 0)).where(*conditions))
    return int(value or 0)


def _utc_bounds(start_date: date, end_date: date) -> tuple[datetime, datetime]:
    start = to_utc(datetime.combine(start_date, time.min, tzinfo=TZ))
    end = to_utc(datetime.combine(end_date + timedelta(days=1), time.min, tzinfo=TZ))
    return start, end


def _local_daily_expenses(db: Session, start_date: date, end_date: date) -> dict[date, int]:
    """Agregasi pengeluaran per tanggal lokal (menghindari bias UTC 00.00-07.00 WIB)."""
    start_utc, end_utc = _utc_bounds(start_date, end_date)
    rows = db.execute(
        select(Transaction.occurred_at, Transaction.amount).where(
            Transaction.kind == "expense",
            Transaction.occurred_at >= start_utc,
            Transaction.occurred_at < end_utc,
            *ACTIVE,
        )
    ).all()
    buckets: dict[date, int] = defaultdict(int)
    for occurred_at, amount in rows:
        if occurred_at:
            buckets[to_local(occurred_at).date()] += int(amount or 0)
    return buckets


def _period_summary(db: Session, period: Period) -> dict:
    if period.has_range:
        data = ledger.range_summary(db, period.start, period.end)
    else:
        income = _sum(db, Transaction.kind == "income", *ACTIVE)
        expense = _sum(db, Transaction.kind == "expense", *ACTIVE)
        income_count = (
            db.scalar(
                select(func.count(Transaction.id)).where(Transaction.kind == "income", *ACTIVE)
            )
            or 0
        )
        expense_count = (
            db.scalar(
                select(func.count(Transaction.id)).where(Transaction.kind == "expense", *ACTIVE)
            )
            or 0
        )
        data = {
            "income": income,
            "expense": expense,
            "net": income - expense,
            "count": int(income_count + expense_count),
            "income_count": int(income_count),
            "expense_count": int(expense_count),
        }

    if period.has_range:
        calendar_days = max((period.end_date - period.start_date).days + 1, 1)
        today = today_local()
        if period.start_date <= today <= period.end_date:
            elapsed_days = (today - period.start_date).days + 1
        else:
            elapsed_days = calendar_days
    else:
        elapsed_days = 1
        first_at = db.scalar(select(func.min(Transaction.occurred_at)).where(*ACTIVE))
        if first_at:
            elapsed_days = max((today_local() - to_local(first_at).date()).days + 1, 1)
        calendar_days = elapsed_days

    active_q = select(Transaction.occurred_at).where(
        Transaction.kind.in_(("income", "expense")), *ACTIVE
    )
    if period.has_range:
        active_q = active_q.where(
            Transaction.occurred_at >= period.start,
            Transaction.occurred_at < period.end,
        )
    active_days = len({to_local(dt).date() for dt in db.scalars(active_q).all() if dt})

    expense_count = data["expense_count"]
    savings_rate = round(data["net"] / data["income"] * 100) if data["income"] > 0 else None

    return {
        **data,
        "savings_rate": savings_rate,
        "daily_average": round(data["expense"] / elapsed_days) if elapsed_days else 0,
        "calendar_days": calendar_days,
        "elapsed_days": elapsed_days,
        "active_days": int(active_days),
        "average_transaction": round(data["expense"] / expense_count) if expense_count else 0,
        "has_data": bool(data["income"] or data["expense"] or data["count"]),
    }


def _comparison(db: Session, period: Period, current: dict, cycle_start_day: int = 1) -> dict | None:
    prev = previous_period(period, cycle_start_day=cycle_start_day)
    if prev is None or not prev.has_range:
        return None

    today = today_local()
    is_active = bool(
        period.has_range and period.start_date and period.end_date and period.start_date <= today <= period.end_date
    )

    def change(current_value: int, previous_value: int) -> int | None:
        if previous_value <= 0:
            return None
        return round((current_value - previous_value) / previous_value * 100)

    prev_full = ledger.range_summary(db, prev.start, prev.end)
    if is_active and period.start_date and prev.start_date and prev.end_date:
        elapsed_offset = max(0, (today - period.start_date).days)
        days_running = elapsed_offset + 1
        cur_ptd_start, cur_ptd_end = _utc_bounds(period.start_date, today)
        prev_cmp_end_date = min(prev.end_date, prev.start_date + timedelta(days=elapsed_offset))
        prev_ptd_start, prev_ptd_end = _utc_bounds(prev.start_date, prev_cmp_end_date)
        cur_ptd = ledger.range_summary(db, cur_ptd_start, cur_ptd_end)
        prev_ptd = ledger.range_summary(db, prev_ptd_start, prev_ptd_end)
        expense_change_pct = change(cur_ptd["expense"], prev_ptd["expense"])
        if expense_change_pct is not None:
            sign = "+" if expense_change_pct > 0 else ""
            compare_label = tr(
                f"{sign}{expense_change_pct}% vs {days_running} hr lalu",
                f"{sign}{expense_change_pct}% vs {days_running}d ago",
            )
            compare_tone = "bad" if expense_change_pct > 0 else ("good" if expense_change_pct < 0 else "neutral")
        else:
            compare_label = tr(
                f"Baru berjalan {days_running} hari",
                f"Day {days_running} running",
            )
            compare_tone = "neutral"
    else:
        expense_change_pct = change(current["expense"], prev_full["expense"])
        if expense_change_pct is not None:
            sign = "+" if expense_change_pct > 0 else ""
            compare_label = tr(
                f"{sign}{expense_change_pct}% vs sblmnya",
                f"{sign}{expense_change_pct}% vs prev",
            )
            compare_tone = "bad" if expense_change_pct > 0 else ("good" if expense_change_pct < 0 else "neutral")
        else:
            compare_label = tr("Belum ada pembanding", "No baseline yet")
            compare_tone = "neutral"

    return {
        "label": prev.label,
        "income": prev_full["income"],
        "expense": prev_full["expense"],
        "net": prev_full["net"],
        "income_change_pct": change(current["income"], prev_full["income"]),
        "expense_change_pct": expense_change_pct,
        "expense_compare_label": compare_label,
        "expense_compare_tone": compare_tone,
        "net_change": current["net"] - prev_full["net"],
    }


def _short_range_label(start_date: date, end_date: date) -> str:
    months = month_labels_active()
    return f"{start_date.day} {months[start_date.month - 1]} – {end_date.day} {months[end_date.month - 1]}"


def _months_in_range(start_date: date, end_date: date) -> list[str]:
    months: list[str] = []
    year, month = start_date.year, start_date.month
    while (year, month) <= (end_date.year, end_date.month):
        months.append(f"{year:04d}-{month:02d}")
        if month == 12:
            year, month = year + 1, 1
        else:
            month += 1
    return months


def _budget_months(period: Period, cycle_start_day: int = 1) -> list[str]:
    if period.type == "month":
        return [period.key]
    if period.type == "week" and period.start_date:
        return [cycle_period_key(period.start_date, cycle_start_day)]
    if period.type == "year" and period.start_date and period.end_date:
        return [f"{period.start_date.year:04d}-{month:02d}" for month in range(1, 13)]
    if period.type == "custom" and period.start_date and period.end_date:
        if cycle_start_day > 1:
            keys = [cycle_period_key(period.start_date, cycle_start_day)]
            end_key = cycle_period_key(period.end_date, cycle_start_day)
            if end_key not in keys:
                keys.append(end_key)
            return keys
        return _months_in_range(period.start_date, period.end_date)
    return [cycle_period_key(today_local(), cycle_start_day)]


def _budget_totals(db: Session, period: Period, cycle_start_day: int = 1) -> dict:
    budget_range = period
    if period.is_all:
        active_key = cycle_period_key(today_local(), cycle_start_day)
        months = [active_key]
        start, end = cycle_utc_bounds(active_key, cycle_start_day)
        c_start, c_end = cycle_bounds_for_period(active_key, cycle_start_day)
        budget_range = Period(
            "month",
            months[0],
            start,
            end,
            c_start,
            c_end,
            tr("Siklus ini", "This cycle"),
        )
    else:
        months = _budget_months(period, cycle_start_day=cycle_start_day)

    if budget_range.start_date and budget_range.end_date:
        card_title = f"Budget {_short_range_label(budget_range.start_date, budget_range.end_date)}"
    else:
        card_title = "Budget"

    budgets = db.scalars(
        select(Budget)
        .options(joinedload(Budget.category))
        .where(Budget.period.in_(months))
    ).all()

    grouped: dict[int, dict] = {}
    for budget in budgets:
        category = budget.category
        if category is None:
            continue
        item = grouped.setdefault(
            budget.category_id,
            {
                "category_id": budget.category_id,
                "name": category.name,
                "color": category.color or "#4f8a6b",
                "amount": 0,
                "spent": 0,
            },
        )
        item["amount"] += int(budget.amount or 0)

    if not grouped:
        return {
            "rows": [],
            "total": 0,
            "spent": 0,
            "remaining": 0,
            "pct": None,
            "over_count": 0,
            "months": months,
            "has_budget": False,
            "reference_label": budget_range.label,
            "card_title": card_title,
        }

    spent_conditions = [
        Transaction.kind == "expense",
        Transaction.category_id.in_(list(grouped)),
        *ACTIVE,
    ]
    if budget_range.has_range:
        spent_conditions += [
            Transaction.occurred_at >= budget_range.start,
            Transaction.occurred_at < budget_range.end,
        ]

    spent_rows = db.execute(
        select(Transaction.category_id, func.coalesce(func.sum(Transaction.amount), 0))
        .where(*spent_conditions)
        .group_by(Transaction.category_id)
    ).all()
    spent_by_category = {row[0]: int(row[1] or 0) for row in spent_rows}

    items = []
    for item in grouped.values():
        spent = spent_by_category.get(item["category_id"], 0)
        amount = item["amount"]
        pct = round(spent / amount * 100) if amount else 0
        items.append(
            {
                **item,
                "spent": spent,
                "remaining": amount - spent,
                "pct": pct,
                "over": spent > amount,
            }
        )

    items.sort(key=lambda item: item["spent"], reverse=True)
    total = sum(item["amount"] for item in items)
    spent = sum(item["spent"] for item in items)
    return {
        "rows": items,
        "total": total,
        "spent": spent,
        "remaining": total - spent,
        "pct": round(spent / total * 100) if total else None,
        "over_count": sum(1 for item in items if item["over"]),
        "months": months,
        "has_budget": True,
        "reference_label": budget_range.label,
        "card_title": card_title,
    }


def _period_extras(db: Session, period: Period, summary: dict) -> dict:
    """Metrik tambahan untuk blok Statistik 2-kartu (Pengeluaran Terbesar & Merchant Teratas)."""
    projected_expense = None
    safe_per_day = None
    remaining_days = 0

    if period.has_range:
        today = today_local()
        if period.start_date <= today <= period.end_date:
            remaining_days = max(1, summary["calendar_days"] - summary["elapsed_days"])
            projected_expense = summary["daily_average"] * summary["calendar_days"]
            if summary["income"] > 0:
                safe_per_day = max(summary["net"], 0) // remaining_days
            else:
                safe_per_day = 0

    conditions = [Transaction.kind == "expense", *ACTIVE]
    if period.has_range:
        conditions += [Transaction.occurred_at >= period.start, Transaction.occurred_at < period.end]
    row = db.scalars(
        select(Transaction)
        .options(joinedload(Transaction.category))
        .where(*conditions)
        .order_by(Transaction.amount.desc(), Transaction.id.desc())
        .limit(1)
    ).first()

    biggest = None
    if row is not None:
        label = (
            row.merchant
            or (row.category.name if row.category else None)
            or row.note
            or "Transaksi"
        )
        biggest = {"amount": int(row.amount), "label": label, "occurred_at": row.occurred_at}

    merchant_rows = db.execute(
        select(Transaction.merchant, Transaction.amount)
        .where(
            *conditions,
            Transaction.merchant.is_not(None),
            func.trim(Transaction.merchant) != "",
        )
    ).all()
    merchant_agg: dict[str, dict] = {}
    for m_name, m_amt in merchant_rows:
        clean = " ".join(str(m_name or "").split())
        if not clean:
            continue
        key = clean.lower()
        entry = merchant_agg.setdefault(key, {"name": clean, "total": 0, "count": 0})
        entry["total"] += int(m_amt or 0)
        entry["count"] += 1

    top_merchant = (
        max(merchant_agg.values(), key=lambda x: (x["total"], x["count"]))
        if merchant_agg
        else None
    )

    return {
        "projected_expense": projected_expense,
        "safe_per_day": safe_per_day,
        "remaining_days": remaining_days,
        "biggest": biggest,
        "top_merchant": top_merchant,
    }


def _local_monthly_expenses(db: Session, year: int) -> dict[int, int]:
    """Agregasi pengeluaran per bulan lokal (1..12) untuk satu tahun kalender."""
    start_utc, end_utc = _utc_bounds(date(year, 1, 1), date(year, 12, 31))
    rows = db.execute(
        select(Transaction.occurred_at, Transaction.amount).where(
            Transaction.kind == "expense",
            Transaction.occurred_at >= start_utc,
            Transaction.occurred_at < end_utc,
            *ACTIVE,
        )
    ).all()
    buckets: dict[int, int] = defaultdict(int)
    for occurred_at, amount in rows:
        if occurred_at:
            buckets[to_local(occurred_at).month] += int(amount or 0)
    return buckets


def _build_chart_modes(
    db: Session,
    period: Period,
    ref_month: str,
    cashflow: list[dict],
    cycle_start_day: int = 1,
) -> dict:
    """Siapkan 3 seri grafik SmoothAreaChart adaptif (Harian/Bulanan, Kumulatif, 6 Bulan)."""
    today = today_local()

    # 1) Seri utama ("daily") — adaptif terhadap rentang (tetap 14 titik untuk month/all)
    months = month_labels_active()
    if period.type == "week" and period.start_date and period.end_date:
        day_names = (
            ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
            if current_lang() == "en"
            else ["Sen", "Sel", "Rab", "Kam", "Jum", "Sab", "Min"]
        )
        daily_map = _local_daily_expenses(db, period.start_date, period.end_date)
        days_list = [period.start_date + timedelta(days=i) for i in range(7)]
        vals = [daily_map.get(d, 0) for d in days_list]
        daily_avg = round(sum(vals) / len(vals)) if vals else 0
        peak_idx = max(range(len(vals)), key=lambda i: vals[i])
        peak_val = vals[peak_idx]
        peak_d = days_list[peak_idx]
        peak_label = f"{peak_d.day} {months[peak_d.month - 1]}" if peak_val > 0 else "-"
        daily_points = [
            {
                "label": day_names[d.weekday()],
                "detail": f"{day_names[d.weekday()]}, {d.day} {months[d.month - 1]}",
                "primary": v,
                "comparison": daily_avg,
            }
            for d, v in zip(days_list, vals)
        ]
        daily_tab_label = tr("Harian 7h", "Daily 7d")
        daily_title_comp = tr(
            f"Rata-rata ({format_idr_compact(daily_avg)})",
            f"Average ({format_idr_compact(daily_avg)})",
        )
        daily_summary = tr(
            f"Rata-rata {format_idr_compact(daily_avg)}/hari · tertinggi {format_idr_compact(peak_val)} ({peak_label}).",
            f"Average {format_idr_compact(daily_avg)}/day · peak {format_idr_compact(peak_val)} ({peak_label}).",
        )
    elif period.type == "year" and period.start_date:
        yr = period.start_date.year
        cur_m_map = _local_monthly_expenses(db, yr)
        vals = [cur_m_map.get(m, 0) for m in range(1, 13)]
        m_avg = round(sum(vals) / 12)
        peak_idx = max(range(12), key=lambda i: vals[i])
        peak_val = vals[peak_idx]
        peak_label = f"{months[peak_idx]} {yr}" if peak_val > 0 else "-"
        daily_points = [
            {
                "label": months[m - 1],
                "detail": f"{months[m - 1]} {yr}",
                "primary": vals[m - 1],
                "comparison": m_avg,
            }
            for m in range(1, 13)
        ]
        daily_tab_label = tr("Bulanan 12b", "Monthly 12m")
        daily_title_comp = tr(
            f"Rata-rata ({format_idr_compact(m_avg)})",
            f"Average ({format_idr_compact(m_avg)})",
        )
        daily_summary = tr(
            f"Rata-rata {format_idr_compact(m_avg)}/bln · tertinggi {format_idr_compact(peak_val)} ({peak_label}).",
            f"Average {format_idr_compact(m_avg)}/mo · peak {format_idr_compact(peak_val)} ({peak_label}).",
        )
    elif period.type == "custom" and period.start_date and period.end_date:
        span = (period.end_date - period.start_date).days + 1
        start_d = period.end_date - timedelta(days=30) if span > 31 else period.start_date
        end_d = period.end_date
        count_days = (end_d - start_d).days + 1
        daily_map = _local_daily_expenses(db, start_d, end_d)
        days_list = [start_d + timedelta(days=i) for i in range(count_days)]
        vals = [daily_map.get(d, 0) for d in days_list]
        daily_avg = round(sum(vals) / len(vals)) if vals else 0
        peak_idx = max(range(len(vals)), key=lambda i: vals[i])
        peak_val = vals[peak_idx]
        peak_d = days_list[peak_idx]
        peak_label = f"{peak_d.day} {months[peak_d.month - 1]}" if peak_val > 0 else "-"
        daily_points = [
            {
                "label": f"{d.day}/{d.month}",
                "detail": f"{d.day} {months[d.month - 1]}",
                "primary": v,
                "comparison": daily_avg,
            }
            for d, v in zip(days_list, vals)
        ]
        daily_tab_label = tr("Harian", "Daily")
        daily_title_comp = tr(
            f"Rata-rata ({format_idr_compact(daily_avg)})",
            f"Average ({format_idr_compact(daily_avg)})",
        )
        daily_summary = tr(
            f"Rata-rata {format_idr_compact(daily_avg)}/hari · tertinggi {format_idr_compact(peak_val)} ({peak_label}).",
            f"Average {format_idr_compact(daily_avg)}/day · peak {format_idr_compact(peak_val)} ({peak_label}).",
        )
    else:
        end_d = min(today, period.end_date) if (period.has_range and period.end_date) else today
        start_d = end_d - timedelta(days=13)
        daily_map = _local_daily_expenses(db, start_d, end_d)
        days_14 = [start_d + timedelta(days=i) for i in range(14)]
        vals_14 = [daily_map.get(d, 0) for d in days_14]
        daily_avg = round(sum(vals_14) / 14)

        peak_idx = max(range(14), key=lambda i: vals_14[i])
        peak_val = vals_14[peak_idx]
        peak_d = days_14[peak_idx]
        peak_label = f"{peak_d.day} {months[peak_d.month - 1]}" if peak_val > 0 else "-"

        daily_points = [
            {
                "label": str(d.day),
                "detail": f"{d.day} {months[d.month - 1]}",
                "primary": v,
                "comparison": daily_avg,
            }
            for d, v in zip(days_14, vals_14)
        ]
        daily_tab_label = tr("Harian 14h", "Daily 14d")
        daily_title_comp = tr(
            f"Rata-rata ({format_idr_compact(daily_avg)})",
            f"Average ({format_idr_compact(daily_avg)})",
        )
        daily_summary = tr(
            f"Rata-rata {format_idr_compact(daily_avg)}/hari · tertinggi {format_idr_compact(peak_val)} ({peak_label}).",
            f"Average {format_idr_compact(daily_avg)}/day · peak {format_idr_compact(peak_val)} ({peak_label}).",
        )

    # 2) Kumulatif rentang aktif vs rentang sebelumnya
    prev = previous_period(period, cycle_start_day=cycle_start_day)
    if period.type == "year" and period.start_date:
        yr = period.start_date.year
        prev_yr = yr - 1
        cur_m_map = _local_monthly_expenses(db, yr)
        prev_m_map = _local_monthly_expenses(db, prev_yr)
        max_m = today.month if yr == today.year else 12
        cum_points = []
        run_cur = 0
        run_prev = 0
        for m in range(1, max_m + 1):
            run_cur += cur_m_map.get(m, 0)
            run_prev += prev_m_map.get(m, 0)
            cum_points.append(
                {
                    "label": months[m - 1],
                    "detail": f"{months[m - 1]} {yr}",
                    "primary": run_cur,
                    "comparison": run_prev,
                }
            )
        cum_pri_title = tr(f"Tahun {yr}", f"Year {yr}")
        cum_comp_title = tr(f"Tahun {prev_yr}", f"Year {prev_yr}")
        cum_summary = tr(
            "Akumulasi pengeluaran tahun ini dibanding tahun sebelumnya.",
            "Cumulative spending this year compared to the previous year.",
        )
    elif period.type in ("week", "custom") and period.start_date and period.end_date and prev and prev.start_date and prev.end_date:
        span = min((period.end_date - period.start_date).days + 1, 31)
        cur_daily = _local_daily_expenses(db, period.start_date, period.end_date)
        prev_daily = _local_daily_expenses(db, prev.start_date, prev.end_date)
        cum_points = []
        run_cur = 0
        run_prev = 0
        for offset in range(span):
            cd = period.start_date + timedelta(days=offset)
            pd = prev.start_date + timedelta(days=offset)
            if period.start_date <= today <= period.end_date and cd > today:
                break
            run_cur += cur_daily.get(cd, 0)
            if pd <= prev.end_date:
                run_prev += prev_daily.get(pd, 0)
            cum_points.append(
                {
                    "label": f"{cd.day}/{cd.month}",
                    "detail": f"{cd.day} {months[cd.month - 1]}",
                    "primary": run_cur,
                    "comparison": run_prev,
                }
            )
        if not cum_points:
            cum_points.append({"label": str(period.start_date.day), "detail": period.label, "primary": 0, "comparison": 0})
        cum_pri_title = period.label
        cum_comp_title = prev.label
        cum_summary = tr(
            "Akumulasi pengeluaran rentang aktif dibanding periode sebelumnya.",
            "Cumulative spending for the active range vs the previous period.",
        )
    else:
        ref_y, ref_m = int(ref_month[:4]), int(ref_month[5:])
        ref_days = calendar.monthrange(ref_y, ref_m)[1]
        prev_month = shift_period(ref_month, -1)
        prev_y, prev_m = int(prev_month[:4]), int(prev_month[5:])
        prev_days = calendar.monthrange(prev_y, prev_m)[1]

        cutoff_day = today.day if ref_month == current_period() else ref_days
        cutoff_day = max(1, min(cutoff_day, ref_days))

        cur_daily = _local_daily_expenses(db, date(ref_y, ref_m, 1), date(ref_y, ref_m, cutoff_day))
        prev_end_day = min(cutoff_day, prev_days)
        prev_daily = _local_daily_expenses(db, date(prev_y, prev_m, 1), date(prev_y, prev_m, prev_end_day))

        cum_points = []
        run_cur = 0
        run_prev = 0
        for day in range(1, cutoff_day + 1):
            run_cur += cur_daily.get(date(ref_y, ref_m, day), 0)
            if day <= prev_days:
                run_prev += prev_daily.get(date(prev_y, prev_m, day), 0)
            cum_points.append(
                {
                    "label": str(day),
                    "detail": tr(f"Tgl {day}", f"Day {day}"),
                    "primary": run_cur,
                    "comparison": run_prev,
                }
            )
        cum_pri_title = period_label(ref_month)
        cum_comp_title = period_label(prev_month)
        cum_summary = tr(
            "Akumulasi pengeluaran bulan ini dibanding periode lalu pada tanggal yang sama.",
            "Cumulative spending this month vs the same day last period.",
        )

    # 3) 6 Bulan (Pengeluaran vs Pemasukan)
    six_points = []
    for item in cashflow:
        month_num = int(item["period"][5:])
        six_points.append(
            {
                "label": months[month_num - 1],
                "detail": item["label"],
                "primary": int(item["expense"]),
                "comparison": int(item["income"]),
            }
        )

    return {
        "daily": {
            "tab_label": daily_tab_label,
            "title_primary": (
                tr("Keluar", "Expense")
                if period.type != "year"
                else tr("Keluar bulanan", "Monthly expense")
            ),
            "title_comp": daily_title_comp,
            "points": daily_points,
            "summary": daily_summary,
        },
        "cumulative": {
            "title_primary": cum_pri_title,
            "title_comp": cum_comp_title,
            "points": cum_points,
            "summary": cum_summary,
        },
        "six_months": {
            "title_primary": tr("Pengeluaran", "Expense"),
            "title_comp": tr("Pemasukan", "Income"),
            "points": six_points,
            "summary": tr(
                "Perbandingan arus kas masuk dan keluar selama 6 bulan terakhir.",
                "Income vs expense cashflow over the last 6 months.",
            ),
        },
    }


def _five_month_baseline(db: Session, ref_month: str, cycle_start_day: int = 1) -> int:
    prev_expenses = [
        ledger.summary(db, shift_period(ref_month, -offset), cycle_start_day=cycle_start_day)["expense"]
        for offset in range(1, 6)
    ]
    active_prev = [val for val in prev_expenses if val > 0]
    return round(sum(active_prev) / len(active_prev)) if active_prev else 0


def _build_alerts(
    db: Session,
    ref_month: str,
    rec_summary: dict | None = None,
    cycle_start_day: int = 1,
) -> list[dict]:
    """Terapkan aturan Alerts Panel Android v1.0.15 + v2.0.0."""
    alerts: list[dict] = []

    ref_budgets = ledger.budget_progress(db, ref_month, cycle_start_day=cycle_start_day)

    # 1. Budget terlampaui (maks 2 kategori % tertinggi)
    over_budgets = sorted(
        (b for b in ref_budgets if b["over"]),
        key=lambda b: b["pct"],
        reverse=True,
    )[:2]
    for b in over_budgets:
        alerts.append(
            {
                "tone": "danger",
                "title": tr(f"Budget {b['name']} terlampaui", f"Budget {b['name']} exceeded"),
                "text": tr(
                    f"Terpakai {format_idr(b['spent'])} dari batas {format_idr(b['amount'])} ({b['pct']}%).",
                    f"Spent {format_idr(b['spent'])} of {format_idr(b['amount'])} limit ({b['pct']}%).",
                ),
            }
        )

    # 2. Budget mendekati batas >= 80% (maks 2 kategori % tertinggi)
    near_budgets = sorted(
        (b for b in ref_budgets if (not b["over"]) and b["pct"] >= 80),
        key=lambda b: b["pct"],
        reverse=True,
    )[:2]
    for b in near_budgets:
        alerts.append(
            {
                "tone": "warning",
                "title": tr(f"Budget {b['name']} hampir habis", f"Budget {b['name']} running low"),
                "text": tr(
                    f"Terpakai {b['pct']}%, sisa {format_idr(b['remaining'])}.",
                    f"Used {b['pct']}%, {format_idr(b['remaining'])} left.",
                ),
            }
        )

    # 3. Hutang / talangan aktif -> tautan ke /receivables
    rec_info = rec_summary or receivables_service.outstanding_summary(db)
    if rec_info["unpaid_receivables_count"] > 0 and rec_info["outstanding_receivables"] > 0:
        alerts.append(
            {
                "tone": "warning",
                "title": tr(
                    f"{rec_info['unpaid_receivables_count']} hutang / talangan belum lunas",
                    f"{rec_info['unpaid_receivables_count']} unpaid debts / loans",
                ),
                "text": tr(
                    f"Total {format_idr(rec_info['outstanding_receivables'])} belum dikembalikan. Klik untuk kelola pelunasan.",
                    f"Total {format_idr(rec_info['outstanding_receivables'])} outstanding. Click to manage repayments.",
                ),
                "href": "/receivables",
            }
        )

    # Data pengeluaran siklus/bulan acuan
    month_start, month_end = cycle_utc_bounds(ref_month, cycle_start_day)
    cycle_start_d, cycle_end_d = cycle_bounds_for_period(ref_month, cycle_start_day)
    month_expense = _sum(
        db,
        Transaction.kind == "expense",
        Transaction.occurred_at >= month_start,
        Transaction.occurred_at < month_end,
        *ACTIVE,
    )

    # 4. Lonjakan belanja bulanan (>= 20% vs rata-rata bulan aktif pada 5 bulan sebelumnya)
    expense_baseline = _five_month_baseline(db, ref_month, cycle_start_day=cycle_start_day)
    if expense_baseline > 0 and ((month_expense - expense_baseline) / expense_baseline * 100) >= 20:
        spike_pct = round((month_expense - expense_baseline) / expense_baseline * 100)
        alerts.append(
            {
                "tone": "danger",
                "title": tr(f"Lonjakan belanja +{spike_pct}%", f"Spending spike +{spike_pct}%"),
                "text": tr(
                    f"Pengeluaran {period_label(ref_month)} ({format_idr(month_expense)}) di atas rata-rata {format_idr(expense_baseline)}.",
                    f"Spending in {period_label(ref_month)} ({format_idr(month_expense)}) is above average {format_idr(expense_baseline)}.",
                ),
            }
        )

    # 5. Puncak harian (daily_avg > 0, peak >= daily_avg * 2.5, peak >= 100_000)
    today = today_local()
    active_key = cycle_period_key(today, cycle_start_day)
    cutoff_date = min(today, cycle_end_d) if ref_month == active_key else cycle_end_d
    if cutoff_date < cycle_start_d:
        cutoff_date = cycle_start_d
    cutoff_days = max((cutoff_date - cycle_start_d).days + 1, 1)

    daily_map = _local_daily_expenses(db, cycle_start_d, cutoff_date)
    daily_avg = month_expense / cutoff_days
    if daily_map:
        peak_day, daily_peak = max(daily_map.items(), key=lambda kv: kv[1])
    else:
        peak_day, daily_peak = cycle_start_d, 0

    months = month_labels_active()
    if daily_avg > 0 and daily_peak >= daily_avg * 2.5 and daily_peak >= 100_000:
        alerts.append(
            {
                "tone": "warning",
                "title": tr(
                    f"Puncak harian {peak_day.day} {months[peak_day.month - 1]}",
                    f"Daily peak {peak_day.day} {months[peak_day.month - 1]}",
                ),
                "text": tr(
                    f"Keluar {format_idr(daily_peak)} dalam sehari (rata-rata {format_idr(round(daily_avg))}/hari).",
                    f"Spent {format_idr(daily_peak)} in one day (average {format_idr(round(daily_avg))}/day).",
                ),
            }
        )

    # 6. Pengeluaran berulang ("Bocor Halus")
    tx_rows = db.scalars(
        select(Transaction)
        .options(joinedload(Transaction.category))
        .where(
            Transaction.kind == "expense",
            Transaction.occurred_at >= month_start,
            Transaction.occurred_at < month_end,
            *ACTIVE,
        )
    ).all()

    grouped: dict[str, dict] = {}
    for tx in tx_rows:
        raw_name = (tx.merchant or "").strip() or (tx.category.name.strip() if tx.category else "")
        if not raw_name:
            continue
        key = raw_name.lower()
        entry = grouped.setdefault(key, {"name": raw_name, "count": 0, "total": 0})
        entry["count"] += 1
        entry["total"] += int(tx.amount or 0)

    candidates = [
        g
        for g in grouped.values()
        if g["count"] >= 4 and (g["total"] >= 100_000 or (month_expense > 0 and g["total"] * 10 >= month_expense))
    ]
    if candidates:
        top_leak = max(candidates, key=lambda g: g["total"])
        alerts.append(
            {
                "tone": "warning",
                "title": tr(f"Bocor halus: {top_leak['name']}", f"Frequent spend: {top_leak['name']}"),
                "text": tr(
                    f"{top_leak['count']}x transaksi di {period_label(ref_month)} · total {format_idr(top_leak['total'])}.",
                    f"{top_leak['count']}x transactions in {period_label(ref_month)} · total {format_idr(top_leak['total'])}.",
                ),
            }
        )

    # 6b. Pengingat langganan jatuh tempo (bila ada)
    due_subs = [s for s in subscriptions_service.list_subscriptions(db, include_inactive=False) if s["is_due_soon"]]
    if due_subs:
        top_sub = due_subs[0]
        alerts.append(
            {
                "tone": "danger" if top_sub["is_overdue"] else "warning",
                "title": tr(
                    f"Tagihan segera jatuh tempo: {top_sub['title']}",
                    f"Bill due soon: {top_sub['title']}",
                ),
                "text": tr(
                    f"{format_idr(top_sub['amount'])} pada {top_sub['next_billing_date']}.",
                    f"{format_idr(top_sub['amount'])} on {top_sub['next_billing_date']}.",
                ),
                "href": "/subscriptions",
            }
        )

    # 7. Fallback sehat
    if not alerts:
        alerts.append(
            {
                "tone": "healthy",
                "title": tr("Keuangan terkendali", "Finances on track"),
                "text": tr(
                    "Budget aman, tidak ada lonjakan belanja atau pengeluaran berulang berlebih.",
                    "Budgets look healthy with no unusual spending spikes or leaks.",
                ),
            }
        )

    return alerts


def _category_totals(db: Session, period: Period, limit: int = 8) -> list[dict]:
    if period.has_range:
        return ledger.category_totals_range(db, period.start, period.end, kind="expense", limit=limit)
    start = datetime(2000, 1, 1)
    end = to_utc(now_local()) + timedelta(days=1)
    return ledger.category_totals_range(db, start, end, kind="expense", limit=limit)


def _latest_sync_timestamp(db: Session) -> datetime | None:
    stamps = [
        db.scalar(select(func.max(Transaction.updated_at))),
        db.scalar(select(func.max(Account.updated_at))),
        db.scalar(select(func.max(Category.updated_at))),
        db.scalar(select(func.max(Budget.updated_at))),
        db.scalar(select(func.max(ChatMessage.updated_at))),
        db.scalar(select(func.max(Receivable.updated_at))),
    ]
    valid = [s for s in stamps if s is not None]
    return max(valid) if valid else None


def _historical_avg_monthly_net(db: Session, cycle_start_day: int = 1) -> int:
    """Rata-rata arus kas bersih per siklus sepanjang seluruh riwayat (terisolasi dari filter aktif)."""
    rows = db.execute(
        select(Transaction.kind, Transaction.amount, Transaction.occurred_at).where(
            Transaction.kind.in_(("income", "expense")),
            *ACTIVE,
        )
    ).all()
    if not rows:
        return 0
    net_by_cycle: dict[str, int] = defaultdict(int)
    for kind, amount, occurred_at in rows:
        if not occurred_at:
            continue
        key = cycle_period_key(to_local(occurred_at).date(), cycle_start_day)
        amt = int(amount or 0)
        net_by_cycle[key] += amt if kind == "income" else -amt
    if not net_by_cycle:
        return 0
    return round(sum(net_by_cycle.values()) / len(net_by_cycle))


def _build_upcoming_bills_strip(db: Session) -> dict | None:
    """Strip tipis Tagihan Terdekat H-7 (cicilan belum lunas & langganan expense aktif)."""
    today = today_local()
    candidates: list[tuple[int, int, str, int, str]] = []

    sched_rows = db.scalars(
        select(InstallmentSchedule)
        .join(Installment, InstallmentSchedule.installment_id == Installment.id)
        .options(joinedload(InstallmentSchedule.installment))
        .where(
            Installment.deleted_at.is_(None),
            Installment.status != "COMPLETED",
            InstallmentSchedule.is_paid.is_(False),
        )
    ).all()
    for s in sched_rows:
        try:
            due = date.fromisoformat(str(s.due_date)[:10])
        except ValueError:
            continue
        days_left = (due - today).days
        if days_left <= 7:
            amt = int(s.principal_amount or 0) + int(s.interest_amount or 0)
            title = s.installment.title if s.installment else "Cicilan"
            candidates.append((days_left, -amt, title, amt, "/installments"))

    sub_rows = db.scalars(
        select(Subscription).where(
            Subscription.deleted_at.is_(None),
            Subscription.active.is_(True),
            Subscription.kind == "expense",
        )
    ).all()
    for sub in sub_rows:
        try:
            due = date.fromisoformat(str(sub.next_billing_date)[:10])
        except ValueError:
            continue
        days_left = (due - today).days
        if days_left <= 7:
            amt = int(sub.amount or 0)
            candidates.append((days_left, -amt, sub.title, amt, "/subscriptions"))

    if not candidates:
        return None

    candidates.sort(key=lambda item: (item[0], item[1]))
    days_left, _neg_amt, title, amount, href = candidates[0]
    if days_left < 0:
        when = tr(f"lewat {abs(days_left)} hari", f"{abs(days_left)}d overdue")
    elif days_left == 0:
        when = tr("jatuh tempo hari ini", "due today")
    else:
        when = tr(f"jatuh tempo {days_left} hari lagi", f"due in {days_left}d")

    return {
        "title": title,
        "amount": amount,
        "days_left": days_left,
        "text": f"{title} {when} · {format_idr(amount)}",
        "extra_count": len(candidates) - 1,
        "href": href,
        "tone": "danger" if days_left <= 0 else "warning",
    }


def _build_daily_pace(
    db: Session,
    period: Period,
    summary: dict,
    budget: dict,
    expense_baseline: int,
    committed_installments_total: int = 0,
    cycle_start_day: int = 1,
) -> dict:
    """Hitung widget Laju Belanja Harian v2.1 (Variable-Only Pace & Sisa Aman Arus Kas Murni)."""
    today = today_local()
    total_range_days = max(int(summary.get("calendar_days") or 1), 1)
    elapsed_days = max(int(summary.get("elapsed_days") or 1), 1)
    in_active_range = bool(
        period.has_range and period.start_date and period.end_date and period.start_date <= today <= period.end_date
    )

    exp_conditions = [Transaction.kind == "expense", *ACTIVE]
    if period.has_range:
        exp_conditions += [Transaction.occurred_at >= period.start, Transaction.occurred_at < period.end]
    expense_rows = db.execute(
        select(
            Transaction.amount,
            Transaction.is_fixed_override,
            Category.is_fixed,
            Category.name,
            Category.kind,
        )
        .outerjoin(Category, Transaction.category_id == Category.id)
        .where(*exp_conditions)
    ).all()

    sum_fixed_expense = 0
    sum_variable_expense = 0
    for amount, is_fixed_override, cat_is_fixed, cat_name, cat_kind in expense_rows:
        amt = int(amount or 0)
        if is_fixed_override is not None:
            is_fixed = bool(is_fixed_override)
        elif cat_is_fixed is not None and (cat_kind or "").strip().lower() == "expense":
            is_fixed = bool(cat_is_fixed)
        elif cat_name is not None:
            is_fixed = ledger.heuristic_category_is_fixed(cat_name, cat_kind or "expense")
        else:
            is_fixed = False
        if is_fixed:
            sum_fixed_expense += amt
        else:
            sum_variable_expense += amt

    avg_daily_variable = round(sum_variable_expense / elapsed_days)
    projected_variable = (
        round(sum_variable_expense / elapsed_days * total_range_days)
        if in_active_range
        else sum_variable_expense
    )

    net_remaining = int(summary.get("income") or 0) - int(summary.get("expense") or 0)
    remaining_days = max(1, total_range_days - elapsed_days) if in_active_range else 0
    if in_active_range:
        if int(summary.get("income") or 0) <= 0:
            safe_daily_spend = 0
        else:
            safe_daily_spend = max(0, net_remaining // remaining_days)
    else:
        safe_daily_spend = None

    breakdown_text = (
        tr(
            f"Tetap {format_idr(sum_fixed_expense)} · Harian {format_idr(sum_variable_expense)}",
            f"Fixed {format_idr(sum_fixed_expense)} · Daily {format_idr(sum_variable_expense)}",
        )
        if sum_fixed_expense > 0
        else tr(
            f"Harian {format_idr(sum_variable_expense)}",
            f"Daily {format_idr(sum_variable_expense)}",
        )
    )

    status = "ok"
    status_label = tr("Terkendali", "On Track")
    if budget.get("has_budget") and budget.get("total", 0) > 0 and projected_variable > budget["total"]:
        status = "over"
        status_label = tr("Melebihi", "Over")
    elif expense_baseline > 0 and projected_variable > round(expense_baseline * 1.15):
        status = "over"
        status_label = tr("Melebihi", "Over")
    elif budget.get("has_budget") and budget.get("pct") is not None and budget["pct"] >= 80:
        status = "warn"
        status_label = tr("Waspada", "Watch")
    elif expense_baseline > 0 and projected_variable > expense_baseline:
        status = "warn"
        status_label = tr("Waspada", "Watch")

    progress_pct = min(100, max(0, round(elapsed_days / total_range_days * 100)))
    return {
        "total_range_days": total_range_days,
        "elapsed_days": elapsed_days,
        "remaining_days": remaining_days,
        "daily_pace": avg_daily_variable,
        "projected_expense": projected_variable,
        "safe_daily_budget": safe_daily_spend,
        "safe_daily_spend": safe_daily_spend,
        "sum_fixed_expense": sum_fixed_expense,
        "sum_variable_expense": sum_variable_expense,
        "breakdown_text": breakdown_text,
        "committed_installments_total": int(committed_installments_total or 0),
        "expense_baseline": expense_baseline,
        "status": status,
        "status_label": status_label,
        "progress_pct": progress_pct,
        "in_active_range": in_active_range,
    }


def build_dashboard(db: Session, period: Period, cycle_start_day: int | None = None) -> dict:
    """Kumpulkan semua data yang dipakai template dashboard."""
    day = cycle_start_day if cycle_start_day is not None else settings_service.get_cycle_start_day(db)
    ref_month = period.month_key
    summary = _period_summary(db, period)
    summary.update(_period_extras(db, period, summary))
    comparison = _comparison(db, period, summary, cycle_start_day=day)
    budget = _budget_totals(db, period, cycle_start_day=day)
    categories = _category_totals(db, period)

    balances = ledger.account_balances(db)
    total_balance = sum(item["balance"] for item in balances)

    cashflow = ledger.cashflow(db, months=6, end_period=ref_month, cycle_start_day=day)
    cashflow_has_data = any(item["income"] or item["expense"] for item in cashflow)
    avg_monthly_net = _historical_avg_monthly_net(db, cycle_start_day=day)

    rec_summary = receivables_service.outstanding_summary(db)
    expense_baseline = _five_month_baseline(db, ref_month, cycle_start_day=day)
    committed_installments_total = (
        installments_service.committed_in_range(db, period.start_date, period.end_date)
        if period.has_range
        else 0
    )
    daily_pace = _build_daily_pace(
        db,
        period,
        summary,
        budget,
        expense_baseline,
        committed_installments_total=committed_installments_total,
        cycle_start_day=day,
    )

    chart_modes = _build_chart_modes(db, period, ref_month, cashflow, cycle_start_day=day)
    alerts = _build_alerts(db, ref_month, rec_summary=rec_summary, cycle_start_day=day)
    upcoming_bill_strip = _build_upcoming_bills_strip(db)

    pinned_presets = db.scalars(
        select(TransactionPreset)
        .options(joinedload(TransactionPreset.account), joinedload(TransactionPreset.category))
        .where(TransactionPreset.deleted_at.is_(None), TransactionPreset.pinned.is_(True))
        .order_by(TransactionPreset.sort_order.asc(), TransactionPreset.id.asc())
        .limit(12)
    ).all()

    upcoming_subscriptions = [
        s for s in subscriptions_service.list_subscriptions(db, include_inactive=False) if s["is_due_soon"]
    ][:4]

    goal_items = goals_service.goal_progress_list(db)
    total_goal_saved = sum(g["saved"] for g in goal_items)
    total_goal_target = sum(g["target_amount"] for g in goal_items)
    goals_teaser = {
        "goals": goal_items[:3],
        "count": len(goal_items),
        "total_saved": total_goal_saved,
        "total_target": total_goal_target,
        "total_pct": round(total_goal_saved / total_goal_target * 100) if total_goal_target > 0 else 0,
    }
    goals_summary = {
        "count": len(goal_items),
        "primary_goal": goal_items[0] if goal_items else None,
        "total_saved": total_goal_saved,
        "total_target": total_goal_target,
        "total_pct": goals_teaser["total_pct"],
    }

    overall = {
        "total_balance": total_balance,
        "wallet_count": len(balances),
        "avg_monthly_net": avg_monthly_net,
        "outstanding_receivables": rec_summary["outstanding_receivables"],
        "unpaid_receivables_count": rec_summary["unpaid_receivables_count"],
    }
    period_flow = {
        "income": summary["income"],
        "expense": summary["expense"],
        "net": summary["net"],
        "savings_rate": summary["savings_rate"],
        "expense_count": summary["expense_count"],
        "expense_change_pct": comparison["expense_change_pct"] if comparison else None,
        "expense_compare_label": comparison["expense_compare_label"] if comparison else None,
        "expense_compare_tone": comparison["expense_compare_tone"] if comparison else "neutral",
    }

    recent_conditions = [*ACTIVE]
    if period.has_range:
        recent_conditions += [Transaction.occurred_at >= period.start, Transaction.occurred_at < period.end]

    recent = db.scalars(
        select(Transaction)
        .options(joinedload(Transaction.category), joinedload(Transaction.account))
        .where(*recent_conditions)
        .order_by(Transaction.occurred_at.desc(), Transaction.id.desc())
        .limit(8)
    ).all()

    return {
        "period": period,
        "ref_month": ref_month,
        "summary": summary,
        "comparison": comparison,
        "budget": budget,
        "alerts": alerts,
        "chart_modes": chart_modes,
        "categories": categories,
        "donut": ledger.donut_segments(categories),
        "balances": balances,
        "total_balance": total_balance,
        "avg_monthly_net": avg_monthly_net,
        "overall": overall,
        "period_flow": period_flow,
        "daily_pace": daily_pace,
        "upcoming_bill_strip": upcoming_bill_strip,
        "committed_installments_total": committed_installments_total,
        "pinned_presets": pinned_presets,
        "upcoming_subscriptions": upcoming_subscriptions,
        "cycle_start_day": day,
        "goals_teaser": goals_teaser,
        "goals_summary": goals_summary,
        "cashflow": cashflow,
        "cashflow_has_data": cashflow_has_data,
        "recent": recent,
        "budget_month_key": ref_month,
        "last_activity_at": _latest_sync_timestamp(db),
    }
