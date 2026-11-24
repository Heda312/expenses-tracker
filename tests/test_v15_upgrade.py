"""Tes regresi untuk Catat v1.5.0 (sync chats, source ai, goals B.0, alerts, AI proxy, audit CSS)."""

from __future__ import annotations

import re
import sys
import uuid
from datetime import datetime, timedelta
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import select, text  # noqa: E402

from app.db import SessionLocal  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Account, Budget, Category, ChatMessage, Goal, GoalDeposit, Transaction, utcnow  # noqa: E402
from app.services import dashboard, goals as goals_service  # noqa: E402
from app.services.dates import TZ, current_period, shift_period, to_utc, today_local  # noqa: E402
from app.services.periods import resolve_period  # noqa: E402

PASSWORD = "passwordpanjang123"
APP_DIR = Path(__file__).resolve().parent.parent / "app"


@pytest.fixture()
def client():
    test_client = TestClient(app, raise_server_exceptions=False)
    test_client.post(
        "/register",
        data={"username": "tester", "password": PASSWORD, "confirm_password": PASSWORD},
        follow_redirects=False,
    )
    resp = test_client.post(
        "/login",
        data={"username": "tester", "password": PASSWORD},
        follow_redirects=False,
    )
    assert resp.status_code == 303
    return test_client


# ---------------------------------------------------------------------------
# 1. Kontrak Sync v1.0.12 / v1.0.13 (chats + TxChange.source + extra=ignore)
# ---------------------------------------------------------------------------


def test_sync_pull_always_includes_chats_key_when_empty(client):
    resp = client.get("/api/v1/sync?since=")
    assert resp.status_code == 200
    data = resp.json()
    assert "chats" in data
    assert data["chats"] == []


def test_sync_push_chats_upsert_idempotent_and_soft_delete(client):
    cid = str(uuid.uuid4())
    sid = str(uuid.uuid4())
    payload = {
        "accounts": [],
        "categories": [],
        "transactions": [],
        "budgets": [],
        "unknown_future_bucket": [{"foo": "bar"}],
        "chats": [
            {
                "local_id": cid,
                "session_id": sid,
                "role": "assistant",
                "content": "Ringkasan pengeluaran bulan ini aman.",
                "created_at": "2026-11-24T02:00:00Z",
                "updated_at": "2026-11-24T02:00:00Z",
                "deleted": False,
                "unknown_field": 123,
            }
        ],
    }

    r1 = client.post("/api/v1/sync", json=payload)
    assert r1.status_code == 200
    d1 = r1.json()
    assert len(d1["chats"]) == 1
    assert d1["chats"][0]["local_id"] == cid
    assert isinstance(d1["chats"][0]["server_id"], int)

    # Idempoten saat push ulang local_id sama
    r2 = client.post("/api/v1/sync", json=payload)
    assert r2.status_code == 200
    with SessionLocal() as db:
        rows = db.scalars(select(ChatMessage).where(ChatMessage.client_id == cid)).all()
        assert len(rows) == 1
        assert rows[0].role == "assistant"

    # Soft delete
    payload["chats"][0]["deleted"] = True
    r3 = client.post("/api/v1/sync", json=payload)
    assert r3.status_code == 200

    pull = client.get("/api/v1/sync?since=").json()
    matched = [c for c in pull["chats"] if c["local_id"] == cid]
    assert len(matched) == 1
    assert matched[0]["deleted"] is True


def test_sync_push_accepts_legacy_payload_without_chats_and_respects_source(client):
    tx_ai_id = str(uuid.uuid4())
    tx_weird_id = str(uuid.uuid4())
    payload = {
        "accounts": [],
        "categories": [],
        "budgets": [],
        "transactions": [
            {
                "local_id": tx_ai_id,
                "kind": "expense",
                "amount": 22000,
                "merchant": "Kopi AI",
                "occurred_at": "2026-11-24T05:00:00Z",
                "status": "confirmed",
                "source": "ai",
                "updated_at": "2026-11-24T05:00:00Z",
                "deleted": False,
            },
            {
                "local_id": tx_weird_id,
                "kind": "expense",
                "amount": 15000,
                "merchant": "Bakso",
                "occurred_at": "2026-11-24T06:00:00Z",
                "status": "confirmed",
                "source": "unknown_client",
                "updated_at": "2026-11-24T06:00:00Z",
                "deleted": False,
            },
        ],
    }
    resp = client.post("/api/v1/sync", json=payload)
    assert resp.status_code == 200

    pull = client.get("/api/v1/sync?since=").json()
    by_id = {t["local_id"]: t for t in pull["transactions"]}
    assert by_id[tx_ai_id]["source"] == "ai"
    assert by_id[tx_weird_id]["source"] == "app"


def test_chat_sync_hooks_and_hard_delete_tombstone(client):
    sid = str(uuid.uuid4())
    cid = str(uuid.uuid4())
    with SessionLocal() as db:
        msg = ChatMessage(client_id=cid, session_id=sid, role="user", content="Halo")
        db.add(msg)
        db.commit()
        assert msg.updated_at is not None

    pull1 = client.get("/api/v1/sync?since=").json()
    assert any(c["local_id"] == cid and c["deleted"] is False for c in pull1["chats"])

    with SessionLocal() as db:
        row = db.scalar(select(ChatMessage).where(ChatMessage.client_id == cid))
        db.delete(row)
        db.commit()
        tomb = db.execute(
            text("SELECT entity, client_id FROM sync_tombstones WHERE client_id = :cid"),
            {"cid": cid},
        ).first()
        assert tomb is not None
        assert tomb[0] == "chats"


# ---------------------------------------------------------------------------
# 2. Target Tabungan (/goals) & Spec B.0
# ---------------------------------------------------------------------------


def test_goals_spec_b0_wallet_progress_and_delete(client):
    res = client.post(
        "/goals/create",
        data={
            "name": "Dana Darurat",
            "target_amount": "1.000.000",
            "initial_amount": "200.000",
            "deadline": "2027-01-01",
            "color": "#4f8a6b",
        },
        follow_redirects=False,
    )
    assert res.status_code == 303

    with SessionLocal() as db:
        items = goals_service.goal_progress_list(db)
        assert len(items) == 1
        g = items[0]
        assert g["saved"] == 200_000
        assert g["pct"] == 20
        assert g["wallet_id"] is not None
        assert g["account_local_id"] is not None
        goal_id = g["id"]
        wallet_id = g["wallet_id"]

    # Pengeluaran dari dompet target menurunkan progres (Spec B.0)
    with SessionLocal() as db:
        db.add(
            Transaction(
                kind="expense",
                amount=50_000,
                account_id=wallet_id,
                merchant="Darurat kecil",
                occurred_at=utcnow(),
                status="confirmed",
            )
        )
        db.commit()
        items = goals_service.goal_progress_list(db)
        assert items[0]["saved"] == 150_000
        assert items[0]["pct"] == 15

    # Setor tambahan lewat web form
    res_dep = client.post(
        f"/goals/{goal_id}/deposit",
        data={"amount": "100.000", "note": "Bonus"},
        follow_redirects=False,
    )
    assert res_dep.status_code == 303
    with SessionLocal() as db:
        items = goals_service.goal_progress_list(db)
        assert items[0]["saved"] == 250_000

    # Hapus goal -> soft delete goal + hapus dompet target
    res_del = client.post(f"/goals/{goal_id}/delete", follow_redirects=False)
    assert res_del.status_code == 303
    with SessionLocal() as db:
        assert goals_service.goal_progress_list(db) == []
        assert db.get(Account, wallet_id) is None


def test_web_pages_render_with_seeded_data(client):
    with SessionLocal() as db:
        goals_service.create_goal_with_wallet(db, name="Liburan", target_amount=2_000_000, initial_amount=500_000)
        msg = ChatMessage(session_id=str(uuid.uuid4()), role="assistant", content="| A | B |\n|---|---|\n| 1 | 2 |")
        db.add(msg)
        db.commit()

    for path in ("/", "/transactions", "/accounts", "/goals", "/budgets", "/categories", "/chats", "/settings"):
        r = client.get(path)
        assert r.status_code == 200, f"{path} failed: {r.status_code}"


# ---------------------------------------------------------------------------
# 3. Web Chat API, Proposal Actions (source=ai), & AI Proxy Security
# ---------------------------------------------------------------------------


def test_web_chat_apply_actions_and_proxy_security(client):
    with SessionLocal() as db:
        acc = Account(name="Cash", kind="cash", opening_balance=500_000)
        cat = Category(name="Makanan", kind="expense", color="#3e7a4e")
        db.add_all([acc, cat])
        db.flush()
        goals_service.create_goal_with_wallet(db, name="Laptop Baru", target_amount=5_000_000)

    ctx_resp = client.get("/api/web-chat/context")
    assert ctx_resp.status_code == 200
    assert "KONDISI SEKARANG:" in ctx_resp.json()["snapshot_text"]

    # Apply all 4 action types
    act_resp = client.post(
        "/api/web-chat/apply-actions",
        json={
            "actions": [
                {
                    "type": "transaction",
                    "kind": "expense",
                    "amount": 25000,
                    "account": "Cash",
                    "category": "Makanan",
                    "merchant": "Warkop",
                    "note": "ngopi",
                    "date": today_local().isoformat(),
                },
                {
                    "type": "budget",
                    "category": "Makanan",
                    "amount": 1500000,
                    "period": current_period(),
                },
                {
                    "type": "goal_deposit",
                    "goal": "Laptop Baru",
                    "amount": 300000,
                    "note": "nabung",
                },
            ]
        },
    )
    assert act_resp.status_code == 200
    body = act_resp.json()
    assert len(body["applied"]) == 3
    assert body["errors"] == []

    tx_id = body["applied"][0]["id"]
    edit_resp = client.post(
        "/api/web-chat/apply-actions",
        json={
            "actions": [
                {"type": "edit_transaction", "targetId": str(tx_id), "amount": 30000}
            ]
        },
    )
    assert edit_resp.status_code == 200
    assert len(edit_resp.json()["applied"]) == 1

    with SessionLocal() as db:
        tx = db.get(Transaction, tx_id)
        assert tx is not None
        assert tx.amount == 30000
        assert tx.source == "ai"

    # Proxy validasi URL
    bad_proxy = client.post(
        "/api/ai-proxy/models",
        json={"base_url": "file:///etc/passwd", "api_key": "x"},
    )
    assert bad_proxy.status_code == 400

    # Unauthenticated request ditolak 401
    anon = TestClient(app, raise_server_exceptions=False)
    assert anon.post("/api/ai-proxy/models", json={"base_url": "http://localhost:11434/v1"}).status_code == 401
    assert anon.post("/api/ai-proxy/chat", json={"base_url": "http://localhost:11434/v1"}).status_code == 401


# ---------------------------------------------------------------------------
# 4. Dashboard Chart Modes & Exact 6-Rule Alerts Panel
# ---------------------------------------------------------------------------


def test_dashboard_chart_modes_and_exact_6_alerts():
    now = to_utc(datetime.combine(today_local(), datetime.min.time(), tzinfo=TZ) + timedelta(hours=10))
    ref = current_period()
    prev = shift_period(ref, -1)
    prev_dt = to_utc(datetime.strptime(prev + "-10 10:00", "%Y-%m-%d %H:%M").replace(tzinfo=TZ))

    with SessionLocal() as db:
        # Healthy fallback when empty
        empty_dash = dashboard.build_dashboard(db, resolve_period("month", ref))
        assert empty_dash["alerts"][0]["tone"] == "healthy"
        assert empty_dash["alerts"][0]["title"] == "Keuangan terkendali"
        assert len(empty_dash["chart_modes"]["daily"]["points"]) == 14
        assert len(empty_dash["chart_modes"]["six_months"]["points"]) == 6

        acc = Account(name="BCA", kind="bank", opening_balance=10_000_000)
        cat_over = Category(name="Belanja", kind="expense")
        cat_near = Category(name="Transport", kind="expense")
        cat_coffee = Category(name="Kopi", kind="expense")
        db.add_all([acc, cat_over, cat_near, cat_coffee])
        db.flush()

        db.add(Budget(category_id=cat_over.id, period=ref, amount=100_000))
        db.add(Budget(category_id=cat_near.id, period=ref, amount=100_000))

        # Baseline bulan lalu kecil (50rb) agar lonjakan bulan ini >= 20%
        db.add(Transaction(kind="expense", amount=50_000, account_id=acc.id, category_id=cat_near.id, occurred_at=prev_dt, status="confirmed"))
        # Budget over (150rb / 100rb) + puncak harian (>= 100rb & >= 2.5x avg)
        db.add(Transaction(kind="expense", amount=150_000, account_id=acc.id, category_id=cat_over.id, merchant="Mall", occurred_at=now, status="confirmed"))
        # Budget near (85rb / 100rb = 85%)
        db.add(Transaction(kind="expense", amount=85_000, account_id=acc.id, category_id=cat_near.id, merchant="Grab", occurred_at=now, status="confirmed"))
        # Bocor halus (4x merchant sama, total 120rb >= 100rb)
        for _ in range(4):
            db.add(
                Transaction(
                    kind="expense",
                    amount=30_000,
                    account_id=acc.id,
                    category_id=cat_coffee.id,
                    merchant="Kopi Susu",
                    occurred_at=now - timedelta(days=1),
                    status="confirmed",
                )
            )
        db.commit()

        dash = dashboard.build_dashboard(db, resolve_period("month", ref))
        titles = [a["title"] for a in dash["alerts"]]
        assert any("terlampaui" in t for t in titles)
        assert any("hampir habis" in t for t in titles)
        assert any("Lonjakan belanja" in t for t in titles)
        assert any("Puncak harian" in t for t in titles)
        assert any("Bocor halus: Kopi Susu" in t for t in titles)


# ---------------------------------------------------------------------------
# 5. Audit CSS Solid, Fonts, Zero "Hermes" di UI, & Public Repo Hygiene
# ---------------------------------------------------------------------------


def test_design_audit_css_fonts_templates_and_no_private_ips():
    css = (APP_DIR / "static" / "app.css").read_text(encoding="utf-8")
    assert "backdrop-filter" not in css.lower()
    assert "radial-gradient(" not in css.lower()
    assert "linear-gradient(" not in css.lower()
    assert not re.search(r"#(?:ffffff|fff|000000|000)\b", css, re.IGNORECASE)

    fonts_dir = APP_DIR / "static" / "fonts"
    for fname in (
        "inter_regular.ttf",
        "inter_medium.ttf",
        "inter_semibold.ttf",
        "inter_bold.ttf",
        "jetbrains_mono_medium.ttf",
        "jetbrains_mono_semibold.ttf",
        "jetbrains_mono_bold.ttf",
    ):
        fpath = fonts_dir / fname
        assert fpath.is_file(), f"Missing font {fname}"
        assert fpath.stat().st_size > 20_000, f"Font file too small: {fname}"

    for tpl in (APP_DIR / "templates").glob("*.html"):
        html = tpl.read_text(encoding="utf-8")
        assert "hermes" not in html.lower(), f"Forbidden mention in {tpl.name}"
        assert "backdrop-filter" not in html.lower(), f"Forbidden blur in {tpl.name}"

    root_dir = APP_DIR.parent
    banned_ips = ("100.68." + "170.16", "192.168." + "1.6")
    for folder in ("app", "alembic", "scripts", "tests"):
        for fpath in (root_dir / folder).rglob("*"):
            if fpath.is_file() and fpath.suffix in {".py", ".html", ".css", ".js"}:
                content = fpath.read_text(encoding="utf-8", errors="ignore")
                for ip in banned_ips:
                    assert ip not in content, f"Private IP found in {fpath}"
