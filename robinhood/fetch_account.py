#!/usr/bin/env python3
"""Fetch Robinhood account data: portfolio summary, positions, and order history.

Uses the unofficial `robin_stocks` library (reverse-engineered Robinhood API).
Not affiliated with or endorsed by Robinhood; use at your own risk and in
accordance with Robinhood's Terms of Service.

Setup:
    pip install robin_stocks

Credentials (read from environment, never hardcode them):
    export ROBINHOOD_USERNAME="you@example.com"
    export ROBINHOOD_PASSWORD="your-password"

If your account has MFA/2FA enabled, robin_stocks will prompt for the code
interactively at login time.

Usage:
    python fetch_account.py
"""

import os
import sys

import robin_stocks.robinhood as rh


def login():
    username = os.environ.get("ROBINHOOD_USERNAME")
    password = os.environ.get("ROBINHOOD_PASSWORD")
    if not username or not password:
        sys.exit(
            "Missing credentials. Set ROBINHOOD_USERNAME and ROBINHOOD_PASSWORD "
            "environment variables before running this script."
        )
    rh.login(username=username, password=password)


def print_portfolio_summary():
    profile = rh.profiles.load_portfolio_profile()
    print("\n=== Portfolio Summary ===")
    print(f"Equity:            {profile.get('equity')}")
    print(f"Market Value:      {profile.get('market_value')}")
    print(f"Buying Power:      {rh.profiles.load_account_profile().get('buying_power')}")
    print(f"Cash:              {profile.get('withdrawable_amount')}")


def print_positions():
    print("\n=== Current Positions ===")
    holdings = rh.account.build_holdings()
    if not holdings:
        print("No open positions.")
        return
    for symbol, data in holdings.items():
        print(
            f"{symbol}: qty={data.get('quantity')} "
            f"price={data.get('price')} "
            f"equity={data.get('equity')} "
            f"pct_change={data.get('percent_change')}"
        )


def print_order_history():
    print("\n=== Order History ===")
    orders = rh.orders.get_all_stock_orders()
    if not orders:
        print("No orders found.")
        return
    for order in orders:
        print(
            f"{order.get('created_at')}: {order.get('side')} "
            f"{order.get('quantity')} of {order.get('instrument')} "
            f"state={order.get('state')}"
        )


def main():
    login()
    try:
        print_portfolio_summary()
        print_positions()
        print_order_history()
    finally:
        rh.logout()


if __name__ == "__main__":
    main()
