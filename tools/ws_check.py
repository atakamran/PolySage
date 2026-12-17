"""Verify production Feed reconnects using new real exchange book snapshots."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from polysage import paper as p, public_http
from polysage.stream import Feed


def check(asset, seconds):
    feed = None
    result = dict(asset=asset, verified=False)
    try:
        slug = f"{asset}-updown-5m-{int(p.clock.now()//300)*300}"
        market, tokens = p.market(slug)
        class CheckedFeed(Feed):
            # Validate at receipt, before a subsequent delta correctly invalidates
            # the snapshot. Polling alone can miss a short-lived initial pair.
            def __init__(self):
                super().__init__(tokens.values(), market["conditionId"])
                self.proofs = {}
            def accept(self, event):
                super().accept(event)
                rows, state = self.read(), self.status()
                if set(rows) != set(tokens.values()):
                    return
                try:
                    parsed = {side:p.parse_book(dict(rows[token], tick_size=market["orderPriceMinTickSize"],
                                  min_order_size=market["orderMinSize"]), token) for side,token in tokens.items()}
                    if all(q["condition"] == market["conditionId"] for q in parsed.values()):
                        with self.lock:
                            self.proofs[state["connections"]] = {side:q["ts"] for side,q in parsed.items()}
                except p.ERRORS:
                    pass
        feed = CheckedFeed()
        feed.worker.start()
        phases = []
        for generation in (1, 2):
            deadline = time.monotonic()+seconds
            valid = None
            while time.monotonic() < deadline:
                with feed.lock:
                    valid = feed.proofs.get(generation)
                if valid:
                    break
                time.sleep(.025)
            phases.append(dict(generation=generation, validated_book_pair=valid, **feed.status()))
            if not valid:
                break
            if generation == 1:
                feed.reconnect()
                if feed.read():
                    raise ValueError("Old book survived reconnect request")
        result.update(slug=slug, phases=phases, verified=len(phases)==2 and all(x["validated_book_pair"] for x in phases))
    except p.ERRORS as exc:
        result["error"] = str(exc)
    finally:
        if feed:
            feed.close()
        public_http.close()
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seconds", type=float, default=30, help="timeout per connection phase")
    parser.add_argument("--output", type=Path, default=p.ROOT.parent/"ws-check.json")
    args = parser.parse_args()
    if not 0 < args.seconds <= 60:
        parser.error("--seconds must be in (0, 60]")
    with ThreadPoolExecutor(4) as pool:
        results = list(pool.map(lambda asset: check(asset, args.seconds), p.ASSETS))
    args.output.parent.mkdir(exist_ok=True, parents=True)
    args.output.write_text(json.dumps(results, indent=2), encoding="utf-8")
    print(json.dumps(results, indent=2))
    return 0 if all(r["verified"] for r in results) else 2


if __name__ == "__main__":
    raise SystemExit(main())
