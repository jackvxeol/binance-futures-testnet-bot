#!/usr/bin/env python3
"""
binance-futures-testnet-bot
===========================
A minimal educational Binance USDT-M futures trading bot that runs
**only** against the Binance futures TESTNET.

    https://testnet.binancefuture.com

It never touches the live Binance API (fapi.binance.com), never uses
real funds and never accepts live API keys. Testnet API keys are read
from the environment (BINANCE_TESTNET_API_KEY /
BINANCE_TESTNET_API_SECRET). With no keys set, the bot runs in
--dry-run mode: it fetches real testnet market data, computes its
signals and logs the orders it WOULD place, placing nothing.

Strategy
--------
Dual simple-moving-average crossover on 15m BTCUSDT klines:
fast SMA(7) vs slow SMA(25). Golden cross -> open a long, death
cross -> close it. One position at a time, fixed quantity 0.001 BTC,
leverage 1x, stop-loss 1%, take-profit 2%.

This is an educational demo, not financial advice.
"""

import argparse
import hashlib
import hmac
import json
import logging
import os
import sys
import time
import urllib.parse

import requests

# ----------------------------------------------------------------------
# Testnet-only guard
# ----------------------------------------------------------------------
TESTNET_BASE_URL = "https://testnet.binancefuture.com"
TESTNET_HOST = "testnet.binancefuture.com"

# Any of these hosts would mean live trading - refuse them outright.
FORBIDDEN_HOSTS = {
    "fapi.binance.com",
    "api.binance.com",
    "api1.binance.com",
    "api2.binance.com",
    "api3.binance.com",
    "api4.binance.com",
}


def validate_base_url(url: str) -> str:
    """Refuse to run unless the base URL is exactly the testnet host."""
    host = urllib.parse.urlparse(url).hostname
    if host != TESTNET_HOST:
        raise SystemExit(
            "REFUSING TO RUN: base URL host is %r, not the Binance "
            "futures testnet host %r. This bot is testnet-only and "
            "will never run against mainnet." % (host, TESTNET_HOST)
        )
    if host in FORBIDDEN_HOSTS:  # unreachable, kept as a second line of defence
        raise SystemExit("REFUSING TO RUN: %r is a live Binance host." % host)
    return url.rstrip("/")


BASE_URL = validate_base_url(os.environ.get("BINANCE_TESTNET_BASE_URL", TESTNET_BASE_URL))

# ----------------------------------------------------------------------
# Strategy constants
# ----------------------------------------------------------------------
SYMBOL = "BTCUSDT"
KLINE_INTERVAL = "15m"
FAST_PERIOD = 7
SLOW_PERIOD = 25
QUANTITY = 0.001          # BTC per trade
LEVERAGE = 1
STOP_LOSS_PCT = 0.01      # 1%
TAKE_PROFIT_PCT = 0.02    # 2%
RECV_WINDOW = 5000

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
    handlers=[
        logging.StreamHandler(sys.stdout),
        logging.FileHandler(os.path.join(os.path.dirname(__file__), "bot.log")),
    ],
)
log = logging.getLogger("testnet-bot")


# ----------------------------------------------------------------------
# Binance client (public + signed testnet endpoints)
# ----------------------------------------------------------------------
class TestnetClient:
    def __init__(self, api_key: str = "", api_secret: str = ""):
        self.api_key = api_key
        self.api_secret = api_secret
        self.session = requests.Session()
        self.session.headers.update({"User-Agent": "binance-futures-testnet-bot/1.0"})

    def public_get(self, path: str, params: dict | None = None) -> dict | list:
        url = BASE_URL + path
        resp = self.session.get(url, params=params or {}, timeout=15)
        resp.raise_for_status()
        return resp.json()

    def _sign(self, params: dict) -> dict:
        params = dict(params)
        params["timestamp"] = int(time.time() * 1000)
        params["recvWindow"] = RECV_WINDOW
        query = urllib.parse.urlencode(params)
        signature = hmac.new(
            self.api_secret.encode(), query.encode(), hashlib.sha256
        ).hexdigest()
        params["signature"] = signature
        return params

    def signed(self, method: str, path: str, params: dict | None = None) -> dict | list:
        if not self.api_key or not self.api_secret:
            raise RuntimeError("signed endpoint called without testnet API keys")
        url = BASE_URL + path
        headers = {"X-MBX-APIKEY": self.api_key}
        signed_params = self._sign(params or {})
        if method == "GET":
            resp = self.session.get(url, params=signed_params, headers=headers, timeout=15)
        elif method == "POST":
            resp = self.session.post(url, params=signed_params, headers=headers, timeout=15)
        elif method == "DELETE":
            resp = self.session.delete(url, params=signed_params, headers=headers, timeout=15)
        else:
            raise ValueError("unsupported method %r" % method)
        resp.raise_for_status()
        return resp.json()

    # -- public ---------------------------------------------------------
    def ping(self) -> dict:
        return self.public_get("/fapi/v1/ping")

    def server_time(self) -> dict:
        return self.public_get("/fapi/v1/time")

    def ticker_price(self, symbol: str = SYMBOL) -> dict:
        return self.public_get("/fapi/v1/ticker/price", {"symbol": symbol})

    def klines(self, symbol: str = SYMBOL, interval: str = KLINE_INTERVAL,
               limit: int = 30) -> list:
        return self.public_get("/fapi/v1/klines",
                               {"symbol": symbol, "interval": interval, "limit": limit})

    # -- signed (live testnet trading only) ------------------------------
    def set_leverage(self, symbol: str = SYMBOL, leverage: int = LEVERAGE) -> dict:
        return self.signed("POST", "/fapi/v1/leverage",
                           {"symbol": symbol, "leverage": leverage})

    def position_risk(self, symbol: str = SYMBOL) -> list:
        return self.signed("GET", "/fapi/v1/positionRisk", {"symbol": symbol})

    def place_order(self, side: str, quantity: float = QUANTITY,
                    symbol: str = SYMBOL) -> dict:
        return self.signed("POST", "/fapi/v1/order", {
            "symbol": symbol, "side": side, "type": "MARKET", "quantity": quantity,
        })

    def close_position(self, side: str, quantity: float = QUANTITY,
                       symbol: str = SYMBOL) -> dict:
        return self.signed("POST", "/fapi/v1/order", {
            "symbol": symbol, "side": side, "type": "MARKET",
            "quantity": quantity, "reduceOnly": "true",
        })


# ----------------------------------------------------------------------
# Strategy
# ----------------------------------------------------------------------
def sma(values: list[float], period: int) -> float:
    return sum(values[-period:]) / period


def evaluate(closes: list[float]) -> dict:
    """Compute SMAs on closed candles and detect a crossover.

    Returns the latest fast/slow SMA values and a signal:
    'golden' (fast crossed above slow), 'death' (fast crossed below
    slow) or 'none'.
    """
    if len(closes) < SLOW_PERIOD + 1:
        raise ValueError(
            "need at least %d closed candles, got %d" % (SLOW_PERIOD + 1, len(closes))
        )
    fast_now = sma(closes, FAST_PERIOD)
    slow_now = sma(closes, SLOW_PERIOD)
    fast_prev = sma(closes[:-1], FAST_PERIOD)
    slow_prev = sma(closes[:-1], SLOW_PERIOD)
    if fast_prev <= slow_prev and fast_now > slow_now:
        signal = "golden"
    elif fast_prev >= slow_prev and fast_now < slow_now:
        signal = "death"
    else:
        signal = "none"
    return {"fast": fast_now, "slow": slow_now, "signal": signal}


# ----------------------------------------------------------------------
# One evaluation cycle
# ----------------------------------------------------------------------
def run_cycle(client: TestnetClient, dry_run: bool, simulated_position: dict) -> dict:
    """Fetch data, evaluate the strategy and act (or log what would happen).

    simulated_position is only used in dry-run mode: {"side": None|"LONG",
    "entry": float|None}. In live mode the real position is read from
    the testnet account.
    """
    log.info("=== signal evaluation cycle: %s %s ===", SYMBOL, KLINE_INTERVAL)

    # Public market data (works without keys).
    time_info = client.server_time()
    log.info("testnet server time: %s", time_info.get("serverTime"))
    ticker = client.ticker_price()
    price = float(ticker["price"])
    log.info("BTCUSDT last price: %s", ticker["price"])

    klines = client.klines(limit=30)
    # The last kline is the still-open current candle; only use closed ones.
    closed = [float(k[4]) for k in klines if k[6] <= int(time.time() * 1000)]
    closes = closed if closed else [float(k[4]) for k in klines[:-1]]
    log.info("closed 15m candles fetched: %d", len(closes))

    result = evaluate(closes)
    log.info("SMA(%d)=%.2f  SMA(%d)=%.2f  signal=%s",
             FAST_PERIOD, result["fast"], SLOW_PERIOD, result["slow"], result["signal"])

    # Current position: real in live mode, simulated in dry-run mode.
    if dry_run:
        position_side = simulated_position["side"]
        entry_price = simulated_position["entry"]
    else:
        risk = client.position_risk()
        pos = next((p for p in risk if p["symbol"] == SYMBOL), None)
        amt = float(pos["positionAmt"]) if pos else 0.0
        position_side = "LONG" if amt > 0 else ("SHORT" if amt < 0 else None)
        entry_price = float(pos["entryPrice"]) if pos and amt else None
    log.info("current position: %s (entry %s)", position_side, entry_price)

    action = "hold"
    if position_side is None and result["signal"] == "golden":
        action = "open_long"
    elif position_side == "LONG" and result["signal"] == "death":
        action = "close_long"
    elif position_side == "LONG" and entry_price:
        if price <= entry_price * (1 - STOP_LOSS_PCT):
            action = "stop_loss"
            log.info("stop-loss hit: price %.2f <= entry %.2f * %.2f",
                     price, entry_price, 1 - STOP_LOSS_PCT)
        elif price >= entry_price * (1 + TAKE_PROFIT_PCT):
            action = "take_profit"
            log.info("take-profit hit: price %.2f >= entry %.2f * %.2f",
                     price, entry_price, 1 + TAKE_PROFIT_PCT)

    if action == "hold":
        log.info("decision: HOLD - no trade")
    elif action == "open_long":
        if dry_run:
            log.info("decision: WOULD OPEN LONG %.3f BTC @ ~%.2f "
                     "(golden cross, leverage %dx) - dry run, no order placed",
                     QUANTITY, price, LEVERAGE)
            simulated_position["side"] = "LONG"
            simulated_position["entry"] = price
        else:
            client.set_leverage()
            order = client.place_order("BUY")
            log.info("decision: OPENED LONG %.3f BTC - order %s", QUANTITY, order)
    else:  # close_long / stop_loss / take_profit
        reason = {"close_long": "death cross",
                  "stop_loss": "stop-loss 1%",
                  "take_profit": "take-profit 2%"}[action]
        if dry_run:
            log.info("decision: WOULD CLOSE LONG %.3f BTC @ ~%.2f (%s) "
                     "- dry run, no order placed", QUANTITY, price, reason)
            simulated_position["side"] = None
            simulated_position["entry"] = None
        else:
            order = client.close_position("SELL")
            log.info("decision: CLOSED LONG %.3f BTC (%s) - order %s",
                     QUANTITY, reason, order)

    return {"price": price, "fast": result["fast"], "slow": result["slow"],
            "signal": result["signal"], "action": action,
            "position": simulated_position if dry_run else position_side}


# ----------------------------------------------------------------------
# Entry point
# ----------------------------------------------------------------------
def main() -> int:
    parser = argparse.ArgumentParser(
        description="Minimal Binance USDT-M futures TESTNET bot (BTCUSDT, SMA crossover)."
    )
    parser.add_argument("--live", action="store_true",
                        help="place real orders on the TESTNET (requires testnet API keys)")
    parser.add_argument("--dry-run", action="store_true",
                        help="log what would be traded without placing any order (default when no keys)")
    parser.add_argument("--once", action="store_true",
                        help="run a single signal-evaluation cycle and exit")
    parser.add_argument("--interval", type=int, default=900,
                        help="seconds between cycles in loop mode (default 900 = 15m)")
    args = parser.parse_args()

    api_key = os.environ.get("BINANCE_TESTNET_API_KEY", "")
    api_secret = os.environ.get("BINANCE_TESTNET_API_SECRET", "")

    if args.live:
        if not api_key or not api_secret:
            log.error("live mode needs BINANCE_TESTNET_API_KEY and "
                      "BINANCE_TESTNET_API_SECRET set in the environment")
            return 2
        dry_run = False
        log.info("LIVE TESTNET mode: orders WILL be placed on the testnet (fake funds only)")
    else:
        dry_run = True
        if api_key and api_secret:
            log.info("testnet keys present but --live not given: staying in DRY-RUN mode")
        else:
            log.info("no testnet API keys in environment: DRY-RUN mode (market data only)")

    log.info("venue: %s (testnet only - mainnet is refused by design)", BASE_URL)
    client = TestnetClient(api_key, api_secret)

    try:
        client.ping()
        log.info("testnet ping OK")
    except Exception as exc:  # noqa: BLE001 - report and exit, don't crash with a traceback
        log.error("cannot reach testnet: %s", exc)
        return 1

    simulated_position = {"side": None, "entry": None}
    run_cycle(client, dry_run, simulated_position)
    if args.once:
        return 0
    log.info("loop mode: evaluating every %d seconds (Ctrl+C to stop)", args.interval)
    try:
        while True:
            time.sleep(args.interval)
            run_cycle(client, dry_run, simulated_position)
    except KeyboardInterrupt:
        log.info("stopped by user")
        return 0


if __name__ == "__main__":
    sys.exit(main())
