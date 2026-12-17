"""Offline, prequential evaluation. Never imports credentials or writes orders."""
import argparse
import hashlib
import heapq
import inspect
import itertools
import json
import math
import random
import time
from importlib.metadata import version
import sqlite3
from collections import Counter, defaultdict
from contextlib import closing
from decimal import Decimal as D
from statistics import mean, correlation

from . import execution, paper
from .fusion import VERSION, choose, confirmed_favorite, favorite_90, favorite_entry, FAVORITE_MIN, FAVORITE_DEPTH

SPEC = "window-v2"
FEATURES = ("mid", "spread", "imbalance", "remaining", "proxy_move", "sigma",
            "depth", "book_age", "predictor_age", "opening_basis", "uncertainty",
            "return_5", "return_30", "return_120", "momentum_missing",
            "binance_flow", "flow_missing", "prior_correlation", "correlation_missing", "fusion")


def progress(db, strategy):
    rows = dataset(db)
    n = len({r["start"] for r in rows})
    last = db.execute("select max(ts) from events where kind='prediction'").fetchone()[0]
    age = f"{max(0, time.time()-last):.0f}s ago" if last else "none"
    health = []
    for asset in paper.ASSETS:
        entry = db.execute("""select ts,detail from events where kind='cycle'
            and (slug=? or slug like ?) order by rowid desc limit 1""", (asset, asset+"-%")).fetchone()
        state = "offline"
        if entry and time.time()-entry[0] <= 45:
            data = json.loads(entry[1])
            state = data.get("source") or data["category"]
            if data.get("data_pause_s"):
                state += "/paused"
        health.append(f"{asset}={state}")
    model = VERSION if strategy == "oracle_fusion" else strategy
    actions = db.execute("""select count(*), count(json_extract(detail,'$.side')),
                         count(json_extract(detail,'$.favorite_90')) from events where kind='favorite-signal'""").fetchone()
    return (f"[research] {model} | signals 90% {actions[2]}/{actions[0]}, confirmed {actions[1]}/{actions[0]} | ML collecting {n} windows, >= {max(0,123-n)} more to first fold "
            f"| last prediction {age} | " + " ".join(health))


def validate_pair(quotes, at, start, rate, *, after=0):
    if set(quotes) != {"UP", "DOWN"}:
        raise ValueError("Incomplete pair")
    for q in quotes.values():
        for k in ("ask", "bid", "size", "support"):
            q[k] = D(q[k])
        if not (q["condition"] and 0 < q["bid"] < q["ask"] < 1 and
                q["ask"]-q["bid"] <= D(".02") and q["support"].is_finite()
                and q["support"] > 0 and q["bid"] % D(q["tick"]) == 0):
            raise ValueError("Invalid quote")
        execution.execute(q, limit=q["ask"], rate=rate, arrival=after, received=at, expiry=start+300)
    if (quotes["UP"]["condition"] != quotes["DOWN"]["condition"] or
            sum(q["ask"] for q in quotes.values()) < 1 or sum(q["bid"] for q in quotes.values()) > 1):
        raise ValueError("Inconsistent outcomes")


def with_history(rows):
    # Cross-asset dependence uses only earlier completed windows, never
    # another coin's later observation in this window or a future label.
    history = []
    for _, group in itertools.groupby(rows, key=lambda r:r["start"]):
        current = {}
        for row in group:
            asset = row["asset"]
            pairs = [(h[asset], mean(v for a,v in h.items() if a != asset))
                     for h in history[-30:] if asset in h and len(h)>1]
            valid = len(pairs) >= 10 and all(len(set(col)) > 1 for col in zip(*pairs))
            row["x"][-3:-1] = [correlation(*zip(*pairs)) if valid else 0, int(not valid)]
            current[asset] = row["x"][4]
        history.append(current)
    return rows


def labels(db):
    outcomes = {s: (outcome, ts) for s, outcome, ts in db.execute(
        "select slug,outcome,settled from orders where paid is not null")}
    for slug, ts, raw in db.execute("select slug,ts,detail from events where kind='official-label'"):
        winner = json.loads(raw)["winner"]
        if slug in outcomes and outcomes[slug][0] != winner:
            raise ValueError("Conflicting official outcomes")
        # Never move a traded settlement earlier than its actual ledger credit.
        outcomes.setdefault(slug, (winner, ts))
    return outcomes


def collect(db, limit=100, stop=None):
    """Backfill even abstained markets. Availability time is when resolution was observed."""
    known = labels(db)
    count = 0
    # Finish the read before any network wait. A live SQLite cursor can block
    # trading commits and deadlock the subsequent read-to-write lock upgrade.
    candidates = db.execute("""select e.slug,json_extract(e.detail,'$.tokens') from events e
        left join (select slug,max(rowid) checked from events where kind='label-check' group by slug) c
        on c.slug=e.slug where e.rowid in (select min(rowid) from events where kind='snapshot'
        and json_type(detail,'$.tokens')='object' group by slug)
        order by coalesce(c.checked,0),e.rowid""").fetchall()
    for slug, raw in candidates:
        if stop is not None and stop.is_set():
            break
        if slug in known:
            continue
        tokens = json.loads(raw)
        if not tokens or int(slug.split("-")[-1])+300 > paper.clock.now():
            continue
        known[slug] = None
        winner, mapped = None, None
        try:
            market, mapped = paper.market(slug)
            winner = paper.winner_of(market, mapped)
        except paper.ERRORS as error:
            print(slug, str(error))
        with db:
            db.execute("begin immediate")
            # Persist attempt ordering, including errors/unresolved outcomes,
            # so a bounded batch cannot starve later resolved observations.
            paper.record(db, slug, "label-check", resolved=bool(winner and tokens == mapped))
            if winner and tokens == mapped and slug not in labels(db):
                paper.record(db, slug, "official-label", winner=winner, tokens=mapped)
        count += 1
        if count >= limit:
            break


def dataset(db):
    outcomes = labels(db)
    mappings = {slug:json.loads(raw).get("tokens") for slug,raw in db.execute(
        "select slug,detail from events where kind='official-label'")}
    traded = {s:(side,token) for s,side,token in db.execute("select slug,side,token from orders")}
    snapshots, samples, arrivals = {}, {}, {}
    for ts, slug, kind, raw in db.execute(
            "select ts,slug,kind,detail from events where kind in ('snapshot','prediction','shadow') order by rowid"):
        detail = json.loads(raw)
        if kind == "shadow":
            arrivals[slug, detail["decision_ts"], detail.get("delay", execution.DELAY)] = detail
            continue
        if kind == "snapshot":
            snapshots[slug] = (ts, detail)
            continue
        if slug in samples or slug not in snapshots or slug not in outcomes:
            continue
        seen, snap = snapshots.pop(slug)
        info = detail["prediction"]
        start = int(slug.split("-")[-1])
        at = snap.get("decision_ts", seen)
        left = start+300-at
        winner, resolved = outcomes[slug]
        if (info.get("strategy") != VERSION or info.get("slug") != slug
                or not 60 <= left <= 90 or not 0 <= ts-at <= 1
                or not 0 <= at-info["asof"] <= 5 or resolved < start+300):
            continue
        asset = slug.split("-")[0]
        tokens = snap.get("tokens", {})
        if (asset not in paper.ASSETS or slug != f"{asset}-updown-5m-{start}" or start%300
                or winner not in ("UP", "DOWN") or info.get("source") != "binance_proxy"
                or info.get("reference_source") != "polymarket_website_openPrice"
                or snap.get("end") != start+300 or not at <= seen <= ts
                or slug in mappings and tokens != mappings[slug]
                or slug in traded and tokens.get(traded[slug][0]) != traded[slug][1]
                or set(tokens) != {"UP","DOWN"} or len(set(tokens.values())) != 2
                or not all(t.isascii() and t.isdigit() and int(t)>0 for t in tokens.values())
                or D(snap["rate"]) != (D(".05") if asset=="btc" else D(".01"))):
            continue
        quotes = snap["quotes"]
        validate_pair(quotes, at, start, D(snap["rate"]))
        if not (0 <= info["p_up"] <= 1 and info["sigma_300"] > 0 and info["reference"] > 0
                and info["current_proxy"] > 0 and info["basis_ratio"] > 0 and math.isfinite(resolved)):
            raise ValueError("Invalid prediction or label")
        up = quotes["UP"]
        mid = float(up["bid"]+up["ask"])/2
        x = [mid, float(up["ask"]-up["bid"]), float(up["support"]/(up["support"]+up["size"])),
             left, info["current_proxy"]/info["reference"]-1, info["sigma_300"]]
        momentum = info.get("momentum", {})
        flow = info.get("binance_flow_30")
        p = info["p_up"]
        depth = min(float(q["size"]) for q in quotes.values())
        x.extend([depth, at-min(q["ts"] for q in quotes.values()), at-info["asof"],
                  info["basis_ratio"]-1, p*(1-p), *(momentum.get(str(i),0) for i in (5,30,120)),
                  int(not momentum), flow or 0, int(flow is None), 0, 1, p])
        if not all(math.isfinite(v) for v in x):
            raise ValueError("Non-finite feature")
        samples[slug] = dict(slug=slug, asset=slug.split("-")[0], start=start, at=at, resolved=resolved,
                             regime="high" if x[5] >= .003 else "low", x=x, y=int(winner == "UP"),
                             trend="trending" if abs(x[4]) >= x[5] else "ranging",
                             liquidity="deep" if depth >= 25 else "thin",
                             quotes=quotes, rate=snap["rate"], tokens=tokens)
    for row in samples.values():
        row["arrivals"] = {}
        for delay in (execution.DELAY, 1.5):
            a = arrivals.get((row["slug"], row["at"], delay))
            if not a:
                continue
            target = row["at"]+delay
            if not target <= a["received"] <= target+2:
                continue
            try:
                validate_pair(a["quotes"], a["received"], row["start"], D(row["rate"]), after=target)
            except paper.ERRORS:
                continue
            if a["quotes"]["UP"]["condition"] == row["quotes"]["UP"]["condition"]:
                row["arrivals"][delay] = a
        row["arrival"] = row["arrivals"].get(execution.DELAY)
    return with_history(sorted(samples.values(), key=lambda r: (r["at"],r["slug"])))


def fit(train, calibration, test, *, save=None):
    from sklearn.linear_model import LogisticRegression
    from sklearn.pipeline import make_pipeline
    from sklearn.preprocessing import StandardScaler
    from lightgbm import LGBMClassifier
    from xgboost import XGBClassifier
    # sklearn 1.10 renamed inverse regularization C to alpha. Preserve the
    # same strength while supporting the declared >=1.5 dependency range.
    regularization = {"alpha":10.0} if "alpha" in inspect.signature(LogisticRegression).parameters else {"C":.1}
    models = dict(logistic=make_pipeline(StandardScaler(), LogisticRegression(**regularization)),
                  lightgbm=LGBMClassifier(n_estimators=40, num_leaves=5, learning_rate=.05,
                                          n_jobs=1, random_state=42, verbosity=-1),
                  xgboost=XGBClassifier(n_estimators=40, max_depth=2, learning_rate=.05,
                                        n_jobs=1, random_state=42))
    for name, model in models.items():
        model.fit([r["x"] for r in train], [r["y"] for r in train])
        def logits(rows):
            return [[math.log(max(1e-9,p)/max(1e-9,1-p))]
                    for p in model.predict_proba([r["x"] for r in rows])[:, 1]]
        scaler = LogisticRegression().fit(logits(calibration), [r["y"] for r in calibration])
        predicted = scaler.predict_proba(logits(test))[:, 1].tolist()
        if save:
            save(name, model, scaler)  # freeze original fit before bootstrap refits
        # Estimate sensitivity to the training windows. Hold calibration data fixed.
        by_window = defaultdict(list)
        for r in train:
            by_window[r["start"]].append(r)
        blocks = list(by_window.values())
        rng = random.Random(42)
        draws = []
        for _ in range(30):
            sample = [row for block in rng.choices(blocks, k=len(blocks)) for row in block]
            if len({r["y"] for r in sample}) < 2:
                continue
            model.fit([r["x"] for r in sample], [r["y"] for r in sample])
            draws.append(scaler.predict_proba(logits(test))[:, 1].tolist())
        bands = [[sorted(col)[2], sorted(col)[-3]] for col in zip(*draws)] if len(draws) >= 25 else [None]*len(test)
        yield name, predicted, bands


def folds(rows):
    # Hold all assets from the same five-minute window together.
    windows = sorted({r["start"] for r in rows})
    # Leave an extra candidate window on each side for label-availability purge.
    for i in range(122, len(windows), 20):
        split, cutoff = windows[i-31], windows[i]
        train = [r for r in rows if r["start"] < split and r["resolved"] < split]
        cal = [r for r in rows if split <= r["start"] < cutoff and r["resolved"] < cutoff]
        test = [r for r in rows if r["start"] in windows[i:i+20]]
        if (len({r["start"] for r in train}) >= 90 and len({r["start"] for r in cal}) >= 30
                and all(len({r["y"] for r in part}) == 2 for part in (train, cal))):
            yield train, cal, test


def interval(rows, values):
    # Bootstrap whole windows, keeping contemporaneous assets together.
    groups = defaultdict(list)
    for row, value in zip(rows, values):
        groups[row["start"]].append(value)
    if len(groups) < 20:
        return None
    rng = random.Random(42)
    blocks = list(groups.values())
    draws = sorted(mean(v for g in rng.choices(blocks, k=len(blocks)) for v in g) for _ in range(500))
    return [draws[12], draws[487]]


def score(rows, probs):
    errors = [(r["y"]-p)**2 for r,p in zip(rows, probs)]
    losses = [-math.log(max(1e-15, p if r["y"] else 1-p)) for r,p in zip(rows, probs)]
    bins = defaultdict(list)
    for row, p in zip(rows, probs):
        if not 0 <= p <= 1:
            raise ValueError("Invalid probability")
        bins[min(9, int(10*p))].append((p,row["y"]))
    calibration = [dict(decile=i, n=len(pairs), predicted=mean(p for p,y in pairs),
                        observed=mean(y for p,y in pairs)) for i,pairs in sorted(bins.items())]
    return dict(n=len(rows), brier=mean(errors), log_loss=mean(losses), calibration=calibration,
                brier_ci95=interval(rows, errors))


def replay(rows, probabilities=None, *, delay=execution.DELAY, cap=20, breakers=False, favorite=False):
    if favorite not in (False, "favorite_90", "confirmed_favorite"):
        raise ValueError("Unknown favorite strategy")
    if cap not in (10, 20) or delay not in (execution.DELAY, 1.5):
        raise ValueError("Unsupported scenario")
    streak = paused_until = attempts = 0
    fees = slippage = D(0)
    equity = peak = D(100)
    dd = D(0)
    profits, trades = [], []
    reasons = Counter()
    pending, reserved, purchased, daily = {}, {}, set(), defaultdict(lambda: D(0))
    serial = itertools.count(len(rows))
    events = [(r["at"], 2, i, "decision", (i, r)) for i, r in enumerate(rows)]
    heapq.heapify(events)
    def push(instant, priority, kind, payload):
        heapq.heappush(events, (instant, priority, next(serial), kind, payload))
    def risk(cost, instant):
        if breakers and instant < paused_until:
            return "loss pause"
        exposure = sum((item[1] for item in pending.values()), D(0))+sum(reserved.values(), D(0))
        units = lambda value: int(value*paper.UNIT)
        return paper.budget_reason(units(cost), cash=units(equity-exposure), exposure=units(exposure),
                                   today=units(daily[int(instant//86400)]), drawdown=units(peak-equity),
                                   slots=len(pending)+len(reserved), cap=cap*paper.UNIT)

    while events:
        instant, _, _, kind, payload = heapq.heappop(events)
        if kind == "settlement":
            r, cost, side = payload
            pending.pop(r["asset"])
            profit = (D(execution.SHARES) if (side == "UP") == bool(r["y"]) else D(0))-cost
            streak = streak+1 if profit < 0 else 0
            if streak >= 4:
                paused_until = instant+1800
            equity += profit
            daily[int(instant//86400)] += profit
            peak = max(peak, equity)
            dd = max(dd, peak-equity)
            profits.append(float(profit))
            trades.append(r)
            continue
        if kind == "arrival":
            r, side, floor, depth, a = payload
            maximum = reserved.pop(r["asset"])
            rate, end = D(r["rate"]), r["start"]+300
            q, initial = a["quotes"][side], r["quotes"][side]
            if favorite == "confirmed_favorite" and (D(q["bid"]) < FAVORITE_MIN or D(q["ask"])-D(q["bid"]) > D(".01")):
                reasons["favorite lost book support"] += 1
                continue
            if (D(q["ask"]) < floor or D(q["size"]) < depth
                    or q.get("condition") != initial.get("condition")):
                reasons["arrival price or depth"] += 1
                continue
            try:
                match = execution.execute(q, limit=initial["ask"], rate=rate,
                                          arrival=r["at"]+delay, received=instant, expiry=end)
            except (ArithmeticError, ValueError, KeyError, TypeError):
                reasons["invalid arrival"] += 1
                continue
            if not match:
                reasons["FOK rejected"] += 1
                continue
            cost = match["gross"]+match["fee"]
            if cost > maximum or risk(cost, instant):
                reasons["risk"] += 1
                continue
            fees += match["fee"]
            slippage += match["gross"]-execution.SHARES*initial["ask"]
            pending[r["asset"]] = (r, cost, side)
            purchased.add((r["asset"], r["start"]))
            push(r["resolved"], 0, "settlement", (r, cost, side))
            continue

        i, r = payload
        a = r["arrival"] if delay == execution.DELAY else r["arrivals"].get(delay)
        if not a or not r["rate"]:
            reasons["missing paired depth"] += 1
            continue
        quotes, rate, end = r["quotes"], D(r["rate"]), r["start"]+300
        if favorite == "favorite_90":
            side, why = favorite_entry(None, quotes, end=end, now=r["at"], rate=rate)
            floor, depth = D(".90"), execution.SHARES
        elif favorite == "confirmed_favorite":
            side, why = favorite_decision(r)
            floor, depth = FAVORITE_MIN, FAVORITE_DEPTH
        elif probabilities is None:
            side = max(quotes, key=lambda k: quotes[k]["bid"])
            why = paper.momentum_reasons(quotes[side], r["at"], end, None)
            floor, depth = D(".65"), 10
        else:
            side, why = choose(dict(p_up=probabilities[i], asof=r["at"]), quotes,
                               end=end, now=r["at"], rate=rate)
            floor, depth = D(".12"), 5
        if why:
            reasons[why[-1].split(" ")[0]] += 1
            continue
        key = (r["asset"], r["start"])
        if key in purchased or r["asset"] in pending or r["asset"] in reserved:
            reasons["shared exposure"] += 1
            continue
        price = quotes[side]["ask"]
        maximum = execution.buy_terms(price,rate)["max_cost"]
        if risk(maximum, instant):
            reasons["risk"] += 1
            continue
        reserved[r["asset"]] = maximum
        attempts += 1
        push(a["received"], 1, "arrival", (r, side, floor, depth, a))
    losses = -sum(p for p in profits if p < 0)
    groups = {}
    for key in ("asset", "regime", "trend", "liquidity"):
        if not rows or key not in rows[0]:
            continue
        for group in sorted({r[key] for r in rows}):
            values = [p for r,p in zip(trades, profits) if r[key] == group]
            groups[group] = dict(n=len(values), pnl=sum(values),
                                 win_rate=mean(p>0 for p in values) if values else None)
    return dict(evidence="historical depth simulation", simulated_delay_s=delay, cap_usd=cap,
                initial=100, ending=float(equity), fees=float(fees), slippage_vs_decision=float(slippage),
                expected_net=mean(profits) if profits else None, attempts=attempts,
                fill_rate=len(profits)/attempts if attempts else None,
                rejection_rate=1-len(profits)/attempts if attempts else None,
                groups=groups, completed=len(profits), pnl=sum(profits), max_drawdown=float(dd), reasons=reasons,
                win_rate=mean(p>0 for p in profits) if profits else None,
                mean_pnl_ci95=interval(trades, profits),
                profit_factor=sum(p for p in profits if p>0)/losses if losses else None)


def favorite_decision(row):
    return confirmed_favorite(dict(p_up=row["x"][-1], asof=row["at"]-row["x"][8]),
                              row["quotes"], now=row["at"], end=row["start"]+300, rate=D(row["rate"]))


def compare_signals(rows):
    """Directional hit rates at a fixed decision point, including missing arrivals.
    Never interpret a correct call as a fill. Later windows are descriptive only.
    """
    windows = sorted({r["start"] for r in rows})
    cutoff = windows[len(windows)*2//3] if windows else None
    groups = {name:[] for name in ("market", "fusion", "favorite_90", "momentum",
                                   "fusion_entry", "confirmed_favorite")}
    for row in rows:
        x, q, at, end = row["x"], row["quotes"], row["at"], row["start"]+300
        side = max(q, key=lambda s:q[s]["bid"])
        def add(name, pick):
            if pick:
                groups[name].append((row,int((pick=="UP")==bool(row["y"])),pick))
        for name,p in (("market",x[0]), ("fusion",x[-1])):
            if p != .5:
                add(name,"UP" if p>.5 else "DOWN")
        add("favorite_90",favorite_90(q))
        if not paper.momentum_reasons(q[side],at,end,None):
            add("momentum",side)
        add("fusion_entry",choose(dict(p_up=x[-1],asof=at-x[8]),q,end=end,now=at,rate=D(row["rate"]))[0])
        add("confirmed_favorite",favorite_decision(row)[0])

    def stats(entries):
        hits = [hit for _,hit,_ in entries]
        costs = [float(execution.buy_terms(row["quotes"][side]["ask"],D(row["rate"]))["max_cost"]
                       /execution.SHARES) for row,_,side in entries]
        return dict(signals=len(entries), correct=sum(hits), hit_rate=mean(hits) if hits else None,
                    windows=len({row["start"] for row,_,_ in entries}),
                    paired_depth=sum(row["arrival"] is not None for row,_,_ in entries),
                    mean_break_even_at_ask=mean(costs) if costs else None,
                    hit_ci95=interval([row for row,_,_ in entries],hits))
    return {name:dict(**stats(entries), abstained=len(rows)-len(entries),
                      earlier=stats([v for v in entries if v[0]["start"] < cutoff]),
                      later=stats([v for v in entries if v[0]["start"] >= cutoff]))
            for name,entries in groups.items()}


def scenarios(rows, probs=None, *, favorite=False):
    matched = [i for i,r in enumerate(rows) if r["arrival"] and r.get("arrivals",{}).get(1.5)]
    subset = [rows[i] for i in matched]
    values = None if probs is None else [probs[i] for i in matched]
    return dict(replay=replay(rows, probs, breakers=True, favorite=favorite),
                conservative=replay(rows, probs, cap=10, breakers=True, favorite=favorite),
                paired_windows=len({r["start"] for r in subset}),
                latency=[replay(subset, values, delay=d, breakers=True, favorite=favorite) for d in (.5,1.5)])


def evaluate(rows):
    output, predictions, versions = [], defaultdict(list), []
    uncertainty = defaultdict(list)
    for train, cal, test in folds(rows):
        digest = hashlib.sha256(json.dumps([(r["slug"],r["x"],r["y"],r["resolved"])
                                            for r in train+cal]).encode()).hexdigest()
        versions.append(dict(spec=SPEC, data=digest, cutoff=test[0]["start"], n_train=len(train), n_cal=len(cal)))
        output.extend(test)
        predictions["market"].extend(r["x"][0] for r in test)
        predictions["fusion"].extend(r["x"][-1] for r in test)
        for name, values, bands in fit(train, cal, test):
            uncertainty[name].extend(bands)
            predictions[name].extend(values)
    report = dict(folds=versions, champion="fusion (research comparator only)", promoted=None)
    if not output:
        report["status"] = "insufficient resolved windows or class coverage"
        return report
    report["libraries"] = {n: version(n) for n in ("lightgbm", "xgboost", "scikit-learn")}
    predictions["ensemble"] = [mean(values) for values in zip(
        predictions["logistic"], predictions["lightgbm"], predictions["xgboost"])]
    # Predeclared rule. Compare against each fixed baseline on the same tests.
    predictions["regime_rule"] = [predictions["ensemble" if r["trend"]=="trending" else "market"][i]
                                  for i,r in enumerate(output)]
    report["predictions"] = [dict(slug=row["slug"], at=row["at"], y=row["y"],
        p={k:v[i] for k,v in predictions.items()}, training_sensitivity={k:v[i] for k,v in uncertainty.items()})
        for i,row in enumerate(output)]
    report["momentum"] = scenarios(output)
    for name in ("confirmed_favorite","favorite_90"):
        report[name] = scenarios(output, favorite=name)
    for name, probs in predictions.items():
        delta = [(r["y"]-p)**2-(r["y"]-r["x"][-1])**2 for r,p in zip(output,probs)]
        metrics = score(output, probs)
        metrics.update(**scenarios(output, probs), paired_brier_delta_ci95=interval(output, delta))
        for key in ("asset", "regime", "trend", "liquidity"):
            for group in sorted({r[key] for r in output}):
                subset = [(r,p) for r,p in zip(output,probs) if r[key] == group]
                metrics[group] = score(*zip(*subset))
        report[name] = metrics
    return report


def baselines(rows):
    if not rows:
        return None
    out = dict(evidence="descriptive only, all eligible historical observations", momentum=scenarios(rows),
               signal_accuracy=compare_signals(rows),
               confirmed_favorite=scenarios(rows, favorite="confirmed_favorite"),
               favorite_90=scenarios(rows, favorite="favorite_90"))
    for name, index in (("market",0), ("fusion",-1)):
        values = [r["x"][index] for r in rows]
        out[name] = dict(**score(rows, values), **scenarios(rows, values))
    return out


def distribution(values):
    if not values:
        return None
    ordered = sorted(values)
    return dict(n=len(values), p50_ms=round(ordered[math.ceil(.5*len(values))-1], 2),
                p95_ms=round(ordered[math.ceil(.95*len(values))-1], 2))


def logged_favorites(signals, rows):
    # Only prospective signals that were actually persisted before observation
    # of arrival and settlement count in this separate cohort.
    recorded = {(slug, entry["decision_ts"]):entry for slug,raw,ts in signals
        for entry in [json.loads(raw)] if 0 <= ts-entry["decision_ts"] < execution.DELAY}
    matched = []
    for row in rows:
        log = recorded.get((row["slug"],row["at"]))
        if log and log["favorite_90"] == favorite_90(row["quotes"]) and log["side"] == favorite_decision(row)[0]:
            matched.append(row)
    return dict(recorded=len(recorded), eligible_labeled=len(matched),
                signals=compare_signals(matched) if matched else {},
                **{name:scenarios(matched, favorite=name) for name in ("favorite_90","confirmed_favorite")})


def execution_stats(db):
    counts, limits = Counter(), {}
    movement = []
    for slug, kind, raw in db.execute("""select slug,kind,detail from events
            where kind in ('intent','fill','cancel') order by rowid"""):
        item = json.loads(raw)
        counts[kind] += 1
        if kind == "intent":
            limits[slug] = item.get("limit")
        else:
            limit = limits.pop(slug,None)
            match = item.get("execution")
            if kind == "fill" and limit and match:
                movement.append(D(match["gross"])-5*D(limit))
    done = counts["fill"]+counts["cancel"]
    return dict(evidence="persistent paper, all recorded versions", events=counts,
                closed_intents=done, fill_rate=counts["fill"]/done if done else None,
                cancellation_rate=counts["cancel"]/done if done else None,
                measured_decision_pairs=len(movement),
                slippage_vs_decision=float(sum(movement)) if movement else None)


def telemetry(db, since=0, until=1e12):
    result = {}
    for asset in paper.ASSETS:
        ages, latencies, decisions, failures = [], [], [], []
        intents = {}
        requests, successful, recovery = Counter(), [], []
        failed_since = last_prediction = None
        markets = set()
        reasons = Counter()
        for slug, kind, ts, raw in db.execute(
                "select slug,kind,ts,detail from events where (slug like ? or slug=?) and ts>=? and ts<? order by rowid",
                (asset+"-%", asset, since, until)):
            data = json.loads(raw)
            if kind == "snapshot":
                markets.add(slug)
                ages.append(1000*(data.get("decision_ts",ts)-min(q["ts"] for q in data["quotes"].values())))
            elif kind == "prediction":
                last_prediction = ts
            elif kind == "intent":
                intents[slug] = ts
            elif kind == "arrival-book" and slug in intents:
                latencies.append(data.get("latency_ms", 1000*(ts-intents.pop(slug))))
            elif kind == "cycle":
                for attempt in data.get("requests", []):
                    if len(attempt) != 3:
                        continue  # older records cannot distinguish HTTP success
                    endpoint, elapsed, status = attempt
                    requests[status] += 1
                    if status == "ok":
                        successful.append(elapsed)
                if data["category"] == "data_error" and failed_since is None:
                    failed_since = ts
                elif failed_since is not None and data["source"] and data["category"] != "data_error":
                    if ts >= failed_since:
                        recovery.append((ts-failed_since)*1000)
                    failed_since = None
                reasons[data["category"]] += 1
                if data["category"] == "data_error":
                    failures.append(data["elapsed_ms"])
                elif data["source"]:
                    decisions.append(data["elapsed_ms"])
        total = sum(requests.values())
        result[asset] = dict(markets=len(markets), requests=requests,
                             request_error_rate=1-requests["ok"]/total if total else None,
                             cycle_error_rate=reasons["data_error"]/sum(reasons.values()) if reasons else None,
                             success_latency=distribution(successful), recovery_to_snapshot=distribution(recovery),
                             last_prediction=last_prediction, cycles=reasons, older_book_age=distribution(ages),
                             intent_to_arrival_book=distribution(latencies), cycle=distribution(decisions),
                             data_error=distribution(failures))
    return result


def check_ml():
    """Exercise real fitting, calibration and bootstrap paths; never promote fixtures."""
    rng = random.Random(7)
    rows = []
    for i in range(150):
        x = [rng.random() for _ in FEATURES]
        rows.append(dict(start=i*300, x=x, y=int(x[0]+x[2]+rng.random() > 1.5)))
    models = {}
    for name, probabilities, bands in fit(rows[:90], rows[90:120], rows[120:]):
        if len(probabilities) != 30 or not all(math.isfinite(p) and 0 <= p <= 1 for p in probabilities):
            raise RuntimeError(f"Invalid runtime predictions from {name}")
        models[name] = dict(predictions=len(probabilities), sensitivity_bands=sum(b is not None for b in bands))
    return dict(status="runtime validated", evidence="synthetic runtime fixtures only; no trading-performance evidence",
                libraries={n:version(n) for n in ("scikit-learn", "lightgbm", "xgboost", "numpy", "scipy")}, models=models)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--collect-labels", action="store_true")
    parser.add_argument("--since", type=float, help="UTC Unix seconds for a bounded ledger audit only")
    parser.add_argument("--until", type=float)
    parser.add_argument("--check-ml", action="store_true", help="fit/calibrate/predict all real ML libraries using runtime fixtures")
    args = parser.parse_args()
    if args.check_ml:
        print(json.dumps(check_ml(), indent=2))
        return
    path = (paper.ROOT/"account.db").as_uri()
    with closing(sqlite3.connect(path+("?mode=rw" if args.collect_labels else "?mode=ro"), uri=True)) as db:
        if args.since is not None or args.until is not None:
            if args.since is None or args.until is None or not 0 <= args.since < args.until:
                parser.error("Specify an increasing --since and --until pair")
            db.execute("begin")
            counts = dict(db.execute("select kind,count(*) from events where ts>=? and ts<? group by kind",
                                     (args.since,args.until)))
            print(json.dumps(dict(evidence="persistent paper ledger", events=counts,
                                  assets=telemetry(db,args.since,args.until)), indent=2))
            return
        if args.collect_labels:
            with closing(paper.writer_lock(paper.ROOT)):
                collect(db)
        db.execute("begin")
        rows = dataset(db)
        categories = dict(db.execute("select json_extract(detail,'$.category'),count(*) from events where kind='cycle' group by 1"))
        assets = telemetry(db)
        events = dict(db.execute("select kind,count(*) from events group by kind"))
        observed = db.execute("select count(distinct slug) from events where kind='snapshot'").fetchone()[0]
        state = paper.summary(db)
        stats = execution_stats(db)
        # Materialize only the prospective signal records under the read lock.
        signals = db.execute("select slug,detail,ts from events where kind='favorite-signal'").fetchall()
        db.rollback()  # release reader before fitting, bootstrapping or disk I/O
        print(json.dumps(dict(assets=assets, cycles=categories, events=events, observed=observed,
                              samples=len(rows), independent_windows=len({r["start"] for r in rows}),
                              samples_by_asset=dict(Counter(r["asset"] for r in rows)),
                              paired_depth_samples=sum(r["arrival"] is not None for r in rows),
                              account=state, paper_execution=stats, evaluation=evaluate(rows),
                              descriptive=baselines(rows), prospective_favorites=logged_favorites(signals,rows)), indent=2))


if __name__ == "__main__":
    main()
