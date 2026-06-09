"""Order execution — paper (simulated, cost-realistic) and live (real CLOB FAK).

Both modes share the exact same signal/sizing path; only the fill differs:
  - paper: run the order through the cost model (costs.py) so it pays the same
    SPREAD + SLIPPAGE + FEE a live order would, then book the position + PnL.
    With REALISTIC_FILLS=false it reverts to the old optimistic touch fill.
  - live : sign and POST a Fill-And-Kill order via py-clob-client, applying the
    2dp collateral / 4dp share truncation and the $1 minimum.

The live path is intentionally conservative and clearly marks the places a
production deployment MUST harden (fill reconciliation, opposing-side exit,
auto-redeem). Validate in paper first.
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import List, Optional, Tuple

from .costs import CostModel, Fill, buy_fill, sell_fill, settle_fill
from .sizing import Sized

# How hard the LIVE FAK path retries a rejected/partial order before giving up.
LIVE_MAX_RETRIES = 3
LIVE_RETRY_BACKOFF = 0.4  # seconds, grows linearly per attempt


@dataclass
class Position:
    slug: str
    asset: str
    side: str          # "UP" / "DOWN"
    token_id: str
    entry: float       # AVERAGE fill price actually paid (includes slippage)
    shares: float
    usd: float         # cash actually spent = shares*entry + entry_fee
    quoted_entry: float = 0.0   # the touch price we sized at (pre-cost), for reporting
    entry_fee: float = 0.0
    entry_slippage: float = 0.0
    opened_at: float = field(default_factory=time.time)
    peak_pnl_pct: float = 0.0
    last_mark: float = 0.0  # latest mark price, for live equity tracking

    def __post_init__(self) -> None:
        if not self.last_mark:
            self.last_mark = self.entry
        if not self.quoted_entry:
            self.quoted_entry = self.entry

    def mark_pnl_pct(self, mark_price: float) -> float:
        """Mark-to-market PnL as a fraction of entry price; updates the peak."""
        self.last_mark = mark_price
        pnl_pct = (mark_price - self.entry) / self.entry if self.entry else 0.0
        self.peak_pnl_pct = max(self.peak_pnl_pct, pnl_pct)
        return pnl_pct

    def realized_usd(self, exit_price: float) -> float:
        """Gross PnL vs the cash spent (entry costs already baked into usd)."""
        return pos_proceeds(self.shares, exit_price) - self.usd


def pos_proceeds(shares: float, exit_price: float) -> float:
    return shares * exit_price


@dataclass
class ExitResult:
    exit_price: float       # average price actually received (incl slippage)
    proceeds_usd: float     # cash returned to the account = shares*exit_price - fee
    realized_usd: float     # proceeds - cash originally spent (net of all costs)
    fee_usd: float
    slippage_usd: float


class Executor:
    def __init__(self, mode: str, client=None, cost_model: Optional[CostModel] = None,
                 realistic: bool = True):
        self.mode = mode
        self.client = client  # ClobClient in live mode, else None
        self.cost = cost_model or CostModel()
        self.realistic = realistic

    # ------------------------------------------------------------------ #
    def open(self, *, slug: str, asset: str, side: str, token_id: str,
             sized: Sized, liquidity: float = 0.0,
             asks: Optional[List[Tuple[float, float]]] = None) -> Optional[Position]:
        if self.mode == "paper":
            if self.realistic:
                fill = buy_fill(quoted_ask=sized.price, shares=sized.shares,
                                liquidity=liquidity, model=self.cost, asks=asks)
            else:
                fill = Fill(price=sized.price, shares=sized.shares,
                            notional=sized.usd, fee_usd=0.0, slippage_usd=0.0)
            usd = fill.notional + fill.fee_usd
            extra = ""
            if self.realistic and (fill.slippage_usd or fill.fee_usd):
                extra = (f"  [slip ${fill.slippage_usd:.3f} fee ${fill.fee_usd:.3f} "
                         f"vs touch {sized.price:.3f}]")
            print(f"[PAPER] BUY {side} {slug}  {fill.shares}@{fill.price:.3f} "
                  f"(${usd:.2f}){extra}")
            return Position(slug=slug, asset=asset, side=side, token_id=token_id,
                            entry=fill.price, shares=fill.shares, usd=usd,
                            quoted_entry=sized.price, entry_fee=fill.fee_usd,
                            entry_slippage=fill.slippage_usd)
        return self._open_live(slug, asset, side, token_id, sized)

    def close(self, pos: Position, exit_price: float, reason: str, *,
              liquidity: float = 0.0, settlement: bool = False,
              bids: Optional[List[Tuple[float, float]]] = None) -> ExitResult:
        """Close a position. `settlement` = window resolved ($1/$0, no spread,
        no fee); otherwise `exit_price` is the side's BID and we cross it to
        sell, walking the real `bids` depth."""
        if self.mode == "paper":
            if not self.realistic:
                fill = Fill(price=exit_price, shares=pos.shares,
                            notional=pos.shares * exit_price, fee_usd=0.0,
                            slippage_usd=0.0)
            elif settlement:
                fill = settle_fill(shares=pos.shares, won=exit_price >= 0.5,
                                   model=self.cost)
            else:
                fill = sell_fill(quoted_bid=exit_price, shares=pos.shares,
                                 liquidity=liquidity, model=self.cost, bids=bids)
            proceeds = fill.notional - fill.fee_usd
            realized = proceeds - pos.usd
            print(f"[PAPER] EXIT {pos.side} {pos.slug} @ {fill.price:.3f} "
                  f"-> {realized:+.2f} USD  ({reason})")
            return ExitResult(exit_price=fill.price, proceeds_usd=proceeds,
                              realized_usd=realized, fee_usd=fill.fee_usd,
                              slippage_usd=fill.slippage_usd)

        # LIVE
        realized = (exit_price - pos.entry) * pos.shares
        print(f"[LIVE] EXIT {pos.side} {pos.slug} @ {exit_price:.3f} "
              f"-> {realized:+.2f} USD  ({reason})")
        self._close_live(pos, exit_price)
        return ExitResult(exit_price=exit_price, proceeds_usd=pos.shares * exit_price,
                          realized_usd=realized, fee_usd=0.0, slippage_usd=0.0)

    # ------------------------------------------------------------------ #
    # LIVE paths
    # ------------------------------------------------------------------ #
    def _open_live(self, slug, asset, side, token_id, sized) -> Optional[Position]:
        """Place a marketable BUY as a Fill-And-Kill order, retrying on rejection.

        FAK = fill whatever liquidity exists at our price right now, cancel the
        rest. If the venue REJECTS the order (transient error, tick-size/price
        drift, momentary no-liquidity), we retry a few times: each attempt
        re-reads the live best ask, re-prices the marketable limit a tick more
        aggressively, and re-signs. We stop on the first accepted fill, or after
        LIVE_MAX_RETRIES.
        """
        from py_clob_client.clob_types import OrderArgs, OrderType
        from py_clob_client.order_builder.constants import BUY

        last_exc = None
        for attempt in range(1, LIVE_MAX_RETRIES + 1):
            # Re-read the live ask so a retry chases the current book, and cross
            # it a touch more on each attempt to stay marketable (cap 0.99).
            ask = self._live_best_ask(token_id) or sized.price
            limit_price = round(min(ask + 0.01 * attempt, 0.99), 2)
            args = OrderArgs(token_id=token_id, price=limit_price,
                             size=sized.shares, side=BUY)
            try:
                signed = self.client.create_order(args)
                resp = self.client.post_order(signed, OrderType.FAK)
            except Exception as exc:
                last_exc = exc
                print(f"[LIVE] BUY {slug} attempt {attempt}/{LIVE_MAX_RETRIES} "
                      f"REJECTED @ {limit_price}: {exc}")
                time.sleep(LIVE_RETRY_BACKOFF * attempt)
                continue

            filled = self._filled_shares(resp, sized.shares)
            if filled <= 0:
                print(f"[LIVE] BUY {slug} attempt {attempt} accepted but "
                      f"unfilled (no liquidity); retrying. resp={resp}")
                time.sleep(LIVE_RETRY_BACKOFF * attempt)
                continue

            print(f"[LIVE] BUY {side} {slug}: filled {filled}/{sized.shares} "
                  f"@~{limit_price} (attempt {attempt})  resp={resp}")
            # PRODUCTION TODO: reconcile `filled` against the on-chain token
            # balance; FAK can partial/over-fill vs what `resp` reports.
            return Position(slug=slug, asset=asset, side=side, token_id=token_id,
                            entry=limit_price, shares=filled,
                            usd=round(filled * limit_price, 2),
                            quoted_entry=sized.price)

        print(f"[LIVE] BUY {slug} GAVE UP after {LIVE_MAX_RETRIES} attempts "
              f"(last error: {last_exc})")
        return None

    def _live_best_ask(self, token_id: str) -> Optional[float]:
        """Live best ask via the SDK, for re-pricing a FAK retry. None on error."""
        try:
            return float(self.client.get_price(token_id, "BUY")["price"])
        except Exception:
            return None

    @staticmethod
    def _filled_shares(resp, requested: float) -> float:
        """Best-effort parse of how many shares a FAK response actually filled."""
        if not isinstance(resp, dict):
            return requested  # can't tell; assume full (paper/live both log resp)
        status = str(resp.get("status", "")).lower()
        if status in ("unmatched", "rejected", "cancelled", "canceled"):
            return 0.0
        for key in ("size_matched", "sizeMatched", "matched_amount", "makingAmount"):
            if key in resp and resp[key] is not None:
                try:
                    return float(resp[key])
                except (TypeError, ValueError):
                    pass
        # `success: true` with no size field -> assume the FAK took the full size.
        if resp.get("success") is True or resp.get("orderID") or resp.get("orderId"):
            return requested
        return requested

    def _close_live(self, pos: Position, exit_price: float) -> None:
        from py_clob_client.clob_types import OrderArgs, OrderType
        from py_clob_client.order_builder.constants import SELL
        from .sizing import trunc

        # Post the opposing-side FAK to flatten, retrying on rejection. Truncate
        # shares to 4dp; cross the bid a touch more aggressively each attempt.
        shares = trunc(pos.shares, 4)
        for attempt in range(1, LIVE_MAX_RETRIES + 1):
            bid = self._live_best_bid(pos.token_id) or exit_price
            limit_price = round(max(bid - 0.01 * attempt, 0.01), 2)
            args = OrderArgs(token_id=pos.token_id, price=limit_price,
                             size=shares, side=SELL)
            try:
                signed = self.client.create_order(args)
                resp = self.client.post_order(signed, OrderType.FAK)
            except Exception as exc:
                print(f"[LIVE] SELL {pos.slug} attempt {attempt}/{LIVE_MAX_RETRIES} "
                      f"REJECTED @ {limit_price}: {exc}")
                time.sleep(LIVE_RETRY_BACKOFF * attempt)
                continue
            if self._filled_shares(resp, shares) <= 0:
                print(f"[LIVE] SELL {pos.slug} attempt {attempt} unfilled; retrying.")
                time.sleep(LIVE_RETRY_BACKOFF * attempt)
                continue
            print(f"[LIVE] SELL {pos.slug}: {resp} (attempt {attempt})")
            return
        print(f"[LIVE] SELL {pos.slug} GAVE UP after {LIVE_MAX_RETRIES} attempts; "
              f"position may still be open — reconcile manually.")
        # PRODUCTION TODO: if the position is held to resolution instead of sold,
        # auto-redeem the winning tokens via the gasless relayer after settlement.

    def _live_best_bid(self, token_id: str) -> Optional[float]:
        try:
            return float(self.client.get_price(token_id, "SELL")["price"])
        except Exception:
            return None

    def live_collateral_usd(self) -> Optional[float]:
        """Real on-chain USDC collateral balance, in dollars. None on error.

        This is the source of truth for live account-level stops (e.g. the hard
        floor). The CLOB SDK reports the balance in USDC base units (6 decimals),
        so we divide by 1e6. Any failure returns None so the caller can decide
        whether to skip the check (and keep the last known good value) rather
        than act on a bad read.
        """
        if self.client is None:
            return None
        try:
            from py_clob_client.clob_types import AssetType, BalanceAllowanceParams
            params = BalanceAllowanceParams(asset_type=AssetType.COLLATERAL)
            resp = self.client.get_balance_allowance(params)
            raw = resp.get("balance") if isinstance(resp, dict) else None
            if raw is None:
                return None
            return float(raw) / 1_000_000.0
        except Exception as exc:
            print("[live] balance read failed:", exc)
            return None
