# B2B Deal & Trigger Radar — Telegram Bot + Mini App

Proactive B2B deal-flow & official-registry radar inside Telegram. Instead of checking SAM.gov, SEC EDGAR, or CMS Medicare manually every day, agencies and B2B sales teams set a keyword once and get pinged automatically when fresh deals land.

## Powered by 5 Live Apify Store Actors
- **US Startup Funding (SEC Form D)** — `unfeigned_caracal/sec-edgar-startup-fundraising-triggers`
- **US Gov Contracts & Grants (SAM.gov / USAspending / Grants.gov)** — `unfeigned_caracal/us-gov-contracts-bids-grants-scraper`
- **US Healthcare Medical Groups (CMS NPPES × Medicare Care Compare v0.2)** — `unfeigned_caracal/us-healthcare-npi-provider-lead-finder`
- **B2B Domain Deliverability & Tech Stack** — `unfeigned_caracal/b2b-domain-deliverability-enricher`
- **EU VAT & Global LEI KYB Validator** — `unfeigned_caracal/b2b-kyb-compliance-validator`

## Key Features
- **Proactive Zero-Spam Push (`src/scheduler.py` / `POST /api/cron/digest`):** SHA-256 deduplicated alerts so users only get pinged on brand-new deals.
- **Native Telegram Stars (`XTR`) Monetization:** 100% compliant with Telegram digital goods rules (`sendInvoice`, `createInvoiceLink`, `pre_checkout_query`, `successful_payment`).
- **HMAC-Verified Telegram Mini App (`webapp/index.html`):** Instant live radar scan + watchlist manager + 1-tap Stars checkout.

## Quickstart (3 Minutes)
```bash
cp .env.example .env
# Fill TELEGRAM_BOT_TOKEN (from @BotFather), APIFY_TOKEN, WEBAPP_URL, CRON_SECRET
pip install -r requirements.txt
uvicorn src.app:app --host 0.0.0.0 --port 8080
```
Set Telegram webhook:
```bash
curl -X POST "https://api.telegram.org/bot$TELEGRAM_BOT_TOKEN/setWebhook" \
  -d "url=$WEBAPP_URL/webhook/telegram"
```
Run daily proactive push (cron / systemd):
```bash
python -m src.scheduler
```
