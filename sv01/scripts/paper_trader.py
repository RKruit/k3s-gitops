#!/usr/bin/env python3
# paper-trader: sv01 host-native paper trading (no exchange keys, no vendor)
#
# Strategy (the one agreed for paper): BTC/USDT spot, 4h candles.
#   ENTRY  RSI(14) crosses above 55 AND close > EMA(50)  -> buy 5% of equity
#   EXIT   RSI(14) < 45  OR  +6% take-profit  OR  3% trailing stop from peak
#   Fees   0.1% per side, fills at the CLOSED candle's close price
#   Start  $10,000 virtual
#
# Price data comes from Binance's public klines endpoint (no key, no account).
# State lives in SQLite under systemd StateDirectory (/var/lib/paper-trader).
# Runs as a timer-driven oneshot: every 5 min it looks at the newest CLOSED 4h
# candle and acts at most once per candle (last_candle_ms is the idempotency
# key), so restarts and overlapping runs cannot double-trade.
#
# Modes:
#   --run        one stateful cycle (default; used by paper-trader.timer)
#   --init       mark the newest closed candle as seen, no trade (fresh start)
#   --backtest N simulate the same rule over the last N days, print stats
#   --status     print state + last trades as JSON
#   --db PATH    override the sqlite path (tests)
#   --no-notify  suppress Telegram (tests/backtests)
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
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone

SYMBOL = "BTCUSDT"
SYMBOL_LABEL = "BTC/USDT"
INTERVAL = "4h"
INTERVAL_MS = 4 * 3600 * 1000

RSI_PERIOD = 14
RSI_ENTRY = 55.0
RSI_EXIT = 45.0
EMA_PERIOD = 50
ALLOC_PCT = 5.0
TAKE_PROFIT_PCT = 6.0
TRAILING_STOP_PCT = 3.0
FEE_PCT = 0.1
START_CASH = 10000.0

DB_PATH = "/var/lib/paper-trader/paper.db"
TELEGRAM_ENV = "/home/rkruit/.hermes/.env"
TELEGRAM_CHAT = "7049024558"
KLINE_URLS = [
    "https://data-api.binance.vision/api/v3/klines",
    "https://api.binance.com/api/v3/klines",
]


# ---------------------------------------------------------------- market data

def fetch_klines(limit=500, start_ms=None):
    """Return klines as list of dicts, oldest first. Tries the public mirrors."""
    params = {"symbol": SYMBOL, "interval": INTERVAL, "limit": str(limit)}
    if start_ms is not None:
        params["startTime"] = str(start_ms)
    qs = urllib.parse.urlencode(params)
    last_err = None
    for base in KLINE_URLS:
        try:
            with urllib.request.urlopen(f"{base}?{qs}", timeout=20) as r:
                raw = json.loads(r.read().decode())
            return [
                {
                    "open_ms": int(k[0]),
                    "open": float(k[1]),
                    "high": float(k[2]),
                    "low": float(k[3]),
                    "close": float(k[4]),
                    "close_ms": int(k[6]),
                }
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

def rsi_series(closes: list[float], period: int = RSI_PERIOD) -> list:
    """Wilder RSI; None until the series is long enough."""
    out: list = [None] * len(closes)
    if len(closes) <= period:
        return out
    gains, losses = 0.0, 0.0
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


def ema_series(closes: list[float], period: int = EMA_PERIOD) -> list:
    out: list = [None] * len(closes)
    if len(closes) < period:
        return out
    seed = sum(closes[:period]) / period
    out[period - 1] = seed
    k = 2.0 / (period + 1)
    for i in range(period, len(closes)):
        out[i] = closes[i] * k + out[i - 1] * (1 - k)
    return out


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
            (START_CASH, utc_now()),
        )
        con.commit()
        row = con.execute("SELECT * FROM state WHERE id = 1").fetchone()
    return dict(row)


def db_save(con, st):
    con.execute(
        "UPDATE state SET cash=?, qty=?, entry_price=?, peak=?, entry_ms=?,"
        " last_candle_ms=?, updated_at=? WHERE id=1",
        (st["cash"], st["qty"], st["entry_price"], st["peak"], st["entry_ms"],
         st["last_candle_ms"], utc_now()),
    )
    con.commit()


def db_log_trade(con, candle_ms, side, qty, price, notional, fee, reason, equity):
    con.execute(
        "INSERT INTO trades (candle_ms, ts, side, qty, price, notional, fee,"
        " reason, equity) VALUES (?,?,?,?,?,?,?,?,?)",
        (candle_ms, utc_now(), side, qty, price, notional, fee, reason, equity),
    )
    con.commit()


# -------------------------------------------------------------------- rules

def decide(st, close, prev_rsi, cur_rsi, ema, candles_held=None):
    """Return (action, reason). action in {hold, buy, sell}."""
    in_position = st["qty"] > 1e-12
    if not in_position:
        if prev_rsi is None or cur_rsi is None or ema is None:
            return "hold", "warmup"
        if prev_rsi <= RSI_ENTRY < cur_rsi and close > ema:
            return "buy", "rsi_cross_up_55"
        return "hold", "no_entry_signal"

    entry = st["entry_price"] or close
    peak = max(st["peak"] or close, close)
    if cur_rsi is not None and cur_rsi < RSI_EXIT:
        return "sell", "rsi_below_45"
    if (close / entry - 1.0) * 100.0 >= TAKE_PROFIT_PCT:
        return "sell", f"take_profit_{TAKE_PROFIT_PCT:g}pct"
    if (close / peak - 1.0) * 100.0 <= -TRAILING_STOP_PCT:
        return "sell", f"trailing_stop_{TRAILING_STOP_PCT:g}pct"
    return "hold", "hold_position"


def apply_buy(st, candle, notional, reason):
    spend = min(notional, st["cash"])
    fee = spend * FEE_PCT / 100.0
    qty = (spend - fee) / candle["close"]
    st["cash"] -= spend
    st["qty"] = qty
    st["entry_price"] = candle["close"]
    st["peak"] = candle["close"]
    st["entry_ms"] = candle["open_ms"]
    return qty, spend, fee


def apply_sell(st, candle, reason):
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
        "chat_id": TELEGRAM_CHAT,
        "text": text,
        "disable_web_page_preview": "true",
    }).encode()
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


def cmd_init(args, con):
    rows = closed_candles(fetch_klines(limit=60))
    last = rows[-1]
    st = db_state(con)
    st["last_candle_ms"] = last["open_ms"]
    db_save(con, st)
    print(f"init: last seen candle {fmt_ts(last['open_ms'])} close={last['close']:.2f} "
          f"cash={st['cash']:.2f} qty={st['qty']:.8f}")
    return 0


def cmd_run(args, con):
    rows = closed_candles(fetch_klines(limit=400))
    if len(rows) < EMA_PERIOD + RSI_PERIOD + 2:
        print("not enough candles for warmup", file=sys.stderr)
        return 1
    candle = rows[-1]
    closes = [c["close"] for c in rows]
    rsis = rsi_series(closes)
    emas = ema_series(closes)
    st = db_state(con)

    if st["last_candle_ms"] is not None and candle["open_ms"] <= st["last_candle_ms"]:
        print(f"no new closed candle (last processed {fmt_ts(st['last_candle_ms'])})")
        return 0

    prev_rsi, cur_rsi, ema, close = rsis[-2], rsis[-1], emas[-1], candle["close"]
    if st["qty"] > 0:
        st["peak"] = max(st["peak"] or close, close)

    action, reason = decide(st, close, prev_rsi, cur_rsi, ema)
    eq_before = equity_of(st, close)
    events = []

    if action == "buy":
        notional = eq_before * ALLOC_PCT / 100.0
        qty, spend, fee = apply_buy(st, candle, notional, reason)
        eq_after = equity_of(st, close)
        db_log_trade(con, candle["open_ms"], "BUY", qty, close, spend, fee, reason, eq_after)
        events.append(
            f"BUY {SYMBOL_LABEL} {qty:.6f} @ ${close:,.2f} (${spend:,.2f}, fee ${fee:.2f})\n"
            f"reason: {reason} | RSI {prev_rsi:.1f}->{cur_rsi:.1f} | EMA50 ${ema:,.2f}\n"
            f"equity ${eq_after:,.2f}")
    elif action == "sell":
        entry = st["entry_price"] or close
        pnl_pct = (close / entry - 1.0) * 100.0
        qty, proceeds, fee = apply_sell(st, candle, reason)
        eq_after = equity_of(st, close)
        db_log_trade(con, candle["open_ms"], "SELL", qty, close, proceeds, fee, reason, eq_after)
        events.append(
            f"SELL {SYMBOL_LABEL} {qty:.6f} @ ${close:,.2f} ({pnl_pct:+.2f}% vs entry, fee ${fee:.2f})\n"
            f"reason: {reason} | RSI {cur_rsi:.1f}\n"
            f"equity ${eq_after:,.2f} (cash ${st['cash']:,.2f})")

    st["last_candle_ms"] = candle["open_ms"]
    db_save(con, st)

    eq = equity_of(st, close)
    line = (f"candle {fmt_ts(candle['open_ms'])} close ${close:,.2f} "
            f"RSI {cur_rsi:.1f} EMA50 ${ema:,.2f} -> {action}/{reason} "
            f"equity ${eq:,.2f}")
    print(line)

    if events and not args.no_notify:
        notify("Paper trader (sv01)\n" + "\n\n".join(events) +
               f"\n\nportfolio: ${eq:,.2f} | cash ${st['cash']:,.2f} | pos {st['qty']:.6f} BTC")
    return 0


def cmd_status(args, con):
    rows = closed_candles(fetch_klines(limit=60))
    last = rows[-1]
    st = db_state(con)
    eq = equity_of(st, last["close"])
    trades = [dict(r) for r in con.execute(
        "SELECT ts, side, qty, price, notional, fee, reason, equity"
        " FROM trades ORDER BY id DESC LIMIT 10").fetchall()]
    out = {
        "symbol": SYMBOL_LABEL,
        "interval": INTERVAL,
        "rule": {
            "entry": f"RSI({RSI_PERIOD}) crosses above {RSI_ENTRY:g} and close > EMA({EMA_PERIOD})",
            "exit": f"RSI < {RSI_EXIT:g} or +{TAKE_PROFIT_PCT:g}% TP or {TRAILING_STOP_PCT:g}% trailing stop",
            "allocation_pct": ALLOC_PCT,
        },
        "last_candle": fmt_ts(last["open_ms"]),
        "last_price": last["close"],
        "last_processed_candle": fmt_ts(st["last_candle_ms"]),
        "cash": round(st["cash"], 2),
        "qty": st["qty"],
        "entry_price": st["entry_price"],
        "peak": st["peak"],
        "equity": round(eq, 2),
        "return_pct": round((eq / START_CASH - 1.0) * 100.0, 3),
        "trades": trades,
    }
    print(json.dumps(out, indent=2))
    return 0


def cmd_backtest(args, con=None):
    days = args.backtest
    now_ms = int(time.time() * 1000)
    start_ms = now_ms - days * 86400 * 1000
    rows, cursor = [], start_ms
    while True:
        batch = fetch_klines(limit=1000, start_ms=cursor)
        if not batch:
            break
        rows.extend(batch)
        if len(batch) < 1000:
            break
        cursor = batch[-1]["open_ms"] + INTERVAL_MS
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
    if len(rows) < EMA_PERIOD + RSI_PERIOD + 2:
        print("not enough history", file=sys.stderr)
        return 1

    closes = [c["close"] for c in rows]
    rsis = rsi_series(closes)
    emas = ema_series(closes)
    st = {"cash": START_CASH, "qty": 0.0, "entry_price": None, "peak": None,
          "entry_ms": None, "last_candle_ms": None}
    trades, curve = [], []
    for i, candle in enumerate(rows):
        close = candle["close"]
        if st["qty"] > 0:
            st["peak"] = max(st["peak"] or close, close)
        action, reason = decide(st, close, rsis[i - 1] if i else None, rsis[i], emas[i])
        if action == "buy":
            eq = equity_of(st, close)
            qty, spend, fee = apply_buy(st, candle, eq * ALLOC_PCT / 100.0, reason)
            trades.append({"ts": fmt_ts(candle["open_ms"]), "side": "BUY", "price": close,
                           "qty": qty, "reason": reason, "fee": fee})
        elif action == "sell":
            pnl = (close / (st["entry_price"] or close) - 1.0) * 100.0
            qty, proceeds, fee = apply_sell(st, candle, reason)
            trades.append({"ts": fmt_ts(candle["open_ms"]), "side": "SELL", "price": close,
                           "qty": qty, "reason": reason, "fee": fee, "pnl_pct": round(pnl, 2)})
        curve.append(equity_of(st, close))

    final_eq = equity_of(st, rows[-1]["close"])
    peak_eq = -1e18
    max_dd = 0.0
    for v in curve:
        peak_eq = max(peak_eq, v)
        max_dd = min(max_dd, (v / peak_eq - 1.0) * 100.0)
    sells = [t for t in trades if t["side"] == "SELL"]
    wins = [t for t in sells if t.get("pnl_pct", 0) > 0]
    bh = (rows[-1]["close"] / rows[0]["close"] - 1.0) * 100.0
    stats = {
        "period": f"{fmt_ts(rows[0]['open_ms'])} .. {fmt_ts(rows[-1]['open_ms'])}",
        "candles": len(rows),
        "start_equity": START_CASH,
        "final_equity": round(final_eq, 2),
        "return_pct": round((final_eq / START_CASH - 1.0) * 100.0, 2),
        "buy_and_hold_pct": round(bh, 2),
        "closed_trades": len(sells),
        "win_rate_pct": round(100.0 * len(wins) / len(sells), 1) if sells else None,
        "max_drawdown_pct": round(max_dd, 2),
        "open_position": st["qty"] > 0,
        "trades": trades,
    }
    print(json.dumps(stats, indent=2))
    return 0


def main():
    p = argparse.ArgumentParser(description="sv01 paper trader (BTC/USDT 4h RSI/EMA)")
    g = p.add_mutually_exclusive_group()
    g.add_argument("--run", action="store_true", help="one stateful cycle")
    g.add_argument("--init", action="store_true", help="mark newest closed candle as seen")
    g.add_argument("--backtest", type=int, metavar="DAYS", help="simulate N days, print stats")
    g.add_argument("--status", action="store_true", help="print state as JSON")
    p.add_argument("--db", default=DB_PATH)
    p.add_argument("--no-notify", action="store_true")
    args = p.parse_args()

    if args.backtest:
        return cmd_backtest(args)
    con = db_connect(args.db)
    try:
        if args.status:
            return cmd_status(args, con)
        if args.init:
            return cmd_init(args, con)
        return cmd_run(args, con)
    finally:
        con.close()


if __name__ == "__main__":
    sys.exit(main())
