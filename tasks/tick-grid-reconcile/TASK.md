# Task: `tick-grid-reconcile`

## Background

`grid_ledger` reconciles order lifecycle and trade-fill events from a spot exchange WebSocket feed into deterministic cash and base-asset balances.

Three production accounting bugs were discovered during reconnect stress tests:

1. **Duplicate Fill Replay vs Same-Millisecond Multi-Fills (`reconciler.py`)**
   WebSocket reconnects replay previously seen fills carrying the same `(order_id, trade_id)`, while aggressive sweep orders legitimately produce multiple distinct `trade_id` fills within the exact same `ts_ms`. The current deduplicator keys on `(order_id, ts_ms)` instead of `(order_id, trade_id)`, dropping valid same-millisecond fills and accepting replayed duplicates if gateway timestamps jitter.

2. **Floating-Point Drift & Maker Rebate Sign (`ticks.py`)**
   All cash balances must be tracked in exact integer **micro-quote units** (`1 quote = 1_000_000 micro_quote`), and base inventory in integer **lots**.
   - Gross notional in micro-quote for `qty_lots` at `price_micro` (per lot) is `qty_lots * price_micro`.
   - Fee in micro-quote for `fee_bps` (integer basis points, where positive = fee charged, negative = maker rebate credited; `1 bps = 1 / 10_000`) must use deterministic half-away-from-zero integer rounding:
     - For `gross = qty_lots * price_micro` and `n = abs(gross * fee_bps)`, `abs_fee = (n + 5_000) // 10_000`, signed by `fee_bps`.
   - For a `BUY` fill: cash decreases by `gross + fee`; base increases by `qty_lots`.
   - For a `SELL` fill: cash increases by `gross - fee`; base decreases by `qty_lots`.
   Currently, `compute_fill_cash_delta` uses IEEE-754 `float` division and `abs(fee_bps)`, turning negative maker rebates into positive fee charges and accumulating rounding drift.

3. **Out-of-Order Cancel vs Partial Fill Margin Release (`reconciler.py`)**
   For `BUY` limit orders, `limit_qty_lots * limit_price_micro` is reserved in `locked_cash_micro` when the order opens (`ORDER_OPEN`). Each `FILL` on that buy order releases `fill_qty_lots * limit_price_micro` from `locked_cash_micro` (note: locked reservation is always valued at the order's `limit_price_micro`, even if filled at a better price!). When `ORDER_CANCELED` arrives, only the **unfilled remaining reservation** `(limit_qty_lots - cumulative_filled_lots) * limit_price_micro` may be released—and if `ORDER_CANCELED` arrives **before** an in-flight `FILL` event in the stream, late fills up to `limit_qty_lots` must still settle cleanly without driving `locked_cash_micro` negative or double-releasing locked cash.

## Constraints

- Pure Python 3.10+ standard library only.
- Do **not** modify files outside `grid_ledger/`.

## Local Smoke Verification

```bash
python3 -m unittest discover -s tests_public -v
```
