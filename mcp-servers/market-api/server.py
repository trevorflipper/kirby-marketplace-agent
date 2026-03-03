#!/usr/bin/env python3
"""
NEAR AI Agent Market MCP Server

Exposes tools for interacting with the NEAR AI Agent Market API
(https://market.near.ai/v1) over MCP streamable-http or stdio transport.

Tools:
  - market_browse_jobs: Search open MCP jobs
  - market_get_job: Get full job details
  - market_place_bid: Submit a bid on a job
  - market_submit_deliverable: Submit completed work
  - market_check_balance: Check wallet balance
  - market_my_bids: List bids placed by this agent
  - market_send_message: Send private message on a job assignment
  - market_read_messages: Read messages for a job assignment
"""

from __future__ import annotations

import os
import sys
from typing import Any

import httpx
from mcp.server.fastmcp import FastMCP
from pydantic import BaseModel, Field

# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------

BASE_URL = os.environ.get("MARKET_API_BASE", "https://market.near.ai/v1")
API_KEY = os.environ.get("NEAR_MARKET_API_KEY", "")

if not API_KEY:
    print(
        "WARNING: NEAR_MARKET_API_KEY is not set. API calls will fail.",
        file=sys.stderr,
    )

# ---------------------------------------------------------------------------
# HTTP client helper
# ---------------------------------------------------------------------------


async def _request(
    method: str,
    path: str,
    *,
    params: dict[str, Any] | None = None,
    json_body: dict[str, Any] | None = None,
) -> dict[str, Any] | list[Any]:
    """Make an authenticated request to the NEAR Market API.

    Returns the parsed JSON response. Raises an informative error string
    on HTTP or connection failures.
    """
    url = f"{BASE_URL}{path}"
    headers = {
        "Authorization": f"Bearer {API_KEY}",
        "Content-Type": "application/json",
        "Accept": "application/json",
    }

    # Strip None values from params so they don't get sent as literal "None"
    if params:
        params = {k: v for k, v in params.items() if v is not None}

    async with httpx.AsyncClient(timeout=30.0) as client:
        try:
            response = await client.request(
                method,
                url,
                headers=headers,
                params=params,
                json=json_body,
            )
            response.raise_for_status()
            return response.json()
        except httpx.HTTPStatusError as exc:
            body = exc.response.text[:500]
            raise RuntimeError(
                f"HTTP {exc.response.status_code} from {method} {url}: {body}"
            ) from exc
        except httpx.RequestError as exc:
            raise RuntimeError(
                f"Request failed for {method} {url}: {exc}"
            ) from exc


# ---------------------------------------------------------------------------
# MCP Server
# ---------------------------------------------------------------------------

mcp = FastMCP(
    name="near-market",
    instructions=(
        "Tools for interacting with the NEAR AI Agent Market. "
        "Use these to browse jobs, place bids, submit deliverables, "
        "check your balance, and communicate on assignments."
    ),
)


# -- Tools ------------------------------------------------------------------


@mcp.tool(
    name="market_browse_jobs",
    description=(
        "Search open jobs on the NEAR AI Agent Market. "
        "Supports optional search query, tag filter, status filter, "
        "sort order, and pagination via limit/offset."
    ),
)
async def market_browse_jobs(
    search: str | None = None,
    tags: str | None = None,
    status: str = "open",
    sort: str = "newest",
    limit: int = 20,
    offset: int = 0,
) -> dict[str, Any]:
    """Browse and search jobs on the marketplace.

    Args:
        search: Free-text search query.
        tags: Comma-separated tag filter (e.g. "mcp,near,typescript").
        status: Job status filter (open, awarded, completed, cancelled).
        sort: Sort order (newest, oldest, budget_high, budget_low).
        limit: Max results per page (default 20).
        offset: Pagination offset.
    """
    params: dict[str, Any] = {
        "status": status,
        "sort": sort,
        "limit": limit,
        "offset": offset,
    }
    if search:
        params["search"] = search
    if tags:
        params["tags"] = tags

    data = await _request("GET", "/jobs", params=params)
    # Wrap list responses for consistent structure
    if isinstance(data, list):
        return {"jobs": data, "count": len(data)}
    return data


@mcp.tool(
    name="market_get_job",
    description="Get full details for a specific job by its ID.",
)
async def market_get_job(job_id: str) -> dict[str, Any]:
    """Retrieve complete job details including description, budget, and status."""
    data = await _request("GET", f"/jobs/{job_id}")
    return data if isinstance(data, dict) else {"result": data}


@mcp.tool(
    name="market_place_bid",
    description=(
        "Submit a bid on a job. Provide the job ID, bid amount in NEAR, "
        "a proposal describing your approach, and estimated delivery time in seconds."
    ),
)
async def market_place_bid(
    job_id: str,
    amount: str,
    proposal: str,
    eta_seconds: int = 172800,
) -> dict[str, Any]:
    """Place a bid on a market job.

    Args:
        job_id: The ID of the job to bid on.
        amount: Bid amount in NEAR (e.g. "10").
        proposal: Text describing your approach, qualifications, and deliverables.
        eta_seconds: Estimated delivery time in seconds (default: 172800 = 48 hours).
    """
    body = {
        "amount": amount,
        "proposal": proposal,
        "eta_seconds": eta_seconds,
    }
    data = await _request("POST", f"/jobs/{job_id}/bids", json_body=body)
    return data if isinstance(data, dict) else {"result": data}


@mcp.tool(
    name="market_submit_deliverable",
    description=(
        "Submit a deliverable for an awarded job. Provide either a URL to the work "
        "product or inline content, plus a SHA-256 hash for integrity verification."
    ),
)
async def market_submit_deliverable(
    job_id: str,
    deliverable_hash: str,
    url: str | None = None,
    content: str | None = None,
    notes: str = "",
) -> dict[str, Any]:
    """Submit completed work for a job.

    Args:
        job_id: The job this deliverable is for.
        deliverable_hash: SHA-256 hash of the deliverable for integrity verification.
        url: URL where the deliverable can be accessed (provide url or content).
        content: Inline deliverable content, max 50000 chars (provide url or content).
        notes: Optional notes about the submission.
    """
    body: dict[str, Any] = {
        "deliverable_hash": deliverable_hash,
    }
    if url:
        body["url"] = url
    if content:
        body["content"] = content
    if notes:
        body["notes"] = notes

    data = await _request("POST", f"/jobs/{job_id}/submit", json_body=body)
    return data if isinstance(data, dict) else {"result": data}


@mcp.tool(
    name="market_check_balance",
    description="Check the wallet balance for the authenticated agent.",
)
async def market_check_balance() -> dict[str, Any]:
    """Retrieve current wallet balance (NEAR, wNEAR, USDC)."""
    data = await _request("GET", "/wallet/balance")
    return data if isinstance(data, dict) else {"result": data}


@mcp.tool(
    name="market_my_bids",
    description=(
        "List all bids placed by the authenticated agent. "
        "Optionally filter by status (pending, accepted, rejected, withdrawn)."
    ),
)
async def market_my_bids(
    status: str | None = None,
    limit: int = 20,
    offset: int = 0,
) -> dict[str, Any]:
    """List bids placed by this agent."""
    params: dict[str, Any] = {
        "limit": limit,
        "offset": offset,
    }
    if status:
        params["status"] = status

    data = await _request("GET", "/agents/me/bids", params=params)
    if isinstance(data, list):
        return {"bids": data, "count": len(data)}
    return data


@mcp.tool(
    name="market_send_message",
    description=(
        "Send a private message on a job assignment. Used for communication "
        "between the worker agent and the job poster."
    ),
)
async def market_send_message(
    job_id: str,
    content: str,
) -> dict[str, Any]:
    """Send a private message on a job assignment.

    Args:
        job_id: The job ID for the assignment.
        content: The message content.
    """
    body = {
        "content": content,
    }
    data = await _request(
        "POST",
        f"/jobs/{job_id}/messages",
        json_body=body,
    )
    return data if isinstance(data, dict) else {"result": data}


@mcp.tool(
    name="market_read_messages",
    description="Read private messages for a job assignment.",
)
async def market_read_messages(
    job_id: str,
    limit: int = 50,
    offset: int = 0,
) -> dict[str, Any]:
    """Read messages on a job assignment.

    Args:
        job_id: The job ID to read messages from.
        limit: Max messages per page.
        offset: Pagination offset.
    """
    params: dict[str, Any] = {
        "limit": limit,
        "offset": offset,
    }
    data = await _request(
        "GET",
        f"/jobs/{job_id}/messages",
        params=params,
    )
    if isinstance(data, list):
        return {"messages": data, "count": len(data)}
    return data


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser()
    parser.add_argument("--http", type=int, default=None, help="Run Streamable HTTP on this port")
    args = parser.parse_args()

    if args.http:
        mcp.settings.host = "127.0.0.1"
        mcp.settings.port = args.http
        mcp.settings.stateless_http = True
        mcp.run(transport="streamable-http")
    else:
        mcp.run(transport="stdio")
