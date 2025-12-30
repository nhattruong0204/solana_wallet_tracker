"""
Telegram bot integration with interactive commands.

Features:
- Async message sending
- Interactive inline keyboards
- Command handlers
- Rich message formatting
- Rate limiting
"""
from __future__ import annotations
import asyncio
import logging
from dataclasses import dataclass
from datetime import datetime
from typing import Optional, Callable, Any
from enum import Enum
import json
import html

import httpx

logger = logging.getLogger(__name__)


class ParseMode(str, Enum):
    HTML = "HTML"
    MARKDOWN = "MarkdownV2"
    PLAIN = None


@dataclass
class InlineButton:
    """Inline keyboard button."""
    text: str
    callback_data: Optional[str] = None
    url: Optional[str] = None


@dataclass
class TelegramMessage:
    """Represents a Telegram message."""
    message_id: int
    chat_id: int
    text: str
    date: datetime
    from_user: Optional[dict] = None


class TelegramClient:
    """
    Async Telegram bot client with rich features.
    """
    
    def __init__(
        self,
        bot_token: str,
        default_chat_id: Optional[str] = None,
        timeout_s: float = 30.0,
        rate_limit_per_second: float = 30.0,
    ):
        self.bot_token = bot_token
        self.default_chat_id = default_chat_id
        self.base_url = f"https://api.telegram.org/bot{bot_token}"
        
        self._client = httpx.AsyncClient(timeout=timeout_s)
        self._rate_limiter = asyncio.Semaphore(int(rate_limit_per_second))
        self._command_handlers: dict[str, Callable] = {}
        self._callback_handlers: dict[str, Callable] = {}
        self._polling = False
        self._last_update_id = 0
    
    async def close(self) -> None:
        """Close the HTTP client."""
        self._polling = False
        await self._client.aclose()
    
    async def _request(
        self,
        method: str,
        data: Optional[dict] = None,
    ) -> dict:
        """Make an API request."""
        async with self._rate_limiter:
            try:
                if data:
                    r = await self._client.post(
                        f"{self.base_url}/{method}",
                        json=data
                    )
                else:
                    r = await self._client.get(f"{self.base_url}/{method}")
                
                r.raise_for_status()
                result = r.json()
                
                if not result.get("ok"):
                    logger.error(f"Telegram API error: {result}")
                    raise RuntimeError(f"Telegram API error: {result.get('description')}")
                
                return result.get("result", {})
                
            except httpx.HTTPStatusError as e:
                logger.error(f"Telegram HTTP error: {e}")
                raise
            except Exception as e:
                logger.error(f"Telegram request failed: {e}")
                raise
    
    # ========== Message Sending ==========
    
    async def send_message(
        self,
        text: str,
        chat_id: Optional[str] = None,
        parse_mode: ParseMode = ParseMode.HTML,
        disable_preview: bool = True,
        reply_to_message_id: Optional[int] = None,
        keyboard: Optional[list[list[InlineButton]]] = None,
    ) -> TelegramMessage:
        """Send a text message."""
        chat_id = chat_id or self.default_chat_id
        if not chat_id:
            raise ValueError("No chat_id provided")
        
        data = {
            "chat_id": chat_id,
            "text": text,
            "disable_web_page_preview": disable_preview,
        }
        
        if parse_mode and parse_mode != ParseMode.PLAIN:
            data["parse_mode"] = parse_mode.value
        
        if reply_to_message_id:
            data["reply_to_message_id"] = reply_to_message_id
        
        if keyboard:
            data["reply_markup"] = {
                "inline_keyboard": [
                    [
                        {"text": btn.text, "callback_data": btn.callback_data}
                        if btn.callback_data else {"text": btn.text, "url": btn.url}
                        for btn in row
                    ]
                    for row in keyboard
                ]
            }
        
        result = await self._request("sendMessage", data)
        
        return TelegramMessage(
            message_id=result.get("message_id", 0),
            chat_id=int(chat_id),
            text=text,
            date=datetime.fromtimestamp(result.get("date", 0)),
        )
    
    async def edit_message(
        self,
        message_id: int,
        text: str,
        chat_id: Optional[str] = None,
        parse_mode: ParseMode = ParseMode.HTML,
        keyboard: Optional[list[list[InlineButton]]] = None,
    ) -> None:
        """Edit an existing message."""
        chat_id = chat_id or self.default_chat_id
        
        data = {
            "chat_id": chat_id,
            "message_id": message_id,
            "text": text,
        }
        
        if parse_mode and parse_mode != ParseMode.PLAIN:
            data["parse_mode"] = parse_mode.value
        
        if keyboard:
            data["reply_markup"] = {
                "inline_keyboard": [
                    [
                        {"text": btn.text, "callback_data": btn.callback_data}
                        if btn.callback_data else {"text": btn.text, "url": btn.url}
                        for btn in row
                    ]
                    for row in keyboard
                ]
            }
        
        await self._request("editMessageText", data)
    
    async def delete_message(
        self,
        message_id: int,
        chat_id: Optional[str] = None,
    ) -> bool:
        """Delete a message."""
        chat_id = chat_id or self.default_chat_id
        
        try:
            await self._request("deleteMessage", {
                "chat_id": chat_id,
                "message_id": message_id,
            })
            return True
        except Exception:
            return False
    
    async def answer_callback(
        self,
        callback_query_id: str,
        text: Optional[str] = None,
        show_alert: bool = False,
    ) -> None:
        """Answer a callback query."""
        data = {"callback_query_id": callback_query_id}
        if text:
            data["text"] = text
            data["show_alert"] = show_alert
        
        await self._request("answerCallbackQuery", data)
    
    # ========== Rich Message Formatting ==========
    
    @staticmethod
    def escape_html(text: str) -> str:
        """Escape HTML special characters."""
        return html.escape(str(text))
    
    @staticmethod
    def format_swap_alert(
        side: str,
        token_symbol: str,
        wallet: str,
        base_amount: float,
        quote_amount: float,
        quote_symbol: str,
        price_usd: Optional[float] = None,
        dex: str = "unknown",
        tx_signature: Optional[str] = None,
        dexscreener_url: Optional[str] = None,
    ) -> str:
        """Format a swap alert message."""
        emoji = "🟢" if side == "BUY" else "🔴"
        action = "BOUGHT" if side == "BUY" else "SOLD"
        
        # Shorten wallet address
        short_wallet = f"{wallet[:6]}...{wallet[-4:]}"
        
        lines = [
            f"{emoji} <b>{action} {token_symbol}</b>",
            "",
            f"💰 Amount: <code>{base_amount:,.4f}</code> {token_symbol}",
            f"💵 Value: <code>{quote_amount:,.4f}</code> {quote_symbol}",
        ]
        
        if price_usd:
            total_usd = base_amount * price_usd
            lines.append(f"💲 USD: <code>${total_usd:,.2f}</code>")
        
        lines.extend([
            "",
            f"👤 Wallet: <code>{short_wallet}</code>",
            f"🏦 DEX: {dex.upper()}",
        ])
        
        # Add links
        links = []
        if tx_signature:
            links.append(f'<a href="https://solscan.io/tx/{tx_signature}">Solscan</a>')
        if dexscreener_url:
            links.append(f'<a href="{dexscreener_url}">DexScreener</a>')
        
        if links:
            lines.append("")
            lines.append(" | ".join(links))
        
        return "\n".join(lines)
    
    @staticmethod
    def format_wallet_summary(
        wallet: str,
        token_symbol: str,
        holdings: float,
        avg_buy_price: float,
        current_price: float,
        realized_pnl: float,
        unrealized_pnl: float,
        total_pnl: float,
        quote_symbol: str = "SOL",
    ) -> str:
        """Format wallet PnL summary."""
        short_wallet = f"{wallet[:6]}...{wallet[-4:]}"
        pnl_emoji = "📈" if total_pnl >= 0 else "📉"
        roi = ((current_price / avg_buy_price) - 1) * 100 if avg_buy_price > 0 else 0
        
        lines = [
            f"📊 <b>Wallet Summary</b>",
            "",
            f"👤 <code>{short_wallet}</code>",
            f"🪙 Token: {token_symbol}",
            "",
            f"💼 Holdings: <code>{holdings:,.4f}</code>",
            f"📥 Avg Buy: <code>{avg_buy_price:,.6f}</code> {quote_symbol}",
            f"📈 Current: <code>{current_price:,.6f}</code> {quote_symbol}",
            "",
            f"{pnl_emoji} <b>PnL ({quote_symbol})</b>",
            f"   Realized: <code>{realized_pnl:+,.4f}</code>",
            f"   Unrealized: <code>{unrealized_pnl:+,.4f}</code>",
            f"   <b>Total: <code>{total_pnl:+,.4f}</code></b>",
            f"   ROI: <code>{roi:+,.2f}%</code>",
        ]
        
        return "\n".join(lines)
    
    @staticmethod
    def format_token_info(
        symbol: str,
        name: str,
        mint: str,
        price_usd: float,
        price_sol: float,
        liquidity_usd: float,
        volume_24h: float,
        price_change_24h: float,
        market_cap: float,
        dex: str,
        pair_age_hours: Optional[float] = None,
    ) -> str:
        """Format token information."""
        trend = "📈" if price_change_24h >= 0 else "📉"
        short_mint = f"{mint[:6]}...{mint[-4:]}"
        
        lines = [
            f"🪙 <b>{symbol}</b> ({name})",
            "",
            f"📍 Mint: <code>{short_mint}</code>",
            f"🏦 DEX: {dex.upper()}",
        ]
        
        if pair_age_hours is not None:
            if pair_age_hours < 1:
                age_str = f"{int(pair_age_hours * 60)} mins"
            elif pair_age_hours < 24:
                age_str = f"{pair_age_hours:.1f} hours"
            else:
                age_str = f"{pair_age_hours / 24:.1f} days"
            lines.append(f"⏰ Age: {age_str}")
        
        lines.extend([
            "",
            f"💵 Price: <code>${price_usd:,.8f}</code>",
            f"🌊 Price (SOL): <code>{price_sol:,.8f}</code>",
            f"{trend} 24h Change: <code>{price_change_24h:+.2f}%</code>",
            "",
            f"💧 Liquidity: <code>${liquidity_usd:,.0f}</code>",
            f"📊 Volume 24h: <code>${volume_24h:,.0f}</code>",
            f"🏛️ Market Cap: <code>${market_cap:,.0f}</code>",
        ])
        
        return "\n".join(lines)
    
    @staticmethod
    def format_leaderboard(
        title: str,
        entries: list[tuple[str, float, float]],  # (wallet, pnl, holdings)
        quote_symbol: str = "SOL",
    ) -> str:
        """Format a PnL leaderboard."""
        lines = [f"🏆 <b>{title}</b>", ""]
        
        medals = ["🥇", "🥈", "🥉"]
        
        for i, (wallet, pnl, holdings) in enumerate(entries[:10], 1):
            medal = medals[i-1] if i <= 3 else f"{i}."
            short_wallet = f"{wallet[:6]}...{wallet[-4:]}"
            pnl_str = f"{pnl:+,.4f}" if pnl != 0 else "0.0000"
            
            lines.append(
                f"{medal} <code>{short_wallet}</code>  "
                f"<b>{pnl_str}</b> {quote_symbol}"
            )
        
        return "\n".join(lines)
    
    # ========== Command Handling ==========
    
    def command(self, name: str):
        """Decorator to register a command handler."""
        def decorator(func: Callable):
            self._command_handlers[name] = func
            return func
        return decorator
    
    def callback(self, prefix: str):
        """Decorator to register a callback handler."""
        def decorator(func: Callable):
            self._callback_handlers[prefix] = func
            return func
        return decorator
    
    async def start_polling(self) -> None:
        """Start polling for updates."""
        self._polling = True
        logger.info("Started Telegram polling")
        
        while self._polling:
            try:
                updates = await self._get_updates()
                
                for update in updates:
                    await self._handle_update(update)
                
            except Exception as e:
                logger.error(f"Polling error: {e}")
                await asyncio.sleep(5)
    
    def stop_polling(self) -> None:
        """Stop polling for updates."""
        self._polling = False
    
    async def _get_updates(self, timeout: int = 30) -> list[dict]:
        """Get updates from Telegram."""
        try:
            result = await self._request("getUpdates", {
                "offset": self._last_update_id + 1,
                "timeout": timeout,
            })
            
            if result:
                self._last_update_id = result[-1].get("update_id", self._last_update_id)
            
            return result or []
        except Exception as e:
            logger.error(f"Failed to get updates: {e}")
            return []
    
    async def _handle_update(self, update: dict) -> None:
        """Handle an incoming update."""
        # Handle messages
        message = update.get("message")
        if message:
            text = message.get("text", "")
            
            # Check for commands
            if text.startswith("/"):
                parts = text[1:].split(maxsplit=1)
                command = parts[0].split("@")[0]  # Handle /command@botname
                args = parts[1] if len(parts) > 1 else ""
                
                handler = self._command_handlers.get(command)
                if handler:
                    try:
                        await handler(message, args)
                    except Exception as e:
                        logger.error(f"Command handler error: {e}")
        
        # Handle callback queries
        callback = update.get("callback_query")
        if callback:
            data = callback.get("data", "")
            
            # Find matching handler by prefix
            for prefix, handler in self._callback_handlers.items():
                if data.startswith(prefix):
                    try:
                        await handler(callback, data)
                    except Exception as e:
                        logger.error(f"Callback handler error: {e}")
                    break
    
    # ========== Utility ==========
    
    async def get_me(self) -> dict:
        """Get bot information."""
        return await self._request("getMe")
    
    async def set_commands(self, commands: list[tuple[str, str]]) -> None:
        """Set bot commands for menu."""
        await self._request("setMyCommands", {
            "commands": [
                {"command": cmd, "description": desc}
                for cmd, desc in commands
            ]
        })


class AlertManager:
    """
    Manages and batches alerts for efficient Telegram delivery.
    """
    
    def __init__(
        self,
        client: TelegramClient,
        batch_interval: float = 2.0,
        max_batch_size: int = 5,
    ):
        self.client = client
        self.batch_interval = batch_interval
        self.max_batch_size = max_batch_size
        self._queue: asyncio.Queue = asyncio.Queue()
        self._running = False
    
    async def add_alert(self, message: str, priority: int = 0) -> None:
        """Add an alert to the queue."""
        await self._queue.put((priority, message))
    
    async def start(self) -> None:
        """Start the alert processing loop."""
        self._running = True
        
        while self._running:
            try:
                batch = []
                
                # Collect alerts
                while len(batch) < self.max_batch_size:
                    try:
                        priority, message = await asyncio.wait_for(
                            self._queue.get(),
                            timeout=self.batch_interval if not batch else 0.1
                        )
                        batch.append((priority, message))
                    except asyncio.TimeoutError:
                        break
                
                if batch:
                    # Sort by priority and send
                    batch.sort(key=lambda x: -x[0])
                    
                    for _, message in batch:
                        try:
                            await self.client.send_message(message)
                            await asyncio.sleep(0.1)  # Rate limit
                        except Exception as e:
                            logger.error(f"Failed to send alert: {e}")
                
            except Exception as e:
                logger.error(f"Alert manager error: {e}")
                await asyncio.sleep(1)
    
    def stop(self) -> None:
        """Stop the alert manager."""
        self._running = False
