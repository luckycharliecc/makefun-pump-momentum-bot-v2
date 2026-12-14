"""Tighter momentum bot for the pump.fun 6-hour paper replay (Dec 13 window).

Variant of a selective-momentum idea, tuned differently on purpose:
a curve must already hold 3 to 25 SOL of real quote, show at least
30 trades, and be up at least 25% from the first price seen. Stake is
a flat 0.03 SOL, one entry per mint ever, at most the position cap.

Exits are tighter than a ride-it-out bot: sell everything at +80%
over cost, at -20% under cost, or after about 600 slots. The fast
time exit keeps round trips completing across many coins instead of
parking capital in dead curves until the final flatten.

Deterministic: events scanned in order, positions in sorted mint
order, integer cross-multiplication for every price comparison, no
randomness, no clock, no network.
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))

import makefun_bot  # noqa: E402

SOL = makefun_bot.LAMPORTS_PER_SOL
STAKE = SOL * 3 // 100       # 0.03 SOL per coin
MIN_REAL_QUOTE = 3 * SOL
MAX_REAL_QUOTE = 25 * SOL
MIN_TRADES = 30
MIN_RISE_BPS = 2500          # +25% from first seen price
TAKE_PROFIT_BPS = 8000       # +80%
STOP_LOSS_BPS = 2000         # -20%
MAX_HOLD_SLOTS = 600
SLIPPAGE_BPS = 3000

first_price = {}
entered = set()
bought_slot = {}
selling = set()


def price_risen(curve, mint):
    base_q, base_t = first_price[mint]
    if base_q <= 0 or base_t <= 0 or curve.virtual_token_reserves <= 0:
        return False
    lhs = curve.virtual_quote_reserves * base_t * 10000
    rhs = base_q * curve.virtual_token_reserves * (10000 + MIN_RISE_BPS)
    return lhs >= rhs


def exit_due(state, mint, holding):
    curve = state.curves.get(mint)
    if curve is None or curve.complete:
        return False
    if state.slot - bought_slot.get(mint, state.slot) >= MAX_HOLD_SLOTS:
        return True
    if curve.virtual_token_reserves <= 0 or holding.cost_lamports <= 0:
        return False
    value_num = holding.token_amount * curve.virtual_quote_reserves
    cost_num = holding.cost_lamports * curve.virtual_token_reserves
    if value_num * 10000 >= cost_num * (10000 + TAKE_PROFIT_BPS):
        return True
    if value_num * 10000 <= cost_num * (10000 - STOP_LOSS_BPS):
        return True
    return False


def on_batch(state, batch):
    caps = state.hello["caps"]
    orders = []
    max_orders = caps["max_orders_per_batch"]

    for event in batch["events"]:
        mint = event["mint"]
        if mint not in first_price:
            curve = state.curves.get(mint)
            if curve is not None and curve.virtual_token_reserves > 0:
                first_price[mint] = (
                    curve.virtual_quote_reserves,
                    curve.virtual_token_reserves,
                )

    for mint in sorted(state.positions):
        if len(orders) >= max_orders:
            break
        if mint in selling:
            continue
        holding = state.positions[mint]
        if exit_due(state, mint, holding):
            orders.append({
                "side": "sell",
                "mint": mint,
                "token_amount": holding.token_amount,
                "max_slippage_bps": SLIPPAGE_BPS,
            })
            selling.add(mint)

    tx = state.tx_fee_lamports()
    free = state.free_cash_lamports()
    slots = caps["max_open_positions"] - state.committed_position_count()
    seen_this_batch = set()
    for event in batch["events"]:
        if len(orders) >= max_orders or slots <= 0:
            break
        mint = event["mint"]
        if mint in seen_this_batch or mint in entered or mint in state.positions:
            continue
        seen_this_batch.add(mint)
        curve = state.curves.get(mint)
        if curve is None or curve.complete:
            continue
        if curve.trades < MIN_TRADES:
            continue
        if not (MIN_REAL_QUOTE <= curve.real_quote_reserves <= MAX_REAL_QUOTE):
            continue
        if mint not in first_price or not price_risen(curve, mint):
            continue
        if state.max_buy_lamports(mint) < STAKE:
            continue
        if free < STAKE + tx:
            continue
        orders.append({
            "side": "buy",
            "mint": mint,
            "quote_lamports": STAKE,
            "max_slippage_bps": SLIPPAGE_BPS,
        })
        entered.add(mint)
        bought_slot[mint] = state.slot
        free -= STAKE + tx
        slots -= 1
    return orders


if __name__ == "__main__":
    makefun_bot.run(on_batch)
