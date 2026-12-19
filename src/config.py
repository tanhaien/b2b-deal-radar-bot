"""Configuration for B2B Deal & Trigger Radar Telegram Bot + Mini App."""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent

# Live verified Apify Store Actors owned by unfeigned_caracal
ACTORS = {
    "startups": {
        "id": "8UqeEVEtERlgMGdmq",
        "slug": "unfeigned_caracal/sec-edgar-startup-fundraising-triggers",
        "label": "US Startup Funding (SEC Form D)",
        "store_url": "https://apify.com/unfeigned_caracal/sec-edgar-startup-fundraising-triggers",
    },
    "govcon": {
        "id": "BtNMW7gFvzx6NmuTf",
        "slug": "unfeigned_caracal/us-gov-contracts-bids-grants-scraper",
        "label": "US Gov Contracts & Grants (SAM.gov)",
        "store_url": "https://apify.com/unfeigned_caracal/us-gov-contracts-bids-grants-scraper",
    },
    "healthcare": {
        "id": "Ck2Kmr06CcUVWKvAu",
        "slug": "unfeigned_caracal/us-healthcare-npi-provider-lead-finder",
        "label": "US Healthcare Groups (NPI + CMS Medicare v0.2)",
        "store_url": "https://apify.com/unfeigned_caracal/us-healthcare-npi-provider-lead-finder",
    },
    "audit": {
        "id": "5gpdCT5a1K0mxPMCl",
        "slug": "unfeigned_caracal/b2b-domain-deliverability-enricher",
        "label": "Domain Deliverability & Tech Stack",
        "store_url": "https://apify.com/unfeigned_caracal/b2b-domain-deliverability-enricher",
    },
    "kyb": {
        "id": "fR9TeEhkvtAil4nNy",
        "slug": "unfeigned_caracal/b2b-kyb-compliance-validator",
        "label": "EU VAT & Global LEI KYB Validator",
        "store_url": "https://apify.com/unfeigned_caracal/b2b-kyb-compliance-validator",
    },
}


@dataclass(frozen=True)
class Settings:
    telegram_bot_token: str
    apify_token: str
    db_path: str
    webapp_url: str
    cron_secret: str
    pro_stars_price: int
    pro_days: int
    free_daily_scans: int
    pro_daily_scans: int
    free_max_watches: int
    pro_max_watches: int
    admin_user_ids: tuple[str, ...]

    @classmethod
    def from_env(cls) -> "Settings":
        admins = tuple(
            x.strip()
            for x in os.environ.get("ADMIN_TELEGRAM_IDS", "").split(",")
            if x.strip()
        )
        return cls(
            telegram_bot_token=os.environ.get("TELEGRAM_BOT_TOKEN", "").strip(),
            apify_token=os.environ.get("APIFY_TOKEN", "").strip(),
            db_path=os.environ.get("RADAR_DB_PATH", str(BASE_DIR / "data" / "b2b_radar.db")),
            webapp_url=os.environ.get("WEBAPP_URL", "").strip().rstrip("/"),
            cron_secret=os.environ.get("CRON_SECRET", "").strip(),
            pro_stars_price=int(os.environ.get("PRO_STARS_PRICE", "450")),
            pro_days=int(os.environ.get("PRO_DURATION_DAYS", "30")),
            free_daily_scans=int(os.environ.get("FREE_DAILY_SCANS", "3")),
            pro_daily_scans=int(os.environ.get("PRO_DAILY_SCANS", "50")),
            free_max_watches=int(os.environ.get("FREE_MAX_WATCHES", "1")),
            pro_max_watches=int(os.environ.get("PRO_MAX_WATCHES", "10")),
            admin_user_ids=admins,
        )
