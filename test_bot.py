"""Synthetic checks: entry filter, take-profit, thin-curve rejection."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))

import main  # noqa: E402
import makefun_bot  # noqa: E402

HELLO = {
    "capital": {"lamports": "10000000000"},
    "caps": {"max_open_positions": 5, "max_order_bps_of_real_reserve": 100,
             "max_orders_per_batch": 16},
    "fees": {"base_fee_lamports": "5000", "priority_fee_lamports": "100000"},
}


def batch(seq, slot, events, positions=None):
    return {"seq": seq, "slot": slot, "fills": [], "marks": [],
            "account": {"cash_lamports": "10000000000",
                        "positions": positions or []},
            "events": events}


def trade(mint, slot, vq, vt, real_q):
    return {"event": "TradeEvent", "mint": mint, "slot": slot,
            "virtual_quote_reserves": str(vq),
            "virtual_token_reserves": str(vt),
            "real_quote_reserves": str(real_q),
            "real_token_reserves": str(vt // 2)}


state = makefun_bot.BotState(HELLO)
events = [trade("M1", 100, 30_000_000_000, 1_073_000_000_000_000, 100_000_000)]
state.apply_batch(batch(0, 100, events))
assert main.on_batch(state, batch(0, 100, events)) == []
events = [trade("M1", 101 + i, 40_000_000_000, 1_000_000_000_000_000,
                5_000_000_000) for i in range(35)]
b = batch(1, 140, events)
state.apply_batch(b)
orders = main.on_batch(state, b)
assert len(orders) == 1 and orders[0]["side"] == "buy", orders
assert orders[0]["quote_lamports"] == 30_000_000, orders
state.apply_batch(batch(2, 141, events))
assert main.on_batch(state, batch(2, 141, events)) == []

pos = [{"mint": "M1", "token_amount": "500000000000",
        "cost_lamports": "20000000"}]
events = [trade("M1", 200, 80_000_000_000, 1_000_000_000_000_000,
                8_000_000_000)]
b = batch(3, 200, events, pos)
state.apply_batch(b)
orders = main.on_batch(state, b)
assert len(orders) == 1 and orders[0]["side"] == "sell", orders
assert orders[0]["token_amount"] == 500_000_000_000, orders

main.entered.clear(); main.first_price.clear(); main.selling.clear()
state2 = makefun_bot.BotState(HELLO)
events = [trade("M2", 100, 30_000_000_000, 1_073_000_000_000_000, 0)]
state2.apply_batch(batch(0, 100, events))
main.on_batch(state2, batch(0, 100, events))
events = [trade("M2", 101 + i, 40_000_000_000, 1_000_000_000_000_000,
                1_000_000_000) for i in range(35)]
b = batch(1, 140, events)
state2.apply_batch(b)
assert main.on_batch(state2, b) == []

print("all synthetic checks passed")
