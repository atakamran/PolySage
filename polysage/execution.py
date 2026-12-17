"""Deterministic buy-side model shared by replay and public paper."""
from decimal import Decimal as D, ROUND_HALF_UP

SHARES = 5
TIF = "FOK"
VERSION = "depth-v4"
DELAY = .5  # simulation floor, never represented as measured live latency


def fee_at(price, rate):
    return (SHARES*rate*price*(1-price)).quantize(D(".00001"), rounding=ROUND_HALF_UP)


def buy_terms(limit, rate):
    if not (0 < limit < 1 and 0 <= rate < 1):
        raise ValueError("Invalid entry price or fee")
    return dict(shares=SHARES, tif=TIF, limit=limit, rate=rate,
                max_cost=SHARES*limit+fee_at(limit,rate))


def prepare_buy(*, slug, outcome, tokens, quotes, rate, now, expiry, strategy):
    """The sole production order specification. Quantity is in shares, never dollars."""
    asset, family, duration, start = slug.split("-")
    if (asset not in ("btc","eth","sol","xrp") or (family,duration) != ("updown","5m")
            or int(start)%300 or int(start)+300 != expiry or not int(start) <= now < expiry-2
            or rate != (D(".05") if asset=="btc" else D(".01"))):
        raise ValueError("Invalid market window or fee")
    if (set(tokens) != {"UP","DOWN"} or set(quotes) != set(tokens) or outcome not in tokens
            or len(set(tokens.values())) != 2 or not all(isinstance(t,str) and t.isascii()
            and t.isdigit() and int(t)>0 and str(int(t))==t for t in tokens.values())):
        raise ValueError("Invalid token mapping")
    q = quotes[outcome]
    market = q.get("condition")
    if not market or any(v.get("condition") != market or not 0 <= now-v["ts"] <= 2
                         for v in quotes.values()):
        raise ValueError("Stale or mismatched decision pair")
    terms = buy_terms(q["ask"],rate)
    if (q["size"] < SHARES or not 0 < q["minimum"] <= SHARES or not 0 < q["tick"] < 1
            or q["ask"] % q["tick"] or not q["asks"]
            or tuple(q["asks"][0]) != (q["ask"],q["size"])):
        raise ValueError("Invalid five-share FOK depth")
    return dict(**terms, slug=slug, asset_id=tokens[outcome], market=market, outcome=outcome,
                side="BUY", strategy=strategy, expiry=expiry, tick=q["tick"], decision_ts=now)


def execute(quote, *, limit, rate, arrival, received, expiry, tif=TIF, quantity=D(SHARES)):
    if tif == TIF and quantity != SHARES:
        raise ValueError("FOK requires exactly five shares")
    if tif not in {TIF, "FAK"}:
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
