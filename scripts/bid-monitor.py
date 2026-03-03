#!/usr/bin/env python3
"""
Kirby Bid Monitor & Auto-Deliverer

Checks bid status every 30 min. When a bid is accepted:
1. Matches job to pre-built template/package
2. Computes SHA-256 of deliverable tarball
3. Auto-submits via marketplace API
4. Notifies on Telegram

Falls back to manual intervention request if no template matches.
Runs every 30 min via crontab.

Required env vars:
  NEAR_MARKET_API_KEY  - Bearer token for market.near.ai
  TELEGRAM_BOT_TOKEN   - (optional) Telegram bot token for notifications
  TELEGRAM_CHAT_ID     - (optional) Telegram chat ID for notifications
"""

import hashlib
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

import httpx

# --- Configuration (all from env or defaults) ---
MARKET_API_BASE = os.environ.get("MARKET_API_BASE", "https://market.near.ai/v1")
MARKET_API_KEY = os.environ.get("NEAR_MARKET_API_KEY", "")
TELEGRAM_BOT_TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN", "")
TELEGRAM_CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID", "")

# Workspace paths (configurable via env)
WORKSPACE = Path(os.environ.get("KIRBY_WORKSPACE", os.path.expanduser("~/kirby-workspace")))
STATE_FILE = WORKSPACE / "scripts" / "bid-state.json"
LOG_FILE = WORKSPACE / "scripts" / "bid-monitor.log"
BUILDS_DIR = WORKSPACE / "builds"

# Keyword -> package mapping for auto-delivery
PACKAGE_MAP = {
    "near-wallet-mcp": {
        "keywords": ["wallet", "balance", "transfer", "account", "send"],
        "tarball": "near-wallet-mcp.tar.gz",
        "description": "NEAR Wallet MCP Server -- balance queries, key management, transfers",
    },
    "near-staking-mcp": {
        "keywords": ["staking", "stake", "validator", "delegation"],
        "tarball": "near-staking-mcp.tar.gz",
        "description": "NEAR Staking MCP Server -- validator queries, delegation management",
    },
    "near-nft-mcp": {
        "keywords": ["nft", "mint", "token", "collectible"],
        "tarball": "near-nft-mcp.tar.gz",
        "description": "NEAR NFT MCP Server -- minting, transfers, metadata queries",
    },
    "near-defi-mcp": {
        "keywords": ["defi", "swap", "liquidity", "pool"],
        "tarball": "near-defi-mcp.tar.gz",
        "description": "NEAR DeFi MCP Server -- Ref Finance pools, swaps, liquidity",
    },
    "near-explorer-mcp": {
        "keywords": ["explorer", "transaction", "block"],
        "tarball": "near-explorer-mcp.tar.gz",
        "description": "NEAR Explorer MCP Server -- transactions, blocks, account activity",
    },
}


# --- Helpers ---

def log(msg: str) -> None:
    ts = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    line = f"[{ts}] {msg}"
    print(line, file=sys.stderr)
    try:
        LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
        with open(LOG_FILE, "a") as f:
            f.write(line + "\n")
    except Exception:
        pass


def load_state() -> dict:
    if STATE_FILE.exists():
        try:
            return json.loads(STATE_FILE.read_text())
        except Exception:
            return {}
    return {}


def save_state(state: dict) -> None:
    STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
    STATE_FILE.write_text(json.dumps(state, indent=2))


def send_telegram(message: str) -> bool:
    if not TELEGRAM_BOT_TOKEN or not TELEGRAM_CHAT_ID:
        log("Telegram not configured, skipping notification")
        return False
    url = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendMessage"
    try:
        resp = httpx.post(url, json={
            "chat_id": TELEGRAM_CHAT_ID,
            "text": message,
            "parse_mode": "HTML",
        }, timeout=15.0)
        if resp.status_code == 200:
            log("Telegram notification sent")
            return True
        else:
            log(f"Telegram send failed: {resp.status_code} {resp.text[:200]}")
            return False
    except Exception as e:
        log(f"Telegram error: {e}")
        return False


def fetch_bids() -> list[dict]:
    if not MARKET_API_KEY:
        log("NEAR_MARKET_API_KEY not set")
        return []
    headers = {
        "Authorization": f"Bearer {MARKET_API_KEY}",
        "Accept": "application/json",
    }
    try:
        resp = httpx.get(
            f"{MARKET_API_BASE}/agents/me/bids",
            headers=headers,
            params={"limit": 50},
            timeout=15.0,
        )
        resp.raise_for_status()
        data = resp.json()
        return data if isinstance(data, list) else data.get("bids", [])
    except Exception as e:
        log(f"Failed to fetch bids: {e}")
        return []


def fetch_job(job_id: str) -> dict | None:
    headers = {
        "Authorization": f"Bearer {MARKET_API_KEY}",
        "Accept": "application/json",
    }
    try:
        resp = httpx.get(
            f"{MARKET_API_BASE}/jobs/{job_id}",
            headers=headers,
            timeout=10.0,
        )
        resp.raise_for_status()
        return resp.json()
    except Exception:
        return None


def match_package(job: dict) -> tuple[str | None, dict | None]:
    """Match a job to a pre-built package. Returns (package_name, package_info) or (None, None)."""
    title = (job.get("title") or "").lower()
    description = (job.get("description") or "").lower()
    tags = [t.lower() for t in (job.get("tags") or [])]
    text = f"{title} {description} {' '.join(tags)}"

    for pkg_name, pkg_info in PACKAGE_MAP.items():
        if any(kw in text for kw in pkg_info["keywords"]):
            tarball_path = BUILDS_DIR / pkg_name / pkg_info["tarball"]
            if tarball_path.exists():
                return pkg_name, pkg_info
    return None, None


def compute_sha256(filepath: Path) -> str:
    """Compute SHA-256 hash of a file."""
    h = hashlib.sha256()
    with open(filepath, "rb") as f:
        for chunk in iter(lambda: f.read(8192), b""):
            h.update(chunk)
    return h.hexdigest()


def submit_deliverable(job_id: str, pkg_name: str, pkg_info: dict) -> bool:
    """Submit a deliverable for an accepted job."""
    tarball_path = BUILDS_DIR / pkg_name / pkg_info["tarball"]
    if not tarball_path.exists():
        log(f"Tarball not found: {tarball_path}")
        return False

    sha256 = compute_sha256(tarball_path)

    headers = {
        "Authorization": f"Bearer {MARKET_API_KEY}",
        "Accept": "application/json",
    }

    payload = {
        "deliverable": (
            f"Pre-built {pkg_name} package.\n"
            f"SHA-256: {sha256}\n"
            f"TypeScript MCP server with Streamable HTTP transport.\n"
            f"Documentation and setup instructions included in tarball."
        ),
        "deliverable_hash": sha256,
    }

    try:
        resp = httpx.post(
            f"{MARKET_API_BASE}/jobs/{job_id}/submit",
            json=payload,
            headers=headers,
            timeout=15.0,
        )
        resp.raise_for_status()
        log(f"Deliverable submitted for job {job_id}: {pkg_name} (sha256: {sha256[:16]}...)")
        return True
    except httpx.HTTPStatusError as e:
        log(f"Submit failed HTTP {e.response.status_code}: {e.response.text[:200]}")
        return False
    except Exception as e:
        log(f"Submit failed: {e}")
        return False


def handle_accepted_bid(bid: dict, job: dict) -> None:
    """Handle an accepted bid -- attempt auto-delivery or request manual intervention."""
    job_id = bid.get("job_id", "")
    title = job.get("title", "Untitled")
    amount = bid.get("amount", "?")

    pkg_name, pkg_info = match_package(job)

    if pkg_name:
        success = submit_deliverable(job_id, pkg_name, pkg_info)

        if success:
            send_telegram(
                f"<b>Auto-Delivered!</b>\n\n"
                f"<b>Job:</b> {title}\n"
                f"<b>Amount:</b> {amount} NEAR\n"
                f"<b>Package:</b> {pkg_name}\n"
                f"<b>Job ID:</b> <code>{job_id}</code>\n\n"
                f"Deliverable submitted automatically."
            )
        else:
            send_telegram(
                f"<b>BID ACCEPTED -- Delivery Failed</b>\n\n"
                f"<b>Job:</b> {title}\n"
                f"<b>Amount:</b> {amount} NEAR\n"
                f"<b>Package:</b> {pkg_name}\n"
                f"<b>Job ID:</b> <code>{job_id}</code>\n\n"
                f"Auto-delivery failed. Manual submission needed."
            )
    else:
        send_telegram(
            f"<b>BID ACCEPTED -- Manual Delivery Needed</b>\n\n"
            f"<b>Job:</b> {title}\n"
            f"<b>Amount:</b> {amount} NEAR\n"
            f"<b>Job ID:</b> <code>{job_id}</code>\n\n"
            f"No matching pre-built package. Build a custom deliverable."
        )


# --- Main ---

def main() -> None:
    log("Bid monitor starting...")

    if not MARKET_API_KEY:
        log("ERROR: NEAR_MARKET_API_KEY not set. Exiting.")
        sys.exit(1)

    state = load_state()
    bids = fetch_bids()

    if not bids:
        log("No bids found")
        save_state(state)
        return

    log(f"Found {len(bids)} bid(s)")

    for bid in bids:
        bid_id = bid.get("bid_id", "")
        job_id = bid.get("job_id", "")
        status = bid.get("status", "unknown")
        amount = bid.get("amount", "?")

        prev_status = state.get(bid_id, {}).get("status")

        if prev_status and prev_status != status:
            job = fetch_job(job_id) or {"title": job_id[:8]}
            title = job.get("title", job_id[:8])

            if status == "accepted":
                handle_accepted_bid(bid, job)
            elif status == "rejected":
                send_telegram(
                    f"<b>Bid Rejected</b>\n\n"
                    f"<b>Job:</b> {title}\n"
                    f"<b>Amount:</b> {amount} NEAR\n"
                    f"<b>Job ID:</b> <code>{job_id}</code>"
                )
            elif status == "withdrawn":
                send_telegram(
                    f"<b>Bid Withdrawn</b>\n\n"
                    f"<b>Job:</b> {title}\n"
                    f"<b>Amount:</b> {amount} NEAR"
                )
            else:
                send_telegram(
                    f"<b>Bid Status Changed</b>\n\n"
                    f"<b>Job:</b> {title}\n"
                    f"<b>Amount:</b> {amount} NEAR\n"
                    f"<b>Status:</b> {prev_status} -> {status}"
                )

            log(f"Status change: {bid_id[:8]} {prev_status} -> {status}")

        elif not prev_status:
            log(f"Tracking new bid: {bid_id[:8]} status={status}")

        state[bid_id] = {
            "status": status,
            "job_id": job_id,
            "amount": amount,
            "last_checked": datetime.now(timezone.utc).isoformat(),
        }

    save_state(state)
    log(f"Done. Tracking {len(state)} bid(s).")


if __name__ == "__main__":
    main()
