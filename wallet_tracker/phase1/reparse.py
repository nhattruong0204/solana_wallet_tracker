"""
Re-parse utility for Phase 1.

Allows re-processing raw messages through updated parsing logic.
This ensures raw data can be re-parsed at any time as per Phase 1 rules.
"""
from __future__ import annotations
import asyncio
import logging
from typing import Optional

from .database import Database
from .parser import MessageParser, get_parser_for_bot

logger = logging.getLogger(__name__)


async def reparse_messages(
    db: Database,
    source_bot: Optional[str] = None,
    batch_size: int = 100,
    reset_parsed: bool = False,
) -> dict:
    """
    Re-parse raw messages and update derived entities.
    
    This is idempotent - can be run multiple times safely.
    
    Args:
        db: Database instance
        source_bot: Filter by source bot (optional)
        batch_size: Number of messages to process per batch
        reset_parsed: If True, resets is_parsed flag first to reprocess all
    
    Returns:
        Statistics dict
    """
    stats = {
        "messages_processed": 0,
        "wallets_updated": 0,
        "tokens_updated": 0,
        "errors": 0,
    }
    
    # Optionally reset parsed flags to reprocess all
    if reset_parsed:
        async with db.acquire() as conn:
            if source_bot:
                await conn.execute(
                    "UPDATE raw_telegram_messages SET is_parsed = FALSE, parse_error = NULL WHERE source_bot = $1",
                    source_bot,
                )
            else:
                await conn.execute(
                    "UPDATE raw_telegram_messages SET is_parsed = FALSE, parse_error = NULL"
                )
        logger.info("Reset parsed flags for re-processing")
    
    # Process in batches
    while True:
        messages = await db.get_unparsed_messages(limit=batch_size, source_bot=source_bot)
        
        if not messages:
            break
        
        for msg in messages:
            try:
                # Get appropriate parser
                parser = get_parser_for_bot(msg.get("source_bot"))
                
                # Parse message
                result = parser.parse(msg["raw_text"])
                
                # Determine source string
                source = f"telegram:{msg.get('source_bot') or 'unknown'}"
                
                # Store tokens
                for token in result.tokens:
                    await db.upsert_token(
                        mint_address=token.mint_address,
                        source=source,
                        source_message_id=msg["id"],
                        symbol=token.symbol,
                        name=token.name,
                    )
                    stats["tokens_updated"] += 1
                
                # Store wallets
                for wallet in result.wallets:
                    await db.upsert_wallet(
                        address=wallet.address,
                        source=source,
                        source_message_id=msg["id"],
                        first_seen_token=wallet.token_mint,
                        first_seen_action=wallet.action.value if wallet.action else None,
                    )
                    stats["wallets_updated"] += 1
                    
                    # Create association
                    await db.insert_wallet_message_association(
                        wallet_address=wallet.address,
                        message_id=msg["id"],
                        action=wallet.action.value if wallet.action else None,
                        token_mint=wallet.token_mint,
                    )
                
                # Mark as parsed
                await db.mark_message_parsed(msg["id"])
                stats["messages_processed"] += 1
                
            except Exception as e:
                logger.error(f"Error parsing message {msg['id']}: {e}")
                await db.mark_message_parsed(msg["id"], error=str(e))
                stats["errors"] += 1
        
        logger.info(
            f"Processed batch: {stats['messages_processed']} messages, "
            f"{stats['wallets_updated']} wallets, {stats['tokens_updated']} tokens"
        )
    
    return stats


async def run_reparse(
    database_dsn: str,
    source_bot: Optional[str] = None,
    reset_parsed: bool = False,
) -> dict:
    """
    Convenience function to run reparse.
    
    Args:
        database_dsn: PostgreSQL connection string
        source_bot: Filter by source bot (optional)
        reset_parsed: If True, resets is_parsed flag first
    
    Returns:
        Statistics dict
    """
    db = Database(database_dsn)
    
    try:
        await db.connect()
        return await reparse_messages(db, source_bot=source_bot, reset_parsed=reset_parsed)
    finally:
        await db.disconnect()
