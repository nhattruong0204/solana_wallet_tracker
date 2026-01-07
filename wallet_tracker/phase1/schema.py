"""
Database schema definitions using SQLAlchemy Core.

Phase 1 tables:
- raw_telegram_messages: Immutable storage of raw Telegram messages
- wallets: Discovered wallet addresses with source labels
- tokens: Discovered token mint addresses

All addresses are stored as TEXT (not bytes).
All timestamps are UTC.
"""
from __future__ import annotations
from datetime import datetime, timezone
from sqlalchemy import (
    MetaData,
    Table,
    Column,
    Integer,
    BigInteger,
    Text,
    Boolean,
    DateTime,
    Index,
    UniqueConstraint,
)

# Naming convention for constraints (helpful for migrations)
NAMING_CONVENTION = {
    "ix": "ix_%(column_0_label)s",
    "uq": "uq_%(table_name)s_%(column_0_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}

metadata = MetaData(naming_convention=NAMING_CONVENTION)


def utc_now() -> datetime:
    """Return current UTC timestamp."""
    return datetime.now(timezone.utc)


# =============================================================================
# RAW TELEGRAM MESSAGES
# Immutable storage - raw data is never modified or deleted
# =============================================================================
raw_telegram_messages = Table(
    "raw_telegram_messages",
    metadata,
    # Primary key
    Column("id", BigInteger, primary_key=True, autoincrement=True),
    
    # Telegram identifiers for deduplication
    Column("telegram_message_id", BigInteger, nullable=False),
    Column("telegram_chat_id", BigInteger, nullable=False),
    
    # Raw content - immutable
    Column("raw_text", Text, nullable=False),
    Column("raw_json", Text, nullable=True),  # Full message JSON if available
    
    # Metadata from Telegram
    Column("sender_id", BigInteger, nullable=True),
    Column("sender_username", Text, nullable=True),
    Column("chat_title", Text, nullable=True),
    Column("message_timestamp", DateTime(timezone=True), nullable=False),
    
    # Source identification
    Column("source_bot", Text, nullable=True),  # e.g., "graybot", "raybot"
    
    # Processing status (soft flags, not deletions)
    Column("is_parsed", Boolean, default=False, nullable=False),
    Column("parse_error", Text, nullable=True),
    
    # Audit timestamps
    Column("ingested_at", DateTime(timezone=True), default=utc_now, nullable=False),
    
    # Unique constraint on telegram message identifiers
    UniqueConstraint("telegram_message_id", "telegram_chat_id", name="uq_telegram_msg"),
)

# Index for efficient queries
Index("ix_raw_telegram_messages_chat_timestamp", 
      raw_telegram_messages.c.telegram_chat_id,
      raw_telegram_messages.c.message_timestamp)
Index("ix_raw_telegram_messages_source_bot", 
      raw_telegram_messages.c.source_bot)
Index("ix_raw_telegram_messages_is_parsed", 
      raw_telegram_messages.c.is_parsed)


# =============================================================================
# WALLETS
# Discovered wallet addresses with source tracking
# =============================================================================
wallets = Table(
    "wallets",
    metadata,
    Column("id", BigInteger, primary_key=True, autoincrement=True),
    
    # Wallet address - base58 Solana address stored as TEXT
    Column("address", Text, nullable=False, unique=True),
    
    # User-assigned label (optional)
    Column("label", Text, nullable=True),
    
    # Source tracking - where was this wallet first discovered?
    Column("source", Text, nullable=True),  # e.g., "telegram:graybot", "telegram:raybot"
    Column("source_message_id", BigInteger, nullable=True),  # FK to raw_telegram_messages.id
    
    # First seen context
    Column("first_seen_token", Text, nullable=True),  # Token mint address when first seen
    Column("first_seen_action", Text, nullable=True),  # e.g., "buy", "sell"
    
    # Soft flags for lifecycle management (no deletions)
    Column("is_active", Boolean, default=True, nullable=False),
    Column("is_ignored", Boolean, default=False, nullable=False),
    
    # Audit timestamps
    Column("created_at", DateTime(timezone=True), default=utc_now, nullable=False),
    Column("updated_at", DateTime(timezone=True), default=utc_now, onupdate=utc_now, nullable=False),
)

Index("ix_wallets_address", wallets.c.address)
Index("ix_wallets_source", wallets.c.source)
Index("ix_wallets_is_active", wallets.c.is_active)


# =============================================================================
# TOKENS
# Discovered token mint addresses
# =============================================================================
tokens = Table(
    "tokens",
    metadata,
    Column("id", BigInteger, primary_key=True, autoincrement=True),
    
    # Token mint address - base58 Solana address stored as TEXT
    Column("mint_address", Text, nullable=False, unique=True),
    
    # Basic metadata (populated from messages or later enrichment)
    Column("symbol", Text, nullable=True),
    Column("name", Text, nullable=True),
    
    # Source tracking
    Column("source", Text, nullable=True),
    Column("source_message_id", BigInteger, nullable=True),
    
    # Soft flags
    Column("is_active", Boolean, default=True, nullable=False),
    
    # Audit timestamps
    Column("created_at", DateTime(timezone=True), default=utc_now, nullable=False),
    Column("updated_at", DateTime(timezone=True), default=utc_now, onupdate=utc_now, nullable=False),
)

Index("ix_tokens_mint_address", tokens.c.mint_address)


# =============================================================================
# WALLET-MESSAGE ASSOCIATIONS
# Track which wallets were mentioned in which messages
# =============================================================================
wallet_message_associations = Table(
    "wallet_message_associations",
    metadata,
    Column("id", BigInteger, primary_key=True, autoincrement=True),
    
    Column("wallet_address", Text, nullable=False),
    Column("message_id", BigInteger, nullable=False),  # FK to raw_telegram_messages.id
    
    # Context from the message
    Column("action", Text, nullable=True),  # "buy", "sell", "transfer", etc.
    Column("token_mint", Text, nullable=True),
    
    # Audit
    Column("created_at", DateTime(timezone=True), default=utc_now, nullable=False),
    
    UniqueConstraint("wallet_address", "message_id", name="uq_wallet_message"),
)

Index("ix_wallet_message_wallet", wallet_message_associations.c.wallet_address)
Index("ix_wallet_message_message", wallet_message_associations.c.message_id)


# Export all tables for easy access
ALL_TABLES = [
    raw_telegram_messages,
    wallets,
    tokens,
    wallet_message_associations,
]
