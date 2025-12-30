"""
DexScreener API integration module with async support and caching.

Features:
- Async HTTP client for faster requests
- Response caching to reduce API calls
- Multiple pair tracking
- Price history fetching
"""
from __future__ import annotations
import asyncio
import logging
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Optional
import time

import httpx

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class DexPair:
    """Represents a DEX trading pair."""
    pair_address: str
    dex_id: str
    base_mint: str
    base_symbol: str
    base_name: str
    quote_mint: str
    quote_symbol: str
    liquidity_usd: float
    price_usd: float
    price_native: float  # price of 1 base token in quote token
    price_change_24h: float
    volume_24h: float
    fdv: float  # Fully diluted valuation
    market_cap: float
    url: str
    created_at: Optional[int] = None  # Unix timestamp
    
    @property
    def age_hours(self) -> Optional[float]:
        """Get pair age in hours."""
        if self.created_at:
            return (time.time() - self.created_at) / 3600
        return None


@dataclass
class TokenInfo:
    """Token metadata from DexScreener."""
    address: str
    symbol: str
    name: str
    pairs: list[DexPair] = field(default_factory=list)
    total_liquidity_usd: float = 0.0
    best_pair: Optional[DexPair] = None


class PriceCache:
    """Simple in-memory cache for price data."""
    
    def __init__(self, ttl_seconds: float = 10.0):
        self.ttl = ttl_seconds
        self._cache: dict[str, tuple[float, any]] = {}
    
    def get(self, key: str) -> Optional[any]:
        """Get cached value if not expired."""
        if key in self._cache:
            timestamp, value = self._cache[key]
            if time.time() - timestamp < self.ttl:
                return value
            del self._cache[key]
        return None
    
    def set(self, key: str, value: any) -> None:
        """Set cache value."""
        self._cache[key] = (time.time(), value)
    
    def clear(self) -> None:
        """Clear all cached values."""
        self._cache.clear()


class DexscreenerClient:
    """
    Async DexScreener API client with caching.
    
    Rate limits: ~300 requests/minute
    """
    
    BASE_URL = "https://api.dexscreener.com"
    
    def __init__(
        self,
        timeout_s: float = 20.0,
        cache_ttl: float = 10.0,
        max_connections: int = 5,
    ):
        self._client = httpx.AsyncClient(
            timeout=timeout_s,
            limits=httpx.Limits(max_connections=max_connections),
            headers={"accept": "application/json"},
        )
        self._cache = PriceCache(ttl_seconds=cache_ttl)
        self._rate_limiter = asyncio.Semaphore(10)  # Max concurrent requests
    
    async def close(self) -> None:
        """Close the HTTP client."""
        await self._client.aclose()
    
    async def _request(self, endpoint: str, cache_key: Optional[str] = None) -> dict:
        """Make a rate-limited request with optional caching."""
        if cache_key:
            cached = self._cache.get(cache_key)
            if cached is not None:
                return cached
        
        async with self._rate_limiter:
            try:
                r = await self._client.get(f"{self.BASE_URL}{endpoint}")
                r.raise_for_status()
                data = r.json()
                
                if cache_key:
                    self._cache.set(cache_key, data)
                
                return data
            except httpx.HTTPStatusError as e:
                logger.error(f"DexScreener API error: {e.response.status_code}")
                raise
            except Exception as e:
                logger.error(f"DexScreener request failed: {e}")
                raise
    
    def _parse_pair(self, pair_data: dict) -> DexPair:
        """Parse pair data from API response."""
        base = pair_data.get("baseToken") or {}
        quote = pair_data.get("quoteToken") or {}
        liquidity = pair_data.get("liquidity") or {}
        price_change = pair_data.get("priceChange") or {}
        volume = pair_data.get("volume") or {}
        
        return DexPair(
            pair_address=str(pair_data.get("pairAddress", "")),
            dex_id=str(pair_data.get("dexId", "")),
            base_mint=str(base.get("address", "")),
            base_symbol=str(base.get("symbol", "???")),
            base_name=str(base.get("name", "")),
            quote_mint=str(quote.get("address", "")),
            quote_symbol=str(quote.get("symbol", "SOL")),
            liquidity_usd=float(liquidity.get("usd", 0)),
            price_usd=float(pair_data.get("priceUsd", 0)),
            price_native=float(pair_data.get("priceNative", 0)),
            price_change_24h=float(price_change.get("h24", 0)),
            volume_24h=float(volume.get("h24", 0)),
            fdv=float(pair_data.get("fdv", 0)),
            market_cap=float(pair_data.get("marketCap", 0)),
            url=str(pair_data.get("url", "")),
            created_at=pair_data.get("pairCreatedAt"),
        )
    
    async def get_token_pairs(self, mint: str) -> list[DexPair]:
        """Get all trading pairs for a token."""
        cache_key = f"token_pairs_{mint}"
        data = await self._request(f"/latest/dex/tokens/{mint}", cache_key)
        
        pairs = data.get("pairs") or []
        return [self._parse_pair(p) for p in pairs]
    
    async def get_best_pair(self, mint: str) -> Optional[DexPair]:
        """Get the best (highest liquidity) pair for a token."""
        pairs = await self.get_token_pairs(mint)
        
        if not pairs:
            return None
        
        # Sort by liquidity USD, descending
        pairs.sort(key=lambda p: p.liquidity_usd, reverse=True)
        return pairs[0]
    
    async def get_pair_by_address(self, pair_address: str) -> Optional[DexPair]:
        """Get pair info by pair address."""
        cache_key = f"pair_{pair_address}"
        data = await self._request(f"/latest/dex/pairs/solana/{pair_address}", cache_key)
        
        pair_data = data.get("pair")
        if not pair_data:
            pairs = data.get("pairs") or []
            if pairs:
                pair_data = pairs[0]
        
        if pair_data:
            return self._parse_pair(pair_data)
        return None
    
    async def get_token_info(self, mint: str) -> Optional[TokenInfo]:
        """Get comprehensive token information."""
        pairs = await self.get_token_pairs(mint)
        
        if not pairs:
            return None
        
        best_pair = max(pairs, key=lambda p: p.liquidity_usd)
        total_liquidity = sum(p.liquidity_usd for p in pairs)
        
        return TokenInfo(
            address=mint,
            symbol=best_pair.base_symbol,
            name=best_pair.base_name,
            pairs=pairs,
            total_liquidity_usd=total_liquidity,
            best_pair=best_pair,
        )
    
    async def get_multiple_tokens(self, mints: list[str]) -> dict[str, TokenInfo]:
        """Get info for multiple tokens concurrently."""
        tasks = [self.get_token_info(mint) for mint in mints]
        results = await asyncio.gather(*tasks, return_exceptions=True)
        
        token_info = {}
        for mint, result in zip(mints, results):
            if isinstance(result, TokenInfo):
                token_info[mint] = result
            elif isinstance(result, Exception):
                logger.warning(f"Failed to get info for {mint}: {result}")
        
        return token_info
    
    async def search_pairs(self, query: str) -> list[DexPair]:
        """Search for pairs by name or symbol."""
        data = await self._request(f"/latest/dex/search?q={query}")
        
        pairs = data.get("pairs") or []
        # Filter for Solana pairs only
        solana_pairs = [
            self._parse_pair(p) 
            for p in pairs 
            if p.get("chainId") == "solana"
        ]
        return solana_pairs
    
    async def get_new_pairs(
        self,
        min_liquidity: float = 1000,
        max_age_hours: float = 24,
    ) -> list[DexPair]:
        """Get newly created pairs on Solana."""
        # DexScreener doesn't have a direct "new pairs" endpoint,
        # but we can use the profiles endpoint for trending/new tokens
        try:
            data = await self._request("/token-profiles/latest/v1")
            pairs = []
            
            for profile in data or []:
                if profile.get("chainId") != "solana":
                    continue
                
                mint = profile.get("tokenAddress")
                if mint:
                    token_pairs = await self.get_token_pairs(mint)
                    for p in token_pairs:
                        if p.liquidity_usd >= min_liquidity:
                            if p.age_hours is None or p.age_hours <= max_age_hours:
                                pairs.append(p)
            
            return pairs
        except Exception as e:
            logger.error(f"Failed to get new pairs: {e}")
            return []
    
    async def get_price_history(
        self,
        pair_address: str,
        timeframe: str = "5m",
    ) -> list[dict]:
        """
        Get OHLCV price history for a pair.
        Note: DexScreener's free API has limited history.
        """
        # This endpoint might require a paid API key
        try:
            data = await self._request(f"/latest/dex/pairs/solana/{pair_address}")
            # Return basic price info as history is limited in free tier
            pair = data.get("pair") or {}
            return [{
                "price_usd": float(pair.get("priceUsd", 0)),
                "price_native": float(pair.get("priceNative", 0)),
                "timestamp": int(time.time()),
            }]
        except Exception as e:
            logger.error(f"Failed to get price history: {e}")
            return []


class PriceMonitor:
    """
    Real-time price monitoring with alerts.
    Polls DexScreener at regular intervals.
    """
    
    def __init__(
        self,
        client: DexscreenerClient,
        poll_interval: float = 5.0,
    ):
        self.client = client
        self.poll_interval = poll_interval
        self._monitored_pairs: dict[str, DexPair] = {}
        self._callbacks: list[callable] = []
        self._running = False
    
    def add_pair(self, pair_address: str) -> None:
        """Add a pair to monitor."""
        self._monitored_pairs[pair_address] = None
    
    def remove_pair(self, pair_address: str) -> None:
        """Remove a pair from monitoring."""
        self._monitored_pairs.pop(pair_address, None)
    
    def on_price_update(self, callback: callable) -> None:
        """Register callback for price updates."""
        self._callbacks.append(callback)
    
    async def start(self) -> None:
        """Start monitoring loop."""
        self._running = True
        
        while self._running:
            try:
                for pair_address in list(self._monitored_pairs.keys()):
                    new_pair = await self.client.get_pair_by_address(pair_address)
                    
                    if new_pair:
                        old_pair = self._monitored_pairs.get(pair_address)
                        self._monitored_pairs[pair_address] = new_pair
                        
                        # Notify callbacks
                        for callback in self._callbacks:
                            try:
                                await callback(pair_address, old_pair, new_pair)
                            except Exception as e:
                                logger.error(f"Price callback error: {e}")
                
                await asyncio.sleep(self.poll_interval)
                
            except Exception as e:
                logger.error(f"Price monitor error: {e}")
                await asyncio.sleep(self.poll_interval)
    
    def stop(self) -> None:
        """Stop monitoring."""
        self._running = False
