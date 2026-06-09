"""Dependency-free equity-curve chart.

Renders a list of (unix_ts, equity) points to a self-contained HTML file with an
inline SVG — no matplotlib, no JS libraries, opens in any browser. Refreshed
periodically by the bot so you can watch the $100 account curve live.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import List, Tuple

_W, _H = 900, 360
_PAD_L, _PAD_R, _PAD_T, _PAD_B = 60, 20, 30, 40


def _fmt_time(ts: float) -> str:
    return datetime.fromtimestamp(ts, timezone.utc).strftime("%H:%M:%S")


def render_equity_html(points: List[Tuple[float, float]], path: str, *,
                       starting: float, strategy: str) -> None:
    """Write an equity-curve HTML chart to `path`."""
    if not points:
        points = [(0.0, starting)]

    ts0 = points[0][0]
    xs = [p[0] for p in points]
    ys = [p[1] for p in points]
    y_min, y_max = min(ys + [starting]), max(ys + [starting])
    span = (y_max - y_min) or 1.0
    y_min -= span * 0.08
    y_max += span * 0.08
    x_min, x_max = xs[0], (xs[-1] if xs[-1] != xs[0] else xs[0] + 1)

    def sx(x: float) -> float:
        return _PAD_L + (x - x_min) / (x_max - x_min) * (_W - _PAD_L - _PAD_R)

    def sy(y: float) -> float:
        return _PAD_T + (y_max - y) / (y_max - y_min) * (_H - _PAD_T - _PAD_B)

    cur = ys[-1]
    ret = (cur / starting - 1) * 100 if starting else 0.0
    up = cur >= starting
    line_color = "#16c784" if up else "#ea3943"

    poly = " ".join(f"{sx(x):.1f},{sy(y):.1f}" for x, y in points)
    # Baseline (starting bankroll) reference line.
    base_y = sy(starting)

    # Y gridlines / labels (5 ticks).
    yticks = []
    for i in range(5):
        yv = y_min + (y_max - y_min) * i / 4
        yy = sy(yv)
        yticks.append(
            f'<line x1="{_PAD_L}" y1="{yy:.1f}" x2="{_W - _PAD_R}" y2="{yy:.1f}" '
            f'stroke="#23304a" stroke-width="1"/>'
            f'<text x="{_PAD_L - 8}" y="{yy + 4:.1f}" fill="#8aa0c0" '
            f'font-size="11" text-anchor="end">${yv:.2f}</text>'
        )
    # X labels (start / mid / end).
    xticks = []
    for frac in (0.0, 0.5, 1.0):
        idx = int(frac * (len(points) - 1))
        x, _ = points[idx]
        xx = sx(x)
        xticks.append(
            f'<text x="{xx:.1f}" y="{_H - 12}" fill="#8aa0c0" font-size="11" '
            f'text-anchor="middle">{_fmt_time(x)}</text>'
        )

    updated = _fmt_time(xs[-1])
    html = f"""<!doctype html>
<html><head><meta charset="utf-8"><meta http-equiv="refresh" content="10">
<title>PolySage equity</title>
<style>
 body{{background:#0d1626;color:#e6edf6;font-family:system-ui,Segoe UI,Arial;margin:0;padding:24px}}
 .card{{max-width:940px;margin:0 auto;background:#111c30;border:1px solid #1e2c44;border-radius:12px;padding:20px}}
 h1{{font-size:18px;margin:0 0 4px}} .sub{{color:#8aa0c0;font-size:13px;margin-bottom:16px}}
 .big{{font-size:30px;font-weight:700;color:{line_color}}} .row{{display:flex;gap:28px;align-items:baseline;margin-bottom:8px}}
 .muted{{color:#8aa0c0;font-size:13px}}
</style></head>
<body><div class="card">
 <h1>PolySage — paper equity curve</h1>
 <div class="sub">strategy <b>{strategy}</b> · auto-refreshes every 10s · updated {updated} UTC</div>
 <div class="row">
   <div class="big">${cur:.2f}</div>
   <div class="muted">start ${starting:.2f} &nbsp;·&nbsp; <span style="color:{line_color}">{ret:+.2f}%</span>
   &nbsp;·&nbsp; {len(points)} points</div>
 </div>
 <svg width="{_W}" height="{_H}" viewBox="0 0 {_W} {_H}">
   <rect x="0" y="0" width="{_W}" height="{_H}" fill="#0d1626" rx="8"/>
   {''.join(yticks)}
   <line x1="{_PAD_L}" y1="{base_y:.1f}" x2="{_W - _PAD_R}" y2="{base_y:.1f}"
         stroke="#5a6b88" stroke-width="1" stroke-dasharray="4 4"/>
   <polyline points="{poly}" fill="none" stroke="{line_color}" stroke-width="2"/>
   {''.join(xticks)}
 </svg>
 <div class="muted" style="margin-top:12px">Paper trading — simulated fills on real Polymarket markets. Not financial advice.</div>
</div></body></html>"""

    with open(path, "w", encoding="utf-8") as f:
        f.write(html)
