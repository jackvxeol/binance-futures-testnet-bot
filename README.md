# Binance Futures Testnet Bot (BTCUSDT)

A minimal educational trading bot for Binance **USDT-M futures on the
TESTNET only**. It trades one pair (BTCUSDT) with a simple
dual-moving-average crossover strategy, one position at a time, fixed
small size, 1x leverage, with a stop-loss and a take-profit.

> **Testnet only — no real money, ever.** The bot hard-codes the
> testnet host `https://testnet.binancefuture.com` and refuses to run
> against any other host, including the live Binance API
> (`fapi.binance.com`). It never accepts live API keys. All trading
> happens with fake testnet funds.

## Strategy

- **Pair:** BTCUSDT, **timeframe:** 15m klines
- **Signal:** fast SMA(7) vs slow SMA(25) on closing prices
  - Golden cross (fast crosses above slow) → open a **long**
  - Death cross (fast crosses below slow) → close the long
- **Size:** 0.001 BTC per trade, **leverage:** 1x
- **Risk:** stop-loss 1%, take-profit 2% from entry
- **Modes:** dry-run by default; live testnet trading only with
  `--live` plus testnet API keys

## Quick start

```bash
# 1. Install the only dependency
pip install -r requirements.txt

# 2. Dry-run (no keys needed): fetch real testnet market data,
#    compute signals, log the orders it WOULD place
python3 bot.py --once

# 3. Loop mode: re-evaluate every 15 minutes
python3 bot.py
```

## Testnet keys (optional, for live testnet trading)

1. Create testnet API keys at
   <https://testnet.binancefuture.com> (sign in with your
   testnet account → API Management). These keys work **only** on
   the testnet and control only fake funds.
2. Export them — never write them into a file or commit them:

```bash
export BINANCE_TESTNET_API_KEY="your-testnet-key"
export BINANCE_TESTNET_API_SECRET="your-testnet-secret"
python3 bot.py --live --once
```

Without `--live` the bot stays in dry-run mode even when keys are
set. A `.env.example` file shows the variable names; a real `.env`
is git-ignored.

## Files

| File | What it is |
| --- | --- |
| `bot.py` | The bot: testnet-only guard, market data, SMA strategy, dry-run / live trading |
| `requirements.txt` | `requests` (the only dependency) |
| `.env.example` | Placeholder testnet key names (no values) |
| `LICENSE` | MIT |

## Logs

Every decision is logged with a timestamp to stdout and to `bot.log`
in the project directory.

## Disclaimer

Educational demo, not financial advice. Testnet fills, latency and
liquidity differ from live markets; a strategy that works on the
testnet may not work live. Do not risk money you cannot afford to
lose.


## Safety & risk controls

- **Testnet only, by construction:** the API base URL is hard-coded to the Binance futures testnet, so the bot cannot place orders on mainnet.
- **Dry-run by default:** without `--live` it only logs the orders it would place — no keys required, nothing is sent.
- **Small, fixed risk per trade:** 0.001 BTC size, 1x leverage, stop-loss 1% and take-profit 2% from entry.
- **Keys stay out of the repo:** testnet keys are read from environment variables; a real `.env` is git-ignored and only `.env.example` (names, no values) is committed.

## Tech stack

Python 3 · `requests` (the only dependency) · Binance USDT-M futures testnet REST API

## License

MIT — see [LICENSE](LICENSE).
