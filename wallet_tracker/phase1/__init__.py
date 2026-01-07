"""
Phase 1: Telegram Bot Parsing (FOUNDATION)

This module handles the foundational data ingestion from Telegram tracking bots
(Graybot, Raybot). It stores raw messages before any parsing, ensuring data
can be re-processed at any time.

Components:
- database: PostgreSQL connection and schema (SQLAlchemy Core + asyncpg)
- parser: Message parsing for wallet/token extraction
- ingestion: Telethon-based Telegram listener
- config: Phase 1 configuration
- cli: Command-line interface

Usage:
    # CLI
    wallet-tracker phase1 init-db
    wallet-tracker phase1 ingest --history
    wallet-tracker phase1 stats
    
    # Programmatic
    from wallet_tracker.phase1 import Database, TelegramIngestion, parse_message
"""

from .database import Database
from .parser import (
    MessageParser,
    ParseResult,
    ExtractedWallet,
    ExtractedToken,
    Action,
    parse_message,
    get_parser_for_bot,
)
from .ingestion import TelegramIngestion, ChannelConfig, IngestionStats, run_ingestion
from .config import Phase1Config, load_phase1_config, setup_logging

__all__ = [
    # Database
    "Database",
    # Parser
    "MessageParser",
    "ParseResult",
    "ExtractedWallet",
    "ExtractedToken",
    "Action",
    "parse_message",
    "get_parser_for_bot",
    # Ingestion
    "TelegramIngestion",
    "ChannelConfig",
    "IngestionStats",
    "run_ingestion",
    # Config
    "Phase1Config",
    "load_phase1_config",
    "setup_logging",
]

