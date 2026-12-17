"""Polar Night SOL hourly entry: trend-filtered cross-sectional momentum.

Universe is a handful of Solana symbols on hourly bars, 72 forward hours,
10,000 USDC, max weight 25% per symbol, at least 8 trades, drawdown cap
25%, and a placement needs to beat buy-and-hold. Holding everything is
buy-and-hold minus fees, so this bot concentrates and sits in cash when
nothing trends:

- Every 6 bars it ranks symbols by 24-bar return. A symbol qualifies
  only if both its 24-bar and its 6-bar returns are positive: a day
  trend still alive in the last quarter of it, not a dead bounce.
- It holds the top 2 qualifiers at the 25% weight cap each (half the
  account at most), so a single bad symbol cannot breach the drawdown
  guardrail and cash drag is bounded.
- Rebalance sells first and buys on the next bar, because a sell's
  proceeds never fund a buy in the same reply. Kept positions are not
  resized; churn only pays the 10 bps fee plus impact.
- If nothing qualifies the target is empty and the bot holds cash,
  which beats buy-and-hold in a falling window by construction.
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))

import makefun_bars  # noqa: E402

LOOKBACK = 24
SHORT = 6
REBALANCE_EVERY = 6
TOP_N = 2
MAX_SLIPPAGE_BPS = 250

history = {}       # symbol -> list of closes (ints) by batch
entering = None    # symbols to buy on this bar, chosen last bar
next_rebalance = LOOKBACK


def ret(closes, seq, span):
    if seq - span < 0:
        return None
    then, now = closes[seq - span], closes[seq]
    if then is None or now is None or then == 0:
        return None
    return now / then - 1.0


def target(state, seq):
    ranked = []
    for item in state.hello["symbols"]:
        symbol = item["symbol"]
        closes = history.get(symbol, [])
        long_r = ret(closes, seq, LOOKBACK)
        short_r = ret(closes, seq, SHORT)
        if long_r is None or short_r is None:
            continue
        if long_r > 0 and short_r > 0:
            ranked.append((long_r + short_r, symbol))
    ranked.sort(reverse=True)
    return [symbol for _, symbol in ranked[:TOP_N]]


def buys(state, symbols):
    caps, fees = state.hello["caps"], state.hello["fees"]
    orders = []
    room = caps["max_open_positions"] - len(state.positions)
    for symbol in symbols:
        if room <= 0 or len(orders) >= caps["max_orders_per_bar"]:
            break
        if symbol in state.positions or state.close(symbol) is None:
            continue
        by_weight = caps["max_weight_bps"] * state.equity // makefun_bars.BPS
        amount = min(by_weight, state.cash)
        if amount < int(fees["min_notional_quote_units"]):
            continue
        orders.append({
            "side": "buy", "symbol": symbol,
            "notional_quote_units": amount,
            "max_slippage_bps": MAX_SLIPPAGE_BPS,
        })
        room -= 1
    return orders


def on_hello(state):
    global next_rebalance
    next_rebalance = max(LOOKBACK, state.warmup_bars)


def on_batch(state, batch):
    global entering, next_rebalance
    for item in state.hello["symbols"]:
        symbol = item["symbol"]
        history.setdefault(symbol, []).append(state.close(symbol))
    if state.warming_up:
        return []
    if entering is not None:
        orders = buys(state, entering)
        entering = None
        return orders
    if batch["seq"] < next_rebalance:
        return []
    next_rebalance = batch["seq"] + REBALANCE_EVERY
    want = target(state, batch["seq"])
    sells = [
        {"side": "sell", "symbol": symbol, "qty": holding.qty,
         "max_slippage_bps": MAX_SLIPPAGE_BPS}
        for symbol, holding in state.positions.items() if symbol not in want
    ]
    if sells:
        entering = want
        return sells
    return buys(state, want)


if __name__ == "__main__":
    makefun_bars.run(on_batch, on_hello=on_hello)
