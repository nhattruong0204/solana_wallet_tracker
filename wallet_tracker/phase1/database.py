"""
Async database module using asyncpg and SQLAlchemy Core.

Provides:
- Connection pool management
- Schema initialization
- Idempotent insert operations
- Query helpers for Phase 1 entities
"""
from __future__ import annotations
import logging
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from typing import Optional, AsyncIterator
import json

import asyncpg
from sqlalchemy import text
from sqlalchemy.dialects.postgresql import insert

from .schema import (
    metadata,
    raw_telegram_messages,
    wallets,
    tokens,
    wallet_message_associations,
)

logger = logging.getLogger(__name__)


class Database:
    """
    Async PostgreSQL database interface.
    
    Uses asyncpg for high-performance async access.
    All operations are idempotent where possible.
    """
    
    def __init__(self, dsn: str, min_pool_size: int = 5, max_pool_size: int = 20):
        """
        Initialize database connection.
        
        Args:
            dsn: PostgreSQL connection string (e.g., postgresql://user:pass@host:port/dbname)
            min_pool_size: Minimum connections in pool
            max_pool_size: Maximum connections in pool
        """
        self.dsn = dsn
        self.min_pool_size = min_pool_size
        self.max_pool_size = max_pool_size
        self._pool: Optional[asyncpg.Pool] = None
    
    async def connect(self) -> None:
        """Establish connection pool."""
        if self._pool is not None:
            logger.warning("Database already connected")
            return
        
        logger.info("Connecting to PostgreSQL", extra={"dsn": self._mask_dsn(self.dsn)})
        self._pool = await asyncpg.create_pool(
            self.dsn,
            min_size=self.min_pool_size,
            max_size=self.max_pool_size,
        )
        logger.info("Database connection pool established")
    
    async def disconnect(self) -> None:
        """Close connection pool."""
        if self._pool is None:
            return
        
        logger.info("Closing database connection pool")
        await self._pool.close()
        self._pool = None
    
    @asynccontextmanager
    async def acquire(self) -> AsyncIterator[asyncpg.Connection]:
        """Acquire a connection from the pool."""
        if self._pool is None:
            raise RuntimeError("Database not connected. Call connect() first.")
        
        async with self._pool.acquire() as conn:
            yield conn
    
    async def init_schema(self) -> None:
        """
        Initialize database schema.
        
        Creates all Phase 1 tables if they don't exist.
        Safe to call multiple times (idempotent).
        """
        async with self.acquire() as conn:
            # Create tables using raw DDL (asyncpg doesn't use SQLAlchemy engine)
            await conn.execute("""
                CREATE TABLE IF NOT EXISTS raw_telegram_messages (
                    id BIGSERIAL PRIMARY KEY,
                    telegram_message_id BIGINT NOT NULL,
                    telegram_chat_id BIGINT NOT NULL,
                    raw_text TEXT NOT NULL,
                    raw_json TEXT,
                    sender_id BIGINT,
                    sender_username TEXT,
                    chat_title TEXT,
                    message_timestamp TIMESTAMPTZ NOT NULL,
                    source_bot TEXT,
                    is_parsed BOOLEAN NOT NULL DEFAULT FALSE,
                    parse_error TEXT,
                    ingested_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                    CONSTRAINT uq_telegram_msg UNIQUE (telegram_message_id, telegram_chat_id)
                )
            """)
            
            await conn.execute("""
                CREATE INDEX IF NOT EXISTS ix_raw_telegram_messages_chat_timestamp 
                ON raw_telegram_messages (telegram_chat_id, message_timestamp)
            """)
            await conn.execute("""
                CREATE INDEX IF NOT EXISTS ix_raw_telegram_messages_source_bot 
                ON raw_telegram_messages (source_bot)
            """)
            await conn.execute("""
                CREATE INDEX IF NOT EXISTS ix_raw_telegram_messages_is_parsed 
                ON raw_telegram_messages (is_parsed)
            """)
            
            await conn.execute("""
                CREATE TABLE IF NOT EXISTS wallets (
                    id BIGSERIAL PRIMARY KEY,
                    address TEXT NOT NULL UNIQUE,
                    label TEXT,
                    source TEXT,
                    source_message_id BIGINT,
                    first_seen_token TEXT,
                    first_seen_action TEXT,
                    is_active BOOLEAN NOT NULL DEFAULT TRUE,
                    is_ignored BOOLEAN NOT NULL DEFAULT FALSE,
                    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
                )
            """)
            
            await conn.execute("""
                CREATE INDEX IF NOT EXISTS ix_wallets_address ON wallets (address)
            """)
            await conn.execute("""
                CREATE INDEX IF NOT EXISTS ix_wallets_source ON wallets (source)
            """)
            await conn.execute("""
                CREATE INDEX IF NOT EXISTS ix_wallets_is_active ON wallets (is_active)
            """)
            
            await conn.execute("""
                CREATE TABLE IF NOT EXISTS tokens (
                    id BIGSERIAL PRIMARY KEY,
                    mint_address TEXT NOT NULL UNIQUE,
                    symbol TEXT,
                    name TEXT,
                    source TEXT,
                    source_message_id BIGINT,
                    is_active BOOLEAN NOT NULL DEFAULT TRUE,
                    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
                )
            """)
            
            await conn.execute("""
                CREATE INDEX IF NOT EXISTS ix_tokens_mint_address ON tokens (mint_address)
            """)
            
            await conn.execute("""
                CREATE TABLE IF NOT EXISTS wallet_message_associations (
                    id BIGSERIAL PRIMARY KEY,
                    wallet_address TEXT NOT NULL,
                    message_id BIGINT NOT NULL,
                    action TEXT,
                    token_mint TEXT,
                    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                    CONSTRAINT uq_wallet_message UNIQUE (wallet_address, message_id)
                )
            """)
            
            await conn.execute("""
                CREATE INDEX IF NOT EXISTS ix_wallet_message_wallet 
                ON wallet_message_associations (wallet_address)
            """)
            await conn.execute("""
                CREATE INDEX IF NOT EXISTS ix_wallet_message_message 
                ON wallet_message_associations (message_id)
            """)
            
            logger.info("Database schema initialized")
    
    # =========================================================================
    # RAW MESSAGE OPERATIONS
    # =========================================================================
    
    async def insert_raw_message(
        self,
        telegram_message_id: int,
        telegram_chat_id: int,
        raw_text: str,
        message_timestamp: datetime,
        raw_json: Optional[str] = None,
        sender_id: Optional[int] = None,
        sender_username: Optional[str] = None,
        chat_title: Optional[str] = None,
        source_bot: Optional[str] = None,
    ) -> Optional[int]:
        """
        Insert a raw Telegram message.
        
        Idempotent: ON CONFLICT DO NOTHING for duplicate messages.
        
        Returns:
            The inserted message ID, or None if duplicate
        """
        async with self.acquire() as conn:
            row = await conn.fetchrow(
                """
                INSERT INTO raw_telegram_messages (
                    telegram_message_id, telegram_chat_id, raw_text, raw_json,
                    sender_id, sender_username, chat_title, message_timestamp, source_bot
                ) VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9)
                ON CONFLICT (telegram_message_id, telegram_chat_id) DO NOTHING
                RETURNING id
                """,
                telegram_message_id,
                telegram_chat_id,
                raw_text,
                raw_json,
                sender_id,
                sender_username,
                chat_title,
                message_timestamp,
                source_bot,
            )
            
            if row:
                logger.debug(
                    "Inserted raw message",
                    extra={
                        "message_id": row["id"],
                        "telegram_message_id": telegram_message_id,
                        "chat_id": telegram_chat_id,
                    }
                )
                return row["id"]
            else:
                logger.debug(
                    "Duplicate message skipped",
                    extra={
                        "telegram_message_id": telegram_message_id,
                        "chat_id": telegram_chat_id,
                    }
                )
                return None
    
    async def get_unparsed_messages(
        self, 
        limit: int = 100,
        source_bot: Optional[str] = None,
    ) -> list[dict]:
        """
        Fetch raw messages that haven't been parsed yet.
        
        Args:
            limit: Maximum number of messages to return
            source_bot: Filter by source bot (optional)
        
        Returns:
            List of message dictionaries
        """
        async with self.acquire() as conn:
            if source_bot:
                rows = await conn.fetch(
                    """
                    SELECT * FROM raw_telegram_messages
                    WHERE is_parsed = FALSE AND source_bot = $1
                    ORDER BY message_timestamp ASC
                    LIMIT $2
                    """,
                    source_bot,
                    limit,
                )
            else:
                rows = await conn.fetch(
                    """
                    SELECT * FROM raw_telegram_messages
                    WHERE is_parsed = FALSE
                    ORDER BY message_timestamp ASC
                    LIMIT $1
                    """,
                    limit,
                )
            
            return [dict(row) for row in rows]
    
    async def mark_message_parsed(
        self,
        message_id: int,
        error: Optional[str] = None,
    ) -> None:
        """
        Mark a message as parsed (with optional error).
        
        Args:
            message_id: The raw_telegram_messages.id
            error: Parse error message (if any)
        """
        async with self.acquire() as conn:
            await conn.execute(
                """
                UPDATE raw_telegram_messages
                SET is_parsed = TRUE, parse_error = $2
                WHERE id = $1
                """,
                message_id,
                error,
            )
    
    async def get_raw_message_by_telegram_id(
        self,
        telegram_message_id: int,
        telegram_chat_id: int,
    ) -> Optional[dict]:
        """Get a raw message by its Telegram identifiers."""
        async with self.acquire() as conn:
            row = await conn.fetchrow(
                """
                SELECT * FROM raw_telegram_messages
                WHERE telegram_message_id = $1 AND telegram_chat_id = $2
                """,
                telegram_message_id,
                telegram_chat_id,
            )
            return dict(row) if row else None
    
    # =========================================================================
    # WALLET OPERATIONS
    # =========================================================================
    
    async def upsert_wallet(
        self,
        address: str,
        source: Optional[str] = None,
        source_message_id: Optional[int] = None,
        first_seen_token: Optional[str] = None,
        first_seen_action: Optional[str] = None,
        label: Optional[str] = None,
    ) -> int:
        """
        Insert or update a wallet.
        
        Idempotent: Updates only non-null fields on conflict.
        First-seen fields are NOT updated if already set.
        
        Returns:
            The wallet ID
        """
        async with self.acquire() as conn:
            row = await conn.fetchrow(
                """
                INSERT INTO wallets (
                    address, source, source_message_id, 
                    first_seen_token, first_seen_action, label
                ) VALUES ($1, $2, $3, $4, $5, $6)
                ON CONFLICT (address) DO UPDATE SET
                    updated_at = NOW(),
                    -- Only update label if new one is provided and current is NULL
                    label = COALESCE(wallets.label, EXCLUDED.label)
                RETURNING id
                """,
                address,
                source,
                source_message_id,
                first_seen_token,
                first_seen_action,
                label,
            )
            
            logger.debug(
                "Upserted wallet",
                extra={"wallet_address": address, "source": source}
            )
            return row["id"]
    
    async def get_wallet(self, address: str) -> Optional[dict]:
        """Get wallet by address."""
        async with self.acquire() as conn:
            row = await conn.fetchrow(
                "SELECT * FROM wallets WHERE address = $1",
                address,
            )
            return dict(row) if row else None
    
    async def get_wallets_by_source(
        self, 
        source: str, 
        active_only: bool = True,
        limit: int = 1000,
    ) -> list[dict]:
        """Get wallets discovered from a specific source."""
        async with self.acquire() as conn:
            if active_only:
                rows = await conn.fetch(
                    """
                    SELECT * FROM wallets
                    WHERE source = $1 AND is_active = TRUE AND is_ignored = FALSE
                    ORDER BY created_at DESC
                    LIMIT $2
                    """,
                    source,
                    limit,
                )
            else:
                rows = await conn.fetch(
                    """
                    SELECT * FROM wallets
                    WHERE source = $1
                    ORDER BY created_at DESC
                    LIMIT $2
                    """,
                    source,
                    limit,
                )
            return [dict(row) for row in rows]
    
    async def count_wallets(self, active_only: bool = True) -> int:
        """Count total wallets."""
        async with self.acquire() as conn:
            if active_only:
                row = await conn.fetchrow(
                    "SELECT COUNT(*) as cnt FROM wallets WHERE is_active = TRUE"
                )
            else:
                row = await conn.fetchrow("SELECT COUNT(*) as cnt FROM wallets")
            return row["cnt"]
    
    # =========================================================================
    # TOKEN OPERATIONS
    # =========================================================================
    
    async def upsert_token(
        self,
        mint_address: str,
        source: Optional[str] = None,
        source_message_id: Optional[int] = None,
        symbol: Optional[str] = None,
        name: Optional[str] = None,
    ) -> int:
        """
        Insert or update a token.
        
        Returns:
            The token ID
        """
        async with self.acquire() as conn:
            row = await conn.fetchrow(
                """
                INSERT INTO tokens (mint_address, source, source_message_id, symbol, name)
                VALUES ($1, $2, $3, $4, $5)
                ON CONFLICT (mint_address) DO UPDATE SET
                    updated_at = NOW(),
                    symbol = COALESCE(EXCLUDED.symbol, tokens.symbol),
                    name = COALESCE(EXCLUDED.name, tokens.name)
                RETURNING id
                """,
                mint_address,
                source,
                source_message_id,
                symbol,
                name,
            )
            
            logger.debug(
                "Upserted token",
                extra={"token_address": mint_address, "symbol": symbol}
            )
            return row["id"]
    
    async def get_token(self, mint_address: str) -> Optional[dict]:
        """Get token by mint address."""
        async with self.acquire() as conn:
            row = await conn.fetchrow(
                "SELECT * FROM tokens WHERE mint_address = $1",
                mint_address,
            )
            return dict(row) if row else None
    
    async def count_tokens(self) -> int:
        """Count total tokens."""
        async with self.acquire() as conn:
            row = await conn.fetchrow("SELECT COUNT(*) as cnt FROM tokens")
            return row["cnt"]
    
    # =========================================================================
    # WALLET-MESSAGE ASSOCIATION OPERATIONS
    # =========================================================================
    
    async def insert_wallet_message_association(
        self,
        wallet_address: str,
        message_id: int,
        action: Optional[str] = None,
        token_mint: Optional[str] = None,
    ) -> Optional[int]:
        """
        Associate a wallet with a message.
        
        Idempotent: ON CONFLICT DO NOTHING.
        """
        async with self.acquire() as conn:
            row = await conn.fetchrow(
                """
                INSERT INTO wallet_message_associations (
                    wallet_address, message_id, action, token_mint
                ) VALUES ($1, $2, $3, $4)
                ON CONFLICT (wallet_address, message_id) DO NOTHING
                RETURNING id
                """,
                wallet_address,
                message_id,
                action,
                token_mint,
            )
            return row["id"] if row else None
    
    # =========================================================================
    # STATISTICS
    # =========================================================================
    
    async def get_ingestion_stats(self) -> dict:
        """Get overall ingestion statistics."""
        async with self.acquire() as conn:
            stats = {}
            
            row = await conn.fetchrow(
                "SELECT COUNT(*) as total, SUM(CASE WHEN is_parsed THEN 1 ELSE 0 END) as parsed FROM raw_telegram_messages"
            )
            stats["total_messages"] = row["total"]
            stats["parsed_messages"] = row["parsed"] or 0
            
            row = await conn.fetchrow("SELECT COUNT(*) as cnt FROM wallets WHERE is_active = TRUE")
            stats["active_wallets"] = row["cnt"]
            
            row = await conn.fetchrow("SELECT COUNT(*) as cnt FROM tokens")
            stats["total_tokens"] = row["cnt"]
            
            # Messages by source
            rows = await conn.fetch(
                """
                SELECT source_bot, COUNT(*) as cnt 
                FROM raw_telegram_messages 
                WHERE source_bot IS NOT NULL
                GROUP BY source_bot
                """
            )
            stats["messages_by_source"] = {row["source_bot"]: row["cnt"] for row in rows}
            
            return stats
    
    # =========================================================================
    # HELPERS
    # =========================================================================
    
    @staticmethod
    def _mask_dsn(dsn: str) -> str:
        """Mask password in DSN for logging."""
        # Simple masking - replace password portion
        if "@" in dsn and ":" in dsn:
            parts = dsn.split("@")
            if len(parts) == 2:
                user_pass = parts[0].split(":")
                if len(user_pass) >= 2:
                    return f"{user_pass[0]}:****@{parts[1]}"
        return dsn
