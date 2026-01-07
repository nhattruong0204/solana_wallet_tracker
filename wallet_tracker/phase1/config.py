"""
Phase 1 Configuration.

Environment variables for Telegram ingestion and PostgreSQL.
"""
from __future__ import annotations
import os
import logging
from dataclasses import dataclass, field
from typing import Optional
from pathlib import Path

# Load .env file if python-dotenv is available
try:
    from dotenv import load_dotenv
    env_path = Path(__file__).parent.parent.parent / ".env"
    if env_path.exists():
        load_dotenv(env_path)
except ImportError:
    pass

logger = logging.getLogger(__name__)


@dataclass
class Phase1Config:
    """
    Configuration for Phase 1 (Telegram ingestion).
    
    All values loaded from environment variables.
    """
    
    # PostgreSQL connection
    postgres_host: str = "localhost"
    postgres_port: int = 5432
    postgres_user: str = "postgres"
    postgres_password: str = ""
    postgres_database: str = "wallet_tracker"
    
    # Telegram API (from https://my.telegram.org)
    telegram_api_id: int = 0
    telegram_api_hash: str = ""
    telegram_phone: Optional[str] = None
    telegram_session_name: str = "wallet_tracker_session"
    
    # Monitored channels (comma-separated list of channel_id:name:bot pairs)
    # Format: "123456:GraybotChannel:graybot,789012:RaybotChannel:raybot"
    telegram_channels: str = ""
    
    # Logging
    log_level: str = "INFO"
    log_format: str = "%(asctime)s - %(name)s - %(levelname)s - %(message)s"
    
    @property
    def database_dsn(self) -> str:
        """PostgreSQL connection string."""
        return (
            f"postgresql://{self.postgres_user}:{self.postgres_password}"
            f"@{self.postgres_host}:{self.postgres_port}/{self.postgres_database}"
        )
    
    @property
    def channel_configs(self) -> list[dict]:
        """
        Parse channel configuration string into structured list.
        
        Returns:
            List of dicts with keys: id, name, source_bot
        """
        if not self.telegram_channels:
            return []
        
        configs = []
        for entry in self.telegram_channels.split(","):
            entry = entry.strip()
            if not entry:
                continue
            
            parts = entry.split(":")
            if len(parts) >= 2:
                try:
                    channel_id = int(parts[0])
                    name = parts[1]
                    source_bot = parts[2] if len(parts) > 2 else None
                    configs.append({
                        "id": channel_id,
                        "name": name,
                        "source_bot": source_bot,
                    })
                except ValueError:
                    logger.warning(f"Invalid channel config: {entry}")
        
        return configs


def load_phase1_config(require_telegram: bool = True) -> Phase1Config:
    """
    Load Phase 1 configuration from environment variables.
    
    Environment variables:
        POSTGRES_HOST: PostgreSQL host (default: localhost)
        POSTGRES_PORT: PostgreSQL port (default: 5432)
        POSTGRES_USER: PostgreSQL user (default: postgres)
        POSTGRES_PASSWORD: PostgreSQL password (required)
        POSTGRES_DATABASE: PostgreSQL database (default: wallet_tracker)
        
        TELEGRAM_API_ID: Telegram API ID (required for ingestion)
        TELEGRAM_API_HASH: Telegram API hash (required for ingestion)
        TELEGRAM_PHONE: Phone number for auth (optional)
        TELEGRAM_SESSION_NAME: Session file name (default: wallet_tracker_session)
        TELEGRAM_CHANNELS: Comma-separated channel config (see format above)
        
        LOG_LEVEL: Logging level (default: INFO)
    
    Args:
        require_telegram: If True, require Telegram credentials. Set False for
                         database-only operations like init-db, stats, etc.
    
    Returns:
        Phase1Config instance
    
    Raises:
        ValueError: If required variables are missing
    """
    # Check required Telegram variables only if needed
    if require_telegram:
        required = {
            "TELEGRAM_API_ID": os.getenv("TELEGRAM_API_ID"),
            "TELEGRAM_API_HASH": os.getenv("TELEGRAM_API_HASH"),
        }
        
        missing = [k for k, v in required.items() if not v]
        if missing:
            raise ValueError(f"Missing required environment variables: {', '.join(missing)}")
    
    # Parse Telegram API ID safely
    telegram_api_id_str = os.getenv("TELEGRAM_API_ID", "").strip()
    telegram_api_id = int(telegram_api_id_str) if telegram_api_id_str else 0
    
    return Phase1Config(
        postgres_host=os.getenv("POSTGRES_HOST", "localhost"),
        postgres_port=int(os.getenv("POSTGRES_PORT", "5432")),
        postgres_user=os.getenv("POSTGRES_USER", "postgres"),
        postgres_password=os.getenv("POSTGRES_PASSWORD", ""),
        postgres_database=os.getenv("POSTGRES_DATABASE", "wallet_tracker"),
        telegram_api_id=telegram_api_id,
        telegram_api_hash=os.getenv("TELEGRAM_API_HASH", ""),
        telegram_phone=os.getenv("TELEGRAM_PHONE"),
        telegram_session_name=os.getenv("TELEGRAM_SESSION_NAME", "wallet_tracker_session"),
        telegram_channels=os.getenv("TELEGRAM_CHANNELS", ""),
        log_level=os.getenv("LOG_LEVEL", "INFO"),
    )


def setup_logging(config: Phase1Config) -> None:
    """Configure logging based on Phase 1 config."""
    logging.basicConfig(
        level=getattr(logging, config.log_level.upper(), logging.INFO),
        format=config.log_format,
    )
    
    # Reduce noise from third-party libraries
    logging.getLogger("telethon").setLevel(logging.WARNING)
    logging.getLogger("asyncpg").setLevel(logging.WARNING)
