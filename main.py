"""Tight momentum bot for the pump.fun 6-hour paper replay.

Entry rule, all four parts required:
  * the curve already holds 3 to 25 SOL of real quote reserves,
  * at least 30 trades have printed on it,
  * the price is at least 25% above the first price this bot saw,
  * this mint has never been bought before.
Stake is a flat 0.03 SOL. One entry per mint, ever.

Exit rule, first trigger wins, sell the whole position:
  * value at least +80% over cost,
  * value at most -20% under cost,
  * 600 slots held, whatever the price is doing.
The short time exit is the point: round trips finish across many
coins instead of capital parking in a dead curve until the flatten.

Every comparison is integer cross-multiplication. No floats, no
randomness, no clock, no network, positions scanned in sorted mint
order, so the same replay always produces the same orders.
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))

import makefun_bot  # noqa: E402

SOL = makefun_bot.LAMPORTS_PER_SOL
STAKE = SOL * 3 // 100            # flat 0.03 SOL per coin
MIN_REAL_QUOTE = 3 * SOL          # curve must already hold real money
MAX_REAL_QUOTE = 25 * SOL         # but not be so big the move is over
MIN_TRADES = 30                   # enough prints to trust the price
MIN_RISE_BPS = 2500               # +25% from first seen price
TAKE_PROFIT_BPS = 8000            # sell everything at +80%
STOP_LOSS_BPS = 2000              # sell everything at -20%
MAX_HOLD_SLOTS = 600              # or after about 600 slots, win or lose
SLIPPAGE_BPS = 3000

first_price = {}                  # mint -> (virtual quote, virtual token)
entered = set()                   # mints already bought once
bought_slot = {}                  # mint -> slot of the buy order
selling = set()                   # mints with a sell already sent


def remember_first_price(state, batch):
    """Record the first reserves seen for every mint in this batch."""
    for event in batch["events"]:
        mint = event["mint"]
        if mint in first_price:
            continue
        curve = state.curves.get(mint)
        if curve is None:
            continue
        if curve.virtual_token_reserves <= 0:
            continue
        first_price[mint] = (
            curve.virtual_quote_reserves,
            curve.virtual_token_reserves,
        )


def price_risen(curve, mint):
    """True when the price is MIN_RISE_BPS above the first sighting.

    Price is virtual_quote / virtual_token, so comparing two prices
    is one cross-multiplication, scaled by 10000 for basis points.
    """
    base_quote, base_token = first_price[mint]
    if base_quote <= 0 or base_token <= 0:
        return False
    if curve.virtual_token_reserves <= 0:
        return False
    now_scaled = curve.virtual_quote_reserves * base_token * 10000
    hurdle = base_quote * curve.virtual_token_reserves
    hurdle = hurdle * (10000 + MIN_RISE_BPS)
    return now_scaled >= hurdle


def exit_due(state, mint, holding):
    """True when any of the three exit triggers has fired."""
    curve = state.curves.get(mint)
    if curve is None or curve.complete:
        return False
    held_slots = state.slot - bought_slot.get(mint, state.slot)
    if held_slots >= MAX_HOLD_SLOTS:
        return True
    if curve.virtual_token_reserves <= 0:
        return False
    if holding.cost_lamports <= 0:
        return False
    # Position value over cost, again as one cross-multiplication:
    # value / cost = (tokens * vq / vt) / cost.
    value_num = holding.token_amount * curve.virtual_quote_reserves
    cost_num = holding.cost_lamports * curve.virtual_token_reserves
    if value_num * 10000 >= cost_num * (10000 + TAKE_PROFIT_BPS):
        return True
    if value_num * 10000 <= cost_num * (10000 - STOP_LOSS_BPS):
        return True
    return False


def sell_orders(state, max_orders):
    """Whole-position sells for every holding whose exit has fired."""
    orders = []
    for mint in sorted(state.positions):
        if len(orders) >= max_orders:
            break
        if mint in selling:
            continue
        holding = state.positions[mint]
        if not exit_due(state, mint, holding):
            continue
        orders.append({
            "side": "sell",
            "mint": mint,
            "token_amount": holding.token_amount,
            "max_slippage_bps": SLIPPAGE_BPS,
        })
        selling.add(mint)
    return orders


def buy_orders(state, batch, room):
    """Flat-stake buys for curves passing all four entry filters."""
    caps = state.hello["caps"]
    fee = state.tx_fee_lamports()
    free = state.free_cash_lamports()
    slots = caps["max_open_positions"] - state.committed_position_count()
    orders = []
    seen_this_batch = set()
    for event in batch["events"]:
        if len(orders) >= room or slots <= 0:
            break
        mint = event["mint"]
        if mint in seen_this_batch:
            continue
        seen_this_batch.add(mint)
        if mint in entered or mint in state.positions:
            continue
        curve = state.curves.get(mint)
        if curve is None or curve.complete:
            continue
        if curve.trades < MIN_TRADES:
            continue
        if curve.real_quote_reserves < MIN_REAL_QUOTE:
            continue
        if curve.real_quote_reserves > MAX_REAL_QUOTE:
            continue
        if mint not in first_price:
            continue
        if not price_risen(curve, mint):
            continue
        if state.max_buy_lamports(mint) < STAKE:
            continue
        if free < STAKE + fee:
            continue
        orders.append({
            "side": "buy",
            "mint": mint,
            "quote_lamports": STAKE,
            "max_slippage_bps": SLIPPAGE_BPS,
        })
        entered.add(mint)
        bought_slot[mint] = state.slot
        free -= STAKE + fee
        slots -= 1
    return orders


def on_batch(state, batch):
    # Sells go first so a firing exit is never crowded out by buys.
    remember_first_price(state, batch)
    max_orders = state.hello["caps"]["max_orders_per_batch"]
    orders = sell_orders(state, max_orders)
    orders.extend(buy_orders(state, batch, max_orders - len(orders)))
    return orders


if __name__ == "__main__":
    makefun_bot.run(on_batch)
