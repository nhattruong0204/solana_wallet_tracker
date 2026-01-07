"""
Helius API integration module with WebSocket support for real-time tracking.

Features:
- WebSocket subscription for real-time transaction monitoring
- Enhanced transaction parsing for multiple DEX protocols
- Async HTTP client with connection pooling
- Automatic reconnection and error handling
"""
from __future__ import annotations
import asyncio
import json
import logging
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, AsyncIterator, Callable, Optional
from collections import defaultdict

import httpx
import websockets
from websockets.exceptions import ConnectionClosed

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class SwapEvent:
    """Represents a token swap event."""
    signature: str
    timestamp: int
    slot: int
    user: str
    base_mint: str
    base_amount: float
    quote_mint: str
    quote_symbol: str
    quote_amount: float
    side: str  # "BUY" or "SELL"
    dex: str = "unknown"
    fee_amount: float = 0.0
    
    @property
    def datetime(self) -> datetime:
        return datetime.fromtimestamp(self.timestamp)
    
    def to_dict(self) -> dict:
        return {
            "signature": self.signature,
            "timestamp": self.timestamp,
            "slot": self.slot,
            "user": self.user,
            "base_mint": self.base_mint,
            "base_amount": self.base_amount,
            "quote_mint": self.quote_mint,
            "quote_symbol": self.quote_symbol,
            "quote_amount": self.quote_amount,
            "side": self.side,
            "dex": self.dex,
            "fee_amount": self.fee_amount,
        }


@dataclass
class TransactionFilter:
    """Filter criteria for transactions."""
    addresses: set[str] = field(default_factory=set)
    mints: set[str] = field(default_factory=set)
    min_amount: float = 0.0
    sides: set[str] = field(default_factory=lambda: {"BUY", "SELL"})


class HeliusClient:
    """
    Helius API client with both REST and WebSocket support.
    
    REST: Enhanced Transaction API for historical data
    WebSocket: Real-time transaction streaming
    """
    
    def __init__(
        self,
        api_key: str,
        timeout_s: float = 30.0,
        max_connections: int = 10,
    ):
        self.api_key = api_key
        self.base_url = "https://api.helius.xyz"
        self.ws_url = f"wss://mainnet.helius-rpc.com/?api-key={api_key}"
        
        # Async HTTP client with connection pooling
        self._client = httpx.AsyncClient(
            timeout=timeout_s,
            limits=httpx.Limits(max_connections=max_connections, max_keepalive_connections=5),
            headers={"accept": "application/json"},
        )
        
        # WebSocket state
        self._ws: Optional[websockets.WebSocketClientProtocol] = None
        self._ws_subscriptions: dict[str, int] = {}  # address -> subscription_id
        self._ws_callbacks: dict[str, list[Callable]] = defaultdict(list)
        self._ws_running = False
        self._reconnect_delay = 5.0
        
    async def close(self) -> None:
        """Close all connections."""
        self._ws_running = False
        if self._ws:
            await self._ws.close()
        await self._client.aclose()
    
    # ========== REST API Methods ==========
    
    async def get_transaction(self, signature: str) -> Optional[dict]:
        """Get parsed transaction by signature."""
        try:
            r = await self._client.get(
                f"{self.base_url}/v0/transactions",
                params={"api-key": self.api_key, "transactions": signature}
            )
            r.raise_for_status()
            txs = r.json()
            return txs[0] if txs else None
        except Exception as e:
            logger.error(f"Failed to get transaction {signature}: {e}")
            return None
    
    async def get_address_transactions(
        self,
        address: str,
        limit: int = 100,
        before: Optional[str] = None,
    ) -> list[dict]:
        """Get transactions for an address."""
        params = {"api-key": self.api_key, "limit": min(limit, 100)}
        if before:
            params["before"] = before
            
        try:
            r = await self._client.get(
                f"{self.base_url}/v0/addresses/{address}/transactions",
                params=params
            )
            r.raise_for_status()
            return r.json()
        except Exception as e:
            logger.error(f"Failed to get transactions for {address}: {e}")
            return []
    
    async def iter_address_transactions(
        self,
        address: str,
        limit_total: int = 1000,
        page_size: int = 100,
    ) -> AsyncIterator[dict]:
        """Iterate through address transactions with pagination."""
        before = None
        fetched = 0
        
        while fetched < limit_total:
            batch_size = min(page_size, limit_total - fetched)
            txs = await self.get_address_transactions(address, limit=batch_size, before=before)
            
            if not txs:
                break
                
            for tx in txs:
                yield tx
                fetched += 1
                
            before = txs[-1].get("signature")
            if not before:
                break
    
    async def get_token_holders(self, mint: str, limit: int = 1000) -> list[dict]:
        """Get top token holders using DAS API."""
        try:
            r = await self._client.post(
                f"{self.base_url}/v0/token-metadata",
                params={"api-key": self.api_key},
                json={"mintAccounts": [mint], "includeOffChain": True}
            )
            r.raise_for_status()
            return r.json()
        except Exception as e:
            logger.error(f"Failed to get token holders for {mint}: {e}")
            return []
    
    # ========== Transaction Parsing ==========
    
    @staticmethod
    def parse_swap_event(tx: dict, target_mint: str) -> Optional[SwapEvent]:
        """
        Parse a swap event from enhanced transaction data.
        Supports Raydium, Orca, Jupiter, and Pump.fun formats.
        """
        events = tx.get("events") or {}
        swap = events.get("swap")
        
        if not swap:
            # Try to parse from token transfers if no swap event
            return HeliusClient._parse_swap_from_transfers(tx, target_mint)
        
        # Extract user wallet (with safe None handling)
        native_input = swap.get("nativeInput") or {}
        native_output = swap.get("nativeOutput") or {}
        inner_swaps = swap.get("innerSwaps") or []
        
        user = native_input.get("account") or \
               native_output.get("account") or \
               (inner_swaps[0].get("programInfo", {}).get("account") if inner_swaps else "") or ""
        
        # Try to get user from token inputs/outputs
        if not user:
            token_inputs = swap.get("tokenInputs") or []
            token_outputs = swap.get("tokenOutputs") or []
            if token_inputs:
                user = token_inputs[0].get("userAccount", "")
            elif token_outputs:
                user = token_outputs[0].get("userAccount", "")
        
        if not user:
            return None
        
        sig = tx.get("signature", "")
        ts = int(tx.get("timestamp") or 0)
        slot = int(tx.get("slot") or 0)
        
        # Parse token movements (reuse the variables we already defined above)
        token_inputs = swap.get("tokenInputs") or []
        token_outputs = swap.get("tokenOutputs") or []
        
        native_in = float(native_input.get("amount", 0)) / 1e9  # lamports to SOL
        native_out = float(native_output.get("amount", 0)) / 1e9
        
        def sum_mint(items: list[dict], mint: str) -> float:
            total = 0.0
            for it in items:
                if (it.get("mint") or "").lower() == mint.lower():
                    raw = float(it.get("rawTokenAmount", {}).get("tokenAmount", 0))
                    decimals = int(it.get("rawTokenAmount", {}).get("decimals", 0))
                    if decimals > 0:
                        total += raw / (10 ** decimals)
                    else:
                        total += float(it.get("tokenAmount", 0))
            return total
        
        base_in = sum_mint(token_inputs, target_mint)
        base_out = sum_mint(token_outputs, target_mint)
        
        # Determine swap direction
        if base_out > 0 and base_in == 0:
            # Bought base token (received base, spent quote)
            side = "BUY"
            base_amt = base_out
            quote_amt = native_in if native_in > 0 else sum_mint(
                token_inputs, 
                "So11111111111111111111111111111111111111112"  # WSOL
            )
            quote_mint = "So11111111111111111111111111111111111111112"
            quote_sym = "SOL"
        elif base_in > 0 and base_out == 0:
            # Sold base token (spent base, received quote)
            side = "SELL"
            base_amt = base_in
            quote_amt = native_out if native_out > 0 else sum_mint(
                token_outputs,
                "So11111111111111111111111111111111111111112"
            )
            quote_mint = "So11111111111111111111111111111111111111112"
            quote_sym = "SOL"
        else:
            # Complex swap or not involving target mint
            return None
        
        # Detect DEX
        dex = "unknown"
        source = tx.get("source", "").upper()
        if "RAYDIUM" in source:
            dex = "raydium"
        elif "ORCA" in source or "WHIRLPOOL" in source:
            dex = "orca"
        elif "JUPITER" in source:
            dex = "jupiter"
        elif "PUMP" in source:
            dex = "pump_fun"
        
        return SwapEvent(
            signature=sig,
            timestamp=ts,
            slot=slot,
            user=user,
            base_mint=target_mint,
            base_amount=base_amt,
            quote_mint=quote_mint,
            quote_symbol=quote_sym,
            quote_amount=quote_amt,
            side=side,
            dex=dex,
        )
    
    @staticmethod
    def _parse_swap_from_transfers(tx: dict, target_mint: str) -> Optional[SwapEvent]:
        """Fallback: parse swap from token transfers when no swap event exists."""
        transfers = tx.get("tokenTransfers") or []
        native_transfers = tx.get("nativeTransfers") or []
        
        if not transfers and not native_transfers:
            return None
        
        # Find transfers involving target mint
        base_in = 0.0
        base_out = 0.0
        user = ""
        
        for t in transfers:
            if t.get("mint", "").lower() == target_mint.lower():
                amt = float(t.get("tokenAmount", 0))
                from_acc = t.get("fromUserAccount", "")
                to_acc = t.get("toUserAccount", "")
                
                # Heuristic: user is the one interacting with the pool
                if from_acc and not user:
                    user = from_acc
                    base_in += amt
                elif to_acc and not user:
                    user = to_acc
                    base_out += amt
        
        if not user or (base_in == 0 and base_out == 0):
            return None
        
        # Calculate SOL amount from native transfers
        sol_amt = sum(
            float(t.get("amount", 0)) / 1e9 
            for t in native_transfers 
            if t.get("fromUserAccount") == user or t.get("toUserAccount") == user
        )
        
        sig = tx.get("signature", "")
        ts = int(tx.get("timestamp") or 0)
        slot = int(tx.get("slot") or 0)
        
        if base_out > base_in:
            side = "BUY"
            base_amt = base_out - base_in
        else:
            side = "SELL"
            base_amt = base_in - base_out
        
        return SwapEvent(
            signature=sig,
            timestamp=ts,
            slot=slot,
            user=user,
            base_mint=target_mint,
            base_amount=base_amt,
            quote_mint="So11111111111111111111111111111111111111112",
            quote_symbol="SOL",
            quote_amount=sol_amt,
            side=side,
            dex="unknown",
        )
    
    async def extract_pool_swaps(
        self,
        pool_address: str,
        target_mint: str,
        scan_txs: int = 1000,
        stop_at_timestamp: Optional[int] = None,
    ) -> list[SwapEvent]:
        """Extract all swap events from a pool for a specific token.
        
        Args:
            pool_address: Pool address to scan
            target_mint: Token mint address
            scan_txs: Max number of transactions to scan
            stop_at_timestamp: Stop scanning when reaching this timestamp (for earliest buyer search)
        """
        swaps: list[SwapEvent] = []
        
        async for tx in self.iter_address_transactions(pool_address, limit_total=scan_txs):
            swap = self.parse_swap_event(tx, target_mint)
            if swap:
                swaps.append(swap)
                # Early stop if we've gone back far enough (save API credits!)
                if stop_at_timestamp and swap.timestamp <= stop_at_timestamp:
                    logger.info(f"Reached target timestamp, stopping scan early (saved API credits!)")
                    break
        
        # Sort oldest first
        swaps.sort(key=lambda s: (s.timestamp, s.signature))
        return swaps
    
    # ========== WebSocket Methods ==========
    
    async def _connect_ws(self) -> None:
        """Establish WebSocket connection."""
        try:
            self._ws = await websockets.connect(
                self.ws_url,
                ping_interval=30,
                ping_timeout=10,
            )
            logger.info("WebSocket connected to Helius")
        except Exception as e:
            logger.error(f"WebSocket connection failed: {e}")
            raise
    
    async def subscribe_account(
        self,
        address: str,
        callback: Callable[[dict], None],
    ) -> int:
        """Subscribe to account changes via WebSocket."""
        if not self._ws:
            await self._connect_ws()
        
        sub_id = len(self._ws_subscriptions) + 1
        
        # Helius enhanced WebSocket subscription
        subscribe_msg = {
            "jsonrpc": "2.0",
            "id": sub_id,
            "method": "transactionSubscribe",
            "params": [
                {"accountInclude": [address]},
                {
                    "commitment": "confirmed",
                    "encoding": "jsonParsed",
                    "transactionDetails": "full",
                    "maxSupportedTransactionVersion": 0,
                }
            ]
        }
        
        await self._ws.send(json.dumps(subscribe_msg))
        self._ws_subscriptions[address] = sub_id
        self._ws_callbacks[address].append(callback)
        
        logger.info(f"Subscribed to account {address[:8]}... (sub_id={sub_id})")
        return sub_id
    
    async def unsubscribe_account(self, address: str) -> None:
        """Unsubscribe from account changes."""
        if address not in self._ws_subscriptions:
            return
        
        sub_id = self._ws_subscriptions[address]
        
        if self._ws:
            unsubscribe_msg = {
                "jsonrpc": "2.0",
                "id": sub_id + 10000,
                "method": "transactionUnsubscribe",
                "params": [sub_id]
            }
            await self._ws.send(json.dumps(unsubscribe_msg))
        
        del self._ws_subscriptions[address]
        del self._ws_callbacks[address]
        logger.info(f"Unsubscribed from account {address[:8]}...")
    
    async def start_ws_listener(self) -> None:
        """Start WebSocket listener loop with auto-reconnect."""
        self._ws_running = True
        
        while self._ws_running:
            try:
                if not self._ws:
                    await self._connect_ws()
                    # Resubscribe to all accounts
                    for address, sub_id in list(self._ws_subscriptions.items()):
                        await self.subscribe_account(address, self._ws_callbacks[address][0])
                
                async for message in self._ws:
                    try:
                        data = json.loads(message)
                        await self._handle_ws_message(data)
                    except json.JSONDecodeError:
                        logger.warning(f"Invalid JSON in WebSocket message")
                        
            except ConnectionClosed as e:
                logger.warning(f"WebSocket connection closed: {e}")
                self._ws = None
                if self._ws_running:
                    await asyncio.sleep(self._reconnect_delay)
            except Exception as e:
                logger.error(f"WebSocket error: {e}")
                self._ws = None
                if self._ws_running:
                    await asyncio.sleep(self._reconnect_delay)
    
    async def _handle_ws_message(self, data: dict) -> None:
        """Handle incoming WebSocket message."""
        # Check if it's a notification
        if data.get("method") == "transactionNotification":
            params = data.get("params", {})
            result = params.get("result", {})
            
            # Extract transaction data
            tx = result.get("transaction", {})
            if not tx:
                return
            
            # Find which subscription this is for
            signature = result.get("signature", "")
            
            # Notify all callbacks (filter by address done at subscription level)
            for address, callbacks in self._ws_callbacks.items():
                for callback in callbacks:
                    try:
                        await callback({"signature": signature, "transaction": tx})
                    except Exception as e:
                        logger.error(f"Callback error: {e}")
    
    def stop_ws_listener(self) -> None:
        """Stop the WebSocket listener."""
        self._ws_running = False


class HeliusWebhook:
    """
    Helius Webhook management for production deployments.
    Webhooks are more reliable than WebSockets for high-volume monitoring.
    """
    
    def __init__(self, api_key: str):
        self.api_key = api_key
        self.base_url = "https://api.helius.xyz"
        self._client = httpx.AsyncClient(timeout=30.0)
    
    async def create_webhook(
        self,
        webhook_url: str,
        addresses: list[str],
        webhook_type: str = "enhanced",
    ) -> dict:
        """Create a new webhook for address monitoring."""
        payload = {
            "webhookURL": webhook_url,
            "transactionTypes": ["SWAP"],
            "accountAddresses": addresses,
            "webhookType": webhook_type,
        }
        
        r = await self._client.post(
            f"{self.base_url}/v0/webhooks",
            params={"api-key": self.api_key},
            json=payload
        )
        r.raise_for_status()
        return r.json()
    
    async def list_webhooks(self) -> list[dict]:
        """List all webhooks."""
        r = await self._client.get(
            f"{self.base_url}/v0/webhooks",
            params={"api-key": self.api_key}
        )
        r.raise_for_status()
        return r.json()
    
    async def delete_webhook(self, webhook_id: str) -> None:
        """Delete a webhook."""
        r = await self._client.delete(
            f"{self.base_url}/v0/webhooks/{webhook_id}",
            params={"api-key": self.api_key}
        )
        r.raise_for_status()
    
    async def close(self) -> None:
        await self._client.aclose()
