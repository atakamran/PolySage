"""Offline reconciliation boundary only. No signer, wallet, API or submit switch."""
from decimal import Decimal as D
from . import execution


def disabled(*args, **kwargs):
    raise RuntimeError("Live execution disabled: independent validation and authorization required")


def retire(function):
    """Keep legacy implementations available for source review only."""
    return disabled


class LiveExecution:
    preview = staticmethod(execution.prepare_buy)
    authenticate = submit = cancel = redeem = disabled

    @staticmethod
    def reconcile(intent, trades, *, balance_delta, cumulative):
        """Validate normalized, independently retrieved taker receipts.

        Unknown/ambiguous state remains blocked. No acknowledgement or timeout
        is proof of non-execution. This result cannot credit a paper ledger.
        """
        if not intent.get("order_id") or intent.get("tif") != execution.TIF or D(intent["shares"]) != execution.SHARES:
            raise ValueError("Invalid intent")
        receipts = {}
        for item in trades:
            if (not item.get("id") or item["taker_order_id"] != intent["order_id"]
                    or item["market"] != intent["market"] or item["asset_id"] != intent["asset_id"]
                    or item["side"] != "BUY"):
                raise ValueError("Unmatched trade")
            if item["status"] != "CONFIRMED" or not item.get("transaction_hash"):
                return "blocked"
            price, size, fee = (D(item[k]) for k in ("price","size","fee"))
            if not (0 < price <= D(intent["limit"]) < 1 and 0 < size <= execution.SHARES
                    and fee.is_finite() and fee >= 0):
                raise ValueError("Invalid fill")
            fill = (size, price, fee, item["transaction_hash"])
            if receipts.setdefault(item["id"],fill) != fill:
                raise ValueError("Conflicting trade")
        quantity = sum(v[0] for v in receipts.values())
        cost = sum(q*p+f for q,p,f,_ in receipts.values())
        if "rate" in intent:
            terms = execution.buy_terms(D(intent["limit"]),D(intent["rate"]))
            if (D(intent["max_cost"]) != terms["max_cost"] or cost > terms["max_cost"]
                    or intent.get("side") != "BUY"):
                return "blocked"
        if quantity != execution.SHARES or D(cumulative) != quantity or D(balance_delta) != -cost:
            return "blocked"
        return "reconciled"
