---
title: Paper trader (crypto)
type: service
description: "Host-native paper trading for BTC/USDT: Binance public candles, virtual $10k ledger in SQLite, daily dual-MA (50/200) rule, Telegram alerts. No exchange keys, no vendor."
related: [services/hermes.md, hosts/sv01.md]
---

# Paper trader — BTC/USDT

Host-native systemd oneshot (`paper-trader.timer`, every 5 min, User=rkruit) that runs a **paper** trading rule against real Binance price data. There is no exchange account, no API key and no vendor in the loop: prices come from Binance's public `klines` endpoint and the money is a virtual ledger.

Built to answer "does this rule do what I think it does?" without paying for a hosted bot platform.

## The live rule: `dual_ma`

| | |
|---|---|
| Market | BTC/USDT spot, daily candles |
| Long | daily close above **both** SMA(50) **and** SMA(200) |
| Cash | daily close below **either** average |
| Size | 100 % of the virtual balance when long |
| Costs | 0.1 % fee per side, fills at the closed candle's close |
| Start capital | $10,000 virtual |

About 12 sides a year (6 round trips, ~1.2 %/yr in fees), out of the market roughly 63 % of the time. The timer polls every 5 minutes but only acts when a **new daily candle has closed**; `last_candle_ms` in the state DB is the idempotency key, so overlapping runs, restarts and duplicate ticks cannot double-trade.

Two earlier rules remain selectable with `--strategy` and keep their own ledgers: `sma200` (long above the 200-day only) and `rsi_ema` (4h RSI/EMA with take-profit and trailing stop). Both are archived, neither is live.

## Why this rule (9 calendar years, 2018-2026)

Each year is simulated with 260 warmup candles fetched **before** the year and never traded, 100 % allocation, 0.1 %/side, fills at the daily close.

| variant | 2018 | 2019 | 2020 | 2021 | 2022 | 2023 | 2024 | 2025 | 2026 | compound | worst DD | trades |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| buy & hold | -72 % | +89 % | +301 % | +57 % | -65 % | +154 % | +112 % | -7 % | -47 % | +204 % | -81 % | 9 |
| SMA200 only | -35 % | +57 % | +174 % | -22 % | 0 % | +94 % | +74 % | -18 % | +3 % | +520 % | -64 % | 69 |
| SMA100 | -45 % | +134 % | +168 % | +75 % | -21 % | +83 % | +58 % | +4 % | +1 % | +1351 % | -57 % | 121 |
| SMA50 | -41 % | +82 % | +314 % | +123 % | -50 % | +140 % | +70 % | +4 % | +15 % | +2312 % | -54 % | 180 |
| **dual 50+200** | **-14 %** | **+62 %** | **+164 %** | **+48 %** | **0 %** | **+93 %** | **+65 %** | **-2 %** | **+17 %** | **+1893 %** | **-43 %** | **106** |
| 50/50 split (200 + 50) | -38 % | +70 % | +244 % | +51 % | -25 % | +117 % | +72 % | -7 % | +9 % | +1441 % | -46 % | 249 |

Read it honestly:

- The dual rule beats the plain SMA200 rule in 7 of 9 years, with a smaller drawdown, while sitting in cash *more* of the time. The gain comes from **exiting earlier** — in a decline the 50-day breaks before the 200-day — not from entering sooner. The obvious patch, "re-enter on a 50-day reclaim but still exit on the 200-day", was tested and is worthless: +504 % against +520 %, 167 trades instead of 69.
- The huge compound numbers are crypto's bull years compounded. Expect much less live; the -43 % drawdown is the realistic part.
- Parameter sweep 30/150 through 50/250 lands between +923 % and +2447 % with -39 % to -49 % drawdown — a plateau, not a fitted spike. The same 50/200 rule on other pairs: ETH +2600 %, BNB +8234 %, SOL +2378 %, drawdowns around -45 %.
- Differences between the good variants (dual, SMA50, split) are noise. The gap to plain SMA200 is the real finding.
- Failure mode: a sideways market stacks small losses, because every crossing of the 50-day costs a round trip. 2025 (-2 %) and 2019 (+62 % against +89 % for holding) are that failure mode in the table.
- All of it is one asset, one decade, in-sample, long-only spot. The first months of live paper results are the only real evidence.

## Where it lives

- Script: `/opt/sv01-config/sv01/scripts/paper_trader.py` (stdlib only — no venv, no packages).
- Units: `/opt/sv01-config/sv01/systemd/paper-trader.{service,timer}` → installed in `/etc/systemd/system`.
- State: `/var/lib/paper-trader/dual_ma.db` (SQLite, `StateDirectory=paper-trader`), tables `state` (cash, qty, entry, last candle) and `trades`. One database per strategy; `sma200.db`, `rsi_ema.db` and the two `*-archive-2026-12-08.db` files hold the retired ledgers.
- Alerts: Telegram via `hermes_opark_bot` (token from `~/.hermes/.env`, chat `7049024558`) — the same channel as Kuma/Beszel. One message per entry and per exit.

## Operating it

```bash
# current position, equity, rule, last 10 trades
python3 /opt/sv01-config/sv01/scripts/paper_trader.py --status

# simulate the live rule over the last N days (no state writes, no alerts)
python3 /opt/sv01-config/sv01/scripts/paper_trader.py --backtest 365

# the retired rules, for comparison
python3 /opt/sv01-config/sv01/scripts/paper_trader.py --backtest 365 --strategy sma200
python3 /opt/sv01-config/sv01/scripts/paper_trader.py --backtest 365 --strategy rsi_ema

# force one cycle / read the log
sudo systemctl start paper-trader.service
journalctl -u paper-trader.service -n 30 --no-pager

# pause / resume
sudo systemctl disable --now paper-trader.timer
sudo systemctl enable --now paper-trader.timer
```

`--db PATH` and `--no-notify` exist for tests: a scratch database plus notifications off lets you exercise the whole cycle without touching the live ledger or pinging Telegram.

## Backtest gotcha worth knowing first

A window must fetch warmup candles **before** its start and must not trade them. Without that a 200-period average is undefined for the first 200 candles, the rule sits flat, and a one-year test silently becomes a half-year test. The shipped `--backtest` does this correctly; the same mistake in a throwaway harness produced four times the real return here before it was caught.

## Not this

This is not a live trader and it holds no keys. Going live would be a separate step and a separate decision: a trade-only exchange key (withdrawal disabled), a slippage model, position sizes that survive a bad fill, and an amount of money whose loss is acceptable. A €200 account earns or loses single-digit euros a year at these percentages — it buys operational experience, not returns.
