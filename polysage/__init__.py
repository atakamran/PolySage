"""PolySage — Python Polymarket 5-minute crypto Up/Down trading bot.

A standalone reimplementation of the oracle-lag / 4-minute-rule edge:
Polymarket 5m crypto markets settle on a Chainlink oracle that lags Binance
spot. After a real CEX move the under-priced side stays cheap until the book
reprices — this bot detects that gap with a Gaussian fair-value model and
trades it, in paper (simulated) or live (real CLOB FAK orders) mode.
"""

__version__ = "1.0.0"
