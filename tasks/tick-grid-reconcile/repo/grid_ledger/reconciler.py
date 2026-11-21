from __future__ import annotations

from dataclasses import dataclass

from .ticks import compute_fill_cash_delta


@dataclass(frozen=True)
class LedgerEvent:
    kind: str  # "ORDER_OPEN" | "FILL" | "ORDER_CANCELED"
    order_id: str
    side: str  # "BUY" | "SELL"
    ts_ms: int
    limit_qty_lots: int = 0
    limit_price_micro: int = 0
    trade_id: str = ""
    fill_qty_lots: int = 0
    fill_price_micro: int = 0
    fee_bps: int = 0


@dataclass(frozen=True)
class AccountSnapshot:
    cash_micro: int
    locked_cash_micro: int
    available_cash_micro: int
    base_lots: int


class GridReconciler:
    def __init__(self, initial_cash_micro: int, initial_base_lots: int = 0) -> None:
        self.cash_micro = int(initial_cash_micro)
        self.locked_cash_micro = 0
        self.base_lots = int(initial_base_lots)
        self._orders: dict[str, tuple[str, int, int]] = {}
        self._filled_lots: dict[str, int] = {}
        # BUG: deduplicates by (order_id, ts_ms) instead of (order_id, trade_id)
        self._seen_fills: set[tuple[str, int]] = set()

    def apply(self, ev: LedgerEvent) -> None:
        if ev.kind == "ORDER_OPEN":
            self._orders[ev.order_id] = (ev.side, ev.limit_qty_lots, ev.limit_price_micro)
            self._filled_lots.setdefault(ev.order_id, 0)
            if ev.side == "BUY":
                self.locked_cash_micro += ev.limit_qty_lots * ev.limit_price_micro
            return

        if ev.kind == "FILL":
            dedup_key = (ev.order_id, ev.ts_ms)
            if dedup_key in self._seen_fills:
                return
            self._seen_fills.add(dedup_key)

            self.cash_micro += compute_fill_cash_delta(
                ev.side, ev.fill_qty_lots, ev.fill_price_micro, ev.fee_bps
            )
            if ev.side == "BUY":
                self.base_lots += ev.fill_qty_lots
                if ev.order_id in self._orders:
                    _, _, lim_px = self._orders[ev.order_id]
                    self.locked_cash_micro -= ev.fill_qty_lots * lim_px
            else:
                self.base_lots -= ev.fill_qty_lots
            self._filled_lots[ev.order_id] = self._filled_lots.get(ev.order_id, 0) + ev.fill_qty_lots
            return

        if ev.kind == "ORDER_CANCELED":
            if ev.order_id in self._orders:
                side, lim_qty, lim_px = self._orders[ev.order_id]
                if side == "BUY":
                    # BUG: releases full limit notional even after partial fills, and breaks on out-of-order fills
                    self.locked_cash_micro -= lim_qty * lim_px
            return

        raise ValueError(f"Unknown event kind: {ev.kind}")

    def snapshot(self) -> AccountSnapshot:
        return AccountSnapshot(
            cash_micro=self.cash_micro,
            locked_cash_micro=self.locked_cash_micro,
            available_cash_micro=self.cash_micro - self.locked_cash_micro,
            base_lots=self.base_lots,
        )
