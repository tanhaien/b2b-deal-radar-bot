"""Telegram Bot command handling, Telegram Stars (XTR) billing, and proactive digest push."""
from __future__ import annotations

import hashlib
import hmac
import html
import json
import time
from typing import Any
from urllib.parse import parse_qsl

import httpx

from src.config import ACTORS, Settings
from src.radar_engine import ApifyRadarClient, format_telegram_cards
from src.store import RadarStore

VALID_WATCH_RADARS = ("startups", "govcon", "healthcare")


def verify_webapp_init_data(init_data: str, bot_token: str, *, max_age_s: int = 86400) -> dict[str, Any]:
    """Verify Telegram Mini App initData HMAC-SHA256 signature."""
    if not init_data or not bot_token:
        raise ValueError("Missing initData or bot token")
    pairs = dict(parse_qsl(init_data, keep_blank_values=True))
    received_hash = pairs.pop("hash", "")
    if not received_hash:
        raise ValueError("Missing hash in initData")
    auth_date = int(pairs.get("auth_date", "0") or "0")
    now = int(time.time())
    if auth_date <= 0 or (now - auth_date) > max_age_s or (auth_date - now) > 300:
        raise ValueError("Expired initData")
    data_check_string = "\n".join(f"{k}={v}" for k, v in sorted(pairs.items()))
    secret_key = hmac.new(b"WebAppData", bot_token.encode("utf-8"), hashlib.sha256).digest()
    expected_hash = hmac.new(secret_key, data_check_string.encode("utf-8"), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected_hash, received_hash):
        raise ValueError("Invalid initData signature")
    user_obj = json.loads(pairs.get("user", "{}") or "{}")
    if not user_obj.get("id"):
        raise ValueError("Missing Telegram user id")
    return {
        "user_id": str(user_obj["id"]),
        "username": str(user_obj.get("username") or ""),
        "first_name": str(user_obj.get("first_name") or ""),
    }


class TelegramApiClient:
    def __init__(self, bot_token: str) -> None:
        self.bot_token = bot_token.strip()

    async def call(self, method: str, payload: dict[str, Any]) -> dict[str, Any]:
        if not self.bot_token:
            return {"ok": False, "error": "Missing TELEGRAM_BOT_TOKEN"}
        url = f"https://api.telegram.org/bot{self.bot_token}/{method}"
        async with httpx.AsyncClient(timeout=20.0) as client:
            resp = await client.post(url, json=payload)
            return resp.json()

    async def send_message(self, chat_id: str | int, text: str, reply_markup: dict[str, Any] | None = None) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "chat_id": chat_id,
            "text": text,
            "parse_mode": "HTML",
            "disable_web_page_preview": True,
        }
        if reply_markup:
            payload["reply_markup"] = reply_markup
        return await self.call("sendMessage", payload)

    async def send_stars_invoice(self, chat_id: str | int, user_id: str, stars_price: int, days: int) -> dict[str, Any]:
        payload = {
            "chat_id": chat_id,
            "title": f"B2B Deal Radar Pro ({days} Days)",
            "description": "Unlock 10 proactive daily alerts, 50 live scans/day, direct official URLs & full CMS Medicare / SEC / SAM.gov data.",
            "payload": f"pro:{user_id}:{days}",
            "provider_token": "",  # Required empty string for Telegram Stars (XTR)
            "currency": "XTR",
            "prices": [{"label": f"Pro Pass ({days} days)", "amount": int(stars_price)}],
        }
        return await self.call("sendInvoice", payload)

    async def create_stars_invoice_link(self, user_id: str, stars_price: int, days: int) -> str:
        res = await self.call(
            "createInvoiceLink",
            {
                "title": f"B2B Deal Radar Pro ({days} Days)",
                "description": "10 proactive daily alerts, 50 live scans/day, official URLs & full dataset access.",
                "payload": f"pro:{user_id}:{days}",
                "provider_token": "",
                "currency": "XTR",
                "prices": [{"label": f"Pro Pass ({days} days)", "amount": int(stars_price)}],
            },
        )
        if not res.get("ok"):
            raise RuntimeError(res.get("description") or "Failed to create Telegram Stars invoice link")
        return str(res["result"])


class DealRadarBotService:
    def __init__(
        self,
        settings: Settings,
        store: RadarStore,
        radar: ApifyRadarClient,
        tg: TelegramApiClient,
    ) -> None:
        self.settings = settings
        self.store = store
        self.radar = radar
        self.tg = tg

    def _main_keyboard(self) -> dict[str, Any] | None:
        if not self.settings.webapp_url:
            return None
        return {
            "inline_keyboard": [
                [{"text": "🚀 Open Deal Radar Mini App", "web_app": {"url": self.settings.webapp_url}}],
            ]
        }

    async def handle_update(self, update: dict[str, Any]) -> dict[str, Any]:
        # 1. Telegram Stars Pre-Checkout verification
        if "pre_checkout_query" in update:
            pq = update["pre_checkout_query"]
            ok = str(pq.get("currency") or "") == "XTR" and str(pq.get("invoice_payload") or "").startswith("pro:")
            await self.tg.call(
                "answerPreCheckoutQuery",
                {
                    "pre_checkout_query_id": pq["id"],
                    "ok": ok,
                    **({} if ok else {"error_message": "Invalid invoice payload"}),
                },
            )
            return {"handled": "pre_checkout_query", "ok": ok}

        msg = update.get("message")
        if not isinstance(msg, dict):
            return {"handled": "ignored"}

        chat_id = str(msg.get("chat", {}).get("id") or "")
        from_user = msg.get("from") or {}
        user_id = str(from_user.get("id") or chat_id)
        username = str(from_user.get("username") or "")
        first_name = str(from_user.get("first_name") or "")
        self.store.upsert_user(user_id, username=username, first_name=first_name)

        # 2. Successful Telegram Stars Payment
        if "successful_payment" in msg:
            sp = msg["successful_payment"]
            charge_id = str(sp.get("telegram_payment_charge_id") or f"xtr-{int(time.time())}")
            amount = int(sp.get("total_amount") or self.settings.pro_stars_price)
            user = self.store.grant_pro(
                user_id,
                self.settings.pro_days,
                provider="telegram_stars",
                currency=str(sp.get("currency") or "XTR"),
                amount=amount,
                charge_id=charge_id,
                payload=str(sp.get("invoice_payload") or ""),
            )
            await self.tg.send_message(
                chat_id,
                f"🎉 <b>Pro Unlocked!</b>\nYour B2B Deal Radar Pro pass is active until <code>{html.escape(user['pro_until'][:10])}</code>.\n\n"
                f"• Up to <b>{self.settings.pro_max_watches}</b> daily proactive alert rules\n"
                f"• Up to <b>{self.settings.pro_daily_scans}</b> live scans/day + official links\n"
                "Try <code>/watch govcon cybersecurity</code> or <code>/healthcare CARDIO CA</code> now!",
                reply_markup=self._main_keyboard(),
            )
            return {"handled": "successful_payment", "user_id": user_id}

        text = str(msg.get("text") or "").strip()
        if not text:
            return {"handled": "empty_text"}

        parts = text.split(maxsplit=1)
        cmd = parts[0].split("@")[0].lower()
        arg = parts[1].strip() if len(parts) > 1 else ""
        user = self.store.get_user(user_id, admin_ids=self.settings.admin_user_ids)

        if cmd in ("/start", "/help"):
            welcome = (
                "<b>📡 B2B Deal & Trigger Radar</b>\n"
                "Stop checking government portals & SEC filings manually. Tell me your niche once — I ping you when fresh deals hit.\n\n"
                "<b>Instant Live Scans:</b>\n"
                "• <code>/startups AI</code> — Fresh SEC Form D funded startups\n"
                "• <code>/govcon cybersecurity</code> — Active US SAM.gov federal bids\n"
                "• <code>/healthcare CARDIO CA</code> — US Medicare medical groups (size + priority score)\n"
                "• <code>/audit stripe.com</code> — Cold-email DMARC/SPF + tech stack\n"
                "• <code>/kyb IE6388047V</code> — EU VAT / Global LEI check\n\n"
                "<b>Proactive Daily Alerts (Zero Noise):</b>\n"
                "• <code>/watch govcon AI</code> — Save a daily deal alert\n"
                "• <code>/watches</code> — Manage saved alerts\n"
                "• <code>/upgrade</code> — Unlock Pro with Telegram Stars ⭐"
            )
            await self.tg.send_message(chat_id, welcome, reply_markup=self._main_keyboard())
            return {"handled": cmd}

        if cmd == "/status":
            watches = self.store.list_watches(user_id)
            used = self.store.get_scans_used_today(user_id)
            scan_lim = self.settings.pro_daily_scans if user["is_pro"] else self.settings.free_daily_scans
            w_lim = self.settings.pro_max_watches if user["is_pro"] else self.settings.free_max_watches
            await self.tg.send_message(
                chat_id,
                f"<b>Account Status</b>\n"
                f"• Tier: <b>{'PRO ⭐' if user['is_pro'] else 'FREE'}</b>"
                + (f" (until <code>{user['pro_until'][:10]}</code>)" if user["pro_until"] else "")
                + f"\n• Live scans today: <b>{used}/{scan_lim}</b>\n"
                f"• Active daily watches: <b>{len(watches)}/{w_lim}</b>",
                reply_markup=self._main_keyboard(),
            )
            return {"handled": "/status"}

        if cmd == "/upgrade":
            await self.tg.send_stars_invoice(
                chat_id, user_id, self.settings.pro_stars_price, self.settings.pro_days
            )
            return {"handled": "/upgrade"}

        if cmd == "/watches":
            watches = self.store.list_watches(user_id)
            if not watches:
                await self.tg.send_message(
                    chat_id,
                    "No active daily watches yet.\nAdd one with: <code>/watch govcon cybersecurity</code>",
                )
            else:
                rows = [
                    f"#{w['id']} · <b>{html.escape(w['radar_type'])}</b> → <code>{html.escape(w['query'])}</code>"
                    for w in watches
                ]
                await self.tg.send_message(
                    chat_id,
                    "<b>Your Proactive Daily Watches</b>\n" + "\n".join(rows) + "\n\nDelete with <code>/unwatch ID</code>",
                )
            return {"handled": "/watches"}

        if cmd == "/unwatch":
            if not arg.isdigit():
                await self.tg.send_message(chat_id, "Usage: <code>/unwatch 1</code>")
                return {"handled": "/unwatch_invalid"}
            deleted = self.store.delete_watch(user_id, int(arg))
            await self.tg.send_message(chat_id, "✅ Watch removed." if deleted else "Watch ID not found.")
            return {"handled": "/unwatch", "deleted": deleted}

        if cmd == "/watch":
            w_parts = arg.split(maxsplit=1)
            if len(w_parts) < 2 or w_parts[0].lower() not in VALID_WATCH_RADARS:
                await self.tg.send_message(
                    chat_id,
                    "Usage: <code>/watch &lt;startups|govcon|healthcare&gt; &lt;keyword&gt;</code>\n"
                    "Example: <code>/watch govcon cybersecurity</code>",
                )
                return {"handled": "/watch_invalid"}
            r_type, r_query = w_parts[0].lower(), w_parts[1].strip()
            max_w = self.settings.pro_max_watches if user["is_pro"] else self.settings.free_max_watches
            try:
                created = self.store.add_watch(user_id, r_type, r_query, max_watches=max_w)
                await self.tg.send_message(
                    chat_id,
                    f"✅ <b>Watch #{created['id']} saved!</b>\n"
                    f"I will proactively ping you when new <b>{html.escape(r_type)}</b> deals match <code>{html.escape(r_query)}</code>.",
                )
            except ValueError as err:
                await self.tg.send_message(chat_id, f"🔒 {html.escape(str(err))}\nTap /upgrade to unlock Pro.")
            return {"handled": "/watch"}

        radar_cmd_map = {
            "/startups": "startups",
            "/govcon": "govcon",
            "/healthcare": "healthcare",
            "/audit": "audit",
            "/kyb": "kyb",
        }
        if cmd in radar_cmd_map:
            radar_type = radar_cmd_map[cmd]
            limit = self.settings.pro_daily_scans if user["is_pro"] else self.settings.free_daily_scans
            allowed, used, cap = self.store.check_and_increment_scan(user_id, limit)
            if not allowed:
                await self.tg.send_message(
                    chat_id,
                    f"⏳ Daily scan limit reached ({used}/{cap}). Use /upgrade with Telegram Stars ⭐ for {self.settings.pro_daily_scans} scans/day.",
                )
                return {"handled": "rate_limited"}
            try:
                items = await self.radar.run_radar(radar_type, arg, limit=8 if user["is_pro"] else 5)
                reply = format_telegram_cards(radar_type, arg, items, is_pro=user["is_pro"])
                await self.tg.send_message(chat_id, reply)
                return {"handled": cmd, "count": len(items)}
            except Exception as exc:
                await self.tg.send_message(
                    chat_id,
                    f"⚠️ Live radar fetch failed: <code>{html.escape(str(exc)[:180])}</code>",
                )
                return {"handled": "error"}

        await self.tg.send_message(
            chat_id,
            "Unknown command. Use /help to see live B2B radar commands or open the Mini App.",
            reply_markup=self._main_keyboard(),
        )
        return {"handled": "unknown"}

    async def run_proactive_digest(self) -> dict[str, int]:
        """Run all active user watches and proactively push ONLY unseen deals."""
        watches = self.store.list_all_active_watches()
        sent_messages = 0
        new_items_total = 0
        for w in watches:
            uid = w["user_id"]
            user = self.store.get_user(uid, admin_ids=self.settings.admin_user_ids)
            try:
                items = await self.radar.run_radar(
                    w["radar_type"],
                    w["query"],
                    limit=6 if user["is_pro"] else 3,
                    params=w.get("params"),
                )
            except Exception:
                continue
            unseen = self.store.filter_unseen_and_mark(uid, w["id"], items)
            if not unseen:
                continue
            new_items_total += len(unseen)
            header = f"🔔 <b>New Deal Alert (Watch #{w['id']})</b>\n"
            body = format_telegram_cards(w["radar_type"], w["query"], unseen, is_pro=user["is_pro"])
            await self.tg.send_message(uid, header + body)
            sent_messages += 1
        return {"watches_checked": len(watches), "messages_sent": sent_messages, "new_items": new_items_total}
