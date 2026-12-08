---
title: Paper trader (crypto)
type: service
description: "Host-native paper trading for BTC/USDT 4h: Binance public candles, virtual $10k ledger in SQLite, RSI/EMA rule, Telegram alerts. No exchange keys, no vendor."
related: [services/hermes.md, hosts/sv01.md]
---

# Paper trader — BTC/USDT 4h

Host-native systemd oneshot (`paper-trader.timer`, every 5 min, User=rkruit) that runs a **paper** trading rule against real Binance price data. There is no exchange account, no API key and no vendor in the loop: prices come from Binance's public `klines` endpoint and the money is a virtual ledger.

Built to answer "does this rule do what I think it does?" without paying for a hosted bot platform.

## The rule

| | |
|---|---|
| Market | BTC/USDT spot, 4h candles |
| Entry | RSI(14) crosses **above 55** AND close > EMA(50) |
| Size | 5 % of current equity, market order at the closed candle's close |
| Exit | RSI(14) < 45 **or** +6 % take-profit **or** 3 % trailing stop from the peak |
| Costs | 0.1 % fee per side, fills at candle close |
| Start capital | $10,000 virtual |

The timer polls every 5 min, but the strategy only acts when a **new 4h candle has closed**. `last_candle_ms` in the state DB is the idempotency key, so overlapping runs, restarts and duplicate ticks can never double-trade.

## Where it lives

- Script: `/opt/sv01-config/sv01/scripts/paper_trader.py` (stdlib only — no venv, no packages).
- Units: `/opt/sv01-config/sv01/systemd/paper-trader.{service,timer}` → installed in `/etc/systemd/system`.
- State: `/var/lib/paper-trader/paper.db` (SQLite, `StateDirectory=paper-trader`), tables `state` (cash, qty, entry, peak, last candle) and `trades`.
- Alerts: Telegram via `hermes_opark_bot` (token from `~/.hermes/.env`, chat `7049024558`) — the same channel as Kuma/Beszel. One message per entry and per exit.

## Operating it

```bash
# current position, equity, rule, last 10 trades
python3 /opt/sv01-config/sv01/scripts/paper_trader.py --status

# simulate the rule over the last N days (no state writes, no alerts)
python3 /opt/sv01-config/sv01/scripts/paper_trader.py --backtest 365

# force one cycle / see the log of the last cycles
sudo systemctl start paper-trader.service
journalctl -u paper-trader.service -n 30 --no-pager

# pause / resume
sudo systemctl disable --now paper-trader.timer
sudo systemctl enable --now paper-trader.timer
```

`--db PATH` and `--no-notify` exist for tests: a scratch database plus notification off lets you exercise the whole cycle without touching the live ledger or pinging Telegram.

## Reading the results honestly

- The rule allocates **5 % per trade**, so ~95 % of the virtual portfolio sits in cash. Equity therefore moves little in either direction — a -1 % or +2 % year is not "the strategy is broken", it is the 5 % sizing.
- Compare against buy-and-hold **on the same period**, not against zero. In the 365 days to 2026-12-08 the rule returned -1.5 % while BTC did -46.9 %: the rule avoided the drawdown, but it also only had one fifth of the exposure.
- A 28 % win rate is normal for this shape (many small RSI exits, few large trend runs). Judge it on the equity curve and max drawdown, not on the win rate.
- Paper fills use the candle close with no slippage model. Real fills in thin moments are worse.

## Not this

This is not a live trader and it holds no keys. Going live would be a separate step and a separate decision: a trade-only exchange key (withdrawal disabled), a slippage model, and a position-size cap that is not "5 % of a number in a SQLite file".
