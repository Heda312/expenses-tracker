"""Titik masuk aplikasi FastAPI.

Menjalankan:
    uvicorn app.main:app --reload
"""

import asyncio
import logging
import os
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles

from app.config import settings
from app.db import SessionLocal
from app.i18n import (
    detect_accept_language,
    normalize_lang,
    reset_current_currency,
    reset_current_lang,
    set_current_currency,
    set_current_lang,
    tr,
)
from app.routers import (
    accounts,
    ai_chat,
    api,
    auth,
    budgets,
    categories,
    dashboard,
    export,
    goals,
    installments,
    notifications,
    ocr,
    presets,
    receivables,
    settings_page,
    subscriptions,
    sync,
    tags,
    transactions,
    wishlist,
)
from app.security import RedirectToLogin, require_user
from app.seed import ensure_seed
from app import webhook
from app.models import Base
from app.db import engine

logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
logger = logging.getLogger(__name__)

STATIC_DIR = Path(__file__).resolve().parent / "static"


def _run_migrations() -> None:
    """Jalankan migrasi Alembic; kalau gagal, pastikan tabel dasar tetap ada."""
    from app.schema_patch import ensure_columns

    if not settings.auto_migrate:
        logger.info("AUTO_MIGRATE=false, migrasi dilewati.")
        ensure_columns()
        return
    try:
        from alembic import command
        from alembic.config import Config

        alembic_config = Config(str(Path(__file__).resolve().parent.parent / "alembic.ini"))
        # Jangan biarkan Alembic menimpa konfigurasi logging aplikasi.
        alembic_config.attributes["configure_logger"] = False
        command.upgrade(alembic_config, "head")
        logger.info("Migrasi database selesai.")
    except Exception:
        # Jangan matikan aplikasi hanya karena migrasi. Tabel yang sudah ada
        # tetap bisa dipakai; create_all menambal tabel yang belum dibuat.
        logger.exception("Migrasi database gagal, fallback ke create_all")
        Base.metadata.create_all(engine)
    finally:
        # Pastikan kolom baru tetap ada walau migrasi dilewati/gagal.
        ensure_columns()




@asynccontextmanager
async def lifespan(_app: FastAPI):
    _run_migrations()

    # Isi kategori & dompet default saat pertama kali dijalankan.
    with SessionLocal() as db:
        ensure_seed(db)
        # Hitung ulang saldo dompet dari transaksi yang sudah ada, supaya
        # cache saldo tidak pernah basi setelah upgrade.
        from app.services import wallet

        wallet.sync_balances(db)

    bot_task = None
    if settings.telegram_bot_token:
        from app.bot import start_bot

        webhook_url = settings.telegram_webhook_url.strip()

        if webhook_url:
            # Mode webhook: Telegram mengirim update ke endpoint /webhook/telegram.
            try:
                ok = await webhook.setup_webhook(webhook_url)
                logger.info("Bot Telegram memakai webhook: %s (%s)", webhook_url, "ok" if ok else "gagal")
            except Exception:
                logger.exception("Gagal setup webhook Telegram")
        else:
            # Mode polling: pastikan webhook lama dihapus agar tidak konflik.
            try:
                await webhook.remove_webhook()
            except Exception:
                logger.warning("Gagal menghapus webhook lama, lanjut polling.", exc_info=True)

            async def _start_bot_wrapper():
                try:
                    await start_bot()
                except asyncio.CancelledError:
                    pass
                except Exception:
                    logger.exception("Bot Telegram berhenti tak terduga")

            bot_task = asyncio.create_task(_start_bot_wrapper())
            logger.info("Bot Telegram dijalankan (polling).")

    try:
        yield
    finally:
        if bot_task:
            bot_task.cancel()
            try:
                await bot_task
            except asyncio.CancelledError:
                pass


app = FastAPI(title=settings.app_name, lifespan=lifespan)
app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


@app.middleware("http")
async def _i18n_context_middleware(request: Request, call_next):
    path = request.url.path
    if path.startswith(("/static/", "/uploads/")):
        return await call_next(request)

    from app.services import settings_service

    cookie_lang = normalize_lang(request.cookies.get("catat_lang"))
    db_lang = None
    db_currency = "IDR"
    try:
        with SessionLocal() as db:
            db_lang, db_currency = settings_service.get_ui_preferences(db)
    except Exception:
        pass

    active_lang = cookie_lang or db_lang or detect_accept_language(request.headers.get("accept-language"))
    tok_lang = set_current_lang(active_lang)
    tok_curr = set_current_currency(db_currency)
    try:
        return await call_next(request)
    finally:
        reset_current_lang(tok_lang)
        reset_current_currency(tok_curr)


def _render_error_page() -> str:
    lang = "en" if tr("id", "en") == "en" else "id"
    title = tr("Terjadi Kesalahan", "Something Went Wrong")
    heading = tr("Terjadi kesalahan", "Something went wrong")
    body = tr(
        "Permintaan ini gagal diproses. Data kamu tetap aman. "
        "Coba muat ulang halaman atau kembali ke dashboard.",
        "This request could not be completed. Your data remains safe. "
        "Try refreshing the page or return to the dashboard.",
    )
    back_label = tr("Kembali ke Dashboard", "Back to Dashboard")
    return f"""<!DOCTYPE html>
<html lang="{lang}">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{title}</title>
<style>
  body {{ font-family: "Inter", system-ui, sans-serif; background:#f5f2eb; color:#1c241e;
         display:flex; align-items:center; justify-content:center; height:100vh; margin:0; padding:16px; }}
  .card {{ background:#fdfbf7; border:1px solid #e2ddd2; padding:36px 32px; border-radius:16px; max-width:460px; text-align:center; }}
  .err-icon {{ width:44px; height:44px; margin:0 auto 14px; border-radius:12px; background:#f9eae6; color:#c84b31;
              display:flex; align-items:center; justify-content:center; border:1px solid #e2ddd2; }}
  h1 {{ font-size:20px; margin:0 0 10px; }}
  p {{ color:#5c665e; line-height:1.6; margin:0 0 22px; }}
  a {{ color:#1b4d3e; text-decoration:none; font-weight:600; display:inline-flex; align-items:center; gap:6px; }}
</style>
</head>
<body>
  <div class="card">
    <div class="err-icon" aria-hidden="true">
      <svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
        <path d="M10.29 3.86L1.82 18a2 2 0 0 0 1.71 3h16.94a2 2 0 0 0 1.71-3L13.71 3.86a2 2 0 0 0-3.42 0z"/>
        <line x1="12" y1="9" x2="12" y2="13"/>
        <line x1="12" y1="17" x2="12.01" y2="17"/>
      </svg>
    </div>
    <h1>{heading}</h1>
    <p>{body}</p>
    <a href="/">&larr; {back_label}</a>
  </div>
</body>
</html>"""


@app.exception_handler(Exception)
async def _unhandled_exception(request: Request, exc: Exception):
    """Tampilkan halaman error yang ramah, bukan traceback mentah."""
    logger.exception("Unhandled error pada %s %s", request.method, request.url.path)

    wants_json = (
        request.url.path.startswith(("/webhook", "/api", "/v1", "/health"))
        or "application/json" in request.headers.get("accept", "")
    )
    if wants_json:
        return JSONResponse({"error": "internal_server_error"}, status_code=500)

    return HTMLResponse(_render_error_page(), status_code=500)


@app.exception_handler(RedirectToLogin)
async def _redirect_to_login(request: Request, _exc: RedirectToLogin):
    # Check if database has any users
    with SessionLocal() as db:
        from sqlalchemy import select
        from app.models import User
        has_users = db.scalar(select(User.id).limit(1)) is not None
    
    # If no users exist and not already on register page, redirect to register
    if not has_users and not request.url.path.startswith("/register"):
        return RedirectResponse("/register", status_code=303)
    
    return RedirectResponse("/login", status_code=303)


@app.get("/health")
def health():
    return {"status": "ok"}


@app.get("/v1/models")
def openai_models():
    """Dummy endpoint buat menghindari 404 dari client yang auto-discover."""
    return {"object": "list", "data": []}


@app.get("/uploads/{filename}")
def uploaded_file(filename: str, _user=Depends(require_user)):
    """Foto struk hanya bisa dibuka oleh pengguna yang sudah login."""
    safe_name = Path(filename).name
    path = Path(settings.upload_dir) / safe_name
    if not path.is_file():
        raise HTTPException(status_code=404, detail="File tidak ditemukan")
    return FileResponse(path)


app.include_router(auth.router)
app.include_router(dashboard.router)
app.include_router(transactions.router)
app.include_router(accounts.router)
app.include_router(categories.router)
app.include_router(budgets.router)
app.include_router(goals.router)
app.include_router(receivables.router)
app.include_router(presets.router)
app.include_router(installments.router)
app.include_router(subscriptions.router)
app.include_router(wishlist.router)
app.include_router(tags.router)
app.include_router(notifications.router)
app.include_router(ai_chat.router)
app.include_router(export.router)
app.include_router(ocr.router)
app.include_router(settings_page.router)
app.include_router(api.router)
app.include_router(sync.router)
app.include_router(webhook.router)
