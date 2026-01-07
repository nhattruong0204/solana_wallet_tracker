"""
Telegram ingestion module using Telethon.

Listens to configured Telegram channels/groups and ingests messages
into the raw_telegram_messages table.

Features:
- Real-time message listening
- Historical message fetching
- Multiple channel support
- Automatic reconnection
- Rate limiting compliance
"""
from __future__ import annotations
import asyncio
import logging
import json
from datetime import datetime, timezone
from typing import Optional, Callable, Awaitable
from dataclasses import dataclass

from telethon import TelegramClient, events
from telethon.tl.types import Message, Channel, Chat, User
from telethon.errors import FloodWaitError, AuthKeyError

from .database import Database
from .parser import MessageParser, ParseResult, get_parser_for_bot

logger = logging.getLogger(__name__)


@dataclass
class ChannelConfig:
    """Configuration for a monitored Telegram channel."""
    id: int  # Telegram channel/chat ID
    name: str  # Human-readable name
    source_bot: Optional[str] = None  # e.g., "graybot", "raybot"
    enabled: bool = True


@dataclass
class IngestionStats:
    """Statistics for ingestion session."""
    messages_received: int = 0
    messages_stored: int = 0
    messages_duplicate: int = 0
    wallets_discovered: int = 0
    tokens_discovered: int = 0
    errors: int = 0
    start_time: Optional[datetime] = None
    
    @property
    def duration_seconds(self) -> float:
        """Duration since start."""
        if self.start_time is None:
            return 0.0
        return (datetime.now(timezone.utc) - self.start_time).total_seconds()


class TelegramIngestion:
    """
    Telegram message ingestion using Telethon.
    
    Connects to Telegram as a user client (not bot) to listen
    to channels and groups.
    """
    
    def __init__(
        self,
        api_id: int,
        api_hash: str,
        session_name: str,
        db: Database,
        channels: list[ChannelConfig],
        phone: Optional[str] = None,
    ):
        """
        Initialize Telegram ingestion.
        
        Args:
            api_id: Telegram API ID (from my.telegram.org)
            api_hash: Telegram API hash
            session_name: Name for the session file
            db: Database instance for storing messages
            channels: List of channels to monitor
            phone: Phone number for authentication (optional, prompted if needed)
        """
        self.api_id = api_id
        self.api_hash = api_hash
        self.session_name = session_name
        self.db = db
        self.channels = {c.id: c for c in channels}
        self.phone = phone
        
        self._client: Optional[TelegramClient] = None
        self._parser = MessageParser()
        self._stats = IngestionStats()
        self._running = False
        
        # Callbacks for external handling
        self._on_message_callbacks: list[Callable[[Message, ParseResult], Awaitable[None]]] = []
    
    @property
    def stats(self) -> IngestionStats:
        """Get current ingestion statistics."""
        return self._stats
    
    def add_message_callback(
        self, 
        callback: Callable[[Message, ParseResult], Awaitable[None]]
    ) -> None:
        """Add a callback to be called for each message."""
        self._on_message_callbacks.append(callback)
    
    async def connect(self) -> None:
        """Connect to Telegram."""
        if self._client is not None:
            logger.warning("Already connected to Telegram")
            return
        
        logger.info("Connecting to Telegram")
        self._client = TelegramClient(
            self.session_name,
            self.api_id,
            self.api_hash,
        )
        
        await self._client.start(phone=self.phone)
        
        me = await self._client.get_me()
        logger.info(
            "Connected to Telegram",
            extra={"user_id": me.id, "username": me.username}
        )
    
    async def disconnect(self) -> None:
        """Disconnect from Telegram."""
        self._running = False
        if self._client is not None:
            await self._client.disconnect()
            self._client = None
            logger.info("Disconnected from Telegram")
    
    async def _handle_message(self, event: events.NewMessage.Event) -> None:
        """Handle an incoming message."""
        message: Message = event.message
        
        try:
            # Get chat info
            chat_id = event.chat_id
            channel_config = self.channels.get(chat_id)
            
            # Skip if not a monitored channel
            if channel_config is None or not channel_config.enabled:
                return
            
            self._stats.messages_received += 1
            
            # Extract message data
            raw_text = message.text or message.message or ""
            if not raw_text.strip():
                return  # Skip empty messages
            
            # Serialize message to JSON for raw storage
            raw_json = self._message_to_json(message)
            
            # Get sender info
            sender_id = None
            sender_username = None
            if message.sender:
                sender_id = message.sender_id
                if isinstance(message.sender, User):
                    sender_username = message.sender.username
            
            # Get chat title
            chat_title = channel_config.name
            if event.chat:
                if hasattr(event.chat, 'title'):
                    chat_title = event.chat.title
            
            # Ensure timestamp is UTC
            msg_timestamp = message.date
            if msg_timestamp.tzinfo is None:
                msg_timestamp = msg_timestamp.replace(tzinfo=timezone.utc)
            
            # Store raw message first (immutable)
            message_id = await self.db.insert_raw_message(
                telegram_message_id=message.id,
                telegram_chat_id=chat_id,
                raw_text=raw_text,
                raw_json=raw_json,
                sender_id=sender_id,
                sender_username=sender_username,
                chat_title=chat_title,
                message_timestamp=msg_timestamp,
                source_bot=channel_config.source_bot,
            )
            
            if message_id is None:
                self._stats.messages_duplicate += 1
                return
            
            self._stats.messages_stored += 1
            
            # Parse message (extract wallets/tokens)
            parser = get_parser_for_bot(channel_config.source_bot)
            parse_result = parser.parse(raw_text)
            
            # Store extracted entities
            await self._store_parsed_entities(message_id, parse_result, channel_config)
            
            # Mark message as parsed
            await self.db.mark_message_parsed(message_id)
            
            # Call external callbacks
            for callback in self._on_message_callbacks:
                try:
                    await callback(message, parse_result)
                except Exception as e:
                    logger.error(f"Callback error: {e}", exc_info=True)
            
            logger.debug(
                "Processed message",
                extra={
                    "message_id": message_id,
                    "chat_id": chat_id,
                    "wallets": len(parse_result.wallets),
                    "tokens": len(parse_result.tokens),
                }
            )
            
        except Exception as e:
            self._stats.errors += 1
            logger.error(
                f"Error processing message: {e}",
                extra={"chat_id": event.chat_id, "message_id": message.id},
                exc_info=True,
            )
    
    async def _store_parsed_entities(
        self,
        message_id: int,
        parse_result: ParseResult,
        channel_config: ChannelConfig,
    ) -> None:
        """Store parsed wallets and tokens from a message."""
        source = f"telegram:{channel_config.source_bot or 'unknown'}"
        
        # Store tokens first (wallets may reference them)
        for token in parse_result.tokens:
            await self.db.upsert_token(
                mint_address=token.mint_address,
                source=source,
                source_message_id=message_id,
                symbol=token.symbol,
                name=token.name,
            )
            self._stats.tokens_discovered += 1
        
        # Store wallets
        for wallet in parse_result.wallets:
            await self.db.upsert_wallet(
                address=wallet.address,
                source=source,
                source_message_id=message_id,
                first_seen_token=wallet.token_mint,
                first_seen_action=wallet.action.value if wallet.action else None,
            )
            self._stats.wallets_discovered += 1
            
            # Create wallet-message association
            await self.db.insert_wallet_message_association(
                wallet_address=wallet.address,
                message_id=message_id,
                action=wallet.action.value if wallet.action else None,
                token_mint=wallet.token_mint,
            )
    
    def _message_to_json(self, message: Message) -> str:
        """Serialize Telegram message to JSON."""
        # Basic serialization of important fields
        data = {
            "id": message.id,
            "date": message.date.isoformat() if message.date else None,
            "text": message.text or message.message,
            "sender_id": message.sender_id,
            "chat_id": message.chat_id,
            "reply_to_msg_id": message.reply_to_msg_id,
            "forward_from_id": getattr(message.forward, 'from_id', None) if message.forward else None,
        }
        return json.dumps(data)
    
    async def start_listening(self) -> None:
        """
        Start listening for new messages.
        
        Runs until stop_listening() is called.
        """
        if self._client is None:
            raise RuntimeError("Not connected. Call connect() first.")
        
        self._running = True
        self._stats = IngestionStats(start_time=datetime.now(timezone.utc))
        
        # Get channel IDs to monitor
        channel_ids = [c.id for c in self.channels.values() if c.enabled]
        
        logger.info(
            "Starting message listener",
            extra={"channels": channel_ids}
        )
        
        # Register event handler
        @self._client.on(events.NewMessage(chats=channel_ids))
        async def handler(event):
            await self._handle_message(event)
        
        # Run until stopped
        try:
            while self._running:
                await asyncio.sleep(1)
        except asyncio.CancelledError:
            logger.info("Listener cancelled")
        finally:
            logger.info(
                "Listener stopped",
                extra={
                    "messages_received": self._stats.messages_received,
                    "messages_stored": self._stats.messages_stored,
                    "wallets_discovered": self._stats.wallets_discovered,
                    "duration_seconds": self._stats.duration_seconds,
                }
            )
    
    def stop_listening(self) -> None:
        """Stop the message listener."""
        self._running = False
    
    async def fetch_history(
        self,
        channel_id: int,
        limit: int = 100,
        offset_date: Optional[datetime] = None,
    ) -> int:
        """
        Fetch historical messages from a channel.
        
        Args:
            channel_id: Telegram channel ID
            limit: Maximum messages to fetch
            offset_date: Fetch messages before this date
        
        Returns:
            Number of new messages stored
        """
        if self._client is None:
            raise RuntimeError("Not connected. Call connect() first.")
        
        channel_config = self.channels.get(channel_id)
        if channel_config is None:
            raise ValueError(f"Channel {channel_id} not configured")
        
        logger.info(
            "Fetching history",
            extra={"channel_id": channel_id, "limit": limit}
        )
        
        stored_count = 0
        
        try:
            async for message in self._client.iter_messages(
                channel_id,
                limit=limit,
                offset_date=offset_date,
            ):
                if not isinstance(message, Message):
                    continue
                
                raw_text = message.text or message.message or ""
                if not raw_text.strip():
                    continue
                
                # Get message timestamp
                msg_timestamp = message.date
                if msg_timestamp.tzinfo is None:
                    msg_timestamp = msg_timestamp.replace(tzinfo=timezone.utc)
                
                # Store raw message
                message_id = await self.db.insert_raw_message(
                    telegram_message_id=message.id,
                    telegram_chat_id=channel_id,
                    raw_text=raw_text,
                    raw_json=self._message_to_json(message),
                    sender_id=message.sender_id,
                    sender_username=getattr(message.sender, 'username', None) if message.sender else None,
                    chat_title=channel_config.name,
                    message_timestamp=msg_timestamp,
                    source_bot=channel_config.source_bot,
                )
                
                if message_id is not None:
                    stored_count += 1
                    
                    # Parse and store entities
                    parser = get_parser_for_bot(channel_config.source_bot)
                    parse_result = parser.parse(raw_text)
                    await self._store_parsed_entities(message_id, parse_result, channel_config)
                    await self.db.mark_message_parsed(message_id)
            
            logger.info(
                "History fetch complete",
                extra={"channel_id": channel_id, "stored": stored_count}
            )
            
        except FloodWaitError as e:
            logger.warning(f"Rate limited, need to wait {e.seconds} seconds")
            raise
        
        return stored_count
    
    async def run(self) -> None:
        """
        Main entry point: connect and start listening.
        
        Handles reconnection on errors.
        """
        retry_delay = 5.0
        max_retry_delay = 300.0
        
        while True:
            try:
                await self.connect()
                await self.start_listening()
                break  # Normal exit
            
            except AuthKeyError:
                logger.error("Authentication failed. Please re-authenticate.")
                raise
            
            except FloodWaitError as e:
                wait_time = e.seconds + 1
                logger.warning(f"Flood wait, sleeping {wait_time}s")
                await asyncio.sleep(wait_time)
            
            except Exception as e:
                logger.error(f"Connection error: {e}", exc_info=True)
                logger.info(f"Reconnecting in {retry_delay}s")
                await asyncio.sleep(retry_delay)
                retry_delay = min(retry_delay * 2, max_retry_delay)
            
            finally:
                await self.disconnect()


async def run_ingestion(
    api_id: int,
    api_hash: str,
    session_name: str,
    database_dsn: str,
    channels: list[ChannelConfig],
    phone: Optional[str] = None,
) -> None:
    """
    Convenience function to run ingestion.
    
    Sets up database, connects to Telegram, and starts listening.
    """
    db = Database(database_dsn)
    
    try:
        await db.connect()
        await db.init_schema()
        
        ingestion = TelegramIngestion(
            api_id=api_id,
            api_hash=api_hash,
            session_name=session_name,
            db=db,
            channels=channels,
            phone=phone,
        )
        
        await ingestion.run()
        
    finally:
        await db.disconnect()
