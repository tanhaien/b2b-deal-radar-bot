"""B2B Radar Engine powered by live Apify Store Actors (with clean card formatting)."""
from __future__ import annotations

import html
from typing import Any

import httpx

from src.config import ACTORS

APIFY_BASE = "https://api.apify.com/v2"


def build_actor_input(radar_type: str, query: str, *, limit: int = 5, params: dict[str, Any] | None = None) -> dict[str, Any]:
    extra = params or {}
    q = (query or "").strip()
    lim = max(1, min(int(limit), 20))

    if radar_type == "startups":
        return {
            "keywords": q or "AI",
            "formTypes": ["D", "D/A"],
            "daysBack": int(extra.get("daysBack", 14)),
            "maxResults": lim,
        }
    if radar_type == "govcon":
        return {
            "mode": extra.get("mode", "sam_opportunities"),
            "keyword": q or "cybersecurity",
            "maxResults": lim,
        }
    if radar_type == "healthcare":
        parts = q.split()
        state = str(extra.get("state") or "").upper()
        specialty = q
        if not state and len(parts) >= 2 and len(parts[-1]) == 2 and parts[-1].isalpha():
            state = parts[-1].upper()
            specialty = " ".join(parts[:-1])
        return {
            "searchMode": extra.get("searchMode", "medicare_groups"),
            "specialty": specialty or "CARDIO",
            "state": state or "CA",
            "minGroupSize": int(extra.get("minGroupSize", 10)),
            "enrichMedicareData": True,
            "maxResults": lim,
        }
    if radar_type == "audit":
        clean_domain = q.replace("https://", "").replace("http://", "").split("/")[0].strip()
        return {"domains": [clean_domain or "stripe.com"]}
    if radar_type == "kyb":
        clean = q.replace(" ", "").upper()
        if len(clean) == 20 and clean.isalnum():
            return {"mode": "lei_lookup", "lei": clean}
        return {"mode": "vat_check", "vatNumber": clean or "IE6388047V"}
    raise ValueError(f"Unsupported radar_type: {radar_type}")


def normalize_actor_item(radar_type: str, raw: dict[str, Any]) -> dict[str, Any]:
    if radar_type == "startups":
        company = raw.get("entity_name") or raw.get("company_name") or raw.get("issuer_name") or "Unknown Startup"
        amount = raw.get("total_offering_amount") or raw.get("amount_sold") or raw.get("offering_amount") or ""
        form = raw.get("form_type") or "Form D"
        filed = raw.get("filed_date") or raw.get("filing_date") or ""
        state = raw.get("state") or raw.get("location") or ""
        return {
            "id": str(raw.get("accession_number") or raw.get("cik") or company),
            "radar_type": radar_type,
            "title": str(company),
            "subtitle": f"{form} · Filed {filed}" + (f" · {state}" if state else ""),
            "badge": f"${amount:,}" if isinstance(amount, (int, float)) and amount > 0 else (str(amount) or "SEC Filing"),
            "highlights": [
                x
                for x in [
                    f"Industry: {raw.get('industry_group')}" if raw.get("industry_group") else "",
                    f"CIK: {raw.get('cik')}" if raw.get("cik") else "",
                ]
                if x
            ],
            "url": str(raw.get("filing_url") or raw.get("edgar_url") or ""),
            "raw": raw,
        }

    if radar_type == "govcon":
        title = raw.get("title") or raw.get("opportunity_title") or "Federal Opportunity"
        agency = raw.get("agency") or raw.get("department") or raw.get("source") or "US Federal"
        deadline = raw.get("response_deadline") or raw.get("close_date") or raw.get("posted_date") or ""
        val = raw.get("award_amount") or raw.get("estimated_funding") or ""
        return {
            "id": str(raw.get("notice_id") or raw.get("award_id") or raw.get("opportunity_id") or title),
            "radar_type": radar_type,
            "title": str(title)[:110],
            "subtitle": f"{agency}" + (f" · Due {deadline}" if deadline else ""),
            "badge": f"${val:,.0f}" if isinstance(val, (int, float)) and val > 0 else str(raw.get("source") or "SAM.gov").upper(),
            "highlights": [
                x
                for x in [
                    f"NAICS: {raw.get('naics_code')}" if raw.get("naics_code") else "",
                    f"Set-Aside: {raw.get('set_aside')}" if raw.get("set_aside") else "",
                ]
                if x
            ],
            "url": str(raw.get("url") or raw.get("source_url") or ""),
            "raw": raw,
        }

    if radar_type == "healthcare":
        name = raw.get("display_name") or raw.get("organization_name") or "Healthcare Provider"
        facility = raw.get("medicare_facility_name") or raw.get("organization_name") or ""
        gsize = raw.get("group_practice_size")
        score = raw.get("lead_priority_score")
        phone = raw.get("phone") or ""
        city_state = ", ".join(x for x in [raw.get("city"), raw.get("state")] if x)
        signals = raw.get("sales_signals") or []
        return {
            "id": str(raw.get("npi") or name),
            "radar_type": radar_type,
            "title": str(name),
            "subtitle": " · ".join(x for x in [facility, city_state] if x),
            "badge": f"Score {score}/100" if score is not None else "Verified NPI",
            "highlights": [
                x
                for x in [
                    f"Group Size: {gsize} clinicians" if gsize else "",
                    f"Phone: {phone}" if phone else "",
                    f"Signals: {', '.join(signals[:3])}" if signals else "",
                ]
                if x
            ],
            "url": f"https://npiregistry.cms.hhs.gov/provider-view/{raw.get('npi')}" if raw.get("npi") else "",
            "raw": raw,
        }

    if radar_type == "audit":
        domain = raw.get("domain") or "domain"
        score = raw.get("deliverability_score")
        provider = raw.get("email_provider") or raw.get("mx_provider") or "Unknown MX"
        tech = raw.get("technologies") or raw.get("tech_stack") or []
        return {
            "id": str(domain),
            "radar_type": radar_type,
            "title": str(domain),
            "subtitle": f"Mail: {provider} · SPF={raw.get('has_spf')} · DMARC={raw.get('has_dmarc')}",
            "badge": f"Deliverability {score}/100" if score is not None else "Domain Audit",
            "highlights": [
                f"Tech: {', '.join(tech[:5])}" if tech else "No public tech fingerprint",
            ],
            "url": f"https://{domain}",
            "raw": raw,
        }

    # kyb
    entity = raw.get("company_name") or raw.get("legal_name") or raw.get("vat_number") or raw.get("lei") or "KYB Entity"
    valid = raw.get("valid")
    status = "VALID" if valid is True else ("INVALID" if valid is False else str(raw.get("status") or "CHECKED"))
    return {
        "id": str(raw.get("lei") or raw.get("vat_number") or entity),
        "radar_type": radar_type,
        "title": str(entity),
        "subtitle": str(raw.get("address") or raw.get("country") or ""),
        "badge": status,
        "highlights": [
            x
            for x in [
                f"VAT: {raw.get('vat_number')}" if raw.get("vat_number") else "",
                f"LEI: {raw.get('lei')}" if raw.get("lei") else "",
            ]
            if x
        ],
        "url": "",
        "raw": raw,
    }


def format_telegram_cards(radar_type: str, query: str, items: list[dict[str, Any]], *, is_pro: bool = False) -> str:
    meta = ACTORS.get(radar_type, {"label": radar_type})
    if not items:
        return (
            f"<b>{html.escape(meta['label'])}</b>\n"
            f"Query: <code>{html.escape(query or 'default')}</code>\n\n"
            "No matching records found right now. Try a broader keyword or save a daily /watch rule."
        )
    lines = [
        f"<b>{html.escape(meta['label'])}</b>",
        f"Filter: <code>{html.escape(query or 'default')}</code> · Found <b>{len(items)}</b> live matches\n",
    ]
    visible = items if is_pro else items[:3]
    for idx, it in enumerate(visible, 1):
        title = html.escape(str(it.get("title", "")))
        badge = html.escape(str(it.get("badge", "")))
        sub = html.escape(str(it.get("subtitle", "")))
        url = str(it.get("url") or "")
        block = f"{idx}. <b>{title}</b> [{badge}]"
        if sub:
            block += f"\n   {sub}"
        for h in it.get("highlights") or []:
            block += f"\n   • {html.escape(str(h))}"
        if url and is_pro:
            block += f"\n   🔗 <a href=\"{html.escape(url)}\">Open official record</a>"
        lines.append(block)
    if not is_pro and len(items) > len(visible):
        lines.append(
            f"\n🔒 <i>+{len(items) - len(visible)} more leads & direct source links locked. Use /upgrade (Telegram Stars) to unlock Pro.</i>"
        )
    return "\n".join(lines)


class ApifyRadarClient:
    def __init__(self, apify_token: str, timeout_s: float = 45.0) -> None:
        self.apify_token = apify_token.strip()
        self.timeout_s = timeout_s

    async def run_radar(
        self,
        radar_type: str,
        query: str,
        *,
        limit: int = 5,
        params: dict[str, Any] | None = None,
    ) -> list[dict[str, Any]]:
        if radar_type not in ACTORS:
            raise ValueError(f"Unknown radar: {radar_type}")
        if not self.apify_token:
            raise RuntimeError("APIFY_TOKEN is not configured on the server.")
        actor_id = ACTORS[radar_type]["id"]
        payload = build_actor_input(radar_type, query, limit=limit, params=params)
        url = f"{APIFY_BASE}/acts/{actor_id}/run-sync-get-dataset-items"
        async with httpx.AsyncClient(timeout=self.timeout_s) as client:
            resp = await client.post(
                url,
                params={"token": self.apify_token, "format": "json", "clean": "true"},
                json=payload,
            )
            resp.raise_for_status()
            rows = resp.json()
        if not isinstance(rows, list):
            return []
        return [normalize_actor_item(radar_type, r) for r in rows[:limit] if isinstance(r, dict)]
