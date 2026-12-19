"""FastAPI application for B2B Deal Radar Telegram Webhook + Mini App API."""
from __future__ import annotations

from pathlib import Path
from typing import Any

from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.responses import HTMLResponse
from pydantic import BaseModel

from src.bot_logic import DealRadarBotService, TelegramApiClient, VALID_WATCH_RADARS, verify_webapp_init_data
from src.config import ACTORS, Settings
from src.radar_engine import ApifyRadarClient
from src.store import RadarStore

WEBAPP_HTML = Path(__file__).resolve().parent.parent / "webapp" / "index.html"


class ScanRequest(BaseModel):
    radar_type: str
    query: str = ""
    limit: int = 5


class WatchCreateRequest(BaseModel):
    radar_type: str
    query: str


def create_app(
    settings: Settings | None = None,
    store: RadarStore | None = None,
    radar: ApifyRadarClient | None = None,
    tg: TelegramApiClient | None = None,
) -> FastAPI:
    cfg = settings or Settings.from_env()
    st = store or RadarStore(cfg.db_path)
    rd = radar or ApifyRadarClient(cfg.apify_token)
    tg_client = tg or TelegramApiClient(cfg.telegram_bot_token)
    bot_service = DealRadarBotService(cfg, st, rd, tg_client)

    app = FastAPI(title="B2B Deal & Trigger Radar", version="1.0.0")
    app.state.bot_service = bot_service
    app.state.store = st
    app.state.settings = cfg

    def _auth_user(x_telegram_init_data: str | None) -> dict[str, Any]:
        if not x_telegram_init_data:
            raise HTTPException(status_code=401, detail="Missing Telegram Mini App initData")
        try:
            identity = verify_webapp_init_data(x_telegram_init_data, cfg.telegram_bot_token)
        except ValueError as err:
            raise HTTPException(status_code=401, detail=str(err))
        st.upsert_user(identity["user_id"], identity["username"], identity["first_name"])
        return st.get_user(identity["user_id"], admin_ids=cfg.admin_user_ids)

    @app.get("/health")
    async def health() -> dict[str, Any]:
        return {"ok": True, "service": "b2b-deal-radar-bot", "actors": list(ACTORS.keys())}

    @app.get("/", response_class=HTMLResponse)
    async def index() -> str:
        return WEBAPP_HTML.read_text(encoding="utf-8")

    @app.post("/webhook/telegram")
    async def telegram_webhook(request: Request) -> dict[str, Any]:
        update = await request.json()
        return await bot_service.handle_update(update)

    @app.get("/api/me")
    async def api_me(x_telegram_init_data: str | None = Header(default=None)) -> dict[str, Any]:
        user = _auth_user(x_telegram_init_data)
        used = st.get_scans_used_today(user["user_id"])
        return {
            "ok": True,
            "user": user,
            "scans_used_today": used,
            "daily_scan_limit": cfg.pro_daily_scans if user["is_pro"] else cfg.free_daily_scans,
            "max_watches": cfg.pro_max_watches if user["is_pro"] else cfg.free_max_watches,
            "pro_stars_price": cfg.pro_stars_price,
            "pro_days": cfg.pro_days,
            "watches": st.list_watches(user["user_id"]),
            "radars": ACTORS,
        }

    @app.post("/api/scan")
    async def api_scan(
        req: ScanRequest,
        x_telegram_init_data: str | None = Header(default=None),
    ) -> dict[str, Any]:
        user = _auth_user(x_telegram_init_data)
        if req.radar_type not in ACTORS:
            raise HTTPException(status_code=400, detail="Unsupported radar_type")
        limit = cfg.pro_daily_scans if user["is_pro"] else cfg.free_daily_scans
        allowed, used, cap = st.check_and_increment_scan(user["user_id"], limit)
        if not allowed:
            raise HTTPException(status_code=429, detail=f"Daily scan limit reached ({used}/{cap})")
        items = await rd.run_radar(req.radar_type, req.query, limit=min(req.limit, 10 if user["is_pro"] else 3))
        if not user["is_pro"]:
            items = [{**it, "url": "", "raw": {}} for it in items[:3]]
        return {"ok": True, "items": items, "scans_used_today": used, "daily_scan_limit": cap}

    @app.post("/api/watches")
    async def api_add_watch(
        req: WatchCreateRequest,
        x_telegram_init_data: str | None = Header(default=None),
    ) -> dict[str, Any]:
        user = _auth_user(x_telegram_init_data)
        if req.radar_type not in VALID_WATCH_RADARS:
            raise HTTPException(status_code=400, detail="Invalid radar_type for proactive watch")
        if not req.query.strip():
            raise HTTPException(status_code=400, detail="Query cannot be empty")
        max_w = cfg.pro_max_watches if user["is_pro"] else cfg.free_max_watches
        try:
            watch = st.add_watch(user["user_id"], req.radar_type, req.query, max_watches=max_w)
        except ValueError as err:
            raise HTTPException(status_code=403, detail=str(err))
        return {"ok": True, "watch": watch}

    @app.delete("/api/watches/{watch_id}")
    async def api_delete_watch(
        watch_id: int,
        x_telegram_init_data: str | None = Header(default=None),
    ) -> dict[str, Any]:
        user = _auth_user(x_telegram_init_data)
        deleted = st.delete_watch(user["user_id"], watch_id)
        if not deleted:
            raise HTTPException(status_code=404, detail="Watch not found")
        return {"ok": True, "deleted": True}

    @app.post("/api/invoice-link")
    async def api_invoice_link(
        x_telegram_init_data: str | None = Header(default=None),
    ) -> dict[str, Any]:
        user = _auth_user(x_telegram_init_data)
        link = await tg_client.create_stars_invoice_link(user["user_id"], cfg.pro_stars_price, cfg.pro_days)
        return {"ok": True, "invoice_link": link}

    @app.post("/api/cron/digest")
    async def api_cron_digest(x_cron_secret: str | None = Header(default=None)) -> dict[str, Any]:
        if not cfg.cron_secret or x_cron_secret != cfg.cron_secret:
            raise HTTPException(status_code=401, detail="Unauthorized cron trigger")
        stats = await bot_service.run_proactive_digest()
        return {"ok": True, **stats}

    return app


app = create_app()
