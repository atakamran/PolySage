"""Pretty, timestamped terminal logging — shared by paper and live.

The whole codebase already speaks in `print("[tag] message")` lines. Rather
than rewrite 90+ call sites, `init_logging()` wraps `builtins.print` once so
EVERY existing line automatically gets:

  * a dimmed full timestamp  (YYYY-MM-DD HH:MM:SS)
  * a colour-coded, column-aligned `[tag]`
  * semantic highlighting of BUY/EXIT/SETTLE, +PnL/-PnL, WARNING, win/loss
  * a plain-text (no-ANSI) copy teed to data/logs/<mode>_<stamp>.log

Colour is auto-disabled when stdout isn't a TTY or NO_COLOR is set, so piped
output and log files stay clean. Calling it twice is a no-op.
"""
from __future__ import annotations

import builtins
import os
import re
import sys
import threading
from datetime import datetime, timezone

_RESET = "\x1b[0m"
_DIM = "\x1b[2m"
_BOLD = "\x1b[1m"

# 8/16-colour SGR codes, kept legible on both dark and light terminals.
_FG = {
    "red": "31", "green": "32", "yellow": "33", "blue": "34",
    "magenta": "35", "cyan": "36", "white": "37", "grey": "90",
    "bred": "91", "bgreen": "92", "byellow": "93", "bblue": "94",
    "bmagenta": "95", "bcyan": "96",
}

# tag (lower-cased) -> colour. Unknown tags fall back to a neutral grey.
_TAG_COLOUR = {
    "live": "bmagenta", "paper": "bblue",
    "account": "bcyan", "status": "grey", "pnl": "bgreen",
    "risk": "bred", "shutdown": "byellow", "log": "grey",
    "chart": "grey", "state": "grey",
    "discover": "blue", "binance": "grey", "spot": "grey", "feed": "grey",
    "auth": "green", "auth-v2": "green", "approve": "green",
    "balance": "bcyan", "watch": "bblue", "config error": "bred",
    "warn": "byellow", "paper sync": "grey",
    "wait": "byellow", "skip": "yellow", "hold": "bblue",
    "no trade": "bred", "paper buy": "bgreen", "settled": "bcyan",
    "cancel": "byellow", "clock": "bcyan",
}

_ANSI_RE = re.compile(r"\x1b\[[0-9;]*m")
_TAG_RE = re.compile(r"^\[([^\]]{1,16})\]\s?(.*)$", re.DOTALL)
# +1.23 / -4.50 / +$1.2 style signed numbers, for green/red PnL emphasis.
_SIGNED_RE = re.compile(r"(?<![\w.])([+-]\$?\d+(?:\.\d+)?)")
_KEYWORDS = [
    (re.compile(r"\b(BUY|ENTER)\b"), "bgreen"),
    (re.compile(r"\b(SELL|EXIT)\b"), "byellow"),
    (re.compile(r"\b(SETTLE)\b"), "bcyan"),
    (re.compile(r"\b(WARNING|FAILED|GAVE UP|error)\b"), "bred"),
]

_installed = False
_use_colour = False
_log_fh = None
_output_lock = threading.RLock()
_SEP = "|"  # gutter between tag and message; upgraded to "│" when supported


def _paint(text: str, colour: str, *, bold: bool = False) -> str:
    if not _use_colour:
        return text
    pre = f"\x1b[{_FG.get(colour, '0')}m"
    if bold:
        pre = _BOLD + pre
    return f"{pre}{text}{_RESET}"


def _enable_windows_vt() -> bool:
    """Turn on ANSI/VT processing for the Windows console. Returns success."""
    if os.name != "nt":
        return True
    try:
        import ctypes

        kernel32 = ctypes.windll.kernel32
        handle = kernel32.GetStdHandle(-11)  # STD_OUTPUT_HANDLE
        mode = ctypes.c_uint32()
        if not kernel32.GetConsoleMode(handle, ctypes.byref(mode)):
            return False
        # ENABLE_VIRTUAL_TERMINAL_PROCESSING = 0x0004
        return bool(kernel32.SetConsoleMode(handle, mode.value | 0x0004))
    except Exception:
        return False


def _highlight_body(body: str) -> str:
    """Colour signed PnL numbers and action keywords inside a message body."""
    if not _use_colour:
        return body

    def _sign(m: re.Match) -> str:
        tok = m.group(1)
        return _paint(tok, "bgreen" if tok[0] == "+" else "bred")

    body = _SIGNED_RE.sub(_sign, body)
    for pat, colour in _KEYWORDS:
        body = pat.sub(lambda m, c=colour: _paint(m.group(0), c, bold=True), body)
    return body


def _format(line: str) -> tuple[str, str]:
    """Return (terminal_line, plain_file_line) for one logical output line.

    Laid out as a fixed-width table:  HH:MM │ tag(9) │ message
    """
    stamp = datetime.now().strftime("%H:%M")
    raw = _ANSI_RE.sub("", line)  # never trust pre-baked ANSI from callers
    sep = f"{_DIM}{_SEP}{_RESET}" if _use_colour else _SEP
    # Width of the "HH:MM │ tag │ " prefix, so wrapped/continuation lines align
    # under the message column: 5 + 3 + 9 + 3 = 20.
    gutter = " " * 20

    m = _TAG_RE.match(raw)
    if not m:
        # Banners, separators ("===") and indented detail lines: timestamp the
        # file copy, leave pure rule/blank lines untouched, and align real
        # content under the message column.
        if raw.strip() and not set(raw.strip()) <= {"=", "-", " "}:
            term = f"{_paint(stamp, 'grey')}{gutter[5:]}{raw}" if _use_colour \
                else f"{stamp}{gutter[5:]}{raw}"
        else:
            term = raw
        return term, f"{stamp}{gutter[5:]}{raw}"

    tag, body = m.group(1), m.group(2)
    colour = _TAG_COLOUR.get(tag.lower(), "white")
    tag_disp = f"{tag:>9.9}"  # right-aligned, fixed 9-col column
    term = (f"{_paint(stamp, 'grey')} {sep} "
            f"{_paint(tag_disp, colour, bold=True)} {sep} "
            f"{_highlight_body(body)}")
    plain = f"{stamp} {_SEP} {tag_disp} {_SEP} {body}"
    return term, plain


def _wrapped_print(*args, sep=" ", end="\n", file=None, flush=False):
    # Pass through anything explicitly aimed at another stream (e.g. stderr).
    if file is not None and file not in (sys.stdout,):
        return _ORIG_PRINT(*args, sep=sep, end=end, file=file, flush=flush)

    msg = sep.join(str(a) for a in args)
    # Preserve a caller's leading blank line(s) (e.g. "\n[shutdown] ...").
    lead = ""
    while msg.startswith("\n"):
        lead += "\n"
        msg = msg[1:]

    term, plain = _format(msg)
    with _output_lock:
        _ORIG_PRINT(lead + term, end=end, file=sys.stdout, flush=flush)
        if _log_fh is not None:
            try:
                _log_fh.write(lead + plain + end)
                _log_fh.flush()
            except Exception:
                pass


_ORIG_PRINT = builtins.print


def init_logging(mode: str = "paper", *, to_file: bool = True,
                 data_dir: str | None = None) -> str | None:
    """Install the pretty `print` wrapper. Idempotent.

    `mode` ("paper"/"live") only labels the log file. Returns the log file
    path (or None if file logging is off / couldn't be opened).
    """
    global _installed, _use_colour, _log_fh, _SEP
    if _installed:
        return getattr(_log_fh, "name", None) if _log_fh else None

    # Prefer UTF-8 on stdout so colours + box glyphs render on Windows consoles
    # (default cp1252 can't encode them and would raise UnicodeEncodeError).
    try:
        sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[attr-defined]
    except Exception:
        pass
    enc = getattr(sys.stdout, "encoding", None) or "ascii"
    try:
        "│".encode(enc)
        _SEP = "│"
    except Exception:
        _SEP = "|"

    _use_colour = (
        sys.stdout.isatty()
        and os.environ.get("NO_COLOR") is None
        and os.environ.get("TERM") != "dumb"
        and _enable_windows_vt()
    )

    if to_file:
        if data_dir is None:
            data_dir = os.path.join(
                os.path.dirname(os.path.dirname(__file__)), "data")
        log_dir = os.path.join(data_dir, "logs")
        try:
            os.makedirs(log_dir, exist_ok=True)
            stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
            path = os.path.join(log_dir, f"{mode}_{stamp}.log")
            _log_fh = open(path, "a", encoding="utf-8")
        except Exception:
            _log_fh = None

    builtins.print = _wrapped_print
    _installed = True
    return getattr(_log_fh, "name", None) if _log_fh else None
