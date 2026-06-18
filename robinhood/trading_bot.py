#!/usr/bin/env python3
"""Robinhood swing-trading bot: 20/50-day MA crossover entries with a
fixed-percentage stop-loss exit.

STRATEGY
  Entry:  Buy when a stock's 20-day SMA crosses above its 50-day SMA
          (golden cross), sized at a fixed % of account equity.
  Exit:   Sell a held position if either:
            - price has fallen STOP_LOSS_PCT below your average cost, or
            - the 20-day SMA crosses back below the 50-day SMA (trend exit)

This is unofficial software built on the reverse-engineered `robin_stocks`
API. It is not affiliated with or endorsed by Robinhood. Automated trading
carries real financial risk -- a bug here can lose you real money. Test
with DRY_RUN=true before ever setting it to false.

Setup:
    pip install -r requirements.txt
    export ROBINHOOD_USERNAME="you@example.com"
    export ROBINHOOD_PASSWORD="your-password"

Run once (e.g. from cron, once per trading day after market data settles):
    python trading_bot.py

Config below or via environment variables (env overrides the constant).
"""

import os
import sys
import time
from datetime import datetime

import pandas as pd
import robin_stocks.robinhood as rh

# ---------------------------------------------------------------------------
# Config
# ---------------------------------------------------------------------------

FAST_MA = int(os.environ.get("FAST_MA", 20))
SLOW_MA = int(os.environ.get("SLOW_MA", 50))
STOP_LOSS_PCT = float(os.environ.get("STOP_LOSS_PCT", 0.03))  # 3%
POSITION_PCT = float(os.environ.get("POSITION_PCT", 0.05))  # 5% of equity per new position
MAX_OPEN_POSITIONS = int(os.environ.get("MAX_OPEN_POSITIONS", 10))

# Set DRY_RUN=true to log intended trades without placing real orders.
DRY_RUN = os.environ.get("DRY_RUN", "false").lower() == "true"

# Fallback watchlist used if the live S&P 500 list can't be fetched.
FALLBACK_WATCHLIST = [
    "AAPL", "MSFT", "AMZN", "GOOGL", "META", "NVDA", "TSLA", "BRK.B", "JPM",
    "V", "UNH", "HD", "PG", "MA", "DIS", "PEP", "KO", "MRK", "CSCO", "ABBV",
]


# ---------------------------------------------------------------------------
# Setup
# ---------------------------------------------------------------------------

def login():
    username = os.environ.get("ROBINHOOD_USERNAME")
    password = os.environ.get("ROBINHOOD_PASSWORD")
    if not username or not password:
        sys.exit(
            "Missing credentials. Set ROBINHOOD_USERNAME and ROBINHOOD_PASSWORD "
            "environment variables before running this script."
        )
    rh.login(username=username, password=password)


def get_sp500_watchlist():
    try:
        tables = pd.read_html("https://en.wikipedia.org/wiki/List_of_S%26P_500_companies")
        tickers = tables[0]["Symbol"].str.replace(".", "-", regex=False).tolist()
        if tickers:
            return tickers
    except Exception as exc:
        print(f"Could not fetch live S&P 500 list ({exc}); using fallback watchlist.")
    return FALLBACK_WATCHLIST


# ---------------------------------------------------------------------------
# Signal logic
# ---------------------------------------------------------------------------

def get_closes(symbol, span="year"):
    historicals = rh.stocks.get_historicals(symbol, interval="day", span=span, bounds="regular")
    if not historicals:
        return None
    closes = pd.Series([float(h["close_price"]) for h in historicals])
    return closes


def crossover_signal(closes):
    """Returns 'golden' if fast MA just crossed above slow MA, 'death' if it
    just crossed below, otherwise None."""
    if closes is None or len(closes) < SLOW_MA + 1:
        return None
    fast = closes.rolling(FAST_MA).mean()
    slow = closes.rolling(SLOW_MA).mean()
    if fast.iloc[-1] > slow.iloc[-1] and fast.iloc[-2] <= slow.iloc[-2]:
        return "golden"
    if fast.iloc[-1] < slow.iloc[-1] and fast.iloc[-2] >= slow.iloc[-2]:
        return "death"
    return None


# ---------------------------------------------------------------------------
# Trading actions
# ---------------------------------------------------------------------------

def place_buy(symbol, dollar_amount):
    print(f"[BUY] {symbol}: ${dollar_amount:.2f}")
    if DRY_RUN:
        return
    rh.orders.order_buy_fractional_by_price(symbol, dollar_amount)


def place_sell(symbol, quantity, reason):
    print(f"[SELL] {symbol}: qty={quantity} reason={reason}")
    if DRY_RUN:
        return
    rh.orders.order_sell_market(symbol, quantity)


def manage_existing_positions():
    """Exit positions that hit the stop-loss or flip to a death cross."""
    holdings = rh.account.build_holdings()
    held_symbols = set()
    for symbol, data in holdings.items():
        held_symbols.add(symbol)
        avg_cost = float(data["average_buy_price"])
        current_price = float(data["price"])
        quantity = float(data["quantity"])
        loss_pct = (avg_cost - current_price) / avg_cost

        if loss_pct >= STOP_LOSS_PCT:
            place_sell(symbol, quantity, f"stop-loss ({loss_pct:.1%} below cost)")
            continue

        signal = crossover_signal(get_closes(symbol))
        if signal == "death":
            place_sell(symbol, quantity, "death cross")

    return held_symbols


def find_and_enter_new_positions(held_symbols, watchlist):
    if len(held_symbols) >= MAX_OPEN_POSITIONS:
        print(f"Already at max open positions ({MAX_OPEN_POSITIONS}); skipping new entries.")
        return

    equity = float(rh.profiles.load_portfolio_profile()["equity"])
    position_size = equity * POSITION_PCT

    for symbol in watchlist:
        if symbol in held_symbols:
            continue
        if len(held_symbols) >= MAX_OPEN_POSITIONS:
            break
        try:
            signal = crossover_signal(get_closes(symbol))
        except Exception as exc:
            print(f"Skipping {symbol}: error fetching data ({exc})")
            continue
        if signal == "golden":
            place_buy(symbol, position_size)
            held_symbols.add(symbol)


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main():
    print(f"=== Run at {datetime.now().isoformat()} (DRY_RUN={DRY_RUN}) ===")
    login()
    try:
        watchlist = get_sp500_watchlist()
        held_symbols = manage_existing_positions()
        find_and_enter_new_positions(held_symbols, watchlist)
    finally:
        rh.logout()


if __name__ == "__main__":
    main()
