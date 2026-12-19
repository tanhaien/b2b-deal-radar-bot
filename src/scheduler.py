"""CLI entrypoint for scheduled proactive Telegram alerts (cron / systemd timer)."""
from __future__ import annotations

import asyncio
import json

from src.bot_logic import DealRadarBotService, TelegramApiClient
from src.config import Settings
from src.radar_engine import ApifyRadarClient
from src.store import RadarStore


async def main() -> None:
    cfg = Settings.from_env()
    svc = DealRadarBotService(
        cfg,
        RadarStore(cfg.db_path),
        ApifyRadarClient(cfg.apify_token),
        TelegramApiClient(cfg.telegram_bot_token),
    )
    stats = await svc.run_proactive_digest()
    print(json.dumps({"ok": True, **stats}))


if __name__ == "__main__":
    asyncio.run(main())
