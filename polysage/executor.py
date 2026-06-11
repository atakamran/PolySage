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
    closed: bool = True     # False if a LIVE early-exit sell didn't fill (no book)
                            # — caller should KEEP the position and hold to settlement.


class Executor:
    def __init__(self, mode: str, client=None, cost_model: Optional[CostModel] = None,
                 realistic: bool = True, signature_type: int = 0, v2: bool = False):
        self.mode = mode
        self.client = client  # ClobClient (v1 or v2) in live mode, else None
        self.cost = cost_model or CostModel()
        self.realistic = realistic
        # Must match the funder's wallet type (0 EOA / 1 POLY_PROXY / 2 SAFE /
        # 3 POLY_1271 deposit wallet) so the balance lookup queries the right
        # collateral holder; omitting it makes the SDK default to type 0.
        self.signature_type = signature_type
        # v2 = Polymarket V2 deposit-wallet flow (py_clob_client_v2, signature
        # type 3 / POLY_1271, pUSD collateral). Changes the SDK call shapes.
        self.v2 = v2
        # Set once the exchange rejects our maker/funder as not a valid deposit
        # wallet. That is a config problem (wrong POLY_FUNDER / signature_type, or
        # no USDC.e on Polygon) that retrying cannot fix, so we stop attempting
        # live orders rather than spam the venue with doomed requests.
        self._maker_blocked = False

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
            elif not bids:
                # Parity with LIVE: no resting bids to sell into -> can't exit
                # early, hold to settlement instead of modeling a phantom fill.
                return ExitResult(exit_price=pos.last_mark, proceeds_usd=0.0,
                                  realized_usd=0.0, fee_usd=0.0, slippage_usd=0.0,
                                  closed=False)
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
        if settlement:
            # Window resolved: winning shares are worth $1, losers $0, and they
            # REDEEM on-chain — there is no order book left to sell into, so a FAK
            # sell would always fail with "no orders found to match". Just book the
            # resolved outcome; Polymarket credits the deposit wallet at resolution.
            print(f"[LIVE] SETTLE {pos.side} {pos.slug} @ {exit_price:.2f} "
                  f"-> {realized:+.2f} USD  ({reason}) [resolves on-chain, no sell]")
            return ExitResult(exit_price=exit_price, proceeds_usd=pos.shares * exit_price,
                              realized_usd=realized, fee_usd=0.0, slippage_usd=0.0,
                              closed=True)
        # Early exit while the market is still live: sell into the book via FAK.
        print(f"[LIVE] EXIT {pos.side} {pos.slug} @ {exit_price:.3f} "
              f"-> {realized:+.2f} USD  ({reason})")
        sold = self._close_live(pos, exit_price)
        if not sold:
            # Thin/empty book — couldn't exit early. Keep the position and let it
            # ride to settlement rather than pretending we closed it.
            return ExitResult(exit_price=pos.last_mark, proceeds_usd=0.0,
                              realized_usd=0.0, fee_usd=0.0, slippage_usd=0.0,
                              closed=False)
        return ExitResult(exit_price=exit_price, proceeds_usd=pos.shares * exit_price,
                          realized_usd=realized, fee_usd=0.0, slippage_usd=0.0,
                          closed=True)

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
        if self._maker_blocked:
            return None  # already explained to the user; don't spam the venue.

        last_exc = None
        for attempt in range(1, LIVE_MAX_RETRIES + 1):
            # Re-read the live ask so a retry chases the current book, and cross
            # it a touch more on each attempt to stay marketable (cap 0.99).
            ask = self._live_best_ask(token_id) or sized.price
            limit_price = round(min(ask + 0.01 * attempt, 0.99), 2)
            try:
                resp = self._place_live(token_id, limit_price, sized.shares, buy=True)
            except Exception as exc:
                last_exc = exc
                print(f"[LIVE] BUY {slug} attempt {attempt}/{LIVE_MAX_RETRIES} "
                      f"REJECTED @ {limit_price}: {exc}")
                if self._is_maker_rejection(exc):
                    self._announce_maker_blocked()
                    return None  # config issue — retrying is pointless.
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

    def _place_live(self, token_id: str, price: float, size: float, *, buy: bool):
        """Sign + POST a marketable FAK order, abstracting the v1/v2 SDK split.

        Returns the venue response dict (or raises on rejection, which the caller
        handles with retries / maker-blocked detection).
        """
        if self.v2:
            from py_clob_client_v2 import (MarketOrderArgs, OrderType, Side,
                                           PartialCreateOrderOptions)
            from .sizing import trunc
            # V2 market orders are specified by AMOUNT, which becomes the maker
            # amount the venue caps at 2 decimals:
            #   BUY  -> amount = pUSD to spend (= size*price), maker is pUSD.
            #   SELL -> amount = shares to sell, maker is shares.
            # Truncate (never round up) so we never overspend pUSD or oversell
            # shares we don't hold. `price` is the slippage cap/floor.
            if buy:
                amount = trunc(size * price, 2)
                side = Side.BUY
            else:
                amount = trunc(size, 2)
                side = Side.SELL
            args = MarketOrderArgs(token_id=token_id, amount=amount, side=side,
                                   price=price)
            return self.client.create_and_post_market_order(
                order_args=args,
                options=PartialCreateOrderOptions(tick_size="0.01"),
                order_type=OrderType.FAK)
        # v1 SDK.
        from py_clob_client.clob_types import OrderArgs, OrderType
        from py_clob_client.order_builder.constants import BUY, SELL
        args = OrderArgs(token_id=token_id, price=price, size=size,
                         side=BUY if buy else SELL)
        signed = self.client.create_order(args)
        return self.client.post_order(signed, OrderType.FAK)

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

    def _close_live(self, pos: Position, exit_price: float) -> bool:
        """Try to flatten via opposing-side FAK. Returns True if it actually sold,
        False if the book was empty/thin and nothing matched (caller then holds
        the position to settlement)."""
        from .sizing import trunc

        # Truncate shares to 4dp; cross the bid a touch more aggressively each try.
        shares = trunc(pos.shares, 4)
        if self._maker_blocked:
            return False  # maker rejected earlier; manual reconciliation needed.
        for attempt in range(1, LIVE_MAX_RETRIES + 1):
            bid = self._live_best_bid(pos.token_id) or exit_price
            limit_price = round(max(bid - 0.01 * attempt, 0.01), 2)
            try:
                resp = self._place_live(pos.token_id, limit_price, shares, buy=False)
            except Exception as exc:
                # "no orders found to match" = nobody is bidding right now; this is
                # NOT an error to retry into — just hold to settlement.
                if self._is_no_match(exc):
                    print(f"[LIVE] {pos.slug}: no bids to sell into — holding to "
                          f"settlement (will resolve on-chain).")
                    return False
                print(f"[LIVE] SELL {pos.slug} attempt {attempt}/{LIVE_MAX_RETRIES} "
                      f"REJECTED @ {limit_price}: {exc}")
                if self._is_maker_rejection(exc):
                    self._announce_maker_blocked()
                    return False  # config issue — reconcile manually, don't loop.
                time.sleep(LIVE_RETRY_BACKOFF * attempt)
                continue
            if self._filled_shares(resp, shares) <= 0:
                print(f"[LIVE] SELL {pos.slug} attempt {attempt} unfilled; retrying.")
                time.sleep(LIVE_RETRY_BACKOFF * attempt)
                continue
            print(f"[LIVE] SELL {pos.slug}: {resp} (attempt {attempt})")
            return True
        print(f"[LIVE] SELL {pos.slug}: couldn't exit early after "
              f"{LIVE_MAX_RETRIES} attempts — holding to settlement.")
        return False

    @staticmethod
    def _is_no_match(exc) -> bool:
        """True when a FAK order found no resting orders to match (empty book)."""
        return "no orders found to match" in str(exc).lower()

    def _live_best_bid(self, token_id: str) -> Optional[float]:
        try:
            return float(self.client.get_price(token_id, "SELL")["price"])
        except Exception:
            return None

    @staticmethod
    def _is_maker_rejection(exc) -> bool:
        """True if the venue rejected our maker/funder as not a deposit wallet.

        This is a configuration error (wrong POLY_FUNDER, wrong signature_type,
        or no USDC.e on Polygon), not a transient one — so the caller should stop
        retrying and surface it instead of looping.
        """
        msg = str(exc).lower()
        return "maker address not allowed" in msg or "deposit wallet" in msg

    def _announce_maker_blocked(self) -> None:
        """Explain the maker rejection once, then suppress further live orders."""
        if self._maker_blocked:
            return
        self._maker_blocked = True
        print(
            "\n[LIVE] *** ORDERS DISABLED — Polymarket rejected your maker wallet. ***\n"
            "  'maker address not allowed, please use the deposit wallet flow' means\n"
            "  the funder/maker you signed with is not a funded Polymarket deposit\n"
            "  (proxy) wallet on Polygon. Retrying cannot fix this. Check that:\n"
            "    1. POLY_FUNDER is EXACTLY the deposit address shown on polymarket.com\n"
            "       (Profile -> Deposit). For an email/Magic login this is the proxy\n"
            "       wallet, NOT your signer EOA.\n"
            "    2. POLY_SIGNATURE_TYPE matches it (1 = email/Gmail/Magic, 2 = browser\n"
            "       MetaMask/Web3).\n"
            "    3. Your USDC is actually on Polygon as USDC.e in that wallet — run\n"
            "       `python tools/live_check.py`; if sections [4]/[5] show $0 the\n"
            "       funds have not bridged yet and NO live order can fill.\n"
            "  No further live orders will be attempted this run.\n"
        )

    def live_collateral_usd(self) -> Optional[float]:
        """Real CLOB collateral balance, in dollars. None on error.

        v1: USDC.e held by the EOA/proxy/safe. v2: pUSD credited to the deposit
        wallet (signature_type 3). Both report base units (6 decimals). This is
        the source of truth for live account-level stops; a failed read returns
        None so the caller can keep the last known good value instead of acting
        on a bad read.
        """
        if self.client is None:
            return None
        try:
            if self.v2:
                from py_clob_client_v2 import (AssetType, BalanceAllowanceParams,
                                               SignatureTypeV2)
                params = BalanceAllowanceParams(
                    asset_type=AssetType.COLLATERAL,
                    signature_type=SignatureTypeV2.POLY_1271)
            else:
                from py_clob_client.clob_types import AssetType, BalanceAllowanceParams
                params = BalanceAllowanceParams(asset_type=AssetType.COLLATERAL,
                                                signature_type=self.signature_type)
            resp = self.client.get_balance_allowance(params)
            raw = resp.get("balance") if isinstance(resp, dict) else None
            if raw is None:
                return None
            # Report the REAL collateral. Never fabricate a balance: a fake number
            # makes the bot size trades it can't afford, which the exchange then
            # rejects in a retry loop. $0 means $0 — the bot places no orders.
            return float(raw) / 1_000_000.0
        except Exception as exc:
            print("[live] balance read failed:", exc)
            return None
