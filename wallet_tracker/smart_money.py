"""
Smart Money Detection and Classification Module.

Features:
- Wallet classification (smart money, whale, dev, new wallet, etc.)
- Profitability scoring
- Activity pattern analysis
- Historical performance tracking
"""
from __future__ import annotations
import asyncio
import logging
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from enum import Enum
from typing import Optional, Any
from collections import defaultdict

logger = logging.getLogger(__name__)


class WalletLabel(str, Enum):
    """Wallet classification labels."""
    SMART_MONEY = "smart_money"      # Consistently profitable traders
    WHALE = "whale"                   # Large balance holders
    EARLY_BUYER = "early_buyer"       # Early token buyers
    DEVELOPER = "developer"           # Likely token developers
    SNIPER = "sniper"                 # Fast entry traders
    DIAMOND_HANDS = "diamond_hands"   # Long-term holders
    PAPER_HANDS = "paper_hands"       # Quick sellers
    NEW_WALLET = "new_wallet"         # Recently created wallets
    BOT = "bot"                       # Automated trading bots
    INFLUENCER = "influencer"         # Known influencer wallets
    EXCHANGE = "exchange"             # Exchange wallets
    UNKNOWN = "unknown"               # Unclassified


@dataclass
class WalletProfile:
    """Comprehensive wallet profile with classification."""
    address: str
    
    # Classification
    labels: list[WalletLabel] = field(default_factory=list)
    primary_label: WalletLabel = WalletLabel.UNKNOWN
    confidence_score: float = 0.0  # 0-100
    
    # Performance metrics
    total_trades: int = 0
    winning_trades: int = 0
    losing_trades: int = 0
    win_rate: float = 0.0
    
    # PnL metrics (in SOL)
    total_realized_pnl: float = 0.0
    total_unrealized_pnl: float = 0.0
    total_pnl: float = 0.0
    best_trade_pnl: float = 0.0
    worst_trade_pnl: float = 0.0
    avg_trade_pnl: float = 0.0
    
    # Balance info
    sol_balance: float = 0.0
    total_token_value_usd: float = 0.0
    total_portfolio_value_usd: float = 0.0
    
    # Activity metrics
    first_seen_ts: Optional[int] = None
    last_activity_ts: Optional[int] = None
    avg_hold_time_hours: float = 0.0
    tokens_traded: int = 0
    
    # Token-specific (when analyzing a specific token)
    token_mint: Optional[str] = None
    token_entry_ts: Optional[int] = None
    token_entry_price: float = 0.0
    token_holdings: float = 0.0
    token_realized_pnl: float = 0.0
    token_unrealized_pnl: float = 0.0
    token_total_pnl: float = 0.0
    token_roi_percent: float = 0.0
    
    # Metadata
    notes: Optional[str] = None
    custom_tags: list[str] = field(default_factory=list)
    created_at: datetime = field(default_factory=datetime.now)
    updated_at: datetime = field(default_factory=datetime.now)
    
    @property
    def is_profitable(self) -> bool:
        return self.total_pnl > 0
    
    @property
    def age_days(self) -> Optional[float]:
        if self.first_seen_ts:
            return (datetime.now().timestamp() - self.first_seen_ts) / 86400
        return None
    
    def to_dict(self) -> dict:
        return {
            "address": self.address,
            "labels": [l.value for l in self.labels],
            "primary_label": self.primary_label.value,
            "confidence_score": self.confidence_score,
            "total_trades": self.total_trades,
            "win_rate": self.win_rate,
            "total_pnl": self.total_pnl,
            "sol_balance": self.sol_balance,
            "total_portfolio_value_usd": self.total_portfolio_value_usd,
            "tokens_traded": self.tokens_traded,
            "first_seen_ts": self.first_seen_ts,
            "last_activity_ts": self.last_activity_ts,
        }


@dataclass
class SmartMoneyStats:
    """Aggregated stats for smart money wallets."""
    total_wallets: int = 0
    total_pnl: float = 0.0
    avg_pnl: float = 0.0
    avg_win_rate: float = 0.0
    total_volume: float = 0.0
    
    by_label: dict[str, int] = field(default_factory=dict)
    top_performers: list[WalletProfile] = field(default_factory=list)


class WalletClassifier:
    """
    Classifies wallets based on their on-chain behavior.
    """
    
    # Thresholds for classification
    WHALE_MIN_BALANCE_SOL = 100.0
    WHALE_MIN_BALANCE_USD = 50000.0
    SMART_MONEY_MIN_WIN_RATE = 60.0
    SMART_MONEY_MIN_TRADES = 10
    SMART_MONEY_MIN_PNL = 10.0  # SOL
    SNIPER_MAX_ENTRY_TIME_SECONDS = 60
    DIAMOND_HANDS_MIN_HOLD_HOURS = 72
    PAPER_HANDS_MAX_HOLD_HOURS = 1
    NEW_WALLET_MAX_AGE_DAYS = 7
    BOT_MIN_TRADES_PER_HOUR = 10
    
    def __init__(self):
        self._known_exchanges: set[str] = set()
        self._known_influencers: set[str] = set()
        self._known_developers: set[str] = set()
    
    def add_known_wallet(self, address: str, label: WalletLabel) -> None:
        """Add a known wallet for classification."""
        if label == WalletLabel.EXCHANGE:
            self._known_exchanges.add(address)
        elif label == WalletLabel.INFLUENCER:
            self._known_influencers.add(address)
        elif label == WalletLabel.DEVELOPER:
            self._known_developers.add(address)
    
    def classify(
        self,
        profile: WalletProfile,
        token_creation_ts: Optional[int] = None,
    ) -> WalletProfile:
        """
        Classify a wallet based on its profile.
        Returns the profile with updated labels.
        """
        labels: list[WalletLabel] = []
        scores: dict[WalletLabel, float] = {}
        
        # Check known wallets first
        if profile.address in self._known_exchanges:
            labels.append(WalletLabel.EXCHANGE)
            scores[WalletLabel.EXCHANGE] = 100.0
        
        if profile.address in self._known_influencers:
            labels.append(WalletLabel.INFLUENCER)
            scores[WalletLabel.INFLUENCER] = 100.0
        
        if profile.address in self._known_developers:
            labels.append(WalletLabel.DEVELOPER)
            scores[WalletLabel.DEVELOPER] = 100.0
        
        # Whale detection
        if (profile.sol_balance >= self.WHALE_MIN_BALANCE_SOL or
            profile.total_portfolio_value_usd >= self.WHALE_MIN_BALANCE_USD):
            labels.append(WalletLabel.WHALE)
            whale_score = min(100, (profile.sol_balance / self.WHALE_MIN_BALANCE_SOL) * 50 +
                             (profile.total_portfolio_value_usd / self.WHALE_MIN_BALANCE_USD) * 50)
            scores[WalletLabel.WHALE] = whale_score
        
        # Smart money detection
        if (profile.win_rate >= self.SMART_MONEY_MIN_WIN_RATE and
            profile.total_trades >= self.SMART_MONEY_MIN_TRADES and
            profile.total_pnl >= self.SMART_MONEY_MIN_PNL):
            labels.append(WalletLabel.SMART_MONEY)
            smart_score = (
                (profile.win_rate / 100) * 40 +
                min(1, profile.total_trades / 50) * 30 +
                min(1, profile.total_pnl / 100) * 30
            )
            scores[WalletLabel.SMART_MONEY] = smart_score * 100
        
        # Early buyer / Sniper detection
        if token_creation_ts and profile.token_entry_ts:
            entry_delay = profile.token_entry_ts - token_creation_ts
            if entry_delay <= self.SNIPER_MAX_ENTRY_TIME_SECONDS:
                labels.append(WalletLabel.SNIPER)
                scores[WalletLabel.SNIPER] = max(0, 100 - entry_delay)
            elif entry_delay <= 300:  # 5 minutes
                labels.append(WalletLabel.EARLY_BUYER)
                scores[WalletLabel.EARLY_BUYER] = max(0, 100 - (entry_delay / 3))
        
        # Hold time classification
        if profile.avg_hold_time_hours >= self.DIAMOND_HANDS_MIN_HOLD_HOURS:
            labels.append(WalletLabel.DIAMOND_HANDS)
            scores[WalletLabel.DIAMOND_HANDS] = min(100, profile.avg_hold_time_hours / 168 * 100)
        elif profile.avg_hold_time_hours <= self.PAPER_HANDS_MAX_HOLD_HOURS and profile.total_trades > 0:
            labels.append(WalletLabel.PAPER_HANDS)
            scores[WalletLabel.PAPER_HANDS] = max(0, 100 - profile.avg_hold_time_hours * 100)
        
        # New wallet detection
        if profile.age_days is not None and profile.age_days <= self.NEW_WALLET_MAX_AGE_DAYS:
            labels.append(WalletLabel.NEW_WALLET)
            scores[WalletLabel.NEW_WALLET] = max(0, 100 - profile.age_days * 14)
        
        # Bot detection (high frequency trading)
        if profile.total_trades > 0 and profile.first_seen_ts and profile.last_activity_ts:
            hours_active = max(1, (profile.last_activity_ts - profile.first_seen_ts) / 3600)
            trades_per_hour = profile.total_trades / hours_active
            if trades_per_hour >= self.BOT_MIN_TRADES_PER_HOUR:
                labels.append(WalletLabel.BOT)
                scores[WalletLabel.BOT] = min(100, trades_per_hour * 10)
        
        # Developer detection heuristics
        if profile.token_entry_ts and token_creation_ts:
            # If wallet received tokens before or at creation, likely dev
            if profile.token_entry_ts <= token_creation_ts + 10:
                labels.append(WalletLabel.DEVELOPER)
                scores[WalletLabel.DEVELOPER] = 90.0
        
        # Set default if no labels
        if not labels:
            labels.append(WalletLabel.UNKNOWN)
            scores[WalletLabel.UNKNOWN] = 50.0
        
        # Determine primary label (highest score)
        if scores:
            primary_label = max(scores.keys(), key=lambda k: scores[k])
            confidence = scores[primary_label]
        else:
            primary_label = WalletLabel.UNKNOWN
            confidence = 0.0
        
        # Update profile
        profile.labels = labels
        profile.primary_label = primary_label
        profile.confidence_score = confidence
        profile.updated_at = datetime.now()
        
        return profile
    
    def calculate_smart_money_score(self, profile: WalletProfile) -> float:
        """
        Calculate a composite "smart money" score (0-100).
        Higher score = more likely to be smart money.
        """
        score = 0.0
        weights = {
            "win_rate": 25,
            "total_pnl": 25,
            "trade_count": 15,
            "roi": 20,
            "consistency": 15,
        }
        
        # Win rate component (0-25 points)
        if profile.total_trades >= 5:
            score += min(weights["win_rate"], profile.win_rate / 100 * weights["win_rate"])
        
        # Total PnL component (0-25 points)
        pnl_score = min(1, profile.total_pnl / 100) if profile.total_pnl > 0 else 0
        score += pnl_score * weights["total_pnl"]
        
        # Trade count component (0-15 points)
        trade_score = min(1, profile.total_trades / 50)
        score += trade_score * weights["trade_count"]
        
        # ROI component (0-20 points)
        if profile.token_roi_percent > 0:
            roi_score = min(1, profile.token_roi_percent / 500)  # Cap at 500%
            score += roi_score * weights["roi"]
        
        # Consistency component (0-15 points)
        if profile.total_trades > 0 and profile.avg_trade_pnl > 0:
            consistency = profile.winning_trades / profile.total_trades
            score += consistency * weights["consistency"]
        
        return round(score, 2)


@dataclass
class TokenAnalysis:
    """Analysis results for a token's smart money activity."""
    token_mint: str
    token_symbol: str
    token_name: str
    
    # Price info
    current_price_sol: float = 0.0
    current_price_usd: float = 0.0
    
    # Smart money metrics
    top_holders: list[WalletProfile] = field(default_factory=list)
    top_profitable: list[WalletProfile] = field(default_factory=list)
    early_buyers: list[WalletProfile] = field(default_factory=list)
    
    # Aggregated stats
    smart_money_holdings_percent: float = 0.0
    smart_money_avg_entry_price: float = 0.0
    smart_money_avg_pnl: float = 0.0
    
    # Signals
    smart_money_buying: bool = False
    smart_money_selling: bool = False
    whale_accumulating: bool = False
    
    analysis_timestamp: datetime = field(default_factory=datetime.now)
    
    def get_summary(self) -> dict:
        return {
            "token": self.token_symbol,
            "price_usd": self.current_price_usd,
            "top_holders_count": len(self.top_holders),
            "profitable_wallets": len([w for w in self.top_profitable if w.is_profitable]),
            "smart_money_holdings_pct": self.smart_money_holdings_percent,
            "signals": {
                "smart_money_buying": self.smart_money_buying,
                "smart_money_selling": self.smart_money_selling,
                "whale_accumulating": self.whale_accumulating,
            }
        }


class SmartMoneyTracker:
    """
    Tracks and analyzes smart money wallets across tokens.
    """
    
    def __init__(
        self,
        storage,  # Storage instance
        helius_client,  # HeliusClient instance
        dex_client,  # DexscreenerClient instance
        solana_client,  # SolanaClient instance
    ):
        self.storage = storage
        self.helius = helius_client
        self.dex = dex_client
        self.solana = solana_client
        self.classifier = WalletClassifier()
    
    async def analyze_token_smart_money(
        self,
        mint: str,
        top_n: int = 15,
        scan_txs: int = 5000,
    ) -> TokenAnalysis:
        """
        Analyze a token to find and classify smart money wallets.
        
        Returns comprehensive analysis with:
        - Top 15 most profitable wallets
        - Top holders
        - Early buyers
        - Wallet classifications
        """
        logger.info(f"Analyzing smart money for token {mint[:8]}...")
        
        # Get token info
        pair = await self.dex.get_best_pair(mint)
        if not pair:
            raise ValueError(f"No trading pair found for {mint}")
        
        analysis = TokenAnalysis(
            token_mint=mint,
            token_symbol=pair.base_symbol,
            token_name=pair.base_name,
            current_price_sol=pair.price_native,
            current_price_usd=pair.price_usd,
        )
        
        # Get token creation timestamp (approximate from pair)
        token_creation_ts = pair.created_at
        
        # Scan pool transactions
        logger.info(f"Scanning {scan_txs} transactions...")
        swaps = await self.helius.extract_pool_swaps(
            pool_address=pair.pair_address,
            target_mint=mint,
            scan_txs=scan_txs,
        )
        
        if not swaps:
            logger.warning("No swap events found")
            return analysis
        
        # Group swaps by wallet
        swaps_by_wallet: dict[str, list] = defaultdict(list)
        first_buy_by_wallet: dict[str, int] = {}
        
        for swap in swaps:
            swaps_by_wallet[swap.user].append(swap)
            if swap.side == "BUY" and swap.user not in first_buy_by_wallet:
                first_buy_by_wallet[swap.user] = swap.timestamp
        
        # Build wallet profiles
        wallet_profiles: list[WalletProfile] = []
        
        # Process wallets concurrently
        wallet_addresses = list(swaps_by_wallet.keys())
        
        # Batch process for efficiency
        batch_size = 20
        for i in range(0, len(wallet_addresses), batch_size):
            batch = wallet_addresses[i:i + batch_size]
            
            tasks = [
                self._build_wallet_profile(
                    address=addr,
                    swaps=swaps_by_wallet[addr],
                    mint=mint,
                    current_price=pair.price_native,
                    token_creation_ts=token_creation_ts,
                )
                for addr in batch
            ]
            
            profiles = await asyncio.gather(*tasks, return_exceptions=True)
            
            for profile in profiles:
                if isinstance(profile, WalletProfile):
                    # Classify the wallet
                    profile = self.classifier.classify(profile, token_creation_ts)
                    wallet_profiles.append(profile)
                    
                    # Store in database
                    await self._store_wallet_profile(profile, mint)
        
        # Sort and categorize
        # Top profitable (by total PnL)
        analysis.top_profitable = sorted(
            wallet_profiles,
            key=lambda w: w.token_total_pnl,
            reverse=True
        )[:top_n]
        
        # Top holders (by current holdings value)
        analysis.top_holders = sorted(
            wallet_profiles,
            key=lambda w: w.token_holdings * pair.price_native,
            reverse=True
        )[:top_n]
        
        # Early buyers (by entry time)
        analysis.early_buyers = sorted(
            [w for w in wallet_profiles if w.token_entry_ts],
            key=lambda w: w.token_entry_ts or float('inf')
        )[:top_n]
        
        # Calculate aggregated metrics
        smart_money_wallets = [w for w in wallet_profiles 
                              if WalletLabel.SMART_MONEY in w.labels]
        
        if smart_money_wallets:
            total_holdings = sum(w.token_holdings for w in smart_money_wallets)
            analysis.smart_money_avg_pnl = sum(w.token_total_pnl for w in smart_money_wallets) / len(smart_money_wallets)
            analysis.smart_money_avg_entry_price = sum(w.token_entry_price for w in smart_money_wallets) / len(smart_money_wallets)
        
        # Detect signals
        recent_swaps = [s for s in swaps if s.timestamp > datetime.now().timestamp() - 3600]  # Last hour
        smart_money_addresses = {w.address for w in smart_money_wallets}
        
        recent_sm_buys = sum(1 for s in recent_swaps if s.user in smart_money_addresses and s.side == "BUY")
        recent_sm_sells = sum(1 for s in recent_swaps if s.user in smart_money_addresses and s.side == "SELL")
        
        analysis.smart_money_buying = recent_sm_buys > recent_sm_sells * 2
        analysis.smart_money_selling = recent_sm_sells > recent_sm_buys * 2
        
        # Whale accumulation
        whale_wallets = [w for w in wallet_profiles if WalletLabel.WHALE in w.labels]
        whale_addresses = {w.address for w in whale_wallets}
        recent_whale_buys = sum(1 for s in recent_swaps if s.user in whale_addresses and s.side == "BUY")
        recent_whale_sells = sum(1 for s in recent_swaps if s.user in whale_addresses and s.side == "SELL")
        analysis.whale_accumulating = recent_whale_buys > recent_whale_sells
        
        logger.info(f"Analysis complete: {len(wallet_profiles)} wallets processed")
        
        return analysis
    
    async def _build_wallet_profile(
        self,
        address: str,
        swaps: list,
        mint: str,
        current_price: float,
        token_creation_ts: Optional[int],
    ) -> WalletProfile:
        """Build a comprehensive wallet profile."""
        profile = WalletProfile(address=address, token_mint=mint)
        
        # Get SOL balance
        try:
            profile.sol_balance = await self.solana.get_sol_balance(address)
        except Exception as e:
            logger.debug(f"Failed to get SOL balance for {address[:8]}...: {e}")
        
        # Get token balance
        try:
            profile.token_holdings = await self.solana.get_token_balance(address, mint)
        except Exception as e:
            logger.debug(f"Failed to get token balance for {address[:8]}...: {e}")
        
        # Process swaps
        buys = [s for s in swaps if s.side == "BUY"]
        sells = [s for s in swaps if s.side == "SELL"]
        
        profile.total_trades = len(swaps)
        
        if buys:
            profile.token_entry_ts = buys[0].timestamp
            total_buy_cost = sum(s.quote_amount for s in buys)
            total_buy_amount = sum(s.base_amount for s in buys)
            profile.token_entry_price = total_buy_cost / total_buy_amount if total_buy_amount > 0 else 0
        
        if swaps:
            profile.first_seen_ts = swaps[0].timestamp
            profile.last_activity_ts = swaps[-1].timestamp
        
        # Calculate PnL
        total_bought_value = sum(s.quote_amount for s in buys)
        total_sold_value = sum(s.quote_amount for s in sells)
        total_bought_amount = sum(s.base_amount for s in buys)
        total_sold_amount = sum(s.base_amount for s in sells)
        
        profile.token_realized_pnl = total_sold_value - (
            total_sold_amount / total_bought_amount * total_bought_value
            if total_bought_amount > 0 else 0
        )
        
        current_value = profile.token_holdings * current_price
        remaining_cost = total_bought_value - (total_sold_amount / total_bought_amount * total_bought_value if total_bought_amount > 0 else 0)
        profile.token_unrealized_pnl = current_value - max(0, remaining_cost)
        
        profile.token_total_pnl = profile.token_realized_pnl + profile.token_unrealized_pnl
        
        # ROI calculation
        if total_bought_value > 0:
            total_returns = total_sold_value + current_value
            profile.token_roi_percent = ((total_returns / total_bought_value) - 1) * 100
        
        # Win/loss tracking (simplified)
        profile.winning_trades = len([s for s in sells if s.quote_amount > 0])
        profile.losing_trades = len(sells) - profile.winning_trades
        if profile.total_trades > 0:
            profile.win_rate = (profile.winning_trades / max(1, len(sells))) * 100 if sells else 50.0
        
        # Average hold time
        if buys and sells:
            avg_buy_ts = sum(s.timestamp for s in buys) / len(buys)
            avg_sell_ts = sum(s.timestamp for s in sells) / len(sells)
            profile.avg_hold_time_hours = max(0, (avg_sell_ts - avg_buy_ts) / 3600)
        
        return profile
    
    async def _store_wallet_profile(self, profile: WalletProfile, token_mint: str) -> None:
        """Store wallet profile in database."""
        # Add/update wallet
        self.storage.add_smart_money_wallet(
            address=profile.address,
            primary_label=profile.primary_label.value,
            labels=[l.value for l in profile.labels],
            confidence_score=profile.confidence_score,
            sol_balance=profile.sol_balance,
            total_pnl=profile.total_pnl,
            win_rate=profile.win_rate,
            total_trades=profile.total_trades,
            first_seen_ts=profile.first_seen_ts,
            last_activity_ts=profile.last_activity_ts,
        )
        
        # Store token-specific stats
        self.storage.add_wallet_token_stats(
            wallet=profile.address,
            token_mint=token_mint,
            entry_ts=profile.token_entry_ts,
            entry_price=profile.token_entry_price,
            holdings=profile.token_holdings,
            realized_pnl=profile.token_realized_pnl,
            unrealized_pnl=profile.token_unrealized_pnl,
            total_pnl=profile.token_total_pnl,
            roi_percent=profile.token_roi_percent,
        )
    
    async def get_smart_money_wallets(
        self,
        label: Optional[WalletLabel] = None,
        min_pnl: float = 0.0,
        limit: int = 100,
    ) -> list[WalletProfile]:
        """Get stored smart money wallets."""
        wallets = self.storage.get_smart_money_wallets(
            label=label.value if label else None,
            min_pnl=min_pnl,
            limit=limit,
        )
        
        profiles = []
        for w in wallets:
            profile = WalletProfile(
                address=w["address"],
                primary_label=WalletLabel(w["primary_label"]),
                labels=[WalletLabel(l) for l in w.get("labels", [])],
                confidence_score=w.get("confidence_score", 0),
                sol_balance=w.get("sol_balance", 0),
                total_pnl=w.get("total_pnl", 0),
                win_rate=w.get("win_rate", 0),
                total_trades=w.get("total_trades", 0),
                first_seen_ts=w.get("first_seen_ts"),
                last_activity_ts=w.get("last_activity_ts"),
            )
            profiles.append(profile)
        
        return profiles
    
    async def get_top_traders(
        self,
        mint: str,
        top_n: int = 15,
        scan_txs: Optional[int] = 5000,
        save_to_db: bool = False,
        add_to_watchlist: bool = False,
    ) -> list[WalletProfile]:
        """
        Get top N most profitable traders for a token.
        
        This method:
        1. Scans pool transactions for the token
        2. Calculates realized + unrealized PnL for each wallet
        3. Returns top N wallets sorted by total PnL
        4. Optionally saves to database and adds to watchlist
        
        Args:
            mint: Token mint address
            top_n: Number of top traders to return (default 15)
            scan_txs: Number of transactions to scan (default 5000, None for ALL)
            save_to_db: Save wallet profiles to smart_money_wallets table
            add_to_watchlist: Also add wallets to the regular watchlist for tracking
            
        Returns:
            List of WalletProfile sorted by total PnL (highest first)
        """
        logger.info(f"Finding top {top_n} traders for token {mint[:8]}...")
        
        # Get token info
        pair = await self.dex.get_best_pair(mint)
        if not pair:
            raise ValueError(f"No trading pair found for {mint}")
        
        token_creation_ts = pair.created_at
        current_price = pair.price_native
        
        # Scan pool transactions
        scan_limit = scan_txs if scan_txs else 999999
        scan_msg = "ALL" if scan_txs is None else f"{scan_txs}"
        logger.info(f"Scanning {scan_msg} transactions from pool {pair.pair_address[:8]}...")
        swaps = await self.helius.extract_pool_swaps(
            pool_address=pair.pair_address,
            target_mint=mint,
            scan_txs=scan_limit,
        )
        
        if not swaps:
            logger.warning("No swap events found")
            return []
        
        logger.info(f"Found {len(swaps)} swap events")
        
        # Group swaps by wallet
        swaps_by_wallet: dict[str, list] = defaultdict(list)
        for swap in swaps:
            swaps_by_wallet[swap.user].append(swap)
        
        logger.info(f"Processing {len(swaps_by_wallet)} unique wallets...")
        
        # Build wallet profiles
        wallet_profiles: list[WalletProfile] = []
        
        # Process wallets in batches for efficiency
        wallet_addresses = list(swaps_by_wallet.keys())
        batch_size = 20
        
        for i in range(0, len(wallet_addresses), batch_size):
            batch = wallet_addresses[i:i + batch_size]
            
            tasks = [
                self._build_wallet_profile(
                    address=addr,
                    swaps=swaps_by_wallet[addr],
                    mint=mint,
                    current_price=current_price,
                    token_creation_ts=token_creation_ts,
                )
                for addr in batch
            ]
            
            profiles = await asyncio.gather(*tasks, return_exceptions=True)
            
            for profile in profiles:
                if isinstance(profile, WalletProfile):
                    # Classify the wallet
                    profile = self.classifier.classify(profile, token_creation_ts)
                    wallet_profiles.append(profile)
        
        # Sort by total PnL (realized + unrealized)
        wallet_profiles.sort(key=lambda w: w.token_total_pnl, reverse=True)
        
        # Get top N
        top_traders = wallet_profiles[:top_n]
        
        # Save to database if requested
        if save_to_db and top_traders:
            logger.info(f"Saving {len(top_traders)} wallets to database...")
            for profile in top_traders:
                self.storage.add_smart_money_wallet(
                    address=profile.address,
                    primary_label=profile.primary_label.value,
                    labels=[l.value for l in profile.labels],
                    confidence_score=profile.confidence_score,
                    sol_balance=profile.sol_balance,
                    total_pnl=profile.token_total_pnl,
                    total_realized_pnl=profile.token_realized_pnl,
                    win_rate=profile.win_rate,
                    total_trades=profile.total_trades,
                    winning_trades=profile.winning_trades,
                    tokens_traded=1,
                    first_seen_ts=profile.first_seen_ts,
                    last_activity_ts=profile.last_activity_ts,
                    is_monitored=add_to_watchlist,
                )
                
                # Store token-specific stats
                self.storage.add_wallet_token_stats(
                    wallet=profile.address,
                    token_mint=mint,
                    token_symbol=pair.base_symbol,
                    entry_ts=profile.token_entry_ts,
                    entry_price=profile.token_entry_price,
                    holdings=profile.token_holdings,
                    realized_pnl=profile.token_realized_pnl,
                    unrealized_pnl=profile.token_unrealized_pnl,
                    total_pnl=profile.token_total_pnl,
                    roi_percent=profile.token_roi_percent,
                )
        
        # Also add to regular watchlist if requested
        if add_to_watchlist and top_traders:
            logger.info(f"Adding {len(top_traders)} wallets to watchlist...")
            for profile in top_traders:
                self.storage.add_wallet(
                    address=profile.address,
                    label=f"top_trader_{pair.base_symbol}",
                    tags=["top_trader", pair.base_symbol.lower()],
                    notes=f"Top trader for {pair.base_symbol} with PnL: {profile.token_total_pnl:.4f} SOL",
                )
        
        logger.info(f"Found top {len(top_traders)} traders")
        return top_traders
    
    async def get_earliest_buyers(
        self,
        mint: str,
        top_n: int = 20,
        scan_txs: Optional[int] = None,
        save_to_db: bool = False,
    ) -> list[WalletProfile]:
        """
        Get the earliest buyers/investors of a token with their current PnL.
        
        Returns wallets sorted by first buy timestamp (earliest first).
        
        Args:
            mint: Token mint address
            top_n: Number of earliest buyers to return (default 20)
            scan_txs: Number of transactions to scan (None for ALL)
            save_to_db: Save wallet profiles to database
            
        Returns:
            List of WalletProfile sorted by entry time (earliest first)
        """
        logger.info(f"Finding {top_n} earliest buyers for token {mint[:8]}...")
        
        # Get token info
        pair = await self.dex.get_best_pair(mint)
        if not pair:
            raise ValueError(f"No trading pair found for {mint}")
        
        # Pool creation timestamp (in seconds)
        token_creation_ts = pair.created_at / 1000 if pair.created_at > 10**10 else pair.created_at
        current_price = pair.price_native
        
        # For earliest buyers, we want to go back to pool creation + buffer
        # Add 5 minutes buffer to catch the first trades
        stop_timestamp = int(token_creation_ts - 300) if scan_txs is None else None
        
        # Scan pool transactions with smart stopping
        scan_limit = scan_txs if scan_txs else 999999
        scan_msg = "ALL" if scan_txs is None else f"{scan_txs}"
        logger.info(f"Scanning {scan_msg} transactions from pool {pair.pair_address[:8]}...")
        if stop_timestamp:
            logger.info(f"Will auto-stop at pool creation time to save API credits")
        
        swaps = await self.helius.extract_pool_swaps(
            pool_address=pair.pair_address,
            target_mint=mint,
            scan_txs=scan_limit,
            stop_at_timestamp=stop_timestamp,
        )
        
        if not swaps:
            logger.warning("No swap events found")
            return []
        
        logger.info(f"Found {len(swaps)} swap events")
        
        # Group swaps by wallet and find first buy timestamp
        swaps_by_wallet: dict[str, list] = defaultdict(list)
        first_buy_ts: dict[str, int] = {}
        
        for swap in swaps:
            swaps_by_wallet[swap.user].append(swap)
            if swap.side == "BUY":
                if swap.user not in first_buy_ts:
                    first_buy_ts[swap.user] = swap.timestamp
                else:
                    first_buy_ts[swap.user] = min(first_buy_ts[swap.user], swap.timestamp)
        
        # Filter to only wallets that have bought
        buyer_addresses = [addr for addr in swaps_by_wallet.keys() if addr in first_buy_ts]
        
        # Sort by first buy time
        buyer_addresses.sort(key=lambda addr: first_buy_ts[addr])
        
        # Take top N earliest
        earliest_addresses = buyer_addresses[:top_n]
        
        logger.info(f"Processing {len(earliest_addresses)} earliest buyers...")
        
        # Build wallet profiles
        wallet_profiles: list[WalletProfile] = []
        
        # Process wallets in batches
        batch_size = 20
        for i in range(0, len(earliest_addresses), batch_size):
            batch = earliest_addresses[i:i + batch_size]
            
            tasks = [
                self._build_wallet_profile(
                    address=addr,
                    swaps=swaps_by_wallet[addr],
                    mint=mint,
                    current_price=current_price,
                    token_creation_ts=token_creation_ts,
                )
                for addr in batch
            ]
            
            profiles = await asyncio.gather(*tasks, return_exceptions=True)
            
            for profile in profiles:
                if isinstance(profile, WalletProfile):
                    # Classify the wallet
                    profile = self.classifier.classify(profile, token_creation_ts)
                    wallet_profiles.append(profile)
        
        # Save to database if requested
        if save_to_db and wallet_profiles:
            logger.info(f"Saving {len(wallet_profiles)} wallets to database...")
            for profile in wallet_profiles:
                self.storage.add_smart_money_wallet(
                    address=profile.address,
                    primary_label=profile.primary_label.value,
                    labels=[l.value for l in profile.labels],
                    confidence_score=profile.confidence_score,
                    sol_balance=profile.sol_balance,
                    total_pnl=profile.token_total_pnl,
                    total_realized_pnl=profile.token_realized_pnl,
                    win_rate=profile.win_rate,
                    total_trades=profile.total_trades,
                    winning_trades=profile.winning_trades,
                    tokens_traded=1,
                    first_seen_ts=profile.first_seen_ts,
                    last_activity_ts=profile.last_activity_ts,
                )
                
                # Store token-specific stats
                self.storage.add_wallet_token_stats(
                    wallet=profile.address,
                    token_mint=mint,
                    token_symbol=pair.base_symbol,
                    entry_ts=profile.token_entry_ts,
                    entry_price=profile.token_entry_price,
                    holdings=profile.token_holdings,
                    realized_pnl=profile.token_realized_pnl,
                    unrealized_pnl=profile.token_unrealized_pnl,
                    total_pnl=profile.token_total_pnl,
                    roi_percent=profile.token_roi_percent,
                )
        
        logger.info(f"Found {len(wallet_profiles)} earliest buyers")
        return wallet_profiles

    async def monitor_smart_money_activity(
        self,
        callback,
        labels: Optional[list[WalletLabel]] = None,
        min_pnl: float = 1.0,
    ) -> None:
        """
        Monitor activity of smart money wallets.
        Calls callback when activity is detected.
        """
        # Get wallets to monitor
        if labels:
            wallets = []
            for label in labels:
                wallets.extend(await self.get_smart_money_wallets(label=label, min_pnl=min_pnl))
        else:
            wallets = await self.get_smart_money_wallets(min_pnl=min_pnl)
        
        wallet_addresses = {w.address for w in wallets}
        
        logger.info(f"Monitoring {len(wallet_addresses)} smart money wallets")
        
        # This would integrate with the WebSocket listener in helius.py
        # For now, we'll use the callback pattern
        return wallet_addresses
