"""
Core wallet tracker engine with real-time monitoring.

Features:
- Real-time transaction monitoring via WebSocket
- Early buyer detection and tracking
- Automatic PnL calculation
- Alert generation
"""
from __future__ import annotations
import asyncio
import logging
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime
from typing import Optional, Callable, Any

from wallet_tracker.config import get_settings, Settings
from wallet_tracker.dexscreener import DexscreenerClient, DexPair
from wallet_tracker.helius import HeliusClient, SwapEvent
from wallet_tracker.pnl import calculate_pnl, PnLReport, PositionTracker
from wallet_tracker.solana_rpc import SolanaClient
from wallet_tracker.storage import Storage, PnLSnapshot
from wallet_tracker.telegram import TelegramClient, InlineButton

logger = logging.getLogger(__name__)


@dataclass
class WalletStats:
    """Statistics for a tracked wallet."""
    address: str
    label: Optional[str] = None
    first_buy_ts: Optional[int] = None
    total_buys: int = 0
    total_sells: int = 0
    total_bought_amount: float = 0.0
    total_sold_amount: float = 0.0
    current_holdings: float = 0.0
    realized_pnl: float = 0.0
    unrealized_pnl: float = 0.0
    total_pnl: float = 0.0
    roi_percent: float = 0.0
    last_activity_ts: Optional[int] = None


@dataclass
class TokenTracker:
    """Tracks a single token across multiple wallets."""
    mint: str
    pair: DexPair
    watch_wallets: set[str] = field(default_factory=set)
    swaps: list[SwapEvent] = field(default_factory=list)
    wallet_stats: dict[str, WalletStats] = field(default_factory=dict)
    position_tracker: PositionTracker = field(default_factory=PositionTracker)
    
    @property
    def symbol(self) -> str:
        return self.pair.base_symbol if self.pair else "???"


class WalletTrackerEngine:
    """
    Main tracking engine that coordinates all components.
    """
    
    def __init__(
        self,
        settings: Optional[Settings] = None,
        storage: Optional[Storage] = None,
    ):
        self.settings = settings or get_settings()
        
        # Initialize storage
        self.storage = storage or Storage(self.settings.db_path)
        
        # Initialize clients
        self.helius = HeliusClient(
            api_key=self.settings.helius_api_key,
            timeout_s=self.settings.request_timeout,
        )
        self.dex = DexscreenerClient(
            timeout_s=self.settings.request_timeout,
        )
        self.solana = SolanaClient(
            rpc_url=self.settings.solana_rpc_url,
        )
        self.telegram: Optional[TelegramClient] = None
        
        if self.settings.telegram_bot_token and self.settings.telegram_chat_id:
            self.telegram = TelegramClient(
                bot_token=self.settings.telegram_bot_token,
                default_chat_id=self.settings.telegram_chat_id,
            )
        
        # Tracking state
        self._token_trackers: dict[str, TokenTracker] = {}
        self._running = False
        self._callbacks: dict[str, list[Callable]] = defaultdict(list)
    
    async def close(self) -> None:
        """Clean up all resources."""
        self._running = False
        await self.helius.close()
        await self.dex.close()
        await self.solana.close()
        if self.telegram:
            await self.telegram.close()
        self.storage.close()
    
    def on_event(self, event_type: str, callback: Callable) -> None:
        """Register callback for events (swap, pnl_update, alert)."""
        self._callbacks[event_type].append(callback)
    
    async def _emit_event(self, event_type: str, data: Any) -> None:
        """Emit an event to registered callbacks."""
        for callback in self._callbacks[event_type]:
            try:
                if asyncio.iscoroutinefunction(callback):
                    await callback(data)
                else:
                    callback(data)
            except Exception as e:
                logger.error(f"Callback error for {event_type}: {e}")
    
    # ========== Token Analysis ==========
    
    async def analyze_token(
        self,
        mint: str,
        scan_txs: int = 5000,
        earliest_wallets: int = 200,
    ) -> tuple[DexPair, list[WalletStats]]:
        """
        Analyze a token to find early buyers and their profits.
        
        Returns:
            Tuple of (pair_info, list of wallet stats sorted by profit)
        """
        logger.info(f"Analyzing token {mint[:8]}...")
        
        # Get pair info
        pair = await self.dex.get_best_pair(mint)
        if not pair:
            raise ValueError(f"No trading pair found for {mint}")
        
        logger.info(f"Found pair: {pair.base_symbol}/{pair.quote_symbol} on {pair.dex_id}")
        
        # Store token info
        self.storage.add_tracked_token(
            mint=mint,
            symbol=pair.base_symbol,
            name=pair.base_name,
            pool_address=pair.pair_address,
            dex=pair.dex_id,
        )
        
        # Scan pool transactions
        logger.info(f"Scanning {scan_txs} transactions from pool...")
        swaps = await self.helius.extract_pool_swaps(
            pool_address=pair.pair_address,
            target_mint=mint,
            scan_txs=scan_txs,
        )
        
        if not swaps:
            raise ValueError("No swap events found in scan window")
        
        logger.info(f"Found {len(swaps)} swap events")
        
        # Store swaps in database
        for swap in swaps:
            self.storage.add_swap(
                signature=swap.signature,
                timestamp=swap.timestamp,
                wallet=swap.user,
                token_mint=swap.base_mint,
                side=swap.side,
                base_amount=swap.base_amount,
                quote_amount=swap.quote_amount,
                quote_symbol=swap.quote_symbol,
                dex=swap.dex,
            )
        
        # Group swaps by wallet
        swaps_by_wallet: dict[str, list[SwapEvent]] = defaultdict(list)
        first_buy_by_wallet: dict[str, int] = {}
        
        for swap in swaps:
            swaps_by_wallet[swap.user].append(swap)
            if swap.side == "BUY" and swap.user not in first_buy_by_wallet:
                first_buy_by_wallet[swap.user] = swap.timestamp
        
        # Get earliest buyers
        earliest_buyers = sorted(
            first_buy_by_wallet.items(),
            key=lambda x: x[1]
        )[:earliest_wallets]
        
        logger.info(f"Found {len(earliest_buyers)} earliest buyers")
        
        # Calculate PnL for each wallet
        wallet_stats: list[WalletStats] = []
        
        # Batch get token balances
        wallets_to_check = [w for w, _ in earliest_buyers]
        
        for wallet, first_buy_ts in earliest_buyers:
            wallet_swaps = swaps_by_wallet[wallet]
            
            buys = [
                (s.base_amount, s.quote_amount / s.base_amount if s.base_amount > 0 else 0, s.timestamp, s.signature)
                for s in wallet_swaps if s.side == "BUY"
            ]
            sells = [
                (s.base_amount, s.quote_amount / s.base_amount if s.base_amount > 0 else 0, s.timestamp, s.signature)
                for s in wallet_swaps if s.side == "SELL"
            ]
            
            # Get current balance
            current_holdings = await self.solana.get_token_balance(wallet, mint)
            
            # Calculate PnL
            pnl_report = calculate_pnl(
                buys=buys,
                sells=sells,
                current_holdings=current_holdings,
                current_price=pair.price_native,
                token_mint=mint,
            )
            
            stats = WalletStats(
                address=wallet,
                first_buy_ts=first_buy_ts,
                total_buys=len(buys),
                total_sells=len(sells),
                total_bought_amount=pnl_report.total_bought_qty,
                total_sold_amount=pnl_report.total_sold_qty,
                current_holdings=current_holdings,
                realized_pnl=pnl_report.realized_pnl,
                unrealized_pnl=pnl_report.unrealized_pnl,
                total_pnl=pnl_report.total_pnl,
                roi_percent=pnl_report.roi_percent,
                last_activity_ts=wallet_swaps[-1].timestamp if wallet_swaps else None,
            )
            
            wallet_stats.append(stats)
            
            # Store PnL snapshot
            self.storage.save_pnl_snapshot(PnLSnapshot(
                wallet=wallet,
                token_mint=mint,
                timestamp=int(datetime.now().timestamp()),
                realized_pnl=pnl_report.realized_pnl,
                unrealized_pnl=pnl_report.unrealized_pnl,
                total_pnl=pnl_report.total_pnl,
                current_holdings=current_holdings,
                total_bought=pnl_report.total_bought_qty,
                total_sold=pnl_report.total_sold_qty,
                avg_buy_price=pnl_report.avg_buy_price,
                current_price=pair.price_native,
            ))
            
            # Add profitable wallets to watchlist
            if pnl_report.total_pnl > self.settings.min_profit_threshold_sol:
                self.storage.add_wallet(
                    address=wallet,
                    tags=["early_buyer", pair.base_symbol],
                )
        
        # Sort by total PnL
        wallet_stats.sort(key=lambda x: x.total_pnl, reverse=True)
        
        return pair, wallet_stats
    
    # ========== Real-time Watching ==========
    
    async def start_watching(
        self,
        mint: str,
        watch_wallets: Optional[set[str]] = None,
        auto_discover_earliest: int = 0,
        scan_txs: int = 5000,
    ) -> None:
        """
        Start watching a token for wallet activity.
        
        Args:
            mint: Token mint address
            watch_wallets: Set of wallet addresses to watch
            auto_discover_earliest: Auto-add N earliest buyers to watchlist
            scan_txs: Number of transactions to scan for auto-discovery
        """
        # Get pair info
        pair = await self.dex.get_best_pair(mint)
        if not pair:
            raise ValueError(f"No trading pair found for {mint}")
        
        # Initialize tracker
        tracker = TokenTracker(mint=mint, pair=pair)
        
        # Add provided wallets
        if watch_wallets:
            tracker.watch_wallets.update(watch_wallets)
        
        # Auto-discover earliest buyers
        if auto_discover_earliest > 0:
            logger.info(f"Auto-discovering {auto_discover_earliest} earliest buyers...")
            swaps = await self.helius.extract_pool_swaps(
                pool_address=pair.pair_address,
                target_mint=mint,
                scan_txs=scan_txs,
            )
            
            seen_buyers = set()
            for swap in swaps:
                if swap.side == "BUY" and swap.user not in seen_buyers:
                    tracker.watch_wallets.add(swap.user)
                    seen_buyers.add(swap.user)
                    if len(seen_buyers) >= auto_discover_earliest:
                        break
            
            logger.info(f"Added {len(seen_buyers)} earliest buyers to watchlist")
        
        if not tracker.watch_wallets:
            raise ValueError("No wallets to watch")
        
        self._token_trackers[mint] = tracker
        
        # Send startup notification
        if self.telegram:
            await self.telegram.send_message(
                f"✅ <b>Started Watching</b>\n\n"
                f"🪙 Token: {pair.base_symbol}\n"
                f"📍 Mint: <code>{mint[:8]}...{mint[-4:]}</code>\n"
                f"🏦 DEX: {pair.dex_id}\n"
                f"👁️ Wallets: {len(tracker.watch_wallets)}\n"
                f"💧 Liquidity: ${pair.liquidity_usd:,.0f}"
            )
        
        logger.info(f"Started watching {pair.base_symbol} with {len(tracker.watch_wallets)} wallets")
    
    async def run_polling_loop(
        self,
        poll_interval: float = 2.0,
        poll_limit: int = 50,
    ) -> None:
        """
        Run the polling loop for all tracked tokens.
        This is a fallback when WebSocket isn't available.
        """
        self._running = True
        last_signatures: dict[str, str] = {}
        
        logger.info("Starting polling loop...")
        
        while self._running:
            try:
                for mint, tracker in list(self._token_trackers.items()):
                    # Fetch latest transactions from pool
                    txs = []
                    async for tx in self.helius.iter_address_transactions(
                        tracker.pair.pair_address,
                        limit_total=poll_limit
                    ):
                        txs.append(tx)
                    
                    if not txs:
                        continue
                    
                    # Get last seen signature
                    last_sig = last_signatures.get(mint)
                    
                    # Process new transactions
                    new_txs = []
                    for tx in txs:
                        sig = tx.get("signature")
                        if sig == last_sig:
                            break
                        new_txs.append(tx)
                    
                    # Update cursor
                    if txs:
                        last_signatures[mint] = txs[0].get("signature")
                    
                    # First run - don't alert on old transactions
                    if last_sig is None:
                        continue
                    
                    # Process new swaps (oldest first)
                    for tx in reversed(new_txs):
                        swap = self.helius.parse_swap_event(tx, mint)
                        if not swap:
                            continue
                        
                        # Check if wallet is in watchlist
                        if swap.user not in tracker.watch_wallets:
                            continue
                        
                        # Emit swap event
                        await self._emit_event("swap", swap)
                        
                        # Store swap
                        self.storage.add_swap(
                            signature=swap.signature,
                            timestamp=swap.timestamp,
                            wallet=swap.user,
                            token_mint=swap.base_mint,
                            side=swap.side,
                            base_amount=swap.base_amount,
                            quote_amount=swap.quote_amount,
                            quote_symbol=swap.quote_symbol,
                            dex=swap.dex,
                        )
                        
                        # Send alert
                        if self.telegram:
                            msg = TelegramClient.format_swap_alert(
                                side=swap.side,
                                token_symbol=tracker.symbol,
                                wallet=swap.user,
                                base_amount=swap.base_amount,
                                quote_amount=swap.quote_amount,
                                quote_symbol=swap.quote_symbol,
                                price_usd=tracker.pair.price_usd,
                                dex=swap.dex,
                                tx_signature=swap.signature,
                                dexscreener_url=tracker.pair.url,
                            )
                            
                            keyboard = [[
                                InlineButton(
                                    text="📊 Wallet PnL",
                                    callback_data=f"pnl:{swap.user}:{mint}"
                                ),
                                InlineButton(
                                    text="🔗 Solscan",
                                    url=f"https://solscan.io/tx/{swap.signature}"
                                ),
                            ]]
                            
                            await self.telegram.send_message(msg, keyboard=keyboard)
                
                await asyncio.sleep(poll_interval)
                
            except Exception as e:
                logger.error(f"Polling error: {e}")
                await asyncio.sleep(poll_interval)
    
    def stop(self) -> None:
        """Stop all tracking loops."""
        self._running = False
        self.helius.stop_ws_listener()
    
    # ========== Wallet Management ==========
    
    def add_wallet_to_watch(self, mint: str, wallet: str) -> bool:
        """Add a wallet to watch for a specific token."""
        tracker = self._token_trackers.get(mint)
        if not tracker:
            return False
        
        tracker.watch_wallets.add(wallet)
        self.storage.add_wallet(address=wallet)
        return True
    
    def remove_wallet_from_watch(self, mint: str, wallet: str) -> bool:
        """Remove a wallet from watch for a specific token."""
        tracker = self._token_trackers.get(mint)
        if not tracker:
            return False
        
        tracker.watch_wallets.discard(wallet)
        return True
    
    async def get_wallet_pnl(
        self,
        wallet: str,
        mint: str,
    ) -> Optional[PnLReport]:
        """Get current PnL for a wallet on a token."""
        tracker = self._token_trackers.get(mint)
        if not tracker:
            # Try to get from database
            swaps = self.storage.get_wallet_swaps(wallet, mint, limit=1000)
            if not swaps:
                return None
            
            pair = await self.dex.get_best_pair(mint)
            if not pair:
                return None
            
            buys = [
                (s.base_amount, s.quote_amount / s.base_amount if s.base_amount > 0 else 0, s.timestamp, s.signature)
                for s in swaps if s.side == "BUY"
            ]
            sells = [
                (s.base_amount, s.quote_amount / s.base_amount if s.base_amount > 0 else 0, s.timestamp, s.signature)
                for s in swaps if s.side == "SELL"
            ]
            
            current_holdings = await self.solana.get_token_balance(wallet, mint)
            
            return calculate_pnl(
                buys=buys,
                sells=sells,
                current_holdings=current_holdings,
                current_price=pair.price_native,
                token_mint=mint,
            )
        
        # Get from active tracker
        swaps = [s for s in tracker.swaps if s.user == wallet]
        
        buys = [
            (s.base_amount, s.quote_amount / s.base_amount if s.base_amount > 0 else 0, s.timestamp, s.signature)
            for s in swaps if s.side == "BUY"
        ]
        sells = [
            (s.base_amount, s.quote_amount / s.base_amount if s.base_amount > 0 else 0, s.timestamp, s.signature)
            for s in swaps if s.side == "SELL"
        ]
        
        current_holdings = await self.solana.get_token_balance(wallet, mint)
        
        return calculate_pnl(
            buys=buys,
            sells=sells,
            current_holdings=current_holdings,
            current_price=tracker.pair.price_native,
            token_mint=mint,
        )
    
    # ========== Leaderboard ==========
    
    async def get_leaderboard(
        self,
        mint: str,
        top_n: int = 20,
    ) -> list[tuple[str, PnLReport]]:
        """Get top profitable wallets for a token."""
        # Get from database
        snapshots = self.storage.get_top_profitable_wallets(mint, limit=top_n)
        
        if not snapshots:
            return []
        
        # Get fresh price
        pair = await self.dex.get_best_pair(mint)
        current_price = pair.price_native if pair else 0
        
        results = []
        for snapshot in snapshots:
            # Get fresh balance
            current_holdings = await self.solana.get_token_balance(snapshot.wallet, mint)
            
            # Recalculate with current price
            unrealized = (current_holdings * current_price) - (snapshot.avg_buy_price * current_holdings)
            total_pnl = snapshot.realized_pnl + unrealized
            
            report = PnLReport(
                current_holdings=current_holdings,
                avg_cost_basis=snapshot.avg_buy_price,
                total_cost_basis=snapshot.avg_buy_price * current_holdings,
                total_bought_qty=snapshot.total_bought,
                total_bought_value=snapshot.total_bought * snapshot.avg_buy_price,
                total_sold_qty=snapshot.total_sold,
                total_sold_value=snapshot.realized_pnl,  # Approximation
                realized_pnl=snapshot.realized_pnl,
                unrealized_pnl=unrealized,
                total_pnl=total_pnl,
                roi_percent=((total_pnl / (snapshot.avg_buy_price * snapshot.total_bought)) * 100) if snapshot.total_bought > 0 else 0,
                current_price=current_price,
                avg_buy_price=snapshot.avg_buy_price,
            )
            
            results.append((snapshot.wallet, report))
        
        # Re-sort by total PnL
        results.sort(key=lambda x: x[1].total_pnl, reverse=True)
        
        return results[:top_n]
