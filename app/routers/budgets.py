"""Halaman budget per kategori."""

from fastapi import APIRouter, Depends, Form, Query, Request
from fastapi.responses import RedirectResponse
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db import get_db
from app.models import Budget, Category
from app.schemas import BudgetInput
from app.security import check_origin, require_user
from app.services import ledger, settings_service
from app.services.dates import cycle_bounds_for_period, cycle_period_key, month_labels_active, period_label, shift_period, today_local
from app.services.periods import _range_label
from app.templating import templates

router = APIRouter()


def _valid_cycle_period(value: str | None, cycle_start_day: int) -> str:
    if value and len(value) == 7 and value[4] == "-":
        try:
            year, month = int(value[:4]), int(value[5:])
            if 2000 <= year <= 2100 and 1 <= month <= 12:
                return value
        except ValueError:
            pass
    return cycle_period_key(today_local(), cycle_start_day)


@router.get("/budgets")
def budgets_page(
    request: Request,
    period: str = Query(""),
    db: Session = Depends(get_db),
    _user=Depends(require_user),
):
    cycle_start_day = settings_service.get_cycle_start_day(db)
    period = _valid_cycle_period(period or None, cycle_start_day)
    c_start, c_end = cycle_bounds_for_period(period, cycle_start_day)
    months = month_labels_active()
    short_range = f"{c_start.day} {months[c_start.month - 1]} – {c_end.day} {months[c_end.month - 1]}"
    cycle_label = _range_label(c_start, c_end) if cycle_start_day > 1 else period_label(period)
    budget_title = f"Budget {short_range}" if cycle_start_day > 1 else f"Budget {period_label(period)}"

    return templates.TemplateResponse(
        request,
        "budgets.html",
        {
            "page_name": "budgets",
            "period": period,
            "cycle_label": cycle_label,
            "budget_title": budget_title,
            "cycle_start_day": cycle_start_day,
            "prev_period": shift_period(period, -1),
            "next_period": shift_period(period, 1),
            "progress": ledger.budget_progress(db, period, cycle_start_day=cycle_start_day),
            "categories": db.scalars(
                select(Category).where(Category.kind == "expense").order_by(Category.sort_order)
            ).all(),
        },
    )


@router.post("/budgets/save")
def save_budget(
    request: Request,
    category_id: str = Form(""),
    period: str = Form(""),
    amount: str = Form(""),
    db: Session = Depends(get_db),
    _user=Depends(require_user),
):
    check_origin(request)
    cycle_start_day = settings_service.get_cycle_start_day(db)
    period = _valid_cycle_period(period or None, cycle_start_day)

    try:
        data = BudgetInput(category_id=category_id, period=period, amount=amount)
    except (ValidationError, ValueError):
        return RedirectResponse(f"/budgets?period={period}&flash=invalid", status_code=303)

    existing = db.scalar(
        select(Budget).where(
            Budget.category_id == data.category_id, Budget.period == data.period
        )
    )

    if existing:
        existing.amount = data.amount
    else:
        db.add(Budget(**data.model_dump()))

    db.commit()
    return RedirectResponse(f"/budgets?period={period}&flash=saved", status_code=303)


@router.post("/budgets/{budget_id}/delete")
def delete_budget(
    budget_id: int,
    request: Request,
    period: str = Form(""),
    db: Session = Depends(get_db),
    _user=Depends(require_user),
):
    check_origin(request)
    cycle_start_day = settings_service.get_cycle_start_day(db)
    period = _valid_cycle_period(period or None, cycle_start_day)

    budget = db.get(Budget, budget_id)
    if budget is None:
        return RedirectResponse(f"/budgets?period={period}&flash=notfound", status_code=303)

    db.delete(budget)
    db.commit()

    return RedirectResponse(f"/budgets?period={period}&flash=deleted", status_code=303)
