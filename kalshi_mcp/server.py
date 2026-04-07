"""
Kalshi MCP Server
Exposes 6 trading tools to Claude via the Model Context Protocol.

Authentication: Kalshi RSA key-based auth (v2 API)
  - Set KALSHI_API_KEY_ID and KALSHI_PRIVATE_KEY_PATH in your environment
    (or KALSHI_PRIVATE_KEY_PEM for the raw PEM string)
  - For demo/paper trading set KALSHI_ENV=demo
"""

import os
import time
import base64
import json
import uuid
from pathlib import Path
from typing import Any

import httpx
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding
from dotenv import load_dotenv
from mcp.server.fastmcp import FastMCP

load_dotenv()

# ── Config ──────────────────────────────────────────────────────────────────

KALSHI_ENV = os.getenv("KALSHI_ENV", "prod").lower()
if KALSHI_ENV == "demo":
    BASE_URL = "https://demo-api.kalshi.co/trade-api/v2"
else:
    BASE_URL = "https://trading-api.kalshi.com/trade-api/v2"

API_KEY_ID = os.getenv("KALSHI_API_KEY_ID", "")

# Load private key — prefer PEM string, fall back to file path
_pem_str = os.getenv("KALSHI_PRIVATE_KEY_PEM", "")
_key_path = os.getenv("KALSHI_PRIVATE_KEY_PATH", "")

if _pem_str:
    _private_key = serialization.load_pem_private_key(_pem_str.encode(), password=None)
elif _key_path:
    _private_key = serialization.load_pem_private_key(
        Path(_key_path).read_bytes(), password=None
    )
else:
    _private_key = None  # Will raise on first API call if not set

# ── Auth helpers ─────────────────────────────────────────────────────────────

def _sign_request(method: str, path: str) -> dict[str, str]:
    """Return the three Kalshi auth headers for a given request."""
    if _private_key is None:
        raise RuntimeError(
            "No private key configured. Set KALSHI_PRIVATE_KEY_PEM or "
            "KALSHI_PRIVATE_KEY_PATH in your environment."
        )
    ts = str(int(time.time() * 1000))
    message = (ts + method.upper() + path).encode()
    signature = _private_key.sign(message, padding.PKCS1v15(), hashes.SHA256())
    return {
        "KALSHI-ACCESS-KEY": API_KEY_ID,
        "KALSHI-ACCESS-SIGNATURE": base64.b64encode(signature).decode(),
        "KALSHI-ACCESS-TIMESTAMP": ts,
        "Content-Type": "application/json",
    }


def _get(path: str, params: dict | None = None) -> Any:
    url = BASE_URL + path
    headers = _sign_request("GET", "/trade-api/v2" + path)
    resp = httpx.get(url, headers=headers, params=params, timeout=10)
    resp.raise_for_status()
    return resp.json()


def _post(path: str, body: dict) -> Any:
    url = BASE_URL + path
    headers = _sign_request("POST", "/trade-api/v2" + path)
    resp = httpx.post(url, headers=headers, json=body, timeout=10)
    resp.raise_for_status()
    return resp.json()


def _delete(path: str) -> Any:
    url = BASE_URL + path
    headers = _sign_request("DELETE", "/trade-api/v2" + path)
    resp = httpx.delete(url, headers=headers, timeout=10)
    resp.raise_for_status()
    return resp.json()


# ── MCP server ───────────────────────────────────────────────────────────────

mcp = FastMCP("kalshi-trading")


@mcp.tool()
def get_open_markets(
    limit: int = 50,
    cursor: str = "",
    event_ticker: str = "",
    series_ticker: str = "",
    status: str = "open",
    with_nested_markets: bool = True,
) -> str:
    """
    Return a list of active Kalshi markets with current YES/NO prices,
    volume, and close dates. Use this to scan for trading opportunities.

    Args:
        limit: Number of markets to return (max 200).
        cursor: Pagination cursor from a previous call.
        event_ticker: Filter to a specific event (e.g. 'FED-24').
        series_ticker: Filter to a series (e.g. 'FED').
        status: Market status filter — 'open', 'closed', or 'settled'.
        with_nested_markets: Include nested market data.
    """
    params: dict[str, Any] = {"limit": limit, "status": status}
    if cursor:
        params["cursor"] = cursor
    if event_ticker:
        params["event_ticker"] = event_ticker
    if series_ticker:
        params["series_ticker"] = series_ticker

    data = _get("/markets", params=params)
    markets = data.get("markets", [])

    rows = []
    for m in markets:
        yes_bid = m.get("yes_bid", "?")
        yes_ask = m.get("yes_ask", "?")
        volume = m.get("volume", 0)
        close_time = m.get("close_time", "?")
        rows.append(
            f"[{m['ticker']}] {m.get('title', '')} | "
            f"YES bid/ask: {yes_bid}/{yes_ask}¢ | "
            f"Vol: {volume:,} | Closes: {close_time}"
        )

    result = "\n".join(rows) if rows else "No markets found."
    cursor_next = data.get("cursor", "")
    if cursor_next:
        result += f"\n\nNext page cursor: {cursor_next}"
    return result


@mcp.tool()
def get_market_detail(market_id: str) -> str:
    """
    Fetch full metadata, current order book depth, and recent trade
    history for a specific market.

    Args:
        market_id: The market ticker (e.g. 'FED-24-B-T6').
    """
    market = _get(f"/markets/{market_id}")
    orderbook = _get(f"/markets/{market_id}/orderbook", params={"depth": 5})
    history = _get(f"/markets/{market_id}/trades", params={"limit": 10})

    m = market.get("market", market)
    ob = orderbook.get("orderbook", {})
    trades = history.get("trades", [])

    lines = [
        f"=== {m.get('ticker')} — {m.get('title')} ===",
        f"Status:      {m.get('status')}",
        f"YES bid/ask: {m.get('yes_bid')}¢ / {m.get('yes_ask')}¢",
        f"NO  bid/ask: {m.get('no_bid')}¢ / {m.get('no_ask')}¢",
        f"Volume:      {m.get('volume', 0):,} contracts",
        f"Open interest: {m.get('open_interest', 0):,}",
        f"Close time:  {m.get('close_time')}",
        f"Rules:       {m.get('rules_primary', '')}",
        "",
        "--- Order Book (top 5) ---",
        "YES bids: " + str(ob.get("yes", [])[:5]),
        "NO  bids: " + str(ob.get("no", [])[:5]),
        "",
        "--- Recent Trades ---",
    ]
    for t in trades[:10]:
        lines.append(
            f"  {t.get('created_time', '')[:19]}  "
            f"{t.get('taker_side','?').upper()} "
            f"{t.get('count',0)} @ {t.get('yes_price',0)}¢"
        )

    return "\n".join(lines)


@mcp.tool()
def get_portfolio() -> str:
    """
    Return current cash balance, open positions, and unrealized P&L.
    Use this before sizing any trade.
    """
    balance_data = _get("/portfolio/balance")
    positions_data = _get("/portfolio/positions", params={"limit": 100})

    balance = balance_data.get("balance", 0) / 100  # cents → dollars
    positions = positions_data.get("market_positions", [])

    lines = [f"Cash balance: ${balance:,.2f}", "", "--- Open Positions ---"]

    if not positions:
        lines.append("No open positions.")
    else:
        total_value = 0.0
        for p in positions:
            qty = p.get("position", 0)
            if qty == 0:
                continue
            side = "YES" if qty > 0 else "NO"
            contracts = abs(qty)
            market_id = p.get("market_id", "?")
            avg_price = p.get("average_yes_price" if qty > 0 else "average_no_price", 0)
            fee = p.get("fees_paid", 0) / 100
            value = contracts * avg_price / 100
            total_value += value
            lines.append(
                f"  {market_id}: {side} {contracts} contracts @ {avg_price}¢ avg "
                f"(cost ~${value:.2f}, fees ${fee:.2f})"
            )
        lines.append(f"\nTotal position value (at cost): ${total_value:,.2f}")

    return "\n".join(lines)


@mcp.tool()
def place_order(
    market_id: str,
    side: str,
    contracts: int,
    price: int,
    order_type: str = "limit",
) -> str:
    """
    Submit a limit or market order on Kalshi.

    Args:
        market_id: Market ticker (e.g. 'INXD-23DEC31-B6000').
        side:      'yes' or 'no' (case-insensitive).
        contracts: Number of contracts to buy (positive integer).
        price:     Limit price in cents (1–99). For market orders, use 99
                   for YES or 1 for NO to get best available fill.
        order_type: 'limit' (default) or 'market'.
    """
    side = side.lower()
    if side not in ("yes", "no"):
        return "Error: side must be 'yes' or 'no'."
    if contracts <= 0:
        return "Error: contracts must be a positive integer."
    if not (1 <= price <= 99):
        return "Error: price must be between 1 and 99 cents."

    body = {
        "action": "buy",
        "client_order_id": str(uuid.uuid4()),
        "count": contracts,
        "side": side,
        "ticker": market_id,
        "type": order_type,
        "yes_price": price if side == "yes" else 100 - price,
    }

    result = _post("/portfolio/orders", body)
    order = result.get("order", result)
    return (
        f"Order submitted.\n"
        f"  Order ID:  {order.get('order_id')}\n"
        f"  Status:    {order.get('status')}\n"
        f"  Market:    {order.get('ticker')}\n"
        f"  Side:      {order.get('side')}\n"
        f"  Contracts: {order.get('count')}\n"
        f"  Price:     {order.get('yes_price')}¢\n"
        f"  Filled:    {order.get('contracts_filled', 0)}"
    )


@mcp.tool()
def cancel_order(order_id: str) -> str:
    """
    Cancel a pending (unfilled or partially filled) order.

    Args:
        order_id: The order UUID returned by place_order.
    """
    result = _delete(f"/portfolio/orders/{order_id}")
    order = result.get("order", result)
    return (
        f"Cancel result:\n"
        f"  Order ID: {order.get('order_id')}\n"
        f"  Status:   {order.get('status')}\n"
        f"  Reduced:  {order.get('decrease_count', 0)} contracts removed"
    )


@mcp.tool()
def close_position(market_id: str) -> str:
    """
    Exit an existing position at the best available market price by
    placing an offsetting order for the full position size.

    Args:
        market_id: The market ticker of the position to close.
    """
    # Get current position size
    positions_data = _get("/portfolio/positions", params={"limit": 100})
    positions = positions_data.get("market_positions", [])

    pos = next((p for p in positions if p.get("market_id") == market_id), None)
    if pos is None or pos.get("position", 0) == 0:
        return f"No open position found for {market_id}."

    qty = pos["position"]
    if qty > 0:
        # Long YES → sell by buying NO at market
        side = "no"
        contracts = qty
        price = 1  # sweep the book
    else:
        # Long NO (short YES) → sell by buying YES at market
        side = "yes"
        contracts = abs(qty)
        price = 99  # sweep the book

    body = {
        "action": "buy",
        "client_order_id": str(uuid.uuid4()),
        "count": contracts,
        "side": side,
        "ticker": market_id,
        "type": "market",
        "yes_price": price if side == "yes" else 100 - price,
    }
    result = _post("/portfolio/orders", body)
    order = result.get("order", result)
    return (
        f"Close order submitted for {market_id}.\n"
        f"  Closing {contracts} {side.upper()} contracts at market.\n"
        f"  Order ID: {order.get('order_id')}\n"
        f"  Status:   {order.get('status')}\n"
        f"  Filled:   {order.get('contracts_filled', 0)}"
    )


# ── Entry point ──────────────────────────────────────────────────────────────

if __name__ == "__main__":
    mcp.run()
