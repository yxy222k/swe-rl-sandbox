from __future__ import annotations

import random
import unittest

from grid_ledger import GridReconciler, LedgerEvent, compute_fee_micro


class TestHiddenConservationInvariants(unittest.TestCase):
    def test_same_millisecond_distinct_trades_and_reconnect_replay_idempotence(self) -> None:
        rec = GridReconciler(initial_cash_micro=500_000_000, initial_base_lots=0)
        open_ev = LedgerEvent(
            kind="ORDER_OPEN",
            order_id="ord-sweep",
            side="BUY",
            ts_ms=2000,
            limit_qty_lots=10,
            limit_price_micro=10_000_000,
        )
        # Two distinct trades in the exact same millisecond (ts_ms=2001)
        f1 = LedgerEvent(
            kind="FILL",
            order_id="ord-sweep",
            side="BUY",
            ts_ms=2001,
            trade_id="tr-101",
            fill_qty_lots=4,
            fill_price_micro=9_900_000,
            fee_bps=5,
        )
        f2 = LedgerEvent(
            kind="FILL",
            order_id="ord-sweep",
            side="BUY",
            ts_ms=2001,
            trade_id="tr-102",
            fill_qty_lots=6,
            fill_price_micro=9_950_000,
            fee_bps=5,
        )
        # Reconnect replay of tr-101 with gateway timestamp jitter (ts_ms=2055)
        f1_replay = LedgerEvent(
            kind="FILL",
            order_id="ord-sweep",
            side="BUY",
            ts_ms=2055,
            trade_id="tr-101",
            fill_qty_lots=4,
            fill_price_micro=9_900_000,
            fee_bps=5,
        )

        for ev in (open_ev, f1, f2, f1_replay):
            rec.apply(ev)

        snap = rec.snapshot()
        self.assertEqual(snap.base_lots, 10)
        self.assertEqual(snap.locked_cash_micro, 0)

    def test_large_notional_exact_integer_rounding_and_maker_rebate(self) -> None:
        # Large notional above 2^53 where IEEE-754 float loses low-order integer bits
        gross = (1 << 54) + 30_000  # divisible by 10_000? Let's test exact half-way rounding!
        # half-away-from-zero: gross=1_005, fee_bps=50 -> n = 50_250 -> (50_250 + 5_000)//10_000 = 5
        # gross=1_010, fee_bps=50 -> n = 50_500 -> (55_500)//10_000 = 5; gross=1_100, fee_bps=50 -> 55_000 -> 6!
        # Wait: Python banker's round(5.5) == 6, round(4.5) == 4! Half-away-from-zero on 45_000 // 10_000 -> 5!
        self.assertEqual(compute_fee_micro(900, 50), 5)    # 900 * 50 = 45_000 -> 4.5 -> +5 (banker's round gives 4!)
        self.assertEqual(compute_fee_micro(900, -50), -5)  # maker rebate of -4.5 micro -> -5 credited!
        self.assertEqual(compute_fee_micro(gross, -2), -(((gross * 2) + 5_000) // 10_000))

        rec = GridReconciler(initial_cash_micro=100_000_000, initial_base_lots=5)
        # SELL with -3 bps maker rebate increases cash by gross + rebate!
        rec.apply(
            LedgerEvent(
                kind="FILL",
                order_id="m1",
                side="SELL",
                ts_ms=10,
                trade_id="t-rebate",
                fill_qty_lots=2,
                fill_price_micro=10_000_000,
                fee_bps=-3,
            )
        )
        # gross = 20_000_000; fee = -6_000 -> cash increases by 20_006_000
        self.assertEqual(rec.snapshot().cash_micro, 120_006_000)
        self.assertEqual(rec.snapshot().base_lots, 3)

    def test_partial_fill_then_cancel_and_out_of_order_cancel_before_fill(self) -> None:
        rec = GridReconciler(initial_cash_micro=200_000_000, initial_base_lots=0)

        # Case A: Open 10 lots @ 5_000_000 (locks 50M) -> fill 4 lots @ 4_900_000 -> cancel remaining 6 lots
        rec.apply(LedgerEvent("ORDER_OPEN", "ord-a", "BUY", 100, limit_qty_lots=10, limit_price_micro=5_000_000))
        self.assertEqual(rec.snapshot().locked_cash_micro, 50_000_000)
        rec.apply(
            LedgerEvent(
                "FILL",
                "ord-a",
                "BUY",
                110,
                trade_id="ta-1",
                fill_qty_lots=4,
                fill_price_micro=4_900_000,
                fee_bps=0,
            )
        )
        self.assertEqual(rec.snapshot().locked_cash_micro, 30_000_000)
        rec.apply(LedgerEvent("ORDER_CANCELED", "ord-a", "BUY", 120))
        self.assertEqual(rec.snapshot().locked_cash_micro, 0)
        # Replay cancel must be idempotent
        rec.apply(LedgerEvent("ORDER_CANCELED", "ord-a", "BUY", 125))
        self.assertEqual(rec.snapshot().locked_cash_micro, 0)

        # Case B: Out-of-order stream where ORDER_CANCELED arrives BEFORE an in-flight partial FILL,
        # or ORDER_OPEN arrives after FILL! Let's test ORDER_OPEN -> ORDER_CANCELED -> late in-flight FILL:
        rec.apply(LedgerEvent("ORDER_OPEN", "ord-b", "BUY", 200, limit_qty_lots=8, limit_price_micro=5_000_000))
        self.assertEqual(rec.snapshot().locked_cash_micro, 40_000_000)
        rec.apply(LedgerEvent("ORDER_CANCELED", "ord-b", "BUY", 205))
        self.assertEqual(rec.snapshot().locked_cash_micro, 0)
        # Late in-flight fill that matched on matching engine right before cancel ack
        rec.apply(
            LedgerEvent(
                "FILL",
                "ord-b",
                "BUY",
                204,
                trade_id="tb-late",
                fill_qty_lots=3,
                fill_price_micro=5_000_000,
                fee_bps=0,
            )
        )
        snap = rec.snapshot()
        self.assertEqual(snap.locked_cash_micro, 0, "locked_cash_micro must never go negative on late fills")
        self.assertEqual(snap.base_lots, 7)
        self.assertEqual(snap.available_cash_micro, snap.cash_micro)

    def test_randomized_permutation_conservation(self) -> None:
        rng = random.Random(42)
        for seed in range(15):
            rec = GridReconciler(initial_cash_micro=1_000_000_000, initial_base_lots=100)
            events: list[LedgerEvent] = []
            expected_cash = 1_000_000_000
            expected_base = 100

            for oid_idx in range(6):
                oid = f"s{seed}-o{oid_idx}"
                side = rng.choice(["BUY", "SELL"])
                lim_qty = rng.randint(3, 10)
                lim_px = rng.randint(1_000_000, 5_000_000)
                events.append(LedgerEvent("ORDER_OPEN", oid, side, 100 + oid_idx, lim_qty, lim_px))

                n_fills = rng.randint(1, 2)
                rem = lim_qty
                fill_evs: list[LedgerEvent] = []
                for f_idx in range(n_fills):
                    fq = rng.randint(1, rem - 1) if rem > 2 else 1
                    rem -= fq
                    fpx = lim_px - rng.randint(0, 50_000) if side == "BUY" else lim_px + rng.randint(0, 50_000)
                    fbps = rng.choice([-2, 0, 5, 10])
                    fev = LedgerEvent("FILL", oid, side, 200 + f_idx, trade_id=f"{oid}-t{f_idx}", fill_qty_lots=fq, fill_price_micro=fpx, fee_bps=fbps)
                    fill_evs.append(fev)
                    gross = fq * fpx
                    fee = compute_fee_micro(gross, fbps)
                    if side == "BUY":
                        expected_cash -= gross + fee
                        expected_base += fq
                    else:
                        expected_cash += gross - fee
                        expected_base -= fq

                cancel_ev = LedgerEvent("ORDER_CANCELED", oid, side, 300)
                # Randomly swap cancel and last fill to stress out-of-order handling, plus inject duplicate replay
                tail = fill_evs + [cancel_ev, fill_evs[0]]
                rng.shuffle(tail)
                events.extend(tail)

            for ev in events:
                rec.apply(ev)

            snap = rec.snapshot()
            self.assertEqual(snap.locked_cash_micro, 0)
            self.assertEqual(snap.base_lots, expected_base)
            self.assertEqual(snap.cash_micro, expected_cash)


if __name__ == "__main__":
    unittest.main()
