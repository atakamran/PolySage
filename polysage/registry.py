"""Offline research registry. No executable pickle artifacts or order path."""
import argparse
from contextlib import closing
import hashlib
import json
import math
from pathlib import Path
import sqlite3
import tempfile
import time
from importlib.metadata import version
from statistics import mean

from . import paper, research as r

LIBS = ("scikit-learn", "lightgbm", "xgboost", "numpy")
MODELS = ("logistic", "lightgbm", "xgboost")


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def load_rows(path):
    with closing(sqlite3.connect(path.resolve().as_uri()+"?mode=ro", uri=True)) as db:
        db.execute("pragma trusted_schema=off")
        db.execute("begin")
        if db.execute("pragma quick_check").fetchone() != ("ok",):
            raise ValueError("Damaged ledger")
        return r.dataset(db)


def archive(path, expected, current):
    """Import only independently pinned, closed PolySage public-data captures."""
    if any(Path(str(path)+s).exists() for s in ("-wal","-journal")) or digest(path) != expected:
        raise ValueError("Require a closed, hash-pinned archive")
    rows = load_rows(path)
    if digest(path) != expected or not rows:
        raise ValueError("Changed or empty archive")
    existing = {row["slug"] for row in current}
    with closing(sqlite3.connect(path.resolve().as_uri()+"?mode=ro", uri=True)) as db:
        db.execute("pragma trusted_schema=off")
        labels = {slug:json.loads(raw) for slug,raw in db.execute(
            "select slug,detail from events where kind='official-label'")}
    for row in rows:
        label = labels.get(row["slug"], {})
        if (row["slug"] in existing or row["resolved"] > time.time()
                or label.get("tokens") != row["tokens"]
                or label.get("winner") != ("UP" if row["y"] else "DOWN")):
            raise ValueError("Archive overlap, future label or unverifiable token mapping")
    if digest(path) != expected:
        raise ValueError("Archive changed")
    return rows


def split(rows):
    windows = sorted({row["start"] for row in rows})
    if len(windows) < 142:
        raise ValueError("Need at least 142 windows including purges and 20 held out")
    cutoff, boundary = windows[-20], windows[-51]
    train = [v for v in rows if v["start"] < boundary and v["resolved"] < boundary]
    cal = [v for v in rows if boundary <= v["start"] < cutoff and v["resolved"] < cutoff]
    test = [v for v in rows if v["start"] >= cutoff]
    for part, n in ((train,90),(cal,30)):
        if len({v["start"] for v in part}) < n or len({v["y"] for v in part}) != 2:
            raise ValueError("Insufficient class coverage or labels available at cutoff")
    return train, cal, test


def save_model(folder, name, model, scaler):
    params = dict(slope=float(scaler.coef_[0,0]), intercept=float(scaler.intercept_[0]))
    if name == "logistic":
        scale, lr = model.steps[0][1], model.steps[1][1]
        params.update(center=scale.mean_.tolist(), scale=scale.scale_.tolist(),
                      weights=lr.coef_[0].tolist(), bias=float(lr.intercept_[0]))
    elif name == "lightgbm":
        model.booster_.save_model(str(folder/"tree.txt"))
    else:
        model.save_model(str(folder/"tree.json"))
    (folder/(name+".json")).write_text(json.dumps(params, allow_nan=False))


def sigmoid(x):
    return 1/(1+math.exp(-max(-700,min(700,x))))


def predict(folder, name, rows):
    if name == "ensemble":
        return [mean(v) for v in zip(*(predict(folder,n,rows) for n in MODELS))]
    if name not in MODELS:
        raise ValueError("Unknown model")
    params = json.loads((folder/(name+".json")).read_text())
    x = [v["x"] for v in rows]
    if name == "logistic":
        raw = [sigmoid(params["bias"]+sum((a-b)*w/s for a,b,w,s in zip(
            row, params["center"], params["weights"], params["scale"], strict=True))) for row in x]
    elif name == "lightgbm":
        from lightgbm import Booster
        import numpy as np
        raw = Booster(model_file=str(folder/"tree.txt")).predict(np.asarray(x))
    else:
        from xgboost import XGBClassifier
        model = XGBClassifier()
        model.load_model(str(folder/"tree.json"))
        raw = model.predict_proba(x)[:,1]
    if not all(0 <= p <= 1 for p in raw):
        raise ValueError("Invalid artifact output")
    return [sigmoid(params["intercept"]+params["slope"]*math.log(
        max(1e-9,float(p))/max(1e-9,1-float(p)))) for p in raw]


def compare(rows, predictions):
    baseline = [v["x"][-1] for v in rows]
    reference = r.scenarios(rows, baseline)
    result = dict(reference=reference, windows=len({v["start"] for v in rows}))
    for name, probs in predictions.items():
        delta = [(v["y"]-p)**2-(v["y"]-b)**2 for v,p,b in zip(rows,probs,baseline)]
        result[name] = dict(**r.score(rows,probs), **r.scenarios(rows,probs),
                            delta_ci=r.interval(rows,delta))
    return result


def train(root, rows, source=None):
    train_rows, cal, test = split(rows)
    if any(v["resolved"] > time.time() for v in rows):
        raise ValueError("Future labels")
    root.mkdir(parents=True, exist_ok=True)
    fingerprint = hashlib.sha256(json.dumps(rows, default=str, sort_keys=True).encode()).hexdigest()
    with tempfile.TemporaryDirectory(dir=root) as scratch:
        folder = Path(scratch)/"bundle"
        folder.mkdir()
        def save(*args):
            save_model(folder,*args)
        outputs = {}
        for name, probs, _ in r.fit(train_rows,cal,test,save=save):
            restored = predict(folder,name,test)
            if any(abs(a-b)>1e-5 for a,b in zip(probs,restored,strict=True)):
                raise ValueError("Saved model failed roundtrip")
            outputs[name] = restored
        outputs["ensemble"] = [mean(v) for v in zip(*outputs.values())]
        manifest = dict(spec=r.SPEC, features=r.FEATURES, data=fingerprint, archive=source,
                        libraries={n:version(n) for n in LIBS}, seed=42,
                        partitions=[[v["slug"] for v in part] for part in (train_rows,cal,test)],
                        holdout=compare(test,outputs), files={p.name:digest(p) for p in folder.iterdir()})
        manifest["frozen"] = time.time()
        path = folder/"manifest.json"
        path.write_text(json.dumps(manifest, sort_keys=True, allow_nan=False))
        key = digest(path)
        folder.rename(root/key)
    return dict(bundle=key, holdout=manifest["holdout"])


def verify(root,key):
    if len(key)!=64 or any(c not in "0123456789abcdef" for c in key):
        raise ValueError("Invalid version")
    path = root/key/"manifest.json"
    if digest(path) != key:
        raise ValueError("Manifest changed")
    m = json.loads(path.read_text())
    if (m["spec"] != r.SPEC or tuple(m["features"]) != r.FEATURES
            or m["libraries"] != {n:version(n) for n in LIBS}
            or any(digest(path.parent/name)!=value for name,value in m["files"].items())):
        raise ValueError("Incompatible runtime or modified artifacts")
    return m


def eligible(report,name):
    candidate = report[name]
    ci = candidate["delta_ci"]
    return bool(report["windows"] >= 20 and ci and ci[1] < 0 and candidate["paired_windows"] >= 20
                and all(a["mean_pnl_ci95"] and a["mean_pnl_ci95"][0] > 0 and a["pnl"] > b["pnl"]
                        for a,b in zip(candidate["latency"],report["reference"]["latency"])))


def review(root,key,name,rows,promote=False):
    manifest = verify(root,key)
    forward = [v for v in rows if manifest["frozen"] < v["start"] and v["resolved"] <= time.time()]
    if not forward:
        raise ValueError("No new forward windows since freeze")
    result = compare(forward,{name:predict(root/key,name,forward)})
    passed = eligible(manifest["holdout"],name) and eligible(result,name)
    if promote:
        if not passed:
            raise ValueError("Independent evidence gate failed")
        record(root,dict(bundle=key,name=name,forward=result))
    return dict(forward=result,eligible=passed,research_only=True)


def record(root, data):
    with (root/"history.jsonl").open("a", encoding="utf8") as out:
        out.write(json.dumps(dict(data, registered=time.time()))+"\n")


def rollback(root):
    record(root,dict(bundle=None,name="fusion"))
    return dict(research_champion="fusion")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action",choices=("train","review","promote","rollback","status"))
    parser.add_argument("--bundle")
    parser.add_argument("--model",choices=MODELS+("ensemble",),default="ensemble")
    parser.add_argument("--archive",type=Path)
    parser.add_argument("--sha256")
    args = parser.parse_args()
    root = paper.ROOT/"models"
    root.mkdir(exist_ok=True)
    if bool(args.sha256) != bool(args.archive):
        parser.error("Use --archive and --sha256 together")
    if args.action == "rollback":
        return rollback(root)
    if args.action == "status":
        path = root/"history.jsonl"
        return json.loads(path.read_text().splitlines()[-1]) if path.exists() else dict(name="fusion")
    rows = load_rows(paper.ROOT/"account.db")
    if args.action == "train":
        if args.archive:
            rows += archive(args.archive,args.sha256,rows)
            rows.sort(key=lambda v:(v["at"],v["slug"]))
            r.with_history(rows)
        return train(root,rows,args.sha256)
    if not args.bundle or args.archive:
        parser.error("Review only local post-freeze data with --bundle")
    return review(root,args.bundle,args.model,rows,args.action=="promote")


if __name__ == "__main__":
    try:
        print(json.dumps(main(),indent=2))
    except (ValueError, ImportError, OSError) as error:
        raise SystemExit(str(error)) from error
