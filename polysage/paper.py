"""Public-data-only BTC 5m paper experiment. No wallet, SDK or dotenv imports."""
import argparse
import json
import sqlite3
import ssl
import time
import uuid
from datetime import datetime
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[1] / "data" / "paper_v2"
UNIT = 1000000
START = 100 * UNIT
D = Decimal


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
               (time.time(), slug, kind, json.dumps(detail, default=str)))


def summary(db):
    exp, start = db.execute("select * from experiment").fetchone()
    cash = peak = start
    day = int(time.time() // 86400)
    daily = fees = pending = wins = losses = 0
    for cost, fee, paid, settled in db.execute(
            "select cost,fee,paid,settled from orders order by filled"):
        cash -= cost
        fees += fee
        if paid is None:
            pending += cost
        else:
            cash += paid
            peak = max(peak, cash)
            wins += paid > cost
            losses += paid < cost
            if int(settled // 86400) == day:
                daily += paid - cost
    return dict(experiment=exp, initial=start/UNIT, cash=cash/UNIT, reserved=0,
                unsettled_cost=pending/UNIT, equity_at_cost=(cash+pending)/UNIT,
                realized=(cash+pending-start)/UNIT, fees=fees/UNIT, today=daily/UNIT,
                drawdown=(peak-cash-pending)/UNIT, wins=wins, losses=losses,
                win_rate=wins/(wins+losses) if wins+losses else None)


def get(url):
    """Fetch public JSON; retry transient transport failures, never HTTP denials."""
    parts = urlsplit(url)
    endpoint = f"{parts.hostname}{parts.path}"
    request = Request(url, headers={
        "User-Agent": "PolySage/2.0 (public market data research)",
        "Accept": "application/json",
    })
    for attempt in range(2):
        try:
            with urlopen(request, timeout=15) as response:
                return json.load(response)
        except HTTPError as error:
            error.close()
            hint = ("; public API access denied by server/network policy"
                    if error.code == 403 else "")
            raise OSError(f"market data {endpoint}: HTTP {error.code}{hint}") from error
        except (URLError, TimeoutError, ConnectionError, ssl.SSLError) as error:
            reason = error.reason if isinstance(error, URLError) else error
            if isinstance(reason, ssl.SSLCertVerificationError):
                raise OSError(f"market data {endpoint}: TLS certificate verification failed; "
                              "check system clock and trusted CA certificates") from error
            if attempt == 1:
                kind = "connection/TLS timed out" if isinstance(reason, TimeoutError) else "connection/TLS failed"
                raise OSError(f"market data {endpoint}: {kind} after 2 attempts "
                              "(15s timeout); check network/proxy connectivity") from error
            time.sleep(1)


def array(value):
    return json.loads(value) if isinstance(value, str) else value


def market(slug):
    event = get("https://gamma-api.polymarket.com/events/slug/" + slug)
    m, = event["markets"]
    if event["slug"] != slug or m["slug"] != slug:
        raise ValueError("Wrong market")
    names = [x.upper() for x in array(m["outcomes"])]
    tokens = array(m["clobTokenIds"])
    if (sorted(names) != ["DOWN", "UP"] or len(set(tokens)) != 2
            or len(tokens) != 2 or not all(t.isdigit() for t in tokens)):
        raise ValueError("Unknown token mapping")
    return m, dict(zip(names, tokens))


def book(token, after=0):
    b = get("https://clob.polymarket.com/book?token_id=" + token)
    ts = int(b["timestamp"]) / 1000
    if str(b["asset_id"]) != token:
        raise ValueError("Book token mismatch; refusing another outcome's quotes")
    age = time.time() - ts
    if age < 0:
        raise ValueError(f"Book timestamp is {-age:.3f}s ahead of local clock; "
                         "synchronize system time before paper trading")
    if age > 2:
        raise ValueError(f"Book is stale (age={age:.3f}s, maximum=2s); "
                         "check connection latency and system clock")
    if ts < after:
        raise ValueError("Book predates simulated order arrival; waiting for a new snapshot")
    tick = D(str(b["tick_size"]))
    if not 0 < tick < 1 or not 0 < D(str(b["min_order_size"])) <= 5:
        raise ValueError("Invalid tick or minimum")
    levels = {}
    for key in ("asks", "bids"):
        rows = sorted((D(x["price"]), D(x["size"])) for x in b[key])
        if not rows or any(not 0 < p < 1 or p % tick or not q > 0 for p,q in rows):
            raise ValueError("Missing or invalid depth")
        levels[key] = rows[0 if key == "asks" else -1]
    ask, size = levels["asks"]
    bid, support = levels["bids"]
    if not 0 < ask-bid <= D(".02"):
        raise ValueError("Crossed or wide book")
    return dict(ts=ts, ask=ask, size=size, bid=bid, support=support)


def fill(db, slug, side, token, end, price, rate):
    # Five-share FOK at the observed ask. No partial exit or synthetic fallback.
    fee = (5*rate*price*(1-price)).quantize(D(".00001"), rounding=ROUND_HALF_UP)
    cost = int((5*price+fee)*UNIT)
    with db:
        db.execute("begin immediate")
        s = summary(db)
        if (not 0 < cost <= 5*UNIT or cost > round(s["cash"]*UNIT)
                or s["unsettled_cost"] or s["today"]-cost/UNIT < -5
                or s["drawdown"]+cost/UNIT > 10 or time.time() >= end
                or db.execute("select 1 from orders where slug=?", (slug,)).fetchone()):
            record(db, slug, "skip-risk")
            return
        db.execute("insert into orders values (?,?,?,?,?,?,?,NULL,NULL,NULL)",
                   (slug, side, token, end, cost, int(fee*UNIT), time.time()))
        record(db, slug, "fill", price=price, shares=5, fee=fee)


def resolve(db, slug, side, token):
    m, mapping = market(slug)
    if mapping[side] != token:
        return
    winner = winner_of(m, mapping)
    if not winner:
        return
    with db:
        updated = db.execute("""update orders set paid=?, outcome=?, settled=?
            where slug=? and paid is null and expiry<=?""",
            (5*UNIT if winner == side else 0, winner, time.time(), slug, time.time()))
        if updated.rowcount:
            record(db, slug, "virtual-payout", winner=winner)


def winner_of(m, mapping):
    if m["closed"] is not True:
        return
    prices = [D(str(p)) for p in array(m["outcomePrices"])]
    if sorted(prices) != [0, 1] or m.get("umaResolutionStatus") != "resolved":
        return
    return list(mapping)[prices.index(1)]


def cycle(db):
    held = db.execute("select slug,side,token,expiry from orders where paid is null").fetchone()
    if held:
        if time.time() >= held[3]:
            resolve(db, *held[:3])
        return
    start = int(time.time()//300)*300
    slug = f"btc-updown-5m-{start}"
    m, tokens = market(slug)
    end = datetime.fromisoformat(m["endDate"].replace("Z", "+00:00")).timestamp()
    if end != start+300 or m["closed"] is not False or m["acceptingOrders"] is not True:
        raise ValueError("Inactive or inconsistent window")
    schedule = m.get("feeSchedule") or {}
    rate = D(str(schedule.get("rate", "0.05")))
    if (m["feesEnabled"] is not True or rate != D(".05")
            or schedule.get("exponent", 1) != 1):
        raise ValueError("Unsupported BTC fee schedule")
    quotes = {side: book(token) for side,token in tokens.items()}
    now = time.time()
    with db:
        record(db, slug, "snapshot", quotes=quotes)
    if (any(now-q["ts"] > 2 for q in quotes.values())
            or sum(q["ask"] for q in quotes.values()) < 1
            or sum(q["bid"] for q in quotes.values()) > 1):
        return
    # Experimental momentum filter. No validated edge implied.
    side = max(quotes, key=lambda k: quotes[k]["bid"])
    q = quotes[side]
    if not (30 <= end-now <= 90 and D(".65") <= q["ask"] <= D(".85")
            and q["support"] >= 2*q["size"] and q["size"] >= 10):
        return
    arrival = now + .5
    with db:
        record(db, slug, "intent", side=side, limit=q["ask"], arrival=arrival)
    time.sleep(.5)
    try:
        fresh = book(tokens[side], arrival)
    except (OSError, ValueError, KeyError, TypeError, ArithmeticError):
        with db:
            record(db, slug, "cancel", reason="arrival book unavailable")
        raise
    with db:
        record(db, slug, "arrival-book", quote=fresh)
    if fresh["ask"] < D(".65") or fresh["ask"] > q["ask"] or fresh["size"] < 10 or time.time() >= end-2:
        with db:
            record(db, slug, "cancel")
        return
    fill(db, slug, side, tokens[side], end, fresh["ask"], rate)


def writer_lock(root):
    # Independent SQLite lock permits concurrent read-only status requests.
    guard = sqlite3.connect(root / "writer.lock", timeout=0)
    try:
        guard.execute("begin exclusive")
    except sqlite3.Error:
        guard.close()
        raise
    return guard


def main(args):
    parser = argparse.ArgumentParser()
    parser.add_argument("--once", action="store_true")
    parser.add_argument("--status", action="store_true")
    parser.add_argument("--history", action="store_true")
    opts = parser.parse_args(args)
    db = account()
    print(json.dumps(summary(db)), flush=True)
    if opts.history:
        for row in db.execute("select * from events order by rowid"):
            print(*row)
    if opts.history or opts.status:
        return 0
    guard = writer_lock(ROOT)
    try:
        return run_loop(db, opts.once)
    finally:
        guard.close()
        db.close()


def run_loop(db, once):
    while True:
        try:
            cycle(db)
        except (OSError, ValueError, KeyError, TypeError, ArithmeticError) as error:
            print("NO TRADE", error, flush=True)
            if once:
                return 2
        else:
            print(json.dumps(summary(db)), flush=True)
        if once:
            return 0
        time.sleep(5)
