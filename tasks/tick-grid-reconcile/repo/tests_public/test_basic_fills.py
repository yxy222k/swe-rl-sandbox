from __future__ import annotations

import unittest

from grid_ledger import GridReconciler, LedgerEvent


class TestBasicFills(unittest.TestCase):
    def test_full_buy_and_sell_cycle(self) -> None:
        rec = GridReconciler(initial_cash_micro=100_000_000, initial_base_lots=0)
        rec.apply(
            LedgerEvent(
                kind="ORDER_OPEN",
                order_id="o1",
                side="BUY",
                ts_ms=1000,
                limit_qty_lots=2,
                limit_price_micro=10_000_000,
            )
        )
        self.assertEqual(rec.snapshot().locked_cash_micro, 20_000_000)

        rec.apply(
            LedgerEvent(
                kind="FILL",
                order_id="o1",
                side="BUY",
                ts_ms=1005,
                trade_id="t1",
                fill_qty_lots=2,
                fill_price_micro=10_000_000,
                fee_bps=10,
            )
        )
        snap = rec.snapshot()
        self.assertEqual(snap.base_lots, 2)
        self.assertEqual(snap.locked_cash_micro, 0)
        self.assertEqual(snap.cash_micro, 100_000_000 - 20_000_000 - 20_000)


if __name__ == "__main__":
    unittest.main()
