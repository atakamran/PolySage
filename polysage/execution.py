"""Deterministic buy-side model shared by replay and public paper."""
from decimal import Decimal as D, ROUND_HALF_UP

VERSION = "depth-v3"
DELAY = .5  # simulation floor, never represented as measured live latency


def execute(quote, *, limit, rate, arrival, received, expiry, tif="FOK", quantity=D(5)):
    if tif not in {"FOK", "FAK"}:
        raise ValueError("Unknown time in force")
    tick, minimum = D(quote["tick"]), D(quote["minimum"])
    if not (0 < tick < 1 and 0 < minimum <= quantity and 0 < limit < 1
            and limit % tick == 0 and 0 <= rate < 1):
        raise ValueError("Invalid order parameters")
    if not (arrival <= quote["ts"] <= received < expiry-2 and received-quote["ts"] <= 2):
        raise ValueError("Invalid arrival time")
    if not quote["asks"] or D(quote["ask"]) != D(quote["asks"][0][0]):
        raise ValueError("Top ask disagrees with executable ladder")
    if "size" in quote and D(quote["size"]) != D(quote["asks"][0][1]):
        raise ValueError("Top size disagrees with executable ladder")
    remaining, gross, fee = quantity, D(0), D(0)
    fills = []
    previous = D(0)
    for p, available in quote["asks"]:
        p, available = D(p), D(available)
        if not (previous < p < 1 and p % tick == 0 and available.is_finite() and available > 0):
            raise ValueError("Invalid ask ladder")
        previous = p
        if p > limit or not remaining:
            continue
        size = min(remaining, available)
        fills.append((p, size))
        gross += p*size
        fee += size*rate*p*(1-p)
        remaining -= size
    if not fills or (remaining and tif == "FOK"):
        return None
    shares = quantity-remaining
    return dict(version=VERSION, tif=tif, fills=fills, shares=shares, gross=gross,
                fee=fee.quantize(D(".00001"), rounding=ROUND_HALF_UP),
                slippage=gross-shares*D(quote["ask"]), unfilled=remaining)
