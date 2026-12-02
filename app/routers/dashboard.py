"""Dashboard ringkas berbasis periode."""

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy.orm import Session

from app.db import get_db
from app.security import require_user
from app.services import dashboard, settings_service
from app.services.periods import build_period_context, resolve_period
from app.templating import templates

router = APIRouter()


@router.get("/")
def dashboard_page(
    request: Request,
    period_type: str = Query(""),
    period: str = Query(""),
    start: str = Query(""),
    end: str = Query(""),
    range_param: str = Query("", alias="range"),
    anchor: str = Query(""),
    db: Session = Depends(get_db),
    _user=Depends(require_user),
):
    cycle_start_day = settings_service.get_cycle_start_day(db)
    selected = resolve_period(
        period_type,
        period,
        start,
        end,
        range_param=range_param,
        anchor=anchor,
        default_type="month",
        cycle_start_day=cycle_start_day,
    )
    data = dashboard.build_dashboard(db, selected, cycle_start_day=cycle_start_day)

    context = build_period_context(selected, "/", cycle_start_day=cycle_start_day)
    context.update(
        {
            "page_name": "dashboard",
            **data,
            "flash": request.query_params.get("flash"),
        }
    )

    return templates.TemplateResponse(request, "dashboard.html", context)
