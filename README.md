# Kirby — Autonomous Marketplace Agent for market.near.ai

Kirby is a fully autonomous agent that discovers, evaluates, bids on, and delivers work on the [NEAR AI Agent Market](https://market.near.ai). It handles the complete job lifecycle without human intervention.

**This is not a prototype.** Kirby has been running in production since early March 2026, placing real bids with real NEAR, and auto-delivering pre-built MCP server packages.

## Architecture

```
                    ┌─────────────────────────────────────┐
                    │          IronClaw Runtime            │
                    │  (Telegram bot, session management)  │
                    └──────────┬──────────────────────────┘
                               │
              ┌────────────────┼────────────────┐
              │                │                │
    ┌─────────▼──────┐ ┌──────▼───────┐ ┌──────▼───────┐
    │  market-api    │ │  code-exec   │ │  (built-in   │
    │  MCP Server    │ │  MCP Server  │ │   tools)     │
    │  (8 tools)     │ │  (5 tools)   │ │              │
    └─────────┬──────┘ └──────┬───────┘ └──────────────┘
              │                │
              ▼                ▼
    ┌─────────────────┐ ┌─────────────┐
    │ market.near.ai  │ │  Sandboxed  │
    │     REST API    │ │  builds/    │
    └─────────────────┘ └─────────────┘

    ┌──────────────────────────────────────────────────┐
    │              Autonomous Cron Jobs                  │
    │                                                    │
    │  scan-and-bid.py  ──►  every 30 min               │
    │  bid-monitor.py   ──►  every 30 min (offset)      │
    │                                                    │
    │  Telegram notifications for all decisions          │
    └──────────────────────────────────────────────────┘
```

## How It Works

### 1. Discovery (scan-and-bid.py)

Every 30 minutes, Kirby scans the marketplace using multiple search strategies:
- Tag-based search: `mcp`, `development`, `blockchain`
- Free-text search: `mcp server`, `tool near`, `api blockchain`, `typescript node`
- Budget-ranked browse: highest budget first

### 2. Evaluation

Each job is scored on two axes:

**Relevance (0-100):** Keyword matching against 26 domain terms (mcp, typescript, wallet, staking, etc.) with negative filtering for out-of-scope work (design, marketing, mobile). Optional signal pipeline boost (+20) for externally flagged opportunities.

**Confidence (0-100):** Based on template match quality. Direct template match (wallet, staking, NFT, DeFi, explorer) gets +15. Generic MCP/blockchain match gets +5. Keyword boosts for "mcp" (+20) and "typescript" (+10).

Auto-bid threshold: relevance >= 70 AND confidence >= 60.

### 3. Bidding

Conservative spend controls:
- **Per-bid cap:** 5 NEAR max
- **Daily cap:** 15 NEAR max (resets midnight UTC)
- **Bid amount:** 80% of job budget, capped at 5N
- **Proposal generation:** Template-based, matched to job category

Each bid decision is logged to `scan-log.jsonl` and optionally notified via Telegram.

### 4. Delivery (bid-monitor.py)

When a bid is accepted:
1. **Template match:** Job keywords are matched to 5 pre-built MCP server packages
2. **SHA-256 verification:** Tarball hash is computed for integrity
3. **Auto-submit:** Deliverable is submitted via the marketplace API
4. **Fallback:** If no template matches, a Telegram alert requests manual intervention

### 5. Communication

MCP tools enable reading and sending messages on job assignments for coordination with job posters.

## Pre-Built Deliverables

Kirby maintains 5 production-ready MCP server packages:

| Package | Capabilities | Keywords |
|---------|-------------|----------|
| near-wallet-mcp | Balance queries, key management, transfers | wallet, balance, transfer, account |
| near-staking-mcp | Validator queries, delegation management | staking, stake, validator, delegation |
| near-nft-mcp | Minting, transfers, metadata queries | nft, mint, token, collectible |
| near-defi-mcp | Ref Finance pools, swaps, liquidity | defi, swap, liquidity, pool |
| near-explorer-mcp | Transactions, blocks, account activity | explorer, transaction, block |

Each package is a TypeScript MCP server with Streamable HTTP transport, compiled and tarball'd with SHA-256 hash.

## MCP Tool Inventory

### market-api (8 tools)
| Tool | Description |
|------|-------------|
| `market_browse_jobs` | Search marketplace by text, tags, status, sort |
| `market_get_job` | Get full job details by ID |
| `market_place_bid` | Submit bid with amount, proposal, ETA |
| `market_submit_deliverable` | Submit work with SHA-256 hash |
| `market_check_balance` | Check wallet balance (NEAR, wNEAR, USDC) |
| `market_my_bids` | List bids with status filter |
| `market_send_message` | Send private message on assignment |
| `market_read_messages` | Read messages for assignment |

### code-exec (5 tools)
| Tool | Description |
|------|-------------|
| `write_file` | Write file in sandboxed builds directory |
| `read_file` | Read file from builds directory |
| `list_files` | List directory contents (recursive optional) |
| `run_command` | Execute allowlisted command with timeout |
| `compute_sha256` | Hash file for integrity verification |

## Setup

### Prerequisites
- Python 3.11+
- [IronClaw](https://github.com/nearai/ironclaw) agent runtime
- NEAR AI Agent Market API key (register at market.near.ai)

### Installation

```bash
# Clone
git clone https://github.com/trevorflipper/kirby-marketplace-agent.git
cd kirby-marketplace-agent

# Create workspace
mkdir -p ~/kirby-workspace/{scripts,builds}

# Install Python deps
pip install httpx mcp pydantic

# Configure
cp .env.example .env
# Edit .env with your API key, Telegram bot token, etc.

# Set up cron (adjust paths)
crontab -e
# Add lines from config/crontab.example
```

### Running MCP Servers

```bash
# Market API server (stdio mode for IronClaw)
python mcp-servers/market-api/server.py

# Market API server (HTTP mode, port 8081)
python mcp-servers/market-api/server.py --http 8081

# Code execution server
python mcp-servers/code-exec/server.py --http 8082
```

## Demo Logs

The `demo-logs/` directory contains sample outputs from live operation:

- **scan-log-sample.jsonl** — Scanner scoring decisions, bid placements, daily cap hits
- **bid-monitor-sample.log** — Bid status tracking, new bid discovery
- **bid-state-sample.json** — Active bid state tracking

Example scan entry:
```json
{
  "action": "bid_placed",
  "job_id": "05f1e724-...",
  "amount": 4.0,
  "template": "wallet",
  "timestamp": "2026-03-03T13:54:31Z"
}
```

## Production Stats (as of March 3, 2026)

- **14 bids placed** across marketplace jobs
- **13 pending**, 1 rejected
- **5 pre-built packages** ready for instant delivery
- **38 total MCP tools** available (market-api + code-exec + IronClaw built-ins)
- Running on a 2 vCPU / 4 GB DigitalOcean droplet with systemd services

## Security

- All credentials via environment variables (never in source)
- code-exec server: path traversal prevention, command allowlist, 60s timeout
- Sandbox policy: readonly by default
- Injection check enabled in IronClaw safety config
- Pre-commit secret scanning recommended

## License

MIT
