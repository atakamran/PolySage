"""Trading-cost & fill-realism model — makes paper PnL match live frictions.

Everything here is grounded in Polymarket's ACTUAL, current rules (verified
against the live API and docs, June 2026), so paper results track live:

  * **TAKER FEE (real formula).** Polymarket charges the *taker* (the side that
    crosses the book — every order this bot sends is a marketable FAK, i.e. a
    taker) a fee in USDC:

          fee = shares * fee_rate * p * (1 - p)

    `p` is the fill price. The fee peaks at p=0.50 and vanishes at the extremes.
    For **crypto** markets `fee_rate = 0.07` (so the max is $1.75 per 100 shares
    at 50¢). Makers are never charged. Holding to resolution and redeeming the
    winning tokens is NOT a CLOB match, so settlement pays NO taker fee.
    Source: https://docs.polymarket.com/trading/fees

  * **SLIPPAGE from the REAL book.** A marketable order walks the live order
    book, so we compute the true average fill price by consuming real resting
    levels (`walk_book`). No coefficient guessing when depth is available; a
    modeled fallback only kicks in if the book is unavailable/stale.

  * **SPREAD.** You BUY at the ask and SELL at the bid — both taken from the live
    CLOB book — so a flatten-before-expiry round trip pays the real spread twice.

Settlement crosses no book, so it is modeled free of spread/slippage and fee.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import List, Optional, Tuple

# Polymarket taker fee_rate by category. Crypto = 0.07 (max $1.75 / 100 shares).
CRYPTO_FEE_RATE = 0.07

# Price level: (price, size_in_shares), best-first.
Level = Tuple[float, float]


@dataclass
class CostModel:
    fee_rate: float = CRYPTO_FEE_RATE   # taker fee coefficient (crypto = 0.07)
    # Fallback impact model, used only when the real book depth is unavailable:
    #   impact ($/share) = slippage_k * notional / liquidity, capped.
    slippage_k: float = 0.40
    max_slippage: float = 0.04
    spread_floor: float = 0.004         # min assumed half-spread when one-sided

    @classmethod
    def from_env(cls) -> "CostModel":
        import os

        def f(name: str, default: float) -> float:
            raw = os.getenv(name, "").strip()
            return float(raw) if raw else default

        return cls(
            fee_rate=f("FEE_RATE", CRYPTO_FEE_RATE),
            slippage_k=f("SLIPPAGE_K", 0.40),
            max_slippage=f("MAX_SLIPPAGE", 0.04),
            spread_floor=f("SPREAD_FLOOR", 0.004),
        )


@dataclass
class Fill:
    price: float          # average price actually paid (buy) / received (sell)
    shares: float         # shares actually filled (may be < requested if thin)
    notional: float       # shares * price
    fee_usd: float        # taker fee paid
    slippage_usd: float   # cost vs the quoted touch (spread walk), this leg


def taker_fee_usd(shares: float, price: float, model: CostModel) -> float:
    """Polymarket taker fee: shares * fee_rate * p * (1-p), in USDC."""
    p = min(max(price, 0.0), 1.0)
    return shares * model.fee_rate * p * (1.0 - p)


def walk_book(levels: List[Level], shares: float) -> Tuple[Optional[float], float]:
    """Average fill price for `shares` consumed from best-first `levels`.

    Returns (avg_price, filled_shares). avg_price is None if nothing filled.
    Partial fill (filled < shares) means the book ran out of depth.
    """
    filled = 0.0
    cost = 0.0
    for price, size in levels:
        if filled >= shares:
            break
        take = min(size, shares - filled)
        cost += take * price
        filled += take
    if filled <= 0:
        return None, 0.0
    return cost / filled, filled


def _impact(notional_usd: float, liquidity: float, model: CostModel) -> float:
    return min(model.slippage_k * (notional_usd / max(liquidity, 1.0)),
               model.max_slippage)


def price_impact(notional_usd: float, liquidity: float, model: CostModel) -> float:
    """Public per-share modeled impact ($/share). Used for the net-edge estimate
    before an order is sized (the real fill walks the book in buy_fill)."""
    return _impact(notional_usd, liquidity, model)


def buy_fill(*, quoted_ask: float, shares: float, liquidity: float,
             model: CostModel, asks: Optional[List[Level]] = None) -> Fill:
    """Marketable BUY. Walks the real `asks` if given, else models impact."""
    if asks:
        avg, filled = walk_book(asks, shares)
        if avg is not None:
            fee = taker_fee_usd(filled, avg, model)
            return Fill(price=avg, shares=filled, notional=filled * avg,
                        fee_usd=fee, slippage_usd=filled * (avg - quoted_ask))
    base_notional = shares * quoted_ask
    fill_price = min(0.999, quoted_ask + _impact(base_notional, liquidity, model))
    fee = taker_fee_usd(shares, fill_price, model)
    return Fill(price=fill_price, shares=shares, notional=shares * fill_price,
                fee_usd=fee, slippage_usd=shares * (fill_price - quoted_ask))


def sell_fill(*, quoted_bid: float, shares: float, liquidity: float,
              model: CostModel, bids: Optional[List[Level]] = None) -> Fill:
    """Marketable SELL. Walks the real `bids` if given, else models impact."""
    if bids:
        avg, filled = walk_book(bids, shares)
        if avg is not None:
            fee = taker_fee_usd(filled, avg, model)
            return Fill(price=avg, shares=filled, notional=filled * avg,
                        fee_usd=fee, slippage_usd=filled * (quoted_bid - avg))
    base_notional = shares * quoted_bid
    fill_price = max(0.001, quoted_bid - _impact(base_notional, liquidity, model))
    fee = taker_fee_usd(shares, fill_price, model)
    return Fill(price=fill_price, shares=shares, notional=shares * fill_price,
                fee_usd=fee, slippage_usd=shares * (quoted_bid - fill_price))


def settle_fill(*, shares: float, won: bool, model: CostModel) -> Fill:
    """Window resolution: each share redeems for $1 (won) or $0 (lost).

    Redemption is not a CLOB trade, so there is NO taker fee and no spread.
    """
    price = 1.0 if won else 0.0
    return Fill(price=price, shares=shares, notional=shares * price,
                fee_usd=0.0, slippage_usd=0.0)
