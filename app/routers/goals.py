"""Halaman Target Tabungan (Goals) terintegrasi dompet (Spec B.0)."""

from __future__ import annotations

from datetime import date

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import RedirectResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db import get_db
from app.models import Goal
from app.security import check_origin, require_user
from app.services import goals as goals_service
from app.services import wallet
from app.services.dates import today_local
from app.services.money import parse_amount
from app.templating import CATEGORY_PALETTE, templates

router = APIRouter()


def _parse_deadline(raw: str) -> str | None:
    text = (raw or "").strip()
    if not text:
        return None
    try:
        date.fromisoformat(text)
        return text
    except ValueError:
        return None


def _parse_color(raw: str) -> str:
    text = (raw or "").strip()
    if len(text) in (4, 7, 9) and text.startswith("#"):
        return text
    return "#4f8a6b"


@router.get("/goals")
def goals_page(
    request: Request,
    db: Session = Depends(get_db),
    _user=Depends(require_user),
):
    items = goals_service.goal_progress_list(db)
    total_saved = sum(item["saved"] for item in items)
    total_target = sum(item["target_amount"] for item in items)
    total_pct = round(total_saved / total_target * 100) if total_target > 0 else 0

    return templates.TemplateResponse(
        request,
        "goals.html",
        {
            "page_name": "goals",
            "goals": items,
            "total_saved": total_saved,
            "total_target": total_target,
            "total_pct": total_pct,
            "palette": CATEGORY_PALETTE,
            "today": today_local().isoformat(),
            "flash": request.query_params.get("flash"),
        },
    )


@router.post("/goals/create")
def create_goal(
    request: Request,
    name: str = Form(""),
    target_amount: str = Form(""),
    initial_amount: str = Form("0"),
    deadline: str = Form(""),
    color: str = Form("#4f8a6b"),
    db: Session = Depends(get_db),
    _user=Depends(require_user),
):
    check_origin(request)
    clean_name = " ".join((name or "").split())
    target = parse_amount(target_amount)
    initial = parse_amount(initial_amount) or 0
    if not clean_name or not target or target <= 0 or initial < 0:
        return RedirectResponse("/goals?flash=invalid", status_code=303)

    goals_service.create_goal_with_wallet(
        db,
        name=clean_name,
        target_amount=target,
        color=_parse_color(color),
        deadline=_parse_deadline(deadline),
        initial_amount=initial,
        source="web",
    )
    return RedirectResponse("/goals?flash=saved", status_code=303)


@router.post("/goals/{goal_id}/update")
def update_goal(
    goal_id: int,
    request: Request,
    name: str = Form(""),
    target_amount: str = Form(""),
    deadline: str = Form(""),
    color: str = Form("#4f8a6b"),
    db: Session = Depends(get_db),
    _user=Depends(require_user),
):
    check_origin(request)
    goal = db.get(Goal, goal_id)
    if goal is None or goal.deleted:
        return RedirectResponse("/goals?flash=notfound", status_code=303)

    clean_name = " ".join((name or "").split())
    target = parse_amount(target_amount)
    if not clean_name or not target or target <= 0:
        return RedirectResponse("/goals?flash=invalid", status_code=303)

    goal.name = clean_name[:120]
    goal.target_amount = int(target)
    goal.deadline = _parse_deadline(deadline)
    goal.color = _parse_color(color)
    goal.updated_at = goals_service.goal_timestamp_now()
    db.commit()
    return RedirectResponse("/goals?flash=updated", status_code=303)


@router.post("/goals/{goal_id}/deposit")
def deposit_goal(
    goal_id: int,
    request: Request,
    amount: str = Form(""),
    deposit_date: str = Form(""),
    note: str = Form(""),
    db: Session = Depends(get_db),
    _user=Depends(require_user),
):
    check_origin(request)
    goal = db.get(Goal, goal_id)
    if goal is None or goal.deleted:
        return RedirectResponse("/goals?flash=notfound", status_code=303)

    parsed_amount = parse_amount(amount)
    if not parsed_amount or parsed_amount <= 0:
        return RedirectResponse("/goals?flash=invalid", status_code=303)

    dep_date = today_local()
    if deposit_date.strip():
        try:
            dep_date = date.fromisoformat(deposit_date.strip())
        except ValueError:
            return RedirectResponse("/goals?flash=invalid", status_code=303)

    goals_service.add_goal_deposit(
        db,
        goal=goal,
        amount=parsed_amount,
        dep_date=dep_date,
        note=note,
        source="web",
    )
    db.commit()
    wallet.sync_balances(db)
    return RedirectResponse("/goals?flash=saved", status_code=303)


@router.post("/goals/{goal_id}/deposits/{deposit_id}/delete")
def delete_deposit(
    goal_id: int,
    deposit_id: int,
    request: Request,
    db: Session = Depends(get_db),
    _user=Depends(require_user),
):
    check_origin(request)
    goal = db.get(Goal, goal_id)
    if goal is None or goal.deleted:
        return RedirectResponse("/goals?flash=notfound", status_code=303)

    if not goals_service.delete_goal_deposit(db, goal, deposit_id):
        return RedirectResponse("/goals?flash=notfound", status_code=303)

    return RedirectResponse("/goals?flash=deleted", status_code=303)


@router.post("/goals/{goal_id}/delete")
def delete_goal(
    goal_id: int,
    request: Request,
    db: Session = Depends(get_db),
    _user=Depends(require_user),
):
    check_origin(request)
    goal = db.scalar(select(Goal).where(Goal.id == goal_id, Goal.deleted == 0).limit(1))
    if goal is None:
        return RedirectResponse("/goals?flash=notfound", status_code=303)

    goals_service.soft_delete_goal(db, goal)
    return RedirectResponse("/goals?flash=deleted", status_code=303)
