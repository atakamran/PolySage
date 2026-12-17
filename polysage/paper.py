"""Public-data-only four-coin 5m paper experiment. No wallet or SDK imports."""
import argparse
from concurrent.futures import ThreadPoolExecutor, wait, FIRST_COMPLETED
from . import execution, public_http
from .stream import Feed

import json
import re
import sqlite3
import ssl
import threading
import time
import uuid
from datetime import datetime
from contextlib import closing, contextmanager
from decimal import Decimal
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import Request
from .fusion import (Fusion, choose as fusion_choice, confirmed_favorite, favorite_90, FAVORITE,
                     FAVORITE_MIN, FAVORITE_DEPTH, FAVORITE_90, favorite_entry)
from .execution import SHARES
from .public_http import urlopen

ROOT = Path(__file__).resolve().parents[1] / "data" / "paper_v2"
UNIT = 1000000
START = 100 * UNIT
# Paper-only capital policy: five shares per entry, one position per asset.
MAX_ENTRY = 5 * UNIT
MAX_EXPOSURE = DAILY_LOSS = MAX_DRAWDOWN = 20 * UNIT
MAX_POSITIONS = 4
D = Decimal
ASSETS = ("btc", "eth", "sol", "xrp")
fusion_engine = Fusion()


class BookTimingError(ValueError):
    """A quote was received outside its usable time window."""


class StaleBookError(BookTimingError):
    """Reacquire depth; old depth does not establish a faulty exchange clock."""


class ClockUnavailableError(BookTimingError):
    """Expected wait while a failed calibration is backing off."""


class NoLiquidityError(ValueError):
    """A valid snapshot lacks liquidity suitable for the configured entry."""


class MarketClock(threading.local):
    def __init__(self):
        self.offset = None
        self.synced = None
        self.uncertainty = None
        self.retry_after = 0

    def now(self):
        if self.offset is None:
            return time.time()
        return time.monotonic() + self.offset

    def sync(self):
        # Bound the exchange's whole-second timestamp by each request's
        # send and receive times. Use the upper bound for conservative ages.
        instant = time.monotonic()
        if instant < self.retry_after:
            raise ClockUnavailableError(f"Exchange clock retry in {self.retry_after-instant:.0f}s")
        # Back off failed attempts, including transport errors, across coins.
        self.retry_after = float("inf")
        try:
            self._sample()
        finally:
            self.retry_after = time.monotonic()+15 if self.retry_after else 0

    def _sample(self):
        low, high = float("-inf"), float("inf")
        for attempt in range(5):
            before = time.monotonic()
            second = int(get("https://clob.polymarket.com/time"))
            received = time.monotonic()
            if not 1_600_000_000 <= second < 4_000_000_000:
                raise BookTimingError("Invalid exchange time")
            low = max(low, second - received)
            high = min(high, second + 1 - before)
            if low > high:
                raise BookTimingError("Inconsistent exchange time samples")
            # Aim for subsecond precision; a wider *conservative upper bound*
            # remains safe within the unchanged 2s freshness budget. Never use
            # the midpoint, which could make old quotes appear fresher.
            if attempt and (high-low <= .9 or attempt == 4 and high-low <= 2):
                self.offset = high
                self.synced = received
                self.uncertainty = high-low
                self.retry_after = 0
                return
            time.sleep((.1, .35, .65, .2, 0)[attempt])
        raise BookTimingError(f"Exchange clock uncertainty {high-low:.3f}s exceeds 2s freshness budget")


clock = MarketClock()
local = threading.local()


def account(root=ROOT):
    root.parent.mkdir(exist_ok=True, parents=True)
    try:
        root.mkdir()
    except FileExistsError:
        db = sqlite3.connect((root / "account.db").as_uri() + "?mode=rw", uri=True)
        if db.execute("pragma quick_check").fetchone() != ("ok",):
            raise RuntimeError("Ledger damaged")
        if db.execute("select count(*) from experiment").fetchone() != (1,):
            raise RuntimeError("Invalid experiment")
        return db
    db = sqlite3.connect(root / "account.db")
    with db:
        db.executescript("""
        CREATE TABLE experiment(id TEXT PRIMARY KEY, start INTEGER CHECK(start=100000000));
        CREATE TABLE orders(slug TEXT PRIMARY KEY, side TEXT, token TEXT, expiry INTEGER,
            cost INTEGER, fee INTEGER, filled REAL, outcome TEXT, paid INTEGER, settled REAL);
        CREATE TABLE events(ts REAL, slug TEXT, kind TEXT, detail TEXT);
        """)
        db.execute("insert into experiment values (?,?)", (str(uuid.uuid4()), START))
    return db


def record(db, slug, kind, **detail):
    db.execute("insert into events values (?,?,?,?)",
               (clock.now(), slug, kind, json.dumps(detail, default=str)))


def summary(db):
    if db.in_transaction:
        return _summary(db)
    with db:
        db.execute("begin")
        return _summary(db)


def _summary(db):
    exp, start = db.execute("select * from experiment").fetchone()
    realized_equity = peak = start
    max_dd = active = expired = 0
    now = clock.now()
    day = int(now // 86400)
    daily = fees = pending = wins = losses = 0
    streak = last_loss = gains = lost = 0
    unsettled = []
    for slug, cost, fee, paid, settled, expiry in db.execute(
            "select slug,cost,fee,paid,settled,expiry from orders order by settled is null,settled,rowid"):
        fees += fee
        if paid is None:
            pending += cost
            unsettled.append((slug, expiry))
            if expiry <= now:
                expired += cost
            else:
                active += cost
        else:
            realized_equity += paid-cost
            peak = max(peak, realized_equity)
            max_dd = max(max_dd, peak-realized_equity)
            gains += max(paid-cost, 0)
            lost += max(cost-paid, 0)
            streak = streak+1 if paid < cost else 0
            if paid < cost:
                last_loss = settled
            wins += paid > cost
            losses += paid < cost
            if int(settled // 86400) == day:
                daily += paid - cost
    reserved = 0
    for table in ("reservation", "reservations"):
        if db.execute("select 1 from sqlite_master where name=?", (table,)).fetchone():
            reserved += db.execute(f"select coalesce(sum(amount),0) from {table}").fetchone()[0]
    value = None if pending else 0
    marks = []
    for slug, expiry in unsettled:
        mark = db.execute("select ts,detail from events where slug=? and kind='mark' order by rowid desc limit 1",
                          (slug,)).fetchone()
        if expiry <= now or not mark or not 0 <= now-mark[0] <= 2:
            break
        marks.append(json.loads(mark[1])["bid_value"])
    else:
        value = sum(marks)
    cash = realized_equity-pending
    decided = wins + losses
    return dict(experiment=exp, initial=start/UNIT, cash=(cash-reserved)/UNIT, reserved=reserved/UNIT,
                consecutive_losses=streak, exposure=(pending+reserved)/UNIT,
                loss_pause_until=last_loss+1800 if streak >= 4 and now < last_loss+1800 else None,
                profit_factor=gains/lost if lost else None,
                mean_net=(realized_equity-start)/UNIT/(wins+losses) if wins+losses else None,
                active_cost=active/UNIT, awaiting_settlement=expired/UNIT,
                unrealized_value=value, max_drawdown=max_dd/UNIT,
                unsettled_cost=pending/UNIT, equity_at_cost=realized_equity/UNIT,
                realized=(realized_equity-start)/UNIT, fees=fees/UNIT, today=daily/UNIT,
                drawdown=(peak-realized_equity)/UNIT, wins=wins, losses=losses,
                open_positions=len(unsettled), max_positions=MAX_POSITIONS,
                exposure_limit=MAX_EXPOSURE/UNIT, daily_loss_limit=DAILY_LOSS/UNIT,
                drawdown_limit=MAX_DRAWDOWN/UNIT,
                win_rate=wins/decided if decided else None,
                loss_rate=losses/decided if decided else None,
                win_pct=round(100*wins/decided, 2) if decided else None,
                loss_pct=round(100*losses/decided, 2) if decided else None)


def get(url, *, book_tokens=None):
    """Fetch public JSON; retry transient transport failures, never HTTP denials."""
    parts = urlsplit(url)
    endpoint = f"{parts.hostname}{parts.path}"
    request = Request(url, headers={
        "User-Agent": "PolySage/2.0 (public market data research)",
        "Accept": "application/json",
        "Cache-Control": "no-cache",
    })
    if book_tokens is not None:
        # Public read-only batch query; never allow this transport to post orders.
        if url != 'https://clob.polymarket.com/books':
            raise ValueError('POST is restricted to public book queries')
        request.data = json.dumps([dict(token_id=t) for t in book_tokens]).encode()
        request.add_header('Content-Type', 'application/json')
    fast = getattr(local, "running", False)
    connect, read = (5, 2 if parts.path in ("/time", "/book", "/books") else 8)
    deadline = getattr(local, 'request_deadline', None)
    for attempt in range(2):
        timeout = (connect, read) if fast else 15
        if deadline is not None:
            remaining = deadline-time.monotonic()
            if remaining <= 0:
                raise BookTimingError("Post-arrival snapshot acquisition deadline exceeded")
            # Budget both connection/TLS setup and the response read. Requests
            # uses separate socket timeouts, not an overall request deadline.
            timeout = (min(connect, remaining/2), min(read, remaining/2))
        public_http.check_limit(parts.hostname)
        sent = time.monotonic()
        status = "transport"
        try:
            with urlopen(request, timeout=timeout) as response:
                status = "invalid_json"
                data = json.load(response)
                status = "ok"
                return data
        except PermissionError:
            status = "local_denial"
            raise
        except HTTPError as error:
            status = f"http_{error.code}"
            error.close()
            if (error.code == 429 or error.code == 403 and fast
                    or error.code in (500, 502, 503, 504) and error.headers and error.headers.get("Retry-After")):
                public_http.defer(parts.hostname, error.headers, 60 if error.code == 403 else 15)
            hint = ("; public API access denied by server/network policy"
                    if error.code == 403 else "")
            if (attempt or error.code not in (500, 502, 503, 504)
                    or error.headers and error.headers.get("Retry-After")):
                raise OSError(f"market data {endpoint}: HTTP {error.code}{hint}") from error
            public_http.close()
        except (URLError, TimeoutError, ConnectionError, ssl.SSLError) as error:
            reason = error.reason if isinstance(error, URLError) else error
            status = "timeout" if isinstance(reason, TimeoutError) else "transport"
            if isinstance(reason, ssl.SSLCertVerificationError):
                status = "certificate"
                raise OSError(f"market data {endpoint}: TLS certificate verification failed; "
                              "check system clock and trusted CA certificates") from error
            public_http.close()  # discard failed pooled sockets before reconnecting
            if deadline is not None and time.monotonic() >= deadline:
                raise BookTimingError("Post-arrival snapshot acquisition deadline exceeded") from error
            if attempt == 1:
                kind = "connection/TLS timed out" if isinstance(reason, TimeoutError) else "connection/TLS failed"
                description = (f"{timeout[0]:g}s connect / {timeout[1]:g}s read"
                               if isinstance(timeout, tuple) else f"{timeout}s")
                raise OSError(f"market data {endpoint}: {kind} after 2 attempts "
                              f"({description} timeout); check network/proxy connectivity") from error

        finally:
            if hasattr(local, "timings"):
                local.timings.append((endpoint, round((time.monotonic()-sent)*1000, 2), status))
        delay = .15 if fast else 1
        if deadline is not None and deadline-time.monotonic() <= delay:
            raise BookTimingError("Post-arrival snapshot acquisition deadline exceeded")
        time.sleep(delay)


def array(value):
    return json.loads(value) if isinstance(value, str) else value


def market(slug):
    event = get("https://gamma-api.polymarket.com/events/slug/" + slug)
    m, = event["markets"]
    if event["slug"] != slug or m["slug"] != slug:
        raise ValueError("Wrong market")
    if getattr(local, "running", False) and m.get("closed") is False:
        asset, _, _, start = slug.split("-")
        Fusion.validate(event, asset, int(start))
        local.observed = slug
    names = [x.upper() for x in array(m["outcomes"])]
    tokens = array(m["clobTokenIds"])
    if (sorted(names) != ["DOWN", "UP"] or len(set(tokens)) != 2
            or len(tokens) != 2 or not all(isinstance(t, str) and t.isascii() and t.isdigit() and str(int(t)) == t and int(t)>0 for t in tokens)):
        raise ValueError("Unknown token mapping")
    return m, dict(zip(names, tokens))


def book(token, after=0):
    b = get("https://clob.polymarket.com/book?token_id=" + token)
    return parse_book(b, token, after)


def books(tokens):
    rows = get('https://clob.polymarket.com/books', book_tokens=list(tokens.values()))
    if not isinstance(rows, list) or len(rows) != len(tokens):
        raise ValueError('Incomplete batch book response')
    by_token = {str(row['asset_id']): row for row in rows}
    if len(by_token) != len(rows) or set(by_token) != set(tokens.values()):
        raise ValueError('Batch book token mismatch or duplicate')
    quotes = {}
    for side, token in tokens.items():
        try:
            quotes[side] = parse_book(by_token[token], token)
        except ValueError as error:
            raise type(error)(f'{side} book: {error}') from error
    return quotes


def parse_book(b, token, after=0):
    ts = int(b["timestamp"]) / 1000
    if str(b["asset_id"]) != token:
        raise ValueError("Book token mismatch; refusing another outcome's quotes")
    age = clock.now() - ts
    if age < 0:
        raise BookTimingError(f"Book timestamp is {-age:.3f}s ahead of local clock; "
                         "synchronize system time before paper trading")
    if age > 2:
        raise StaleBookError(f"Book is stale (age={age:.3f}s, maximum=2s); "
                         "check connection latency and system clock")
    if ts < after:
        raise BookTimingError("Book predates simulated order arrival; waiting for a new snapshot")
    tick = D(str(b["tick_size"]))
    if not 0 < tick < 1 or not 0 < D(str(b["min_order_size"])) <= 5:
        raise ValueError("Invalid tick or minimum")
    levels = {}
    for key in ("asks", "bids"):
        if not b[key]:
            raise NoLiquidityError(f"Empty {key} depth; no executable liquidity on this side")
        rows = []
        for row in b[key]:
            price, size = D(row["price"]), D(row["size"])
            if not price.is_finite() or not size.is_finite():
                reason = "non-finite price or size"
            elif not 0 < price < 1:
                reason = f"price {price} outside (0, 1)"
            elif price % tick:
                reason = f"price {price} off tick {tick}"
            elif size <= 0:
                reason = f"nonpositive size {size}"
            else:
                rows.append((price, size))
                continue
            raise ValueError(f"Invalid {key} depth: {reason}")
        rows.sort()
        if len({p for p, _ in rows}) != len(rows):
            raise ValueError("Duplicate depth price")
        if key == "asks":
            ladder = rows
        levels[key] = rows[0 if key == "asks" else -1]
    ask, size = levels["asks"]
    bid, support = levels["bids"]
    if ask <= bid:
        raise ValueError(f"Crossed book (bid={bid}, ask={ask})")
    if ask-bid > D(".02"):
        raise NoLiquidityError(f"Bid/ask spread {ask-bid} exceeds 0.02 maximum (bid={bid}, ask={ask})")
    return dict(ts=ts, ask=ask, size=size, bid=bid, support=support, asks=ladder,
                tick=tick, minimum=D(str(b["min_order_size"])), condition=b.get("market"))


def risk_reason(db, slug, amount, state):
    """Called under BEGIN IMMEDIATE; pending outcomes are always fully at risk."""
    asset = slug.split("-", 1)[0]
    directory = Path(db.execute("pragma database_list").fetchone()[2]).parent
    if (directory / "STOP").exists():
        return "emergency STOP"
    if state["loss_pause_until"]:
        return "four consecutive losses: 30 minute entry pause"
    if time.monotonic() < getattr(local, "data_pause", 0):
        return "data quality pause"
    positions = [s for s, in db.execute("select slug from orders where paid is null")]
    reservations = [s for s, in db.execute("select slug from reservations")]
    exposure = round((state["unsettled_cost"]+state["reserved"])*UNIT)
    if db.execute("select 1 from orders where slug=?", (slug,)).fetchone():
        return "market already purchased"
    if any(s.split("-", 1)[0] == asset for s in positions+reservations):
        return f"{asset.upper()} already held or reserved"
    return budget_reason(amount, cash=round(state["cash"]*UNIT), exposure=exposure,
                         today=round(state["today"]*UNIT), drawdown=round(state["drawdown"]*UNIT),
                         slots=len(positions)+len(reservations))


def budget_reason(amount, *, cash, exposure, today, drawdown, slots, cap=MAX_EXPOSURE):
    """Integer microdollars shared by online accounting and offline replay."""
    if not 0 < amount <= MAX_ENTRY:
        return "per-entry cost limit"
    if slots >= MAX_POSITIONS:
        return "maximum simultaneous positions"
    if amount > cash:
        return "insufficient available cash"
    if exposure+amount > cap:
        return "aggregate exposure limit"
    if today-exposure-amount < -min(cap, DAILY_LOSS):
        return "daily worst-case loss limit"
    if drawdown+exposure+amount > min(cap, MAX_DRAWDOWN):
        return "worst-case drawdown limit"


def reservation_schema(db):
    # Add a new table without rewriting old orders or an interrupted v2 intent.
    db.execute("""create table if not exists reservations(
        slug text primary key, asset text not null unique,
        amount integer not null check(amount>0))""")


def reserve(db, slug, amount, **detail):
    with db:
        db.execute("begin immediate")
        reservation_schema(db)
        state = summary(db)
        reason = risk_reason(db, slug, amount, state)
        if reason:
            record(db, slug, "skip-risk", reason=reason)
            local.skip_reason = reason
            return False
        db.execute("insert into reservations values(?,?,?)", (slug, slug.split("-", 1)[0], amount))
        record(db, slug, "intent", version=execution.VERSION, tif=execution.TIF, shares=SHARES, **detail)
    return True


def release(db, slug, **detail):
    with db:
        db.execute("begin immediate")
        for table in ("reservation", "reservations"):
            if db.execute("select 1 from sqlite_master where name=?", (table,)).fetchone():
                if db.execute(f"delete from {table} where slug=?", (slug,)).rowcount:
                    record(db, slug, "cancel", **detail)


def recover(db):
    # Called only after taking the exclusive runner lock. No remote orders exist.
    for table in ("reservation", "reservations"):
        if db.execute("select 1 from sqlite_master where name=?", (table,)).fetchone():
            for slug, in db.execute(f"select slug from {table}").fetchall():
                release(db, slug, reason="interrupted paper intent")


def fill(db, slug, side, token, end, price, rate, match=None, *, require_reservation=False):
    # Five-share FOK at the observed ask. No partial exit or synthetic fallback.
    fee = execution.fee_at(price,rate)
    if match:
        if match["shares"] != SHARES or match["tif"] != execution.TIF or match.get("unfilled", 0):
            raise ValueError("Ledger accepts only completed five-share FOK orders")
        fee = match["fee"]
    cost = int(((match["gross"] if match else SHARES*price)+fee)*UNIT)
    with db:
        db.execute("begin immediate")
        reservation_schema(db)
        reserved = db.execute("select amount from reservations where slug=?", (slug,)).fetchone()
        db.execute("delete from reservations where slug=?", (slug,))
        s = summary(db)
        reason = risk_reason(db, slug, cost, s)
        if require_reservation and not reserved:
            reason = "missing reservation"
        if reason or clock.now() >= end or reserved and cost > reserved[0]:
            record(db, slug, "skip-risk", reason=reason or "expired or cost exceeds reservation")
            if reserved:
                record(db, slug, "cancel", reason=reason or "expired or cost exceeds reservation")
            return
        db.execute("insert into orders values (?,?,?,?,?,?,?,NULL,NULL,NULL)",
                   (slug, side, token, end, cost, int(fee*UNIT), clock.now()))
        record(db, slug, "fill", price=price, shares=SHARES, fee=fee, execution=match)
    return True


def resolve(db, slug, side, token):
    m, mapping = market(slug)
    if mapping[side] != token:
        return
    winner = winner_of(m, mapping)
    if not winner:
        return
    with db:
        updated = db.execute("""update orders set paid=?, outcome=?, settled=?
            where slug=? and paid is null and expiry<=? and side=? and token=?""",
            (SHARES*UNIT if winner == side else 0, winner, clock.now(), slug, clock.now(), side, token))
        if updated.rowcount:
            record(db, slug, "virtual-payout", winner=winner)


def winner_of(m, mapping):
    if m["closed"] is not True:
        return
    prices = [D(str(p)) for p in array(m["outcomePrices"])]
    official = (m.get("umaResolutionStatus") == "resolved"
                or m.get("resolutionStatus") == "resolved" and m.get("resolutionMechanism") == "oracle")
    if sorted(prices) != [0, 1] or not official:
        return
    return list(mapping)[prices.index(1)]


def observe(asset="btc", *, prediction=None):
    if asset not in ASSETS:
        raise ValueError("Unsupported asset")
    start = int(clock.now()//300)*300
    slug = f"{asset}-updown-5m-{start}"
    m, tokens = market(slug)
    end = datetime.fromisoformat(m["endDate"].replace("Z", "+00:00")).timestamp()
    if end != start+300 or m["closed"] is not False or m["acceptingOrders"] is not True:
        raise ValueError("Inactive or inconsistent window")
    schedule = m.get("feeSchedule")
    if not isinstance(schedule, dict) or "rate" not in schedule or "exponent" not in schedule:
        raise ValueError("Missing verified market fee schedule")
    rate = D(str(schedule["rate"]))
    expected_rate = D(".05") if asset == "btc" else D(".01")
    if (m["feesEnabled"] is not True or rate != expected_rate
            or schedule["exponent"] != 1):
        raise ValueError(f"Unsupported {asset.upper()} fee schedule")
    # Slow predictor I/O must finish before the short-lived execution quotes.
    # A single public batch read avoids waiting on a second HTTP connection.
    condition = m.get("conditionId")
    if getattr(local, "running", False) and not condition:
        raise ValueError("Missing market condition ID")
    if getattr(local, "running", False) and condition:
        if local.feed is None or (local.feed.tokens, local.feed.condition) != (tuple(tokens.values()), condition):
            if local.feed:
                local.feed.close()
            local.feed = Feed(tokens.values(), condition)
            local.feed.worker.start()
    info = prediction() if prediction else None
    quotes = None
    if getattr(local, "feed", None) and condition:
        rows = local.feed.read()
        if set(rows) == set(tokens.values()):
            try:
                quotes = {side: parse_book(dict(rows[token], tick_size=m["orderPriceMinTickSize"],
                                                min_order_size=m["orderMinSize"]), token)
                          for side, token in tokens.items()}
                local.source = "ws"
            except (KeyError, TypeError, ValueError, ArithmeticError):
                pass
    if quotes is None:
        quotes = books(tokens)
        local.source = "rest"
    if condition and any(q.get("condition") != condition for q in quotes.values()):
        raise ValueError("Wrong book condition")
    now = clock.now()
    if any(not 0 <= now-q["ts"] <= 2 for q in quotes.values()):
        raise StaleBookError("Batch books expired before decision")
    if now >= end:
        raise BookTimingError("Market expired during snapshot")
    result = slug, tokens, end, rate, quotes
    return (*result, info) if prediction else result


def snapshot(asset="btc", *, prediction=None):
    if time.monotonic() < clock.retry_after:
        raise ClockUnavailableError(f"Exchange clock retry in {clock.retry_after-time.monotonic():.0f}s")
    if getattr(local, "probing", False) or clock.synced is not None and time.monotonic()-clock.synced >= 60:
        clock.sync()
    acquire = lambda: observe(asset, prediction=prediction) if prediction else observe(asset)
    try:
        return acquire()
    except StaleBookError:
        # Refresh prediction and both books together. Do not create extra time
        # requests/cooldowns because the exchange returned an old depth sample.
        time.sleep(.15)
        return acquire()
    except BookTimingError:
        # Discard both quotes. Never reuse a rejected book after clock recovery.
        if clock.synced is None or time.monotonic()-clock.synced >= 15:
            clock.sync()
        else:
            time.sleep(.2)
        return acquire()


def cycle(db, asset="btc", strategy="momentum", *, sample_only=False):
    if strategy not in ("oracle_fusion", FAVORITE, FAVORITE_90, "momentum"):
        raise ValueError("Unsupported paper strategy")
    holdings = [] if sample_only else [row for row in db.execute("select slug,side,token,expiry from orders where paid is null order by expiry,rowid")
                if row[0].split("-", 1)[0] == asset or row[0].split("-", 1)[0] not in ASSETS and asset == "btc"]
    held_asset = asset if holdings else None
    current_start = int(clock.now()//300)*300
    current_slug = f"{asset}-updown-5m-{current_start}"
    if (holdings and strategy in ("oracle_fusion", FAVORITE, FAVORITE_90) and getattr(local, "running", False)
            and 60 <= current_start+300-clock.now() <= 90 and getattr(local, "sampled", None) != current_slug):
        try:
            cycle(db, asset, strategy, sample_only=True)
        except ERRORS as error:
            with db:
                record(db, current_slug, "research-error", reason=str(error))
    messages = []
    for held in holdings:
        if clock.now() >= held[3]:
            resolve(db, *held[:3])
            paid = db.execute("select paid from orders where slug=?", (held[0],)).fetchone()[0]
            if paid is not None:
                messages.append(f"SETTLED {held[0]}: official outcome; virtual payout ${paid/UNIT:.2f}")
            else:
                messages.append(f"WAIT {held[0]}: expired position pending official resolution")
            continue
        if getattr(local, "running", False):
            mark = book(held[2])
            if mark["support"] >= SHARES:
                with db:
                    db.execute("insert into events values (?,?,?,?)", (mark["ts"], held[0], "mark",
                               json.dumps(dict(bid_value=float(SHARES*mark["bid"])))))
        messages.append(f"HOLD {held[0]}: position open; {held[3]-clock.now():.0f}s until expiry")
    if messages:
        return "; ".join(messages)
    info = None
    if strategy == "momentum" and getattr(local, "running", False) and clock.synced is None:
        clock.sync()
    if strategy in ("oracle_fusion", FAVORITE, FAVORITE_90):
        if clock.synced is None or time.monotonic()-clock.synced >= 60:
            clock.sync()
        # Warm immutable window metadata before acquiring fast-changing data.
        fusion_engine.reference(asset, int(clock.now()//300)*300, get)
        slug, tokens, end, rate, quotes, info = snapshot(asset, prediction=lambda:
            fusion_engine.prepare(asset, clock.now, get, clock.uncertainty))
        # snapshot reruns the prediction as well as both books after clock
        # recovery, so the returned observation already uses the new clock.
    else:
        slug, tokens, end, rate, quotes = snapshot(asset)
    now = clock.now()
    if any(not 0 <= now-q["ts"] <= 2 for q in quotes.values()):
        return f"SKIP {slug}: books became stale before decision"
    if sum(q["ask"] for q in quotes.values()) < 1 or sum(q["bid"] for q in quotes.values()) > 1:
        return f"SKIP {slug}: UP/DOWN quotes inconsistent across snapshots"
    with db:
        record(db, slug, "snapshot", quotes=quotes, strategy=strategy, rate=rate,
               tokens=tokens, end=end, decision_ts=now, source=getattr(local, "source", None))
    minimum_price, minimum_depth = D(".65"), 10
    if info is not None:
        if info['slug'] != slug:
            return f"WAIT {slug}: reference window changed during prediction"
        with db:
            record(db, slug, "prediction", prediction=info)
        if (getattr(local, "running", False) and 60 <= end-now <= 90
                and getattr(local, "sampled", None) != slug and 0 <= now-info["asof"] <= 5):
            local.sampled = slug
            local.shadow = (slug, now, tokens, quotes, end)
            # Log before any later depth or result is known. Never reserve
            # money for a shadow signal or use a second account for sizing.
            candidate, why = confirmed_favorite(info, quotes, end=end, now=now, rate=rate)
            with db:
                record(db, slug, "favorite-signal", decision_ts=now, side=candidate,
                       favorite_90=favorite_90(quotes), reasons=why, strategy=FAVORITE,
                       research_only=strategy != FAVORITE or sample_only)
        choose = {FAVORITE:confirmed_favorite, FAVORITE_90:favorite_entry}.get(strategy, fusion_choice)
        side, reasons = choose(info, quotes, end=end, now=now, rate=rate)
        details = (f"{slug}: {end-now:.0f}s left; fusion P(up)={info['p_up']:.3f} "
                   f"[uncalibrated proxy]; PTB={info['reference']:.6f}")
        if reasons or side is None:
            return f"WAIT {details}; " + "; ".join(reasons)
        minimum_price, minimum_depth = {
            FAVORITE:(FAVORITE_MIN, FAVORITE_DEPTH), FAVORITE_90:(D(".90"), SHARES)
        }.get(strategy, (D(".12"), SHARES))
        q = quotes[side]
    else:
        # Previous experimental favorite-price filter, retained explicitly.
        side = max(quotes, key=lambda k: quotes[k]["bid"])
        q = quotes[side]
        reasons = momentum_reasons(q, now, end, held_asset)
        context = f"{slug}: {end-now:.0f}s left; {side} ask={q['ask']}"
        if reasons:
            return f"WAIT {context}; " + "; ".join(reasons)
    if sample_only:
        return f"WAIT {slug}: research observation only; no order"
    started = time.monotonic()
    submitted = clock.now()
    if any(not 0 <= submitted-quote["ts"] <= 2 for quote in quotes.values()):
        return f"SKIP {slug}: books became stale before intent"
    if strategy in (FAVORITE, FAVORITE_90) and not 60 <= end-submitted <= 90:
        return f"SKIP {slug}: favorite window changed before intent"
    if info and not 0 <= submitted-info["asof"] <= 5:
        return f"SKIP {slug}: predictor stale before intent"
    arrival = submitted + execution.DELAY
    if getattr(local, "running", False):
        plan = execution.prepare_buy(slug=slug, outcome=side, tokens=tokens, quotes=quotes,
                                     rate=rate, now=submitted, expiry=end, strategy=strategy)
    else:
        # Standalone offline cycles may supply only top-of-book observations.
        plan = execution.buy_terms(q["ask"],rate)
    maximum = int(plan["max_cost"]*UNIT)
    if not reserve(db, slug, maximum, side=side, limit=plan["limit"], arrival=arrival, plan=plan,
                   clock_uncertainty=clock.uncertainty, strategy=strategy, rate=rate,
                   model_version=info.get('strategy') if info else None):
        return f"SKIP {slug}: risk, cash, expiry, or duplicate-market guard ({getattr(local, 'skip_reason', 'unknown')})"
    try:
        return arrive(db, slug, side, tokens, end, q, rate, strategy, minimum_price,
                      minimum_depth, arrival, started, require_reservation=True)
    finally:
        release(db, slug, reason="interrupted execution")


@contextmanager
def request_budget(deadline):
    previous = getattr(local, 'request_deadline', None)
    local.request_deadline = deadline if previous is None else min(deadline, previous)
    try:
        yield
    finally:
        local.request_deadline = previous


def arrival_book(token, after, initial):
    feed = getattr(local, 'feed', None)
    if feed:
        row = feed.read().get(token)
        if row and row.get('market') == initial.get('condition'):
            try:
                # Execution needs the arrival book's own order parameters.
                # A tick change can make the original limit off-grid; do not
                # overwrite it with decision-time metadata or invent missing fields.
                return parse_book(row, token, after)
            except (KeyError, TypeError, ValueError, ArithmeticError):
                pass  # missing, invalid or pre-arrival WS depth requires fresh REST
    return book(token, after)


def arrive(db, slug, side, tokens, end, q, rate, strategy, minimum_price,
           minimum_depth, arrival, started, *, require_reservation=False):
    time.sleep(execution.DELAY)
    # Arrival is expressed using the conservative exchange-clock upper bound.
    # Allow that uncertainty to elapse before declaring an exchange snapshot old.
    wait_budget = 2 + (clock.uncertainty or 0)
    deadline = time.monotonic() + wait_budget
    try:
        while True:
            try:
                if time.monotonic() >= deadline:
                    raise BookTimingError("Post-arrival snapshot acquisition deadline exceeded")
                with request_budget(deadline):
                    fresh = arrival_book(tokens[side], arrival, q)
                if time.monotonic() > deadline:
                    raise BookTimingError("Post-arrival snapshot acquisition deadline exceeded")
                break
            except BookTimingError:
                if time.monotonic() >= deadline or clock.now() >= end-2:
                    raise
                time.sleep(max(0, min(.25, deadline-time.monotonic())))
    except BookTimingError as error:
        release(db, slug, reason=str(error), acquisition_budget=wait_budget)
        return f"CANCEL {slug}: no valid post-arrival book within {wait_budget:.3f}s; {error}"
    except (OSError, ValueError, KeyError, TypeError, ArithmeticError):
        release(db, slug, reason="arrival book unavailable")
        raise
    received = clock.now()
    with db:
        record(db, slug, "arrival-book", quote=fresh, received=received,
               latency_ms=round((time.monotonic()-started)*1000, 2))
    cancelled = []
    if q.get("condition") != fresh.get("condition"):
        cancelled.append("arrival condition mismatch")
    if strategy == FAVORITE and (fresh["bid"] < FAVORITE_MIN or fresh["ask"]-fresh["bid"] > D(".01")):
        cancelled.append("favorite lost book support")
    if fresh["ask"] < minimum_price:
        cancelled.append(f"arrival ask {fresh['ask']} below {minimum_price}")
    if fresh["ask"] > q["ask"]:
        cancelled.append(f"ask moved from limit {q['ask']} to {fresh['ask']}")
    if fresh["size"] < minimum_depth:
        cancelled.append(f"arrival ask depth {fresh['size']} < {minimum_depth} shares")
    if clock.now() >= end-2:
        cancelled.append("too close to market expiry")
    if cancelled:
        release(db, slug, reasons=cancelled)
        return f"CANCEL {slug}: " + "; ".join(cancelled)
    match = None
    if getattr(local, "running", False) and "asks" not in fresh:
        raise ValueError("Missing validated depth")
    if "asks" in fresh:
        match = execution.execute(fresh, limit=q["ask"], rate=rate, arrival=arrival,
                                  received=received, expiry=end)
        if not match:
            release(db, slug, reason="FOK depth")
            return f"CANCEL {slug}: insufficient FOK depth"
    if fill(db, slug, side, tokens[side], end, fresh["ask"], rate, match, require_reservation=require_reservation):
        return f"PAPER BUY {slug}: 5 {side} shares @ {fresh['ask']} plus simulated fee ({strategy})"
    return f"SKIP {slug}: risk, cash, expiry, or duplicate-market guard"


def momentum_reasons(q, now, end, held_asset):
    reasons = []
    if held_asset:
        reasons.append(f"shared account exposure already held by {held_asset.upper()}")
    if not 30 <= end-now <= 90:
        reasons.append("entry window requires 30-90s remaining")
    if not D(".65") <= q["ask"] <= D(".85"):
        reasons.append("price must be 0.65-0.85")
    if q["support"] < 2*q["size"]:
        reasons.append(f"bid depth {q['support']} < 2 x ask depth {q['size']}")
    if q["size"] < 10:
        reasons.append(f"ask depth {q['size']} < 10 shares")
    return reasons


def writer_lock(root):
    # Independent SQLite lock permits concurrent read-only status requests.
    guard = sqlite3.connect(root / "writer.lock", timeout=0)
    try:
        guard.execute("begin exclusive")
    except sqlite3.Error:
        guard.close()
        raise
    return guard


ERRORS = (OSError, ValueError, KeyError, TypeError, ArithmeticError, IndexError, AttributeError)


def probe(asset):
    start = time.monotonic()
    local.timings = []
    local.probing = True
    try:
        slug, _, end, rate, quotes = snapshot(asset)
        result = dict(asset=asset, slug=slug, remaining=end-clock.now(),
                      fee_rate=rate, clock_uncertainty=clock.uncertainty, quotes=quotes)
    except ERRORS as exc:
        result = dict(asset=asset, error=str(exc))
    finally:
        local.probing = False
        public_http.close()
    result.update(elapsed_ms=round((time.monotonic()-start)*1000, 2), requests=local.timings)
    return result


def shadow(db, slug, decision, tokens, quotes, end):
    # After the strategy has returned, never delay an order to obtain research data.
    # Retain independent post-decision pairs for latency sensitivity.
    # Never backdate a later pair or reuse a pre-arrival book.
    for delay in (execution.DELAY, 1.5):
        target = decision + delay
        time.sleep(max(0, target-clock.now()))
        try:
            deadline = min(end-2, target+2)
            if clock.now() >= deadline:
                raise BookTimingError("Shadow deadline missed")
            with request_budget(time.monotonic()+deadline-clock.now()):
                fresh = books(tokens)
            received = clock.now()
            if not target <= received <= deadline or any(
                    not target <= q["ts"] <= received or q["condition"] != quotes[k]["condition"]
                    for k, q in fresh.items()):
                raise BookTimingError("Unpaired or late shadow depth")
            with db:
                record(db, slug, "shadow", decision_ts=decision, received=received,
                       delay=delay, quotes=fresh)
        except ERRORS as exc:
            with db:
                record(db, slug, "shadow-error", delay=delay, reason=str(exc))


def monitor(path, asset, strategy, stop, watch):
    local.running = True
    local.feed = None
    local.data_pause = 0
    failures = 0
    try:
        with closing(sqlite3.connect(path.as_uri()+"?mode=rw", uri=True, timeout=15)) as db:
            while not stop.is_set():
                if not watch and not db.execute("select 1 from orders where paid is null and slug like ?",
                                                (asset+"-%",)).fetchone():
                    return
                start = time.monotonic()
                local.timings = []
                local.observed = local.source = local.shadow = None
                try:
                    decision = cycle(db, asset, strategy)
                    category = decision.split()[0]
                    message = status_line(decision)
                    if category in ("WAIT", "SKIP") and any(x in decision for x in (
                            "stale", "predictor age", "window changed", "quotes inconsistent")):
                        category = "data_error"
                    if "shared account exposure" in decision:
                        category = "exposure"
                except ClockUnavailableError as exc:
                    category, message = "clock_wait", f"[wait] {asset.upper()} | {exc}"
                except NoLiquidityError as exc:
                    category, message = "liquidity", f"[skip] {asset.upper()} | {exc}"
                except sqlite3.OperationalError as exc:
                    if getattr(exc, "sqlite_errorcode", None) not in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED):
                        raise
                    print(f"[warn] {asset.upper()} | ledger busy, pausing entries", flush=True)
                    local.data_pause = time.monotonic()+30
                    stop.wait(5)
                    continue
                except ERRORS as exc:
                    category, message = "data_error", f"[warn] {asset.upper()} | {exc}"
                if category == "data_error":
                    failures += 1
                    if failures >= 3:
                        local.data_pause = time.monotonic()+30
                        failures = 0
                elif category != "clock_wait":
                    failures = 0
                elapsed = round((time.monotonic()-start)*1000, 2)
                with db:
                    record(db, local.observed or asset, "cycle", category=category,
                           message=message, requests=local.timings, elapsed_ms=elapsed,
                           source=local.source, strategy=strategy,
                           data_pause_s=max(0, local.data_pause-time.monotonic()),
                           stream=local.feed.status() if local.feed else None,
                           ws_error=local.feed.error if local.feed else None)
                print(message, flush=True)
                if local.shadow:
                    shadow(db, *local.shadow)
                # Once officially paid, this asset can observe the new window
                # immediately. Other workers and their holdings are independent.
                if category != "SETTLED":
                    stop.wait(5)
    finally:
        if local.feed:
            local.feed.close()
        public_http.close()
        local.running = False


def parallel(db, assets, strategy):
    path = Path(db.execute("pragma database_list").fetchone()[2])
    stop = threading.Event()
    held = {slug.split("-")[0] for slug, in db.execute("select slug from orders where paid is null")}
    work = set(assets) | held.intersection(ASSETS)
    with ThreadPoolExecutor(len(work)+1, thread_name_prefix="paper") as pool:
        try:
            futures = [pool.submit(monitor, path, a, strategy, stop, a in assets) for a in work]
            futures.append(pool.submit(label_monitor, path, stop))
            while futures:
                done, futures = wait(futures, timeout=.5, return_when=FIRST_COMPLETED)
                for future in done:
                    future.result()
        finally:
            stop.set()
    return 0


def label_monitor(path, stop):
    """Resolve observed abstentions as well as trades, without delaying entries."""
    from .research import collect
    try:
        with closing(sqlite3.connect(path.as_uri()+"?mode=rw", uri=True, timeout=15)) as db:
            while not stop.wait(60):
                collect(db, limit=8, stop=stop)
    finally:
        public_http.close()


def main(args):
    parser = argparse.ArgumentParser()
    parser.add_argument("--once", action="store_true")
    parser.add_argument("--status", action="store_true")
    parser.add_argument("--history", action="store_true")
    parser.add_argument("--probe", action="store_true", help="read public books without writing to the account")
    parser.add_argument("--assets", default=",".join(ASSETS), help="comma-separated subset of btc,eth,sol,xrp")
    parser.add_argument("--strategy", choices=("oracle_fusion", FAVORITE, "momentum"), default="oracle_fusion")
    opts = parser.parse_args(args)
    assets = tuple(dict.fromkeys(value.strip().lower() for value in opts.assets.split(",")))
    if not assets or any(asset not in ASSETS for asset in assets):
        parser.error("--assets must contain btc,eth,sol,xrp or a subset")
    if opts.probe:
        failed = False
        with ThreadPoolExecutor(len(assets)) as pool:
            for result in pool.map(probe, assets):
                print(json.dumps(result, default=str), flush=True)
                failed |= "error" in result
        return 2 if failed else 0
    db = account()
    if opts.history or opts.status:
        print(json.dumps(summary(db)), flush=True)
    else:
        from .logx import init_logging
        path = init_logging(mode="paper")
        print(f"[paper] Monitoring {', '.join(a.upper() for a in assets)} | strategy={opts.strategy} | shared persistent $100 paper account")
        print("[paper] Five shares per buy | one position per coin | up to four positions | "
              "$20 exposure/daily-loss/drawdown caps | FOK only")
        if opts.strategy in ('oracle_fusion', FAVORITE):
            print("[warn] Experimental TWAP proxy model; uncalibrated probabilities, no validated trading edge")
        print("[warn] Chainlink PolyBolt unavailable in public mode (authenticated feed)")
        if path:
            print(f"[log] {path}")
        print(account_line(summary(db)), flush=True)
    if opts.history:
        for row in db.execute("select * from events order by rowid"):
            print(*row)
    if opts.history or opts.status:
        db.close()
        return 0
    try:
        guard = writer_lock(ROOT)
    except sqlite3.OperationalError as error:
        db.close()
        if getattr(error, "sqlite_errorcode", None) != sqlite3.SQLITE_BUSY:
            raise
        print("Paper runner already active. Stop it with Ctrl+C before restarting. "
              "Use --probe for a read-only market check.")
        return 1
    try:
        recover(db)
        if not opts.once:
            with account_heartbeat(db, strategy=opts.strategy):
                return parallel(db, assets, opts.strategy)
        local.running = True
        local.feed = None
        try:
            return run_loop(db, opts.once, assets, opts.strategy)
        finally:
            if local.feed:
                local.feed.close()
            local.feed = None
            local.running = False
    finally:
        guard.close()
        db.close()


def account_line(state):
    rates = (f"W {state['win_pct']:.2f}% / L {state['loss_pct']:.2f}%"
             if state["win_pct"] is not None else "rates pending")
    return (f"[account] cash ${state['cash']:.2f} | held ${state['unsettled_cost']:.2f} | "
            f"reserved ${state['reserved']:.2f} | pending ${state['awaiting_settlement']:.2f} | "
            f"open {state['open_positions']}/{state['max_positions']} | "
            f"P&L ${state['realized']:+.2f} | fees ${state['fees']:.4f} | "
            f"W/L {state['wins']}/{state['losses']} ({rates})")


@contextmanager
def account_heartbeat(db, interval=30, strategy=None):
    # Keep the single writer on the trading thread. Slow public requests must
    # not prevent a periodic account report, and the reporter cannot trade.
    path = Path(db.execute('pragma database_list').fetchone()[2])
    stop = threading.Event()
    def report():
        try:
            with closing(sqlite3.connect(path.as_uri()+'?mode=ro', uri=True, timeout=1)) as reader:
                deadline = time.monotonic()+interval
                while not stop.wait(max(0, deadline-time.monotonic())):
                    try:
                        print(account_line(summary(reader)), flush=True)
                        if strategy:
                            from .research import progress
                            print(progress(reader, strategy), flush=True)
                    except (sqlite3.Error, *ERRORS):
                        print('[warn] Account report unavailable; retrying next interval', flush=True)
                    deadline = max(deadline+interval, time.monotonic()+.001)
        except sqlite3.Error:
            print('[warn] Account reporter could not open the saved ledger', flush=True)
    worker = threading.Thread(target=report, name='paper-account-log', daemon=True)
    worker.start()
    try:
        yield
    finally:
        stop.set()
        worker.join(timeout=2)


def compact_decision(body):
    match = re.match(r'(btc|eth|sol|xrp)-updown-5m-\d+:\s*(.*)', body, re.I)
    if not match:
        return body
    asset, detail = match[1].upper(), match[2]
    held = re.search(r'shared account exposure already held by (\w+)', detail)
    if held:
        return f'{asset} | position held: {held[1]}'
    if 'expired position pending official resolution' in detail:
        return f'{asset} | awaiting official settlement'
    if 'official outcome; virtual payout' in detail:
        return f"{asset} | official payout {detail.rsplit(' ', 1)[-1]}"
    if 'fusion P(up)=' not in detail:
        return f'{asset} | {detail}'
    fields = [asset]
    remaining = re.search(r'(\d+)s left', detail)
    ask = re.search(r'(UP|DOWN) ask=([\d.]+)', detail)
    edge = re.search(r'estimated net edge=([+-]?[\d.]+)', detail)
    if remaining:
        fields.append(remaining[1]+'s')
    if ask:
        fields.append(f'{ask[1]} {ask[2]}')
    if edge:
        fields.append(f'edge {edge[1]}')
    if 'favorite entry window requires' in detail and remaining:
        seconds = int(remaining[1])
        fields.append(f'entry opens in {seconds-90}s (60-90s left)' if seconds > 90
                      else 'entry closed (60-90s left)')
        return ' | '.join(fields)
    if 'confirmed favorite:' in detail:
        if edge and '< 0.040' in detail:
            fields[-1] += ' < 0.040'
        for reason in detail.split(';'):
            reason = reason.strip()
            if reason.startswith('favorite '):
                fields.append(reason.removeprefix('favorite '))
            elif reason.startswith('proxy p=') and ' < ' in reason:
                fields.append(reason.replace('proxy p=', 'p '))
        return ' | '.join(fields)
    reasons = []
    for text, label in (('entry window requires', 'outside entry window'),
                        ('fusion price range', 'price outside range'),
                        ('< 0.040', 'edge too low'),
                        ('observed ask depth', 'insufficient ask depth'),
                        ('predictor age', 'predictor stale')):
        if text in detail:
            reasons.append(label)
    if reasons:
        fields.append(reasons[0])
    else:
        # Preserve unexpected refusal reasons instead of losing diagnostics.
        fields.append(detail.split(';')[-1].strip())
    return ' | '.join(fields)


def status_line(message):
    for tag in ("PAPER BUY", "NO TRADE", "WAIT", "HOLD", "SETTLED", "CANCEL", "SKIP"):
        if message.startswith(tag+" "):
            return f"[{tag.lower()}] {compact_decision(message[len(tag)+1:])}"
    return f"[status] {message}"


def run_loop(db, once, assets=ASSETS, strategy="oracle_fusion"):
    if once:
        return _run_cycles(db, once, assets, strategy)
    with account_heartbeat(db):
        return _run_cycles(db, once, assets, strategy)


def _run_cycles(db, once, assets, strategy):
    while True:
        failed = False
        work_assets = list(assets)
        for held in db.execute("select slug from orders where paid is null order by rowid desc").fetchall():
            held_asset = held[0].split("-", 1)[0]
            if held_asset in ASSETS and held_asset not in work_assets:
                # Changing the watch list must never orphan an existing position.
                work_assets.insert(0, held_asset)
        for asset in work_assets:
            try:
                previous_sync = clock.synced
                decision = cycle(db, asset, strategy=strategy)
                if clock.synced != previous_sync:
                    print(f"[clock] exchange time calibrated; conservative uncertainty {clock.uncertainty:.3f}s", flush=True)
            except ClockUnavailableError as error:
                print(f"[wait] {asset.upper()} | {error}", flush=True)
                failed = True
            except NoLiquidityError as error:
                print(f"[skip] {asset.upper()} | {error}", flush=True)
                failed = True
            except (OSError, ValueError, KeyError, TypeError, ArithmeticError) as error:
                print(f"[no trade] {asset.upper()} | {error}", flush=True)
                failed = True
            else:
                print(status_line(decision), flush=True)
        if once:
            return 2 if failed else 0
        time.sleep(5)
