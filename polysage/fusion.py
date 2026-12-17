"""Experimental TWAP-aware Oracle Fusion. Public GETs only; no wallet imports.

The opening reference is published by Polymarket. Current/future prices are a
Binance proxy with a window-opening basis adjustment, NOT live Chainlink data.
Gaussian probabilities and constant-basis assumptions are not calibrated.
"""
import math
import threading
from datetime import datetime, timezone
from decimal import Decimal
from .execution import SHARES, fee_at
from statistics import NormalDist
from urllib.parse import urlencode

D = Decimal
VERSION = "oracle_fusion_twap_proxy_v2"


def future_variance_seconds(remaining):
    """Integrated Brownian variance for an average over the final 60 seconds."""
    if remaining <= 0:
        raise ValueError("Expired prediction horizon")
    return remaining-40 if remaining >= 60 else remaining**3/(3*60**2)


def forecast(rows, *, start, end, now, reference):
    if not math.isfinite(reference) or reference <= 0:
        raise ValueError("Invalid published opening reference")
    prices, flow = {}, {}
    previous = None
    for row in rows:
        opened, closed = int(row[0]), int(row[6])
        if closed >= now*1000:
            continue  # unfinished/future bars cannot influence this prediction
        if opened % 1000 or closed != opened+999:
            raise ValueError("Expected closed one-second candles")
        second = opened//1000
        if previous is not None and second != previous+1:
            raise ValueError("Candle sequence gap or duplicate")
        price = float(row[4])
        if not math.isfinite(price) or price <= 0:
            raise ValueError("Invalid predictor price")
        if len(row) >= 10:
            total, buys = float(row[5]), float(row[9])
            if not math.isfinite(total) or not 0 <= buys <= total:
                raise ValueError("Invalid predictor volume")
            flow[second] = total, buys
        prices[second] = price
        previous = second
    if not prices:
        raise ValueError("Predictor candle history unavailable")
    asof = max(prices)+1
    if not 0 <= now-asof <= 5:
        raise ValueError("Predictor candles are stale")
    opening = [prices.get(second) for second in range(start-60, start)]
    if any(value is None for value in opening):
        raise ValueError("Opening TWAP proxy has a data gap")
    values = list(prices.values())
    returns = [math.log(b/a) for a,b in zip(values, values[1:])][-180:]
    if len(returns) < 120:
        raise ValueError("Volatility warmup requires 120 observed returns")
    # Zero-drift forecast: retain squared observed moves rather than subtract
    # an estimated trend and make a sustained move look artificially quiet.
    var_per_second = sum(value*value for value in returns)/len(returns)
    if not math.isfinite(var_per_second) or var_per_second <= 0:
        raise ValueError("Observed volatility is unavailable")
    opening_proxy = sum(opening)/60
    basis_ratio = reference/opening_proxy
    current = values[-1]*basis_ratio
    remaining = end-asof
    if remaining >= 60:
        expected_twap = current
    else:
        known = [prices.get(second) for second in range(end-60, asof)]
        if any(value is None for value in known):
            raise ValueError("Final TWAP proxy has a data gap")
        expected_twap = (sum(known)*basis_ratio + remaining*current)/60
    standard_error = current*math.sqrt(var_per_second*future_variance_seconds(remaining))
    p_up = NormalDist().cdf((expected_twap-reference)/standard_error)
    recent = [flow[t] for t in range(asof-30, asof) if t in flow]
    volume = sum(v for v, _ in recent)
    imbalance = 2*sum(b for _, b in recent)/volume-1 if len(recent) == 30 and volume else None
    return dict(momentum={str(n): math.log(values[-1]/values[-1-n]) for n in (5, 30, 120)},
                binance_flow_30=imbalance, strategy=VERSION, source="binance_proxy", calibrated=False,
                reference_source="polymarket_website_openPrice", twap_seconds=60,
                reference=reference, opening_proxy=opening_proxy, basis_ratio=basis_ratio,
                current_proxy=current, expected_twap=expected_twap, p_up=p_up,
                sigma_300=math.sqrt(var_per_second*300), asof=asof)


def choose(info, quotes, *, end, now, rate):
    if not 0 <= now-info['asof'] <= 5:
        return None, [f"predictor age {now-info['asof']:.3f}s outside 0-5s validity window"]
    p_up = info['p_up']
    if not math.isfinite(p_up) or not 0 <= p_up <= 1:
        raise ValueError("Invalid model probability")
    candidates = []
    for side, probability in (("UP", p_up), ("DOWN", 1-p_up)):
        q = quotes[side]
        fee = fee_at(q["ask"], rate)/SHARES
        edge = probability-float(q['ask']+fee)
        reasons = []
        if not 20 <= end-now <= 240:
            reasons.append("fusion entry window requires 20-240s remaining")
        if not D('.12') <= q['ask'] <= D('.88'):
            reasons.append("fusion price range is 0.12-0.88")
        if edge < .04:
            reasons.append(f"estimated net edge {edge:+.3f} < 0.040")
        if q['size'] < 5:
            reasons.append(f"observed ask depth {q['size']} < 5 shares")
        candidates.append((edge, side, reasons))
    eligible = [candidate for candidate in candidates if not candidate[2]]
    edge, side, reasons = max(eligible or candidates)
    if not eligible:
        probability = p_up if side == 'UP' else 1-p_up
        reasons.insert(0, f"{side} ask={quotes[side]['ask']}; model p={probability:.3f}; estimated net edge={edge:+.3f}")
    return (side if eligible else None), reasons


FAVORITE_90 = "favorite_90"
FAVORITE = "confirmed_favorite"
FAVORITE_MIN = D(".80")
FAVORITE_DEPTH = 2*SHARES


def favorite_90(quotes):
    """Directional comparator only. A high midpoint alone is not an edge."""
    up = quotes["UP"]
    midpoint = (up["ask"]+up["bid"])/2
    if midpoint >= D(".90"):
        return "UP"
    if midpoint <= D(".10"):
        return "DOWN"
    return None


def favorite_entry(info, quotes, *, end, now, rate):
    """Price-only comparator for the isolated forward harness."""
    if not 60 <= end-now <= 90:
        return None, ["favorite entry window requires 60-90s remaining"]
    side = favorite_90(quotes)
    if side is None:
        return None, ["no market favorite at 90%"]
    if quotes[side]["size"] < SHARES or quotes[side]["ask"] < D(".90"):
        return None, ["no executable favorite"]
    return side, []


def confirmed_favorite(info, quotes, *, end, now, rate):
    """Predefined paper challenger. Require market and TWAP proxy agreement."""
    if not 60 <= end-now <= 90:
        return None, ["favorite entry window requires 60-90s remaining"]
    if not 0 <= now-info["asof"] <= 5 or not 0 <= info["p_up"] <= 1:
        return None, ["invalid or stale predictor"]
    side = max(quotes, key=lambda s: quotes[s]["bid"])
    q = quotes[side]
    ask = q["ask"]
    probability = D(str(info["p_up"]))
    if side == "DOWN":
        probability = 1-probability
    edge = probability-ask-fee_at(ask,rate)/SHARES
    reasons = []
    if q["bid"] < FAVORITE_MIN:
        reasons.append(f"favorite bid {q['bid']} < 0.80")
    if ask > D(".95"):
        reasons.append(f"favorite ask {ask} > 0.95")
    spread = ask-q["bid"]
    if not 0 < spread <= D(".01"):
        reasons.append(f"favorite spread {spread} outside (0, 0.01]")
    if q["size"] < FAVORITE_DEPTH:
        reasons.append(f"favorite depth {q['size']} < 10 shares")
    if probability < D(".90"):
        reasons.append(f"proxy p={probability:.3f} < 0.900")
    if edge < D(".04"):
        reasons.append(f"estimated net edge {edge:+.3f} < 0.040")
    if reasons:
        reasons.insert(0, f"confirmed favorite: {side} ask={ask}; proxy p={probability:.3f}; "
                          f"estimated net edge={edge:+.3f}")
    return (None if reasons else side), reasons


class Fusion(threading.local):
    def __init__(self):
        self._references = {}

    def reference(self, asset, start, fetch):
        key = (asset, start)
        if key in self._references:
            return self._references[key]
        slug = f"{asset}-updown-5m-{start}"
        event = fetch("https://gamma-api.polymarket.com/events/slug/"+slug)
        self.validate(event, asset, start)
        return self.published(asset, start, fetch)

    @staticmethod
    def validate(event, asset, start):
        slug = f"{asset}-updown-5m-{start}"
        market, = event['markets']
        config = market.get('cryptoMarketConfig') or {}
        expected_source = f"https://data.chain.link/streams/{asset}-usd-twap-60s-streams"
        if (event['slug'] != slug or market['slug'] != slug or config.get('asset') != asset
                or config.get('duration') != '5m' or config.get('twapEnabled') is not True
                or config.get('twapLookbackSeconds') != 60 or market.get('resolutionSource') != expected_source):
            raise ValueError("Unsupported or unverified 60-second TWAP market rules")
        boundaries = ((event.get('startTime'), start), (market.get('eventStartTime'), start),
                      (market.get('endDate'), start+300))
        if any(not isinstance(raw, str) or datetime.fromisoformat(raw.replace('Z', '+00:00')).timestamp() != expected
               for raw, expected in boundaries):
            raise ValueError("Inconsistent reference market window")

    def published(self, asset, start, fetch):
        key = (asset, start)
        iso = lambda second: datetime.fromtimestamp(second, timezone.utc).isoformat().replace('+00:00','Z')
        query = urlencode(dict(symbol=asset.upper(), eventStartTime=iso(start),
                               variant='fiveminute', endDate=iso(start+300)))
        response = fetch("https://polymarket.com/api/crypto/crypto-price?"+query)
        raw = response.get('openPrice')
        if isinstance(raw, bool) or raw is None:
            raise ValueError("Published opening reference unavailable")
        value = float(raw)
        if not math.isfinite(value) or value <= 0 or not start*1000 <= int(response['timestamp']) < (start+300)*1000:
            raise ValueError("Invalid published opening reference")
        self._references[key] = value
        if len(self._references) > 20:
            del self._references[min(self._references, key=lambda k:k[1])]
        return value

    def prepare(self, asset, now, fetch, uncertainty=0):
        current_time = now if callable(now) else lambda: now
        start = int(current_time()//300)*300
        reference = self.reference(asset, start, fetch)
        instant = current_time()
        if int(instant//300)*300 != start:
            raise ValueError("Reference window changed during warmup")
        query = urlencode(dict(symbol=asset.upper()+'USDT', interval='1s',
                               startTime=(start-180)*1000, limit=1000))
        rows = fetch("https://data-api.binance.vision/api/v3/klines?"+query)
        received = current_time()
        if int(received//300)*300 != start:
            raise ValueError("Reference window changed during candle acquisition")
        # Use the latest received closed candles, not a cutoff frozen before
        # network latency elapsed. The lower clock bound still excludes every
        # unfinished/future candle at the time the data becomes available.
        cutoff = received-(uncertainty or 0)
        # The latest REST candle can have been serialized while still forming,
        # even if its scheduled close has passed by receipt. Drop it always;
        # only earlier candles are demonstrably closed at server observation.
        result = forecast(rows[:-1], start=start, end=start+300, now=cutoff, reference=reference)
        result['slug'] = f"{asset}-updown-5m-{start}"
        return result
