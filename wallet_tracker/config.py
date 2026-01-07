"""Configuration module for Sol Wallet Tracker"""
from __future__ import annotations
from pydantic import BaseModel, Field
from typing import Optional
import os
from pathlib import Path

# Try to load .env file if python-dotenv is available
try:
    from dotenv import load_dotenv
    # Load .env from project root
    env_path = Path(__file__).parent.parent / ".env"
    if env_path.exists():
        load_dotenv(env_path)
except ImportError:
    pass  # python-dotenv not installed, will use system env vars


class Settings(BaseModel):
    """Application settings loaded from environment variables."""
    
    # API Keys
    helius_api_key: str
    helius_ws_url: str = "wss://mainnet.helius-rpc.com"
    solscan_api_key: Optional[str] = None  # Optional Solscan Pro API key
    
    # Solana RPC
    solana_rpc_url: str = "https://api.mainnet-beta.solana.com"
    solana_ws_url: str = "wss://api.mainnet-beta.solana.com"
    
    # Telegram
    telegram_bot_token: Optional[str] = None
    telegram_chat_id: Optional[str] = None
    telegram_admin_ids: list[str] = Field(default_factory=list)
    
    # Storage
    db_path: Path = Field(default_factory=lambda: Path.home() / ".sol_wallet_tracker" / "tracker.db")
    
    # Performance tuning
    max_concurrent_requests: int = 10
    request_timeout: float = 30.0
    ws_reconnect_delay: float = 5.0
    poll_interval: float = 2.0  # Fast polling fallback
    
    # Tracking settings
    default_scan_txs: int = 5000
    default_earliest_wallets: int = 200
    min_profit_threshold_sol: float = 0.1  # Minimum profit to report
    
    # Rate limiting
    helius_rate_limit: int = 50  # requests per second
    dexscreener_rate_limit: int = 10
    
    class Config:
        env_prefix = ""


def get_settings() -> Settings:
    """Load settings from environment variables."""
    key = os.getenv("HELIUS_API_KEY", "").strip()
    if not key:
        raise RuntimeError("Missing HELIUS_API_KEY env var")
    
    # Parse admin IDs from comma-separated string
    admin_ids_str = os.getenv("TELEGRAM_ADMIN_IDS", "")
    admin_ids = [aid.strip() for aid in admin_ids_str.split(",") if aid.strip()]
    
    # Database path
    db_path_str = os.getenv("DB_PATH", "")
    db_path = Path(db_path_str) if db_path_str else Path.home() / ".sol_wallet_tracker" / "tracker.db"
    
    return Settings(
        helius_api_key=key,
        helius_ws_url=os.getenv("HELIUS_WS_URL", f"wss://mainnet.helius-rpc.com/?api-key={key}"),
        solscan_api_key=os.getenv("SOLSCAN_API_KEY"),
        solana_rpc_url=os.getenv("SOLANA_RPC_URL", "https://api.mainnet-beta.solana.com"),
        solana_ws_url=os.getenv("SOLANA_WS_URL", "wss://api.mainnet-beta.solana.com"),
        telegram_bot_token=os.getenv("TELEGRAM_BOT_TOKEN"),
        telegram_chat_id=os.getenv("TELEGRAM_CHAT_ID"),
        telegram_admin_ids=admin_ids,
        db_path=db_path,
        max_concurrent_requests=int(os.getenv("MAX_CONCURRENT_REQUESTS", "10")),
        request_timeout=float(os.getenv("REQUEST_TIMEOUT", "30.0")),
        ws_reconnect_delay=float(os.getenv("WS_RECONNECT_DELAY", "5.0")),
        poll_interval=float(os.getenv("POLL_INTERVAL", "2.0")),
        default_scan_txs=int(os.getenv("DEFAULT_SCAN_TXS", "5000")),
        default_earliest_wallets=int(os.getenv("DEFAULT_EARLIEST_WALLETS", "200")),
        min_profit_threshold_sol=float(os.getenv("MIN_PROFIT_THRESHOLD_SOL", "0.1")),
    )


# Well-known addresses
WSOL_MINT = "So11111111111111111111111111111111111111112"
USDC_MINT = "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v"
USDT_MINT = "Es9vMFrzaCERmJfrF4H2FYD4KCoNkY11McCe8BenwNYB"

# Known DEX program IDs for swap detection
DEX_PROGRAMS = {
    "raydium_v4": "675kPX9MHTjS2zt1qfr1NYHuzeLXfQM9H24wFSUt1Mp8",
    "raydium_clmm": "CAMMCzo5YL8w4VFF8KVHrK22GGUsp5VTaW7grrKgrWqK",
    "orca_whirlpool": "whirLbMiicVdio4qvUfM5KAg6Ct8VwpYzGff3uctyCc",
    "jupiter_v6": "JUP6LkbZbjS1jKKwapdHNy74zcZ3tLUZoi5QNyVTaV4",
    "pump_fun": "6EF8rrecthR5Dkzon8Nwu78hRvfCKubJ14M5uBEwF6P",
}
