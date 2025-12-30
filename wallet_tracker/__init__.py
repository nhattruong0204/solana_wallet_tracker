"""
Sol Wallet Tracker - High-performance Solana wallet monitoring.

Features:
- Real-time transaction monitoring
- Early buyer detection
- PnL tracking and analysis
- Telegram bot integration
"""

__version__ = "1.0.0"
__author__ = "Sol Wallet Tracker"

from wallet_tracker.tracker import WalletTrackerEngine
from wallet_tracker.helius import HeliusClient, SwapEvent
from wallet_tracker.dexscreener import DexscreenerClient, DexPair
from wallet_tracker.storage import Storage
from wallet_tracker.pnl import calculate_pnl, PnLReport
from wallet_tracker.config import get_settings, Settings

__all__ = [
    "WalletTrackerEngine",
    "HeliusClient",
    "SwapEvent",
    "DexscreenerClient", 
    "DexPair",
    "Storage",
    "calculate_pnl",
    "PnLReport",
    "get_settings",
    "Settings",
]
