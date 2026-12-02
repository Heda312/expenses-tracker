"""Budget alert notification service."""

from sqlalchemy.orm import Session
from sqlalchemy import select
from aiogram import Bot

from app.models import Budget
from app.services import activity_log, ledger, settings_service
from app.services.dates import cycle_period_key, today_local
from app.services.money import format_idr


def _reset_alerts_if_needed(db: Session, budget: Budget, period: str) -> None:
    """Reset alert flags if period changed."""
    if budget.period != period:
        budget.alert_70_sent = False
        budget.alert_90_sent = False


def check_and_log_budget_alerts(
    db: Session,
    period: str | None = None,
    cycle_start_day: int | None = None,
) -> list[dict]:
    """Cek threshold budget 80% / >=100% sesuai siklus gajian & catat ke activity_logs (dedup)."""
    day = cycle_start_day if cycle_start_day is not None else settings_service.get_cycle_start_day(db)
    target_period = period or cycle_period_key(today_local(), day)
    progress = ledger.budget_progress(db, target_period, cycle_start_day=day)
    logged: list[dict] = []

    for item in progress:
        pct = int(item.get("pct") or 0)
        if pct >= 100:
            key = f"budget:{item['id']}:{target_period}:100"
            if activity_log.claim_dedup(db, key):
                activity_log.log_activity(
                    db,
                    category="REMINDER",
                    severity="DANGER",
                    title=f"Budget {item['name']} terlampaui ({pct}%)",
                    message=(
                        f"Terpakai {format_idr(item['spent'])} dari batas "
                        f"{format_idr(item['amount'])}."
                    ),
                    amount=int(item["spent"]),
                    route=f"/budgets?period={target_period}",
                )
                logged.append({"key": key, "severity": "DANGER", **item})
        elif pct >= 80:
            key = f"budget:{item['id']}:{target_period}:80"
            if activity_log.claim_dedup(db, key):
                activity_log.log_activity(
                    db,
                    category="REMINDER",
                    severity="WARNING",
                    title=f"Budget {item['name']} mencapai {pct}%",
                    message=(
                        f"Terpakai {format_idr(item['spent'])}, "
                        f"sisa {format_idr(item['remaining'])}."
                    ),
                    amount=int(item["spent"]),
                    route=f"/budgets?period={target_period}",
                )
                logged.append({"key": key, "severity": "WARNING", **item})

    if logged:
        db.commit()
    return logged


async def check_and_send_alerts(db: Session, bot: Bot, chat_id: int, period: str) -> None:
    """Check budget thresholds and send Telegram alerts if needed (async for bot)."""
    day = settings_service.get_cycle_start_day(db)
    check_and_log_budget_alerts(db, period=period, cycle_start_day=day)
    progress = ledger.budget_progress(db, period, cycle_start_day=day)
    
    for item in progress:
        budget = db.get(Budget, item["id"])
        if not budget:
            continue
        
        _reset_alerts_if_needed(db, budget, period)
        
        pct = item["pct"]
        
        # Alert untuk setiap 10% mulai dari 60%
        if pct >= 100 and not budget.alert_90_sent:
            await bot.send_message(
                chat_id,
                f"🚨 <b>Budget {item['name']} sudah {pct}%!</b>\n"
                f"Terpakai: {format_idr(item['spent'])} dari {format_idr(item['amount'])}\n"
                f"Over budget: {format_idr(item['spent'] - item['amount'])}",
                parse_mode="HTML"
            )
            budget.alert_90_sent = True
            db.commit()
        elif pct >= 90 and not budget.alert_90_sent:
            await bot.send_message(
                chat_id,
                f"⚠️ <b>Budget {item['name']} sudah {pct}%!</b>\n"
                f"Terpakai: {format_idr(item['spent'])} dari {format_idr(item['amount'])}\n"
                f"Sisa: {format_idr(item['remaining'])}",
                parse_mode="HTML"
            )
            budget.alert_90_sent = True
            db.commit()
        elif pct >= 80 and not budget.alert_70_sent:
            await bot.send_message(
                chat_id,
                f"⚡ <b>Budget {item['name']} sudah {pct}%</b>\n"
                f"Terpakai: {format_idr(item['spent'])} dari {format_idr(item['amount'])}\n"
                f"Sisa: {format_idr(item['remaining'])}",
                parse_mode="HTML"
            )
            budget.alert_70_sent = True
            db.commit()
        elif pct >= 70 and not budget.alert_70_sent:
            await bot.send_message(
                chat_id,
                f"💡 <b>Budget {item['name']} sudah {pct}%</b>\n"
                f"Terpakai: {format_idr(item['spent'])} dari {format_idr(item['amount'])}\n"
                f"Sisa: {format_idr(item['remaining'])}",
                parse_mode="HTML"
            )
            budget.alert_70_sent = True
            db.commit()
        elif pct >= 60 and not budget.alert_70_sent:
            await bot.send_message(
                chat_id,
                f"📊 <b>Budget {item['name']} sudah {pct}%</b>\n"
                f"Terpakai: {format_idr(item['spent'])} dari {format_idr(item['amount'])}\n"
                f"Sisa: {format_idr(item['remaining'])}",
                parse_mode="HTML"
            )
            budget.alert_70_sent = True
            db.commit()


def send_alert_if_needed(db: Session, bot_token: str, chat_id: int, period: str) -> None:
    """Check and send alerts synchronously (for web transactions)."""
    import asyncio
    from aiogram import Bot

    day = settings_service.get_cycle_start_day(db)
    check_and_log_budget_alerts(db, period=period, cycle_start_day=day)
    progress = ledger.budget_progress(db, period, cycle_start_day=day)
    bot = Bot(token=bot_token)
    
    async def _send():
        for item in progress:
            budget = db.get(Budget, item["id"])
            if not budget:
                continue
            
            _reset_alerts_if_needed(db, budget, period)
            
            pct = item["pct"]
            
            # Alert untuk setiap 10% mulai dari 60%
            if pct >= 100 and not budget.alert_90_sent:
                await bot.send_message(
                    chat_id,
                    f"🚨 <b>Budget {item['name']} sudah {pct}%!</b>\n"
                    f"Terpakai: {format_idr(item['spent'])} dari {format_idr(item['amount'])}\n"
                    f"Over budget: {format_idr(item['spent'] - item['amount'])}",
                    parse_mode="HTML"
                )
                budget.alert_90_sent = True
                db.commit()
            elif pct >= 90 and not budget.alert_90_sent:
                await bot.send_message(
                    chat_id,
                    f"⚠️ <b>Budget {item['name']} sudah {pct}%!</b>\n"
                    f"Terpakai: {format_idr(item['spent'])} dari {format_idr(item['amount'])}\n"
                    f"Sisa: {format_idr(item['remaining'])}",
                    parse_mode="HTML"
                )
                budget.alert_90_sent = True
                db.commit()
            elif pct >= 80 and not budget.alert_70_sent:
                await bot.send_message(
                    chat_id,
                    f"⚡ <b>Budget {item['name']} sudah {pct}%</b>\n"
                    f"Terpakai: {format_idr(item['spent'])} dari {format_idr(item['amount'])}\n"
                    f"Sisa: {format_idr(item['remaining'])}",
                    parse_mode="HTML"
                )
                budget.alert_70_sent = True
                db.commit()
            elif pct >= 70 and not budget.alert_70_sent:
                await bot.send_message(
                    chat_id,
                    f"💡 <b>Budget {item['name']} sudah {pct}%</b>\n"
                    f"Terpakai: {format_idr(item['spent'])} dari {format_idr(item['amount'])}\n"
                    f"Sisa: {format_idr(item['remaining'])}",
                    parse_mode="HTML"
                )
                budget.alert_70_sent = True
                db.commit()
            elif pct >= 60 and not budget.alert_70_sent:
                await bot.send_message(
                    chat_id,
                    f"📊 <b>Budget {item['name']} sudah {pct}%</b>\n"
                    f"Terpakai: {format_idr(item['spent'])} dari {format_idr(item['amount'])}\n"
                    f"Sisa: {format_idr(item['remaining'])}",
                    parse_mode="HTML"
                )
                budget.alert_70_sent = True
                db.commit()
        await bot.session.close()
    
    # Run in event loop
    try:
        loop = asyncio.get_event_loop()
        if loop.is_running():
            asyncio.create_task(_send())
        else:
            loop.run_until_complete(_send())
    except RuntimeError:
        asyncio.run(_send())
