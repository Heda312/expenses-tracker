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

from app.models import Account, Budget, Category, ChatMessage, Transaction
from app.services import goals as goals_service
from app.services import ledger
from app.services.dates import (
    MONTH_LABELS,
    TZ,
    current_period,
    month_bounds,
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

    active_q = select(Transaction.occurred_at).where(Transaction.kind != "transfer", *ACTIVE)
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


def _comparison(db: Session, period: Period, current: dict) -> dict | None:
    prev = previous_period(period)
    if prev is None or not prev.has_range:
        return None

    data = ledger.range_summary(db, prev.start, prev.end)

    def change(current_value: int, previous_value: int) -> int | None:
        if previous_value <= 0:
            return None
        return round((current_value - previous_value) / previous_value * 100)

    return {
        "label": prev.label,
        "income": data["income"],
        "expense": data["expense"],
        "net": data["net"],
        "income_change_pct": change(current["income"], data["income"]),
        "expense_change_pct": change(current["expense"], data["expense"]),
        "net_change": current["net"] - data["net"],
    }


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


def _budget_months(period: Period) -> list[str]:
    if period.type == "month":
        return [period.key]
    if period.type == "week" and period.start_date:
        return [period.start_date.strftime("%Y-%m")]
    if period.type == "year" and period.start_date and period.end_date:
        return [f"{period.start_date.year:04d}-{month:02d}" for month in range(1, 13)]
    if period.type == "custom" and period.start_date and period.end_date:
        return _months_in_range(period.start_date, period.end_date)
    return [now_local().strftime("%Y-%m")]


def _budget_totals(db: Session, period: Period) -> dict:
    budget_range = period
    if period.is_all:
        months = [now_local().strftime("%Y-%m")]
        start, end = month_bounds(months[0])
        today = today_local()
        budget_range = Period(
            "month",
            months[0],
            start,
            end,
            today.replace(day=1),
            today,
            "Bulan ini",
        )
    else:
        months = _budget_months(period)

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
    }


def _period_extras(db: Session, period: Period, summary: dict) -> dict:
    """Metrik tambahan untuk kartu Statistik bulan / periode."""
    projected_expense = None
    safe_per_day = None
    remaining_days = 0

    if period.has_range:
        today = today_local()
        if period.start_date <= today <= period.end_date:
            remaining_days = (period.end_date - today).days + 1
            projected_expense = summary["daily_average"] * summary["calendar_days"]
            if remaining_days > 0:
                safe_per_day = max(summary["net"], 0) // remaining_days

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

    return {
        "projected_expense": projected_expense,
        "safe_per_day": safe_per_day,
        "remaining_days": remaining_days,
        "biggest": biggest,
    }


def _build_chart_modes(
    db: Session,
    period: Period,
    ref_month: str,
    cashflow: list[dict],
) -> dict:
    """Siapkan 3 seri grafik SmoothAreaChart (Harian 14h, Kumulatif, 6 Bulan)."""
    today = today_local()

    # 1) Harian 14 hari terakhir
    end_d = min(today, period.end_date) if (period.has_range and period.end_date) else today
    start_d = end_d - timedelta(days=13)
    daily_map = _local_daily_expenses(db, start_d, end_d)
    days_14 = [start_d + timedelta(days=i) for i in range(14)]
    vals_14 = [daily_map.get(d, 0) for d in days_14]
    daily_avg = round(sum(vals_14) / 14)

    peak_idx = max(range(14), key=lambda i: vals_14[i])
    peak_val = vals_14[peak_idx]
    peak_d = days_14[peak_idx]
    peak_label = f"{peak_d.day} {MONTH_LABELS[peak_d.month - 1]}" if peak_val > 0 else "-"

    daily_points = [
        {
            "label": str(d.day),
            "detail": f"{d.day} {MONTH_LABELS[d.month - 1]}",
            "primary": v,
            "comparison": daily_avg,
        }
        for d, v in zip(days_14, vals_14)
    ]

    # 2) Kumulatif bulan acuan vs bulan sebelumnya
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
                "detail": f"Tgl {day}",
                "primary": run_cur,
                "comparison": run_prev,
            }
        )

    # 3) 6 Bulan (Pengeluaran vs Pemasukan)
    six_points = []
    for item in cashflow:
        month_num = int(item["period"][5:])
        six_points.append(
            {
                "label": MONTH_LABELS[month_num - 1],
                "detail": item["label"],
                "primary": int(item["expense"]),
                "comparison": int(item["income"]),
            }
        )

    return {
        "daily": {
            "title_primary": "Keluar harian",
            "title_comp": f"Rata-rata ({format_idr_compact(daily_avg)})",
            "points": daily_points,
            "summary": (
                f"Rata-rata {format_idr_compact(daily_avg)}/hari · "
                f"tertinggi {format_idr_compact(peak_val)} ({peak_label})."
            ),
        },
        "cumulative": {
            "title_primary": period_label(ref_month),
            "title_comp": period_label(prev_month),
            "points": cum_points,
            "summary": "Akumulasi pengeluaran bulan ini dibanding periode lalu pada tanggal yang sama.",
        },
        "six_months": {
            "title_primary": "Pengeluaran",
            "title_comp": "Pemasukan",
            "points": six_points,
            "summary": "Perbandingan arus kas masuk dan keluar selama 6 bulan terakhir.",
        },
    }


def _build_alerts(db: Session, ref_month: str) -> list[dict]:
    """Terapkan tepat 6 aturan Alerts Panel Android DashboardScreen.buildAlerts."""
    alerts: list[dict] = []

    ref_budgets = ledger.budget_progress(db, ref_month)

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
                "title": f"Budget {b['name']} terlampaui",
                "text": (
                    f"Terpakai {format_idr(b['spent'])} dari batas "
                    f"{format_idr(b['amount'])} ({b['pct']}%)."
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
                "title": f"Budget {b['name']} hampir habis",
                "text": f"Terpakai {b['pct']}%, sisa {format_idr(b['remaining'])}.",
            }
        )

    # Data pengeluaran bulan acuan
    month_start, month_end = month_bounds(ref_month)
    month_expense = _sum(
        db,
        Transaction.kind == "expense",
        Transaction.occurred_at >= month_start,
        Transaction.occurred_at < month_end,
        *ACTIVE,
    )

    # 3. Lonjakan belanja bulanan (>= 20% vs rata-rata bulan aktif pada 5 bulan sebelumnya)
    prev_expenses = [
        ledger.summary(db, shift_period(ref_month, -offset))["expense"]
        for offset in range(1, 6)
    ]
    active_prev = [val for val in prev_expenses if val > 0]
    expense_baseline = round(sum(active_prev) / len(active_prev)) if active_prev else 0
    if expense_baseline > 0 and ((month_expense - expense_baseline) / expense_baseline * 100) >= 20:
        spike_pct = round((month_expense - expense_baseline) / expense_baseline * 100)
        alerts.append(
            {
                "tone": "danger",
                "title": f"Lonjakan belanja +{spike_pct}%",
                "text": (
                    f"Pengeluaran {period_label(ref_month)} ({format_idr(month_expense)}) "
                    f"di atas rata-rata {format_idr(expense_baseline)}."
                ),
            }
        )

    # 4. Puncak harian (daily_avg > 0, peak >= daily_avg * 2.5, peak >= 100_000)
    ref_y, ref_m = int(ref_month[:4]), int(ref_month[5:])
    ref_days = calendar.monthrange(ref_y, ref_m)[1]
    today = today_local()
    cutoff_day = today.day if ref_month == current_period() else ref_days
    cutoff_day = max(1, min(cutoff_day, ref_days))

    daily_map = _local_daily_expenses(db, date(ref_y, ref_m, 1), date(ref_y, ref_m, cutoff_day))
    daily_avg = month_expense / cutoff_day
    if daily_map:
        peak_day, daily_peak = max(daily_map.items(), key=lambda kv: kv[1])
    else:
        peak_day, daily_peak = date(ref_y, ref_m, 1), 0

    if daily_avg > 0 and daily_peak >= daily_avg * 2.5 and daily_peak >= 100_000:
        alerts.append(
            {
                "tone": "warning",
                "title": f"Puncak harian {peak_day.day} {MONTH_LABELS[peak_day.month - 1]}",
                "text": (
                    f"Keluar {format_idr(daily_peak)} dalam sehari "
                    f"(rata-rata {format_idr(round(daily_avg))}/hari)."
                ),
            }
        )

    # 5. Pengeluaran berulang ("Bocor Halus")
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
                "title": f"Bocor halus: {top_leak['name']}",
                "text": (
                    f"{top_leak['count']}x transaksi di {period_label(ref_month)} · "
                    f"total {format_idr(top_leak['total'])}."
                ),
            }
        )

    # 6. Fallback sehat
    if not alerts:
        alerts.append(
            {
                "tone": "healthy",
                "title": "Keuangan terkendali",
                "text": "Budget aman, tidak ada lonjakan belanja atau pengeluaran berulang berlebih.",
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
    ]
    valid = [s for s in stamps if s is not None]
    return max(valid) if valid else None


def build_dashboard(db: Session, period: Period) -> dict:
    """Kumpulkan semua data yang dipakai template dashboard."""
    ref_month = period.month_key
    summary = _period_summary(db, period)
    summary.update(_period_extras(db, period, summary))
    comparison = _comparison(db, period, summary)
    budget = _budget_totals(db, period)
    categories = _category_totals(db, period)

    balances = ledger.account_balances(db)
    total_balance = sum(item["balance"] for item in balances)

    cashflow = ledger.cashflow(db, months=6, end_period=ref_month)
    cashflow_has_data = any(item["income"] or item["expense"] for item in cashflow)
    # Selisih saldo 6 bulan dibagi 5 (5 interval bulanan di antara 6 titik bulan)
    avg_monthly_net = round(sum(m["income"] - m["expense"] for m in cashflow[1:]) / 5)

    chart_modes = _build_chart_modes(db, period, ref_month, cashflow)
    alerts = _build_alerts(db, ref_month)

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
        "goals_teaser": goals_teaser,
        "cashflow": cashflow,
        "cashflow_has_data": cashflow_has_data,
        "recent": recent,
        "budget_month_key": ref_month,
        "last_activity_at": _latest_sync_timestamp(db),
    }
