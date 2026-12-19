"""Automated tests for B2B Deal Radar Telegram Bot, Stars billing, dedup, and Mini App API."""
from __future__ import annotations

import hashlib
import hmac
import json
import time
from typing import Any
from urllib.parse import urlencode

import pytest
from fastapi.testclient import TestClient

from src.app import create_app
from src.bot_logic import TelegramApiClient, verify_webapp_init_data
from src.config import Settings
from src.radar_engine import ApifyRadarClient, build_actor_input, normalize_actor_item
from src.store import RadarStore


BOT_TOKEN = "123456:TEST_BOT_TOKEN_SECRET"


def make_init_data(user_id: int, bot_token: str = BOT_TOKEN, auth_date: int | None = None) -> str:
    payload = {
        "auth_date": str(auth_date or int(time.time())),
        "query_id": "AAHdF6IQAAAAAN0XohDhrOrc",
        "user": json.dumps({"id": user_id, "first_name": "Alex", "username": "alex_sales"}),
    }
    data_check = "\n".join(f"{k}={v}" for k, v in sorted(payload.items()))
    secret = hmac.new(b"WebAppData", bot_token.encode(), hashlib.sha256).digest()
    sig = hmac.new(secret, data_check.encode(), hashlib.sha256).hexdigest()
    payload["hash"] = sig
    return urlencode(payload)


class FakeRadar(ApifyRadarClient):
    def __init__(self) -> None:
        super().__init__("fake-token")
        self.calls: list[tuple[str, str]] = []

    async def run_radar(self, radar_type: str, query: str, *, limit: int = 5, params=None) -> list[dict[str, Any]]:
        self.calls.append((radar_type, query))
        if radar_type == "healthcare":
            return [
                normalize_actor_item(
                    "healthcare",
                    {
                        "npi": "1538162995",
                        "display_name": "NAINESH GANDHI, MD",
                        "medicare_facility_name": "SOUTHERN CALIFORNIA PERMANENTE MEDICAL GROUP",
                        "group_practice_size": 11353,
                        "lead_priority_score": 90,
                        "city": "ANAHEIM",
                        "state": "CA",
                        "phone": "833-574-2273",
                        "sales_signals": ["large_group_practice", "telehealth_ready"],
                    },
                )
            ]
        return [
            normalize_actor_item(
                "govcon",
                {
                    "notice_id": "SAM-9991",
                    "title": "Zero Trust Cybersecurity Modernization RFP",
                    "agency": "DEPT OF HOMELAND SECURITY",
                    "response_deadline": "2027-01-15",
                    "source": "sam_gov",
                    "url": "https://sam.gov/opp/SAM-9991/view",
                },
            ),
            normalize_actor_item(
                "govcon",
                {
                    "notice_id": "SAM-9992",
                    "title": "Cloud SOC Threat Intelligence Contract",
                    "agency": "DEPT OF DEFENSE",
                    "response_deadline": "2027-01-20",
                    "source": "sam_gov",
                    "url": "https://sam.gov/opp/SAM-9992/view",
                },
            ),
        ]


class FakeTelegram(TelegramApiClient):
    def __init__(self) -> None:
        super().__init__(BOT_TOKEN)
        self.sent: list[tuple[str, dict[str, Any]]] = []

    async def call(self, method: str, payload: dict[str, Any]) -> dict[str, Any]:
        self.sent.append((method, payload))
        if method == "createInvoiceLink":
            return {"ok": True, "result": "https://t.me/$mock_stars_invoice"}
        return {"ok": True, "result": {"message_id": len(self.sent)}}


def build_test_env(tmp_path):
    cfg = Settings(
        telegram_bot_token=BOT_TOKEN,
        apify_token="fake-apify",
        db_path=str(tmp_path / "radar.db"),
        webapp_url="https://radar.example.com",
        cron_secret="cron-secret-123",
        pro_stars_price=450,
        pro_days=30,
        free_daily_scans=2,
        pro_daily_scans=50,
        free_max_watches=1,
        pro_max_watches=10,
        admin_user_ids=(),
    )
    store = RadarStore(cfg.db_path)
    radar = FakeRadar()
    tg = FakeTelegram()
    app = create_app(cfg, store, radar, tg)
    return TestClient(app), store, radar, tg


def test_actor_input_and_hmac_verification():
    hc = build_actor_input("healthcare", "CARDIO CA", limit=5)
    assert hc["searchMode"] == "medicare_groups"
    assert hc["specialty"] == "CARDIO"
    assert hc["state"] == "CA"

    init_data = make_init_data(777001)
    ident = verify_webapp_init_data(init_data, BOT_TOKEN)
    assert ident["user_id"] == "777001"
    with pytest.raises(ValueError):
        verify_webapp_init_data(init_data + "tampered", BOT_TOKEN)


def test_telegram_stars_upgrade_and_quota_unlock(tmp_path):
    client, store, radar, tg = build_test_env(tmp_path)

    # Free user adds 1 watch (allowed), 2nd watch blocked
    r1 = client.post("/webhook/telegram", json={"message": {"chat": {"id": 1001}, "from": {"id": 1001, "username": "u1"}, "text": "/watch govcon cybersecurity"}})
    assert r1.status_code == 200
    assert len(store.list_watches("1001")) == 1

    r2 = client.post("/webhook/telegram", json={"message": {"chat": {"id": 1001}, "from": {"id": 1001}, "text": "/watch startups AI"}})
    assert r2.status_code == 200
    assert len(store.list_watches("1001")) == 1  # Blocked by free tier limit

    # Pre-checkout query for Telegram Stars
    pq = client.post("/webhook/telegram", json={"pre_checkout_query": {"id": "pq-1", "currency": "XTR", "invoice_payload": "pro:1001:30"}})
    assert pq.json()["ok"] is True

    # Successful Stars payment unlocks Pro
    pay = client.post(
        "/webhook/telegram",
        json={
            "message": {
                "chat": {"id": 1001},
                "from": {"id": 1001},
                "successful_payment": {
                    "currency": "XTR",
                    "total_amount": 450,
                    "invoice_payload": "pro:1001:30",
                    "telegram_payment_charge_id": "xtr_charge_001",
                },
            }
        },
    )
    assert pay.status_code == 200
    assert store.get_user("1001")["is_pro"] is True

    # Now 2nd watch succeeds!
    r3 = client.post("/webhook/telegram", json={"message": {"chat": {"id": 1001}, "from": {"id": 1001}, "text": "/watch healthcare CARDIO CA"}})
    assert r3.status_code == 200
    assert len(store.list_watches("1001")) == 2


def test_proactive_digest_deduplicates_alerts(tmp_path):
    client, store, radar, tg = build_test_env(tmp_path)
    store.add_watch("2002", "govcon", "cybersecurity", max_watches=1)

    # First digest sends unseen alerts
    d1 = client.post("/api/cron/digest", headers={"X-Cron-Secret": "cron-secret-123"})
    assert d1.status_code == 200
    assert d1.json()["messages_sent"] == 1
    assert d1.json()["new_items"] == 2

    # Second digest sends 0 messages (anti-spam deduplication!)
    d2 = client.post("/api/cron/digest", headers={"X-Cron-Secret": "cron-secret-123"})
    assert d2.status_code == 200
    assert d2.json()["messages_sent"] == 0
    assert d2.json()["new_items"] == 0


def test_mini_app_api_auth_scan_and_invoice(tmp_path):
    client, store, radar, tg = build_test_env(tmp_path)
    hdrs = {"X-Telegram-Init-Data": make_init_data(3003)}

    me = client.get("/api/me", headers=hdrs)
    assert me.status_code == 200
    assert me.json()["user"]["tier"] == "free"

    scan = client.post("/api/scan", headers=hdrs, json={"radar_type": "healthcare", "query": "CARDIO CA"})
    assert scan.status_code == 200
    items = scan.json()["items"]
    assert len(items) == 1
    assert "PERMANENTE" in items[0]["subtitle"]
    assert items[0]["url"] == ""  # Direct source link gated for Free tier

    inv = client.post("/api/invoice-link", headers=hdrs)
    assert inv.status_code == 200
    assert inv.json()["invoice_link"].startswith("https://t.me/")
