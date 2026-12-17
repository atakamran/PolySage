"""Offline, prequential evaluation. Never imports credentials or writes orders."""
import argparse
import hashlib
import heapq
import inspect
import itertools
import json
import math
import random
from importlib.metadata import version
import sqlite3
from collections import Counter, defaultdict
from contextlib import closing
from decimal import Decimal as D, ROUND_HALF_UP
from statistics import mean

from . import execution, paper
from .fusion import VERSION, choose

SPEC = "window-v1"
FEATURES = ("mid", "spread", "imbalance", "remaining", "proxy_move", "sigma", "fusion")


def labels(db):
    outcomes = {s: (outcome, ts) for s, outcome, ts in db.execute(
        "select slug,outcome,settled from orders where paid is not null")}
    for slug, ts, raw in db.execute("select slug,ts,detail from events where kind='official-label'"):
        outcomes[slug] = (json.loads(raw)["winner"], ts)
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
    snapshots, samples, arrivals = {}, {}, {}
    for ts, slug, kind, raw in db.execute(
            "select ts,slug,kind,detail from events where kind in ('snapshot','prediction','shadow') order by rowid"):
        detail = json.loads(raw)
        if kind == "shadow":
            arrivals[slug, detail["decision_ts"]] = detail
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
        quotes = snap["quotes"]
        if any(not 0 <= at-q["ts"] <= 2 for q in quotes.values()):
            continue
        for q in quotes.values():
            for k in ("ask", "bid", "size", "support"):
                q[k] = D(q[k])
        up = quotes["UP"]
        mid = float(up["bid"]+up["ask"])/2
        x = [mid, float(up["ask"]-up["bid"]), float(up["support"]/(up["support"]+up["size"])),
             left, info["current_proxy"]/info["reference"]-1, info["sigma_300"], info["p_up"]]
        samples[slug] = dict(slug=slug, asset=slug.split("-")[0], start=start, at=at, resolved=resolved,
                             regime="high" if x[5] >= .003 else "low", x=x, y=int(winner == "UP"),
                             quotes=quotes, rate=snap.get("rate"))
    for row in samples.values():
        row["arrival"] = arrivals.get((row["slug"], row["at"]))
    return sorted(samples.values(), key=lambda r: r["at"])


def fit(train, calibration, test):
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
    return dict(n=len(rows), brier=mean(errors), log_loss=mean(losses),
                brier_ci95=interval(rows, errors))


def replay(rows, probabilities=None):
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
        exposure = sum((item[1] for item in pending.values()), D(0))+sum(reserved.values(), D(0))
        units = lambda value: int(value*paper.UNIT)
        return paper.budget_reason(units(cost), cash=units(equity-exposure), exposure=units(exposure),
                                   today=units(daily[int(instant//86400)]), drawdown=units(peak-equity),
                                   slots=len(pending)+len(reserved))

    while events:
        instant, _, _, kind, payload = heapq.heappop(events)
        if kind == "settlement":
            r, cost, side = payload
            pending.pop(r["asset"])
            profit = (D(5) if (side == "UP") == bool(r["y"]) else D(0))-cost
            equity += profit
            daily[int(instant//86400)] += profit
            peak = max(peak, equity)
            dd = max(dd, peak-equity)
            profits.append(float(profit))
            trades.append(r)
            continue
        if kind == "arrival":
            r, side, floor, depth = payload
            maximum = reserved.pop(r["asset"])
            a, rate, end = r["arrival"], D(r["rate"]), r["start"]+300
            q, initial = a["quotes"][side], r["quotes"][side]
            if (D(q["ask"]) < floor or D(q["size"]) < depth
                    or q.get("condition") != initial.get("condition")):
                reasons["arrival price or depth"] += 1
                continue
            match = execution.execute(q, limit=initial["ask"], rate=rate,
                                      arrival=r["at"]+execution.DELAY, received=instant, expiry=end)
            if not match:
                reasons["FOK rejected"] += 1
                continue
            cost = match["gross"]+match["fee"]
            if cost > maximum or risk(cost, instant):
                reasons["risk"] += 1
                continue
            pending[r["asset"]] = (r, cost, side)
            purchased.add((r["asset"], r["start"]))
            push(r["resolved"], 0, "settlement", (r, cost, side))
            continue

        i, r = payload
        a = r["arrival"]
        if not a or not r["rate"]:
            reasons["missing paired depth"] += 1
            continue
        quotes, rate, end = r["quotes"], D(r["rate"]), r["start"]+300
        if probabilities is None:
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
        maximum = 5*price+(5*rate*price*(1-price)).quantize(D(".00001"), rounding=ROUND_HALF_UP)
        if risk(maximum, instant):
            reasons["risk"] += 1
            continue
        reserved[r["asset"]] = maximum
        push(a["received"], 1, "arrival", (r, side, floor, depth))
    losses = -sum(p for p in profits if p < 0)
    groups = {}
    for key in ("asset", "regime"):
        for group in sorted({r[key] for r in rows}):
            values = [p for r,p in zip(trades, profits) if r[key] == group]
            groups[group] = dict(n=len(values), pnl=sum(values),
                                 win_rate=mean(p>0 for p in values) if values else None)
    return dict(groups=groups, completed=len(profits), pnl=sum(profits), max_drawdown=float(dd), reasons=reasons,
                win_rate=mean(p>0 for p in profits) if profits else None,
                mean_pnl_ci95=interval(trades, profits),
                profit_factor=sum(p for p in profits if p>0)/losses if losses else None)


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
    report["predictions"] = [dict(slug=row["slug"], at=row["at"], y=row["y"],
        p={k:v[i] for k,v in predictions.items()}, training_sensitivity={k:v[i] for k,v in uncertainty.items()})
        for i,row in enumerate(output)]
    report["momentum"] = replay(output)
    for name, probs in predictions.items():
        delta = [(r["y"]-p)**2-(r["y"]-r["x"][-1])**2 for r,p in zip(output,probs)]
        metrics = score(output, probs)
        metrics.update(replay=replay(output, probs), paired_brier_delta_ci95=interval(output, delta))
        for key in ("asset", "regime"):
            for group in sorted({r[key] for r in output}):
                subset = [(r,p) for r,p in zip(output,probs) if r[key] == group]
                metrics[group] = score(*zip(*subset))
        report[name] = metrics
    return report


def distribution(values):
    if not values:
        return None
    ordered = sorted(values)
    return dict(n=len(values), p50_ms=round(ordered[math.ceil(.5*len(values))-1], 2),
                p95_ms=round(ordered[math.ceil(.95*len(values))-1], 2))


def telemetry(db):
    result = {}
    for asset in paper.ASSETS:
        ages, latencies, decisions, failures = [], [], [], []
        intents = {}
        markets = set()
        reasons = Counter()
        for slug, kind, ts, raw in db.execute(
                "select slug,kind,ts,detail from events where slug like ? or slug=? order by rowid",
                (asset+"-%", asset)):
            data = json.loads(raw)
            if kind == "snapshot":
                markets.add(slug)
                ages.append(1000*(ts-min(q["ts"] for q in data["quotes"].values())))
            elif kind == "intent":
                intents[slug] = ts
            elif kind == "arrival-book" and slug in intents:
                latencies.append(data.get("latency_ms", 1000*(ts-intents.pop(slug))))
            elif kind == "cycle":
                reasons[data["category"]] += 1
                if data["category"] == "data_error":
                    failures.append(data["elapsed_ms"])
                elif data["source"]:
                    decisions.append(data["elapsed_ms"])
        result[asset] = dict(markets=len(markets), cycles=reasons, older_book_age=distribution(ages),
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
    parser.add_argument("--check-ml", action="store_true", help="fit/calibrate/predict all real ML libraries using runtime fixtures")
    args = parser.parse_args()
    if args.check_ml:
        print(json.dumps(check_ml(), indent=2))
        return
    path = (paper.ROOT/"account.db").as_uri()
    with closing(sqlite3.connect(path+("?mode=rw" if args.collect_labels else "?mode=ro"), uri=True)) as db:
        if args.collect_labels:
            with closing(paper.writer_lock(paper.ROOT)):
                collect(db)
        db.execute("begin")
        rows = dataset(db)
        categories = dict(db.execute("select json_extract(detail,'$.category'),count(*) from events where kind='cycle' group by 1"))
        print(json.dumps(dict(assets=telemetry(db), cycles=categories, events=dict(db.execute("select kind,count(*) from events group by kind")),
                              observed=db.execute("select count(distinct slug) from events where kind='snapshot'").fetchone()[0],
                              samples=len(rows), independent_windows=len({r["start"] for r in rows}),
                              samples_by_asset=dict(Counter(r["asset"] for r in rows)),
                              paired_depth_samples=sum(r["arrival"] is not None for r in rows),
                              account=paper.summary(db), evaluation=evaluate(rows)), indent=2))


if __name__ == "__main__":
    main()
