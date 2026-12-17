"""Bounded real-public-data paper run, isolated from the user's saved account.

python tools/forward_check.py --seconds 600
No wallet settings, private API calls, synthetic outcomes or persistent processes.
"""
import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import datetime, timezone
import json
from pathlib import Path
import sqlite3
import sys
import threading
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from polysage import paper as p, public_http, research


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seconds", type=float, default=600)
    parser.add_argument("--strategy", choices=("oracle_fusion", "momentum", p.FAVORITE, p.FAVORITE_90),
                        default="oracle_fusion")
    args = parser.parse_args()
    if not 0 < args.seconds <= 86400:
        parser.error("--seconds must be in (0, 86400]")
    root = p.ROOT.parent/("forward_"+datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ"))
    with closing(p.account(root)) as db, closing(p.writer_lock(root)):
        stop = threading.Event()
        timer = threading.Timer(args.seconds, stop.set)
        timer.daemon = True
        timer.start()
        began = time.monotonic()
        try:
            with ThreadPoolExecutor(4) as pool:
                jobs = [pool.submit(p.monitor, root/"account.db", asset, args.strategy, stop, True)
                        for asset in p.ASSETS]
                try:
                    for job in jobs:
                        job.result()
                finally:
                    stop.set()
        finally:
            timer.cancel()
        research.collect(db, limit=8)
        with db:
            db.execute("begin")
            rows = research.dataset(db)
            report = dict(strategy=args.strategy, root=str(root), elapsed_seconds=time.monotonic()-began,
                          account=p.summary(db), assets=research.telemetry(db),
                          events=dict(db.execute("select kind,count(*) from events group by kind")),
                          resolved_samples=len(rows), independent_windows=len({r["start"] for r in rows}),
                          evaluation=research.evaluate(rows))
        (root/"report.json").write_text(json.dumps(report, indent=2, default=str), encoding="utf-8")
        print(json.dumps(report, indent=2, default=str))
    public_http.close()


if __name__ == "__main__":
    main()
