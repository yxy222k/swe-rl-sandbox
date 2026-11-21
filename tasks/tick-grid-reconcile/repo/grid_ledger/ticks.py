from __future__ import annotations


def compute_fee_micro(gross_micro: int, fee_bps: int) -> int:
    """Compute signed fee in micro-quote units (positive = fee paid, negative = rebate earned)."""
    # BUG: float math + abs(fee_bps) turns maker rebates (-2 bps) into positive charges
    return int(round(gross_micro * (abs(fee_bps) / 10_000.0)))


def compute_fill_cash_delta(side: str, qty_lots: int, price_micro: int, fee_bps: int) -> int:
    """Return signed change to total cash_micro for a fill."""
    if qty_lots <= 0 or price_micro <= 0:
        raise ValueError("qty_lots and price_micro must be positive integers")
    gross = int(float(qty_lots) * float(price_micro))
    fee = compute_fee_micro(gross, fee_bps)
    if side == "BUY":
        return -(gross + fee)
    if side == "SELL":
        return gross - fee
    raise ValueError(f"Unsupported side: {side}")
