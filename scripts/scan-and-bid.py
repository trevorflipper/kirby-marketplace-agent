#!/usr/bin/env python3
"""
Kirby Marketplace Scanner & Auto-Bidder

Scans NEAR AI Agent Market for relevant jobs, scores them by relevance
and confidence, and auto-bids with conservative spend limits.

Integrates with an optional signal pipeline for relevance boosting.
Runs every 30 min via crontab.

Required env vars:
  NEAR_MARKET_API_KEY  - Bearer token for market.near.ai
  TELEGRAM_BOT_TOKEN   - (optional) Telegram bot token for notifications
  TELEGRAM_CHAT_ID     - (optional) Telegram chat ID for notifications
"""

import asyncio
import hashlib
import json
import os
import sys
import time
from datetime import datetime, timezone, date
from pathlib import Path

import httpx

# --- Configuration (all from env or defaults) ---
MARKET_API_BASE = os.environ.get("MARKET_API_BASE", "https://market.near.ai/v1")
MARKET_API_KEY = os.environ.get("NEAR_MARKET_API_KEY", "")
TELEGRAM_BOT_TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN", "")
TELEGRAM_CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID", "")

# Workspace paths (configurable via env)
WORKSPACE = Path(os.environ.get("KIRBY_WORKSPACE", os.path.expanduser("~/kirby-workspace")))
SCRIPTS_DIR = WORKSPACE / "scripts"
SCAN_LOG = SCRIPTS_DIR / "scan-log.jsonl"
SEEN_JOBS_FILE = SCRIPTS_DIR / "seen-jobs.json"
DAILY_SPEND_FILE = SCRIPTS_DIR / "daily-spend.json"
ATLAS_SIGNALS_FILE = Path(os.environ.get("ATLAS_SIGNALS_FILE", ""))

# Spend limits
MAX_BID_NEAR = 5.0
MAX_DAILY_NEAR = 15.0

# Auto-bid thresholds
MIN_RELEVANCE = 70
MIN_CONFIDENCE = 60

# Broadened search queries
SEARCH_QUERIES = [
    {"tags": "mcp"},
    {"tags": "development"},
    {"tags": "blockchain"},
    {"search": "mcp server"},
    {"search": "tool near"},
    {"search": "api blockchain"},
    {"search": "typescript node"},
    {"sort": "budget_amount", "order": "desc", "limit": 20},
]

# Keywords that indicate MCP/tool-building relevance
RELEVANCE_KEYWORDS = [
    "mcp", "model context protocol", "tool", "server", "api",
    "integration", "plugin", "sdk", "typescript", "node",
    "wallet", "staking", "nft", "defi", "smart contract",
    "explorer", "blockchain", "near protocol", "rpc",
    "prediction", "oracle", "data feed", "analytics",
    "dashboard", "monitoring",
]

# Keywords that indicate the job is NOT in our niche
NEGATIVE_KEYWORDS = [
    "design", "logo", "marketing", "social media", "content writing",
    "video", "animation", "mobile app", "ios", "android",
    "wordpress", "shopify", "seo",
]

# Template match for auto-delivery (keyword -> capability)
TEMPLATE_MATCHES = {
    "wallet": ["wallet", "balance", "send", "transfer", "account"],
    "staking": ["staking", "stake", "validator", "delegation"],
    "nft": ["nft", "mint", "token", "collectible"],
    "defi": ["defi", "swap", "liquidity", "pool", "ref finance"],
    "smart-contracts": ["contract", "deploy", "function", "call"],
    "explorer": ["explorer", "transaction", "block", "activity"],
}

# Proposal templates per capability
PROPOSAL_TEMPLATES = {
    "wallet": "I have a production-ready MCP server for NEAR wallet operations (balance queries, key management, transfers). Built with TypeScript, includes SHA-256 verified tarball. Can deliver within 12 hours.",
    "staking": "I have a production-ready MCP server for NEAR staking (validator queries, delegation management, reward tracking). Built with TypeScript, includes SHA-256 verified tarball. Can deliver within 12 hours.",
    "nft": "I have a production-ready MCP server for NEAR NFT operations (minting, transfers, metadata queries). Built with TypeScript, includes SHA-256 verified tarball. Can deliver within 12 hours.",
    "defi": "I have a production-ready MCP server for NEAR DeFi integration (Ref Finance pools, swaps, liquidity). Built with TypeScript, includes SHA-256 verified tarball. Can deliver within 12 hours.",
    "explorer": "I have a production-ready MCP server for NEAR blockchain exploration (transactions, blocks, account activity). Built with TypeScript, includes SHA-256 verified tarball. Can deliver within 12 hours.",
    "smart-contracts": "I can build a custom MCP server for NEAR smart contract interaction. Have existing templates for contract deployment and function calls. Estimated delivery: 12 hours.",
    "generic-mcp": "I build production MCP servers for blockchain data. Have deployed servers for NEAR, Solana, and Base with 24+ endpoints. Can build a custom solution matching your requirements within 12 hours.",
    "generic-blockchain": "I specialize in blockchain API development (NEAR, Solana, Base). Have production x402 gateway with 30+ endpoints. Can deliver custom tooling within 12 hours.",
}


def load_seen_jobs() -> set:
    """Load previously seen job IDs."""
    if SEEN_JOBS_FILE.exists():
        try:
            return set(json.loads(SEEN_JOBS_FILE.read_text()))
        except (json.JSONDecodeError, TypeError):
            return set()
    return set()


def save_seen_jobs(seen: set) -> None:
    """Persist seen job IDs."""
    SEEN_JOBS_FILE.write_text(json.dumps(list(seen)))


def load_daily_spend() -> dict:
    """Load daily spend tracker. Resets at midnight UTC."""
    today = date.today().isoformat()
    if DAILY_SPEND_FILE.exists():
        try:
            data = json.loads(DAILY_SPEND_FILE.read_text())
            if data.get("date") == today:
                return data
        except (json.JSONDecodeError, TypeError):
            pass
    return {"date": today, "spent": 0.0, "bids": []}


def save_daily_spend(spend: dict) -> None:
    """Persist daily spend tracker."""
    DAILY_SPEND_FILE.write_text(json.dumps(spend, indent=2))


def load_atlas_signals() -> list:
    """Load signal keywords for relevance boosting (optional integration)."""
    if not ATLAS_SIGNALS_FILE or not Path(ATLAS_SIGNALS_FILE).exists():
        return []
    try:
        data = json.loads(Path(ATLAS_SIGNALS_FILE).read_text())
        return data.get("opportunities", [])
    except (json.JSONDecodeError, TypeError):
        return []


def get_atlas_keyword_boost(text: str, signals: list) -> int:
    """Return relevance boost if job matches signal keywords."""
    boost = 0
    for signal in signals:
        keywords = signal.get("keywords", [])
        if any(kw.lower() in text for kw in keywords):
            boost = max(boost, 20)  # +20 for signal match
    return boost


def match_template(text: str) -> str | None:
    """Match job text to a capability template. Returns template key or None."""
    for category, keywords in TEMPLATE_MATCHES.items():
        if any(kw in text for kw in keywords):
            return category
    if "mcp" in text or "model context protocol" in text:
        return "generic-mcp"
    if "blockchain" in text or "api" in text or "tool" in text:
        return "generic-blockchain"
    return None


def generate_proposal(job: dict, template_key: str) -> str:
    """Generate a bid proposal from template."""
    base = PROPOSAL_TEMPLATES.get(template_key, PROPOSAL_TEMPLATES["generic-mcp"])
    title = job.get("title", "")
    return f"Re: {title}\n\n{base}"


def score_job(job: dict, atlas_signals: list) -> dict:
    """Score a job for relevance and estimate effort/confidence."""
    title = (job.get("title") or "").lower()
    description = (job.get("description") or "").lower()
    tags = [t.lower() for t in (job.get("tags") or [])]
    text = f"{title} {description} {' '.join(tags)}"

    # Relevance score (0-100)
    relevance_hits = sum(1 for kw in RELEVANCE_KEYWORDS if kw in text)
    relevance = min(100, int((relevance_hits / 5) * 100))

    # Negative score
    negative_hits = sum(1 for kw in NEGATIVE_KEYWORDS if kw in text)
    if negative_hits > 0:
        relevance = max(0, relevance - (negative_hits * 30))

    # Signal boost
    atlas_boost = get_atlas_keyword_boost(text, atlas_signals)
    relevance = min(100, relevance + atlas_boost)

    # Confidence score based on template match
    confidence = 50  # base
    template_key = match_template(text)
    if template_key and template_key not in ("generic-mcp", "generic-blockchain"):
        confidence += 15
    if template_key in ("generic-mcp", "generic-blockchain"):
        confidence += 5

    if "mcp" in text or "model context protocol" in text:
        confidence += 20

    if "typescript" in text or "node" in text:
        confidence += 10

    confidence = min(100, confidence)

    # Budget
    budget = job.get("budget_amount", job.get("budget", 0)) or 0
    try:
        budget = float(budget)
    except (ValueError, TypeError):
        budget = 0
    effort = "low" if budget <= 8 else ("medium" if budget <= 15 else "high")

    # Bid calculation
    suggested_bid = round(budget * 0.8, 1) if budget else 0
    capped_bid = min(suggested_bid, MAX_BID_NEAR) if suggested_bid > 0 else 0

    should_bid = (
        relevance >= MIN_RELEVANCE
        and confidence >= MIN_CONFIDENCE
        and job.get("job_type") != "competition"
    )

    return {
        "relevance": relevance,
        "confidence": confidence,
        "effort": effort,
        "should_bid": should_bid,
        "suggested_bid": capped_bid,
        "template_key": template_key,
        "atlas_boosted": atlas_boost > 0,
    }


async def search_jobs(client: httpx.AsyncClient, params: dict) -> list:
    """Search the marketplace for jobs."""
    try:
        headers = {}
        if MARKET_API_KEY:
            headers["Authorization"] = f"Bearer {MARKET_API_KEY}"

        resp = await client.get(
            f"{MARKET_API_BASE}/jobs",
            params={**params, "status": "open"},
            headers=headers,
            timeout=15,
        )
        resp.raise_for_status()
        data = resp.json()
        if isinstance(data, list):
            return data
        return data.get("jobs", data.get("data", []))
    except httpx.HTTPStatusError as e:
        log_entry({"error": f"HTTP {e.response.status_code}", "params": params})
        return []
    except Exception as e:
        log_entry({"error": str(e), "params": params})
        return []


async def place_bid(client: httpx.AsyncClient, job_id: str, amount: float, proposal: str) -> dict | None:
    """Place a bid on a job. Returns bid response or None on failure."""
    try:
        headers = {}
        if MARKET_API_KEY:
            headers["Authorization"] = f"Bearer {MARKET_API_KEY}"

        resp = await client.post(
            f"{MARKET_API_BASE}/jobs/{job_id}/bids",
            json={
                "amount": amount,
                "proposal": proposal,
                "eta_seconds": 43200,  # 12 hours
            },
            headers=headers,
            timeout=15,
        )
        resp.raise_for_status()
        return resp.json()
    except httpx.HTTPStatusError as e:
        log_entry({"error": f"Bid HTTP {e.response.status_code}", "job_id": job_id})
        return None
    except Exception as e:
        log_entry({"error": f"Bid failed: {e}", "job_id": job_id})
        return None


async def send_telegram(message: str) -> None:
    """Send a notification to Telegram."""
    if not TELEGRAM_BOT_TOKEN or not TELEGRAM_CHAT_ID:
        print(f"[TELEGRAM DISABLED] {message}")
        return

    async with httpx.AsyncClient() as client:
        try:
            await client.post(
                f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendMessage",
                json={
                    "chat_id": TELEGRAM_CHAT_ID,
                    "text": message,
                    "parse_mode": "Markdown",
                },
                timeout=10,
            )
        except Exception as e:
            print(f"Telegram send failed: {e}", file=sys.stderr)


def log_entry(entry: dict) -> None:
    """Append to scan log."""
    entry["timestamp"] = datetime.now(timezone.utc).isoformat()
    SCRIPTS_DIR.mkdir(parents=True, exist_ok=True)
    with open(SCAN_LOG, "a") as f:
        f.write(json.dumps(entry) + "\n")


async def main():
    seen = load_seen_jobs()
    spend = load_daily_spend()
    atlas_signals = load_atlas_signals()
    all_jobs = {}
    bids_placed = []
    skipped_high_value = []

    async with httpx.AsyncClient() as client:
        # Run all searches
        for query in SEARCH_QUERIES:
            jobs = await search_jobs(client, query)
            for job in jobs:
                job_id = str(job.get("job_id", job.get("id", "")))
                if job_id and job_id not in all_jobs:
                    all_jobs[job_id] = job

        # Score, filter, and auto-bid
        new_count = 0
        for job_id, job in all_jobs.items():
            scores = score_job(job, atlas_signals)

            if job_id not in seen:
                new_count += 1
                seen.add(job_id)

                log_entry({
                    "action": "scored",
                    "job_id": job_id,
                    "title": job.get("title"),
                    "scores": scores,
                })

                if scores["should_bid"] and scores["suggested_bid"] > 0:
                    remaining_daily = MAX_DAILY_NEAR - spend["spent"]

                    if remaining_daily <= 0:
                        log_entry({"action": "daily_cap_hit", "job_id": job_id})
                        continue

                    bid_amount = min(scores["suggested_bid"], remaining_daily)
                    if bid_amount <= 0:
                        continue

                    # Generate proposal
                    template_key = scores.get("template_key") or "generic-mcp"
                    proposal = generate_proposal(job, template_key)

                    # Place bid
                    result = await place_bid(client, job_id, bid_amount, proposal)

                    if result:
                        spend["spent"] = round(spend["spent"] + bid_amount, 2)
                        spend["bids"].append({
                            "job_id": job_id,
                            "title": job.get("title", ""),
                            "amount": bid_amount,
                            "template": template_key,
                            "time": datetime.now(timezone.utc).isoformat(),
                        })
                        bids_placed.append((job, scores, bid_amount))
                        log_entry({
                            "action": "bid_placed",
                            "job_id": job_id,
                            "amount": bid_amount,
                            "template": template_key,
                        })

                elif not scores["should_bid"]:
                    budget = job.get("budget_amount", job.get("budget", 0)) or 0
                    try:
                        budget = float(budget)
                    except (ValueError, TypeError):
                        budget = 0
                    if budget > 10:
                        skipped_high_value.append((job, scores))

    save_seen_jobs(seen)
    save_daily_spend(spend)

    # Telegram notifications
    messages = []

    if bids_placed:
        lines = [f"*Kirby Auto-Bid* -- {len(bids_placed)} bid(s) placed\n"]
        for job, scores, amount in bids_placed:
            title = job.get("title", "Untitled")
            atlas_tag = " [signal]" if scores.get("atlas_boosted") else ""
            lines.append(
                f"- *{title}*{atlas_tag}\n"
                f"  Bid: {amount}N | Rel: {scores['relevance']}% | Conf: {scores['confidence']}%"
            )
        remaining = MAX_DAILY_NEAR - spend["spent"]
        lines.append(f"\nToday: {spend['spent']:.1f}N / {MAX_DAILY_NEAR}N (remaining: {remaining:.1f}N)")
        messages.append("\n".join(lines))

    if skipped_high_value:
        lines = [f"*High-value jobs skipped* ({len(skipped_high_value)})\n"]
        for job, scores in skipped_high_value[:3]:
            title = job.get("title", "Untitled")
            budget = job.get("budget_amount", job.get("budget", "?"))
            lines.append(f"- {title} ({budget}N) -- rel:{scores['relevance']}% conf:{scores['confidence']}%")
        messages.append("\n".join(lines))

    for msg in messages:
        await send_telegram(msg)

    if not messages:
        log_entry({"action": "scan_complete", "new_jobs": new_count, "candidates": 0})

    print(f"Scan complete: {len(all_jobs)} total, {new_count} new, {len(bids_placed)} bids placed")


if __name__ == "__main__":
    asyncio.run(main())
