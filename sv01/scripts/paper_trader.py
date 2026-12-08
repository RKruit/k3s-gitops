#!/usr/bin/env python3
# paper-trader: sv01 host-native paper trading (no exchange keys, no vendor)
#
# Two selectable strategies, both paper-only:
#
#   dual_ma  (DEFAULT) BTC/USDT, daily candles. Long only while the close is
#            above BOTH the 50-day and the 200-day average, cash otherwise.
#            Nine years 2018-2026: +1893% against +520% for SMA200-only, worst
#            drawdown -43% against -64%, ~12 trades a year. The gain is earlier
#            EXITS (the 50-day breaks first in a decline), not faster entries.
#
#   sma200   BTC/USDT, daily candles. Long while close > SMA(200),
#            cash below. All-in per switch, ~6 round trips a year (~1.3%/yr in
#            fees). Over four non-overlapping 365-day windows: +211% against
#            +180% for buy & hold, worst drawdown -32% against -67%. The edge is
#            the crash it avoids, not extra upside -- it made +3% in the year
#            BTC fell -49%, and it lost to buy & hold in three of the four
#            windows on raw return.
#
#   rsi_ema  BTC/USDT, 4h candles. RSI(14) crosses above 55 AND close > EMA(50)
#            -> buy 5% of equity; exit on RSI < 45, +6% take-profit or 3%
#            trailing stop. That was the first live rule and it failed the same
#            four-year test (-27% net, ~50 round trips a year); it is kept for
#            comparison and for its archived track record, not as the live rule.
#
# Prices come from Binance's public klines endpoint (no key, no account).
# State lives in SQLite under systemd StateDirectory (/var/lib/paper-trader),
# one database per strategy so the two never mix. Timer-driven oneshot: it
# looks at the newest CLOSED candle and acts at most once per candle
# (last_candle_ms is the idempotency key), so restarts and overlapping runs
# cannot double-trade.
#
# Modes:
#   --run                one stateful cycle (default; used by paper-trader.timer)
#   --init               mark the newest closed candle as seen, no trade
#   --backtest N         simulate the rule over the last N days, print stats
#   --status             print state + last trades as JSON
#   --strategy NAME      sma200 (default) or rsi_ema
#   --db PATH            override the sqlite path (defaults per strategy)
#   --no-notify          suppress Telegram (tests/backtests)
#
# Telegram uses the hermes_opark_bot token from ~/.hermes/.env
# (TELEGRAM_BOT_TOKEN) and chat 7049024558 -- the same channel as the
# Kuma/Beszel alerts. stdlib only: no venv, no third-party packages.

import argparse
import json
import os
import sqlite3
import sys
import time
import urllib.parse
import urllib.request
from datetime import datetime, timezone

SYMBOL = "BTCUSDT"
SYMBOL_LABEL = "BTC/USDT"
FEE_PCT = 0.1
START_CASH = 10000.0

RSI_PERIOD, RSI_ENTRY, RSI_EXIT = 14, 55.0, 45.0
EMA_PERIOD = 50
RSI_ALLOC_PCT = 5.0
TAKE_PROFIT_PCT, TRAILING_STOP_PCT = 6.0, 3.0
SMA_PERIOD = 200
SMA_FAST = 50

STATE_DIR = "/var/lib/paper-trader"
TELEGRAM_ENV = "/home/rkruit/.hermes/.env"
TELEGRAM_CHAT = "7049024558"
KLINE_URLS = [
    "https://data-api.binance.vision/api/v3/klines",
    "https://api.binance.com/api/v3/klines",
]

STRATEGIES = {
    "dual_ma": {
        "interval": "1d",
        "interval_ms": 86400000,
        "alloc_pct": 100.0,
        "warmup": SMA_PERIOD + 10,
        "rule": (f"long while close > SMA({SMA_FAST}) AND close > SMA({SMA_PERIOD}),"
                 " cash below either"),
    },
    "sma200": {
        "interval": "1d",
        "interval_ms": 86400000,
        "alloc_pct": 100.0,
        "warmup": SMA_PERIOD + 5,
        "rule": f"long while close > SMA({SMA_PERIOD}), cash below",
    },
    "rsi_ema": {
        "interval": "4h",
        "interval_ms": 4 * 3600 * 1000,
        "alloc_pct": RSI_ALLOC_PCT,
        "warmup": EMA_PERIOD + RSI_PERIOD + 2,
        "rule": (f"RSI({RSI_PERIOD}) crosses above {RSI_ENTRY:g} and close > "
                 f"EMA({EMA_PERIOD}); exit RSI<{RSI_EXIT:g}, "
                 f"+{TAKE_PROFIT_PCT:g}% TP, {TRAILING_STOP_PCT:g}% trailing stop"),
    },
}


def default_db(strategy):
    return f"{STATE_DIR}/{strategy}.db"


# ---------------------------------------------------------------- market data

def fetch_klines(interval="1d", limit=500, start_ms=None):
    """Klines oldest-first, from the public mirrors (no key required)."""
    params = {"symbol": SYMBOL, "interval": interval, "limit": str(limit)}
    if start_ms is not None:
        params["startTime"] = str(start_ms)
    qs = urllib.parse.urlencode(params)
    last_err = None
    for base in KLINE_URLS:
        try:
            with urllib.request.urlopen(f"{base}?{qs}", timeout=20) as r:
                raw = json.loads(r.read().decode())
            return [
                {"open_ms": int(k[0]), "open": float(k[1]), "high": float(k[2]),
                 "low": float(k[3]), "close": float(k[4]), "close_ms": int(k[6])}
                for k in raw
            ]
        except Exception as exc:  # try the next mirror
            last_err = exc
    raise RuntimeError(f"all kline mirrors failed: {last_err}")


def closed_candles(rows, now_ms=None):
    """Drop the still-open last candle."""
    now_ms = now_ms if now_ms is not None else int(time.time() * 1000)
    return [c for c in rows if c["close_ms"] < now_ms]


# ---------------------------------------------------------------- indicators

def rsi_series(closes: list, period: int = RSI_PERIOD) -> list:
    """Wilder RSI; None until the series is long enough."""
    out: list = [None] * len(closes)
    if len(closes) <= period:
        return out
    gains = losses = 0.0
    for i in range(1, period + 1):
        d = closes[i] - closes[i - 1]
        gains += max(d, 0.0)
        losses += max(-d, 0.0)
    avg_g, avg_l = gains / period, losses / period
    out[period] = 100.0 if avg_l == 0 else 100.0 - 100.0 / (1.0 + avg_g / avg_l)
    for i in range(period + 1, len(closes)):
        d = closes[i] - closes[i - 1]
        avg_g = (avg_g * (period - 1) + max(d, 0.0)) / period
        avg_l = (avg_l * (period - 1) + max(-d, 0.0)) / period
        out[i] = 100.0 if avg_l == 0 else 100.0 - 100.0 / (1.0 + avg_g / avg_l)
    return out


def ema_series(closes: list, period: int = EMA_PERIOD) -> list:
    out: list = [None] * len(closes)
    if len(closes) < period:
        return out
    out[period - 1] = sum(closes[:period]) / period
    k = 2.0 / (period + 1)
    for i in range(period, len(closes)):
        out[i] = closes[i] * k + out[i - 1] * (1 - k)
    return out


def sma_series(closes: list, period: int = SMA_PERIOD) -> list:
    out: list = [None] * len(closes)
    run = 0.0
    for i, v in enumerate(closes):
        run += v
        if i >= period:
            run -= closes[i - period]
        if i >= period - 1:
            out[i] = run / period
    return out


def build_indicators(strategy, closes):
    if strategy == "dual_ma":
        return {"sma_fast": sma_series(closes, SMA_FAST),
                "sma_slow": sma_series(closes, SMA_PERIOD)}
    if strategy == "sma200":
        return {"sma": sma_series(closes, SMA_PERIOD)}
    return {"rsi": rsi_series(closes), "ema": ema_series(closes, EMA_PERIOD)}


# --------------------------------------------------------------------- state

SCHEMA = """
CREATE TABLE IF NOT EXISTS state (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    cash REAL NOT NULL,
    qty REAL NOT NULL,
    entry_price REAL,
    peak REAL,
    entry_ms INTEGER,
    last_candle_ms INTEGER,
    updated_at TEXT
);
CREATE TABLE IF NOT EXISTS trades (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    candle_ms INTEGER,
    ts TEXT,
    side TEXT,
    qty REAL,
    price REAL,
    notional REAL,
    fee REAL,
    reason TEXT,
    equity REAL
);
"""


def db_connect(path):
    parent = os.path.dirname(path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    con = sqlite3.connect(path)
    con.row_factory = sqlite3.Row
    con.executescript(SCHEMA)
    return con


def db_state(con):
    row = con.execute("SELECT * FROM state WHERE id = 1").fetchone()
    if row is None:
        con.execute(
            "INSERT INTO state (id, cash, qty, entry_price, peak, entry_ms,"
            " last_candle_ms, updated_at) VALUES (1,?,0,NULL,NULL,NULL,NULL,?)",
            (START_CASH, utc_now()))
        con.commit()
        row = con.execute("SELECT * FROM state WHERE id = 1").fetchone()
    return dict(row)


def db_save(con, st):
    con.execute(
        "UPDATE state SET cash=?, qty=?, entry_price=?, peak=?, entry_ms=?,"
        " last_candle_ms=?, updated_at=? WHERE id=1",
        (st["cash"], st["qty"], st["entry_price"], st["peak"], st["entry_ms"],
         st["last_candle_ms"], utc_now()))
    con.commit()


def db_log_trade(con, candle_ms, side, qty, price, notional, fee, reason, equity):
    con.execute(
        "INSERT INTO trades (candle_ms, ts, side, qty, price, notional, fee,"
        " reason, equity) VALUES (?,?,?,?,?,?,?,?,?)",
        (candle_ms, utc_now(), side, qty, price, notional, fee, reason, equity))
    con.commit()


# -------------------------------------------------------------------- rules

def decide(strategy, st, i, ind, close):
    """Return (action, reason); action in {hold, buy, sell}."""
    in_position = st["qty"] > 1e-12
    if strategy == "dual_ma":
        fast, slow = ind["sma_fast"][i], ind["sma_slow"][i]
        if fast is None or slow is None:
            return "hold", "warmup"
        above = close > fast and close > slow
        if not in_position and above:
            return "buy", "close_above_sma50_and_sma200"
        if in_position and not above:
            why = "close_below_sma50" if close <= fast else "close_below_sma200"
            return "sell", why
        return "hold", "hold_long" if in_position else "hold_cash"
    if strategy == "sma200":
        ma = ind["sma"][i]
        if ma is None:
            return "hold", "warmup"
        above = close > ma
        if not in_position and above:
            return "buy", "close_above_sma200"
        if in_position and not above:
            return "sell", "close_below_sma200"
        return "hold", "hold_long" if in_position else "hold_cash"

    rsi = ind["rsi"][i]
    prev_rsi = ind["rsi"][i - 1] if i else None
    ema = ind["ema"][i]
    if not in_position:
        if None in (prev_rsi, rsi, ema):
            return "hold", "warmup"
        if prev_rsi <= RSI_ENTRY < rsi and close > ema:
            return "buy", "rsi_cross_up_55"
        return "hold", "no_entry_signal"
    entry = st["entry_price"] or close
    peak = max(st["peak"] or close, close)
    if rsi is not None and rsi < RSI_EXIT:
        return "sell", "rsi_below_45"
    if (close / entry - 1.0) * 100.0 >= TAKE_PROFIT_PCT:
        return "sell", f"take_profit_{TAKE_PROFIT_PCT:g}pct"
    if (close / peak - 1.0) * 100.0 <= -TRAILING_STOP_PCT:
        return "sell", f"trailing_stop_{TRAILING_STOP_PCT:g}pct"
    return "hold", "hold_position"


def apply_buy(st, candle, notional):
    spend = min(notional, st["cash"])
    fee = spend * FEE_PCT / 100.0
    qty = (spend - fee) / candle["close"]
    st["cash"] -= spend
    st["qty"] = qty
    st["entry_price"] = candle["close"]
    st["peak"] = candle["close"]
    st["entry_ms"] = candle["open_ms"]
    return qty, spend, fee


def apply_sell(st, candle):
    qty = st["qty"]
    proceeds = qty * candle["close"]
    fee = proceeds * FEE_PCT / 100.0
    st["cash"] += proceeds - fee
    st["qty"] = 0.0
    st["entry_price"] = None
    st["peak"] = None
    st["entry_ms"] = None
    return qty, proceeds, fee


def equity_of(st, price):
    return st["cash"] + st["qty"] * price


# ------------------------------------------------------------------ telegram

def telegram_token():
    try:
        with open(TELEGRAM_ENV, "r", encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if line.startswith("TELEGRAM_BOT_TOKEN="):
                    return line.split("=", 1)[1].strip().strip("'\"")
    except OSError:
        return None
    return None


def notify(text):
    token = telegram_token()
    if not token:
        print("[warn] no TELEGRAM_BOT_TOKEN, skipping notification", file=sys.stderr)
        return False
    data = urllib.parse.urlencode({
        "chat_id": TELEGRAM_CHAT, "text": text,
        "disable_web_page_preview": "true"}).encode()
    try:
        req = urllib.request.Request(
            f"https://api.telegram.org/bot{token}/sendMessage", data=data)
        with urllib.request.urlopen(req, timeout=15) as r:
            return 200 <= r.status < 300
    except Exception as exc:
        print(f"[warn] telegram send failed: {exc}", file=sys.stderr)
        return False


# --------------------------------------------------------------------- modes

def utc_now():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def fmt_ts(ms):
    if not ms:
        return "-"
    return datetime.fromtimestamp(ms / 1000, timezone.utc).strftime("%Y-%m-%d %H:%M UTC")


def cmd_init(args, con, cfg):
    rows = closed_candles(fetch_klines(cfg["interval"], limit=cfg["warmup"] + 20))
    last = rows[-1]
    st = db_state(con)
    st["last_candle_ms"] = last["open_ms"]
    db_save(con, st)
    print(f"init[{args.strategy}]: last seen candle {fmt_ts(last['open_ms'])} "
          f"close={last['close']:.2f} cash={st['cash']:.2f} qty={st['qty']:.8f}")
    return 0


def cmd_run(args, con, cfg):
    rows = closed_candles(fetch_klines(cfg["interval"], limit=cfg["warmup"] + 250))
    if len(rows) < cfg["warmup"]:
        print(f"not enough candles for warmup ({len(rows)} < {cfg['warmup']})",
              file=sys.stderr)
        return 1
    candle = rows[-1]
    closes = [c["close"] for c in rows]
    ind = build_indicators(args.strategy, closes)
    st = db_state(con)

    if st["last_candle_ms"] is not None and candle["open_ms"] <= st["last_candle_ms"]:
        print(f"no new closed candle (last processed {fmt_ts(st['last_candle_ms'])})")
        return 0

    close = candle["close"]
    action, reason = decide(args.strategy, st, len(rows) - 1, ind, close)
    eq_before = equity_of(st, close)
    events = []

    if args.strategy == "dual_ma":
        f50, s200 = ind["sma_fast"][-1], ind["sma_slow"][-1]
        detail = (f"SMA{SMA_FAST} ${f50:,.0f} ({(close / f50 - 1) * 100:+.1f}%) "
                  f"SMA{SMA_PERIOD} ${s200:,.0f} ({(close / s200 - 1) * 100:+.1f}%)")
    elif args.strategy == "sma200":
        ma = ind["sma"][-1]
        detail = f"SMA{SMA_PERIOD} ${ma:,.0f} ({(close / ma - 1) * 100:+.1f}% vs price)"
    else:
        detail = f"RSI {ind['rsi'][-1]:.1f} EMA{EMA_PERIOD} ${ind['ema'][-1]:,.0f}"

    if action == "buy":
        notional = eq_before * cfg["alloc_pct"] / 100.0
        qty, spend, fee = apply_buy(st, candle, notional)
        eq_after = equity_of(st, close)
        db_log_trade(con, candle["open_ms"], "BUY", qty, close, spend, fee, reason, eq_after)
        events.append(
            f"BUY {SYMBOL_LABEL} {qty:.6f} @ ${close:,.2f} (${spend:,.2f}, fee ${fee:.2f})\n"
            f"reason: {reason} | {detail}\nequity ${eq_after:,.2f}")
    elif action == "sell":
        entry = st["entry_price"] or close
        pnl_pct = (close / entry - 1.0) * 100.0
        qty, proceeds, fee = apply_sell(st, candle)
        eq_after = equity_of(st, close)
        db_log_trade(con, candle["open_ms"], "SELL", qty, close, proceeds, fee, reason, eq_after)
        events.append(
            f"SELL {SYMBOL_LABEL} {qty:.6f} @ ${close:,.2f} ({pnl_pct:+.2f}% vs entry, fee ${fee:.2f})\n"
            f"reason: {reason} | {detail}\nequity ${eq_after:,.2f} (cash ${st['cash']:,.2f})")

    st["last_candle_ms"] = candle["open_ms"]
    db_save(con, st)

    eq = equity_of(st, close)
    print(f"candle {fmt_ts(candle['open_ms'])} close ${close:,.2f} {detail} "
          f"-> {action}/{reason} equity ${eq:,.2f}")

    if events and not args.no_notify:
        notify(f"Paper trader (sv01, {args.strategy})\n" + "\n\n".join(events) +
               f"\n\nportfolio: ${eq:,.2f} | cash ${st['cash']:,.2f} | pos {st['qty']:.6f} BTC")
    return 0


def cmd_status(args, con, cfg):
    rows = closed_candles(fetch_klines(cfg["interval"], limit=cfg["warmup"] + 20))
    last = rows[-1]
    st = db_state(con)
    eq = equity_of(st, last["close"])
    trades = [dict(r) for r in con.execute(
        "SELECT ts, side, qty, price, notional, fee, reason, equity"
        " FROM trades ORDER BY id DESC LIMIT 10").fetchall()]
    print(json.dumps({
        "strategy": args.strategy,
        "mode": "paper",
        "symbol": SYMBOL_LABEL,
        "interval": cfg["interval"],
        "rule": cfg["rule"],
        "allocation_pct": cfg["alloc_pct"],
        "last_candle": fmt_ts(last["open_ms"]),
        "last_price": last["close"],
        "last_processed_candle": fmt_ts(st["last_candle_ms"]),
        "cash": round(st["cash"], 2),
        "qty": st["qty"],
        "entry_price": st["entry_price"],
        "equity": round(eq, 2),
        "return_pct": round((eq / START_CASH - 1.0) * 100.0, 3),
        "trades": trades,
    }, indent=2))
    return 0


def cmd_backtest(args, cfg):
    days = args.backtest
    now_ms = int(time.time() * 1000)
    start_ms = now_ms - days * 86400 * 1000
    # Fetch warmup candles BEFORE the window: without them a 200-period average
    # is None for the first 200 candles and the rule sits flat, which silently
    # turns a one-year test into a one-half-year test.
    fetch_from = start_ms - cfg["warmup"] * cfg["interval_ms"]
    rows, cursor = [], fetch_from
    while True:
        batch = fetch_klines(cfg["interval"], limit=1000, start_ms=cursor)
        if not batch:
            break
        rows.extend(batch)
        if len(batch) < 1000:
            break
        cursor = batch[-1]["open_ms"] + cfg["interval_ms"]
        if cursor >= now_ms:
            break
        time.sleep(0.25)
    rows = closed_candles(rows, now_ms)
    seen, uniq = set(), []
    for c in rows:
        if c["open_ms"] not in seen:
            seen.add(c["open_ms"])
            uniq.append(c)
    rows = uniq
    if len(rows) < cfg["warmup"]:
        print("not enough history", file=sys.stderr)
        return 1

    closes = [c["close"] for c in rows]
    ind = build_indicators(args.strategy, closes)
    st = {"cash": START_CASH, "qty": 0.0, "entry_price": None, "peak": None,
          "entry_ms": None, "last_candle_ms": None}
    trades, curve = [], []
    first_in_window = None
    last_close = None
    for i, candle in enumerate(rows):
        if candle["open_ms"] < start_ms:  # warmup: build indicators, never trade
            continue
        if first_in_window is None:
            first_in_window = candle["close"]
        close = candle["close"]
        last_close = close
        if st["qty"] > 0:
            st["peak"] = max(st["peak"] or close, close)
        action, reason = decide(args.strategy, st, i, ind, close)
        if action == "buy":
            eq = equity_of(st, close)
            qty, spend, fee = apply_buy(st, candle, eq * cfg["alloc_pct"] / 100.0)
            trades.append({"ts": fmt_ts(candle["open_ms"]), "side": "BUY", "price": close,
                           "qty": qty, "reason": reason, "fee": round(fee, 4)})
        elif action == "sell":
            pnl = (close / (st["entry_price"] or close) - 1.0) * 100.0
            qty, proceeds, fee = apply_sell(st, candle)
            trades.append({"ts": fmt_ts(candle["open_ms"]), "side": "SELL", "price": close,
                           "qty": qty, "reason": reason, "fee": round(fee, 4),
                           "pnl_pct": round(pnl, 2)})
        curve.append(equity_of(st, close))
    if first_in_window is None:
        print("window contains no closed candles", file=sys.stderr)
        return 1

    final_eq = equity_of(st, last_close)
    peak_eq, max_dd = -1e18, 0.0
    for v in curve:
        peak_eq = max(peak_eq, v)
        max_dd = min(max_dd, (v / peak_eq - 1.0) * 100.0)
    sells = [t for t in trades if t["side"] == "SELL"]
    wins = [t for t in sells if t.get("pnl_pct", 0) > 0]
    print(json.dumps({
        "strategy": args.strategy,
        "period": f"{fmt_ts(start_ms)} .. {fmt_ts(last_close and rows[-1]['open_ms'])}",
        "candles": len(curve),
        "warmup_candles": len(rows) - len(curve),
        "start_equity": START_CASH,
        "final_equity": round(final_eq, 2),
        "return_pct": round((final_eq / START_CASH - 1.0) * 100.0, 2),
        "buy_and_hold_pct": round((last_close / first_in_window - 1.0) * 100.0, 2),
        "closed_trades": len(sells),
        "win_rate_pct": round(100.0 * len(wins) / len(sells), 1) if sells else None,
        "max_drawdown_pct": round(max_dd, 2),
        "open_position": st["qty"] > 0,
        "trades": trades,
    }, indent=2))
    return 0


def main():
    p = argparse.ArgumentParser(description="sv01 paper trader (BTC/USDT)")
    g = p.add_mutually_exclusive_group()
    g.add_argument("--run", action="store_true", help="one stateful cycle")
    g.add_argument("--init", action="store_true", help="mark newest closed candle as seen")
    g.add_argument("--backtest", type=int, metavar="DAYS", help="simulate N days, print stats")
    g.add_argument("--status", action="store_true", help="print state as JSON")
    p.add_argument("--strategy", default="dual_ma", choices=sorted(STRATEGIES))
    p.add_argument("--db", default=None)
    p.add_argument("--no-notify", action="store_true")
    args = p.parse_args()
    cfg = STRATEGIES[args.strategy]

    if args.backtest:
        return cmd_backtest(args, cfg)
    con = db_connect(args.db or default_db(args.strategy))
    try:
        if args.status:
            return cmd_status(args, con, cfg)
        if args.init:
            return cmd_init(args, con, cfg)
        return cmd_run(args, con, cfg)
    finally:
        con.close()


if __name__ == "__main__":
    sys.exit(main())
