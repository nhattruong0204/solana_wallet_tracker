"""
Persistent storage module using SQLite for wallet tracking data.

Features:
- Wallet watchlist management
- Transaction history storage
- PnL snapshots
- Token metadata caching
"""
from __future__ import annotations
import sqlite3
import json
import logging
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Optional, Iterator
import threading

logger = logging.getLogger(__name__)


@dataclass
class WalletInfo:
    """Wallet information."""
    address: str
    label: Optional[str]
    first_seen_tx: Optional[str]
    first_seen_ts: Optional[int]
    tags: list[str]
    notes: Optional[str]
    is_active: bool
    created_at: datetime
    updated_at: datetime


@dataclass
class TrackedToken:
    """Token being tracked."""
    mint: str
    symbol: str
    name: str
    pool_address: Optional[str]
    dex: Optional[str]
    created_at: datetime
    is_active: bool


@dataclass
class SwapRecord:
    """Stored swap transaction."""
    signature: str
    timestamp: int
    wallet: str
    token_mint: str
    side: str
    base_amount: float
    quote_amount: float
    quote_symbol: str
    dex: str
    created_at: datetime


@dataclass
class PnLSnapshot:
    """Point-in-time PnL snapshot for a wallet+token."""
    wallet: str
    token_mint: str
    timestamp: int
    realized_pnl: float
    unrealized_pnl: float
    total_pnl: float
    current_holdings: float
    total_bought: float
    total_sold: float
    avg_buy_price: float
    current_price: float


class Storage:
    """
    SQLite-based storage for wallet tracker data.
    Thread-safe with connection pooling.
    """
    
    def __init__(self, db_path: Path):
        self.db_path = db_path
        self._local = threading.local()
        
        # Ensure directory exists
        db_path.parent.mkdir(parents=True, exist_ok=True)
        
        # Initialize schema
        self._init_schema()
    
    def _get_connection(self) -> sqlite3.Connection:
        """Get thread-local database connection."""
        if not hasattr(self._local, 'conn') or self._local.conn is None:
            self._local.conn = sqlite3.connect(
                self.db_path,
                check_same_thread=False,
                timeout=30.0,
            )
            self._local.conn.row_factory = sqlite3.Row
            # Enable WAL mode for better concurrent access
            self._local.conn.execute("PRAGMA journal_mode=WAL")
            self._local.conn.execute("PRAGMA synchronous=NORMAL")
        return self._local.conn
    
    @contextmanager
    def _cursor(self) -> Iterator[sqlite3.Cursor]:
        """Context manager for database cursor."""
        conn = self._get_connection()
        cursor = conn.cursor()
        try:
            yield cursor
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            cursor.close()
    
    def _init_schema(self) -> None:
        """Initialize database schema."""
        with self._cursor() as cur:
            # Wallets table
            cur.execute("""
                CREATE TABLE IF NOT EXISTS wallets (
                    address TEXT PRIMARY KEY,
                    label TEXT,
                    first_seen_tx TEXT,
                    first_seen_ts INTEGER,
                    tags TEXT DEFAULT '[]',
                    notes TEXT,
                    is_active INTEGER DEFAULT 1,
                    created_at TEXT DEFAULT CURRENT_TIMESTAMP,
                    updated_at TEXT DEFAULT CURRENT_TIMESTAMP
                )
            """)
            
            # Tracked tokens table
            cur.execute("""
                CREATE TABLE IF NOT EXISTS tracked_tokens (
                    mint TEXT PRIMARY KEY,
                    symbol TEXT,
                    name TEXT,
                    pool_address TEXT,
                    dex TEXT,
                    created_at TEXT DEFAULT CURRENT_TIMESTAMP,
                    is_active INTEGER DEFAULT 1
                )
            """)
            
            # Swaps table
            cur.execute("""
                CREATE TABLE IF NOT EXISTS swaps (
                    signature TEXT PRIMARY KEY,
                    timestamp INTEGER NOT NULL,
                    wallet TEXT NOT NULL,
                    token_mint TEXT NOT NULL,
                    side TEXT NOT NULL,
                    base_amount REAL NOT NULL,
                    quote_amount REAL NOT NULL,
                    quote_symbol TEXT DEFAULT 'SOL',
                    dex TEXT,
                    created_at TEXT DEFAULT CURRENT_TIMESTAMP,
                    FOREIGN KEY (wallet) REFERENCES wallets(address),
                    FOREIGN KEY (token_mint) REFERENCES tracked_tokens(mint)
                )
            """)
            
            # PnL snapshots table
            cur.execute("""
                CREATE TABLE IF NOT EXISTS pnl_snapshots (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    wallet TEXT NOT NULL,
                    token_mint TEXT NOT NULL,
                    timestamp INTEGER NOT NULL,
                    realized_pnl REAL,
                    unrealized_pnl REAL,
                    total_pnl REAL,
                    current_holdings REAL,
                    total_bought REAL,
                    total_sold REAL,
                    avg_buy_price REAL,
                    current_price REAL,
                    created_at TEXT DEFAULT CURRENT_TIMESTAMP,
                    FOREIGN KEY (wallet) REFERENCES wallets(address),
                    FOREIGN KEY (token_mint) REFERENCES tracked_tokens(mint)
                )
            """)
            
            # Alerts table
            cur.execute("""
                CREATE TABLE IF NOT EXISTS alerts (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    alert_type TEXT NOT NULL,
                    wallet TEXT,
                    token_mint TEXT,
                    message TEXT NOT NULL,
                    data TEXT,
                    is_sent INTEGER DEFAULT 0,
                    created_at TEXT DEFAULT CURRENT_TIMESTAMP
                )
            """)
            
            # Smart money wallets table
            cur.execute("""
                CREATE TABLE IF NOT EXISTS smart_money_wallets (
                    address TEXT PRIMARY KEY,
                    primary_label TEXT NOT NULL DEFAULT 'unknown',
                    labels TEXT DEFAULT '[]',
                    confidence_score REAL DEFAULT 0.0,
                    sol_balance REAL DEFAULT 0.0,
                    total_portfolio_value_usd REAL DEFAULT 0.0,
                    total_pnl REAL DEFAULT 0.0,
                    total_realized_pnl REAL DEFAULT 0.0,
                    win_rate REAL DEFAULT 0.0,
                    total_trades INTEGER DEFAULT 0,
                    winning_trades INTEGER DEFAULT 0,
                    tokens_traded INTEGER DEFAULT 0,
                    avg_trade_pnl REAL DEFAULT 0.0,
                    best_trade_pnl REAL DEFAULT 0.0,
                    first_seen_ts INTEGER,
                    last_activity_ts INTEGER,
                    notes TEXT,
                    custom_tags TEXT DEFAULT '[]',
                    is_monitored INTEGER DEFAULT 0,
                    created_at TEXT DEFAULT CURRENT_TIMESTAMP,
                    updated_at TEXT DEFAULT CURRENT_TIMESTAMP
                )
            """)
            
            # Wallet token stats table (per token performance)
            cur.execute("""
                CREATE TABLE IF NOT EXISTS wallet_token_stats (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    wallet TEXT NOT NULL,
                    token_mint TEXT NOT NULL,
                    token_symbol TEXT,
                    entry_ts INTEGER,
                    entry_price REAL DEFAULT 0.0,
                    exit_ts INTEGER,
                    exit_price REAL DEFAULT 0.0,
                    holdings REAL DEFAULT 0.0,
                    total_bought REAL DEFAULT 0.0,
                    total_sold REAL DEFAULT 0.0,
                    realized_pnl REAL DEFAULT 0.0,
                    unrealized_pnl REAL DEFAULT 0.0,
                    total_pnl REAL DEFAULT 0.0,
                    roi_percent REAL DEFAULT 0.0,
                    trade_count INTEGER DEFAULT 0,
                    is_active INTEGER DEFAULT 1,
                    created_at TEXT DEFAULT CURRENT_TIMESTAMP,
                    updated_at TEXT DEFAULT CURRENT_TIMESTAMP,
                    UNIQUE(wallet, token_mint)
                )
            """)
            
            # Wallet activity history
            cur.execute("""
                CREATE TABLE IF NOT EXISTS wallet_activity (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    wallet TEXT NOT NULL,
                    activity_type TEXT NOT NULL,
                    token_mint TEXT,
                    token_symbol TEXT,
                    side TEXT,
                    amount REAL,
                    value_sol REAL,
                    value_usd REAL,
                    tx_signature TEXT,
                    timestamp INTEGER NOT NULL,
                    created_at TEXT DEFAULT CURRENT_TIMESTAMP
                )
            """)
            
            # Create indexes
            cur.execute("CREATE INDEX IF NOT EXISTS idx_swaps_wallet ON swaps(wallet)")
            cur.execute("CREATE INDEX IF NOT EXISTS idx_swaps_token ON swaps(token_mint)")
            cur.execute("CREATE INDEX IF NOT EXISTS idx_swaps_timestamp ON swaps(timestamp)")
            cur.execute("CREATE INDEX IF NOT EXISTS idx_pnl_wallet_token ON pnl_snapshots(wallet, token_mint)")
            cur.execute("CREATE INDEX IF NOT EXISTS idx_alerts_unsent ON alerts(is_sent) WHERE is_sent = 0")
            cur.execute("CREATE INDEX IF NOT EXISTS idx_smart_money_label ON smart_money_wallets(primary_label)")
            cur.execute("CREATE INDEX IF NOT EXISTS idx_smart_money_pnl ON smart_money_wallets(total_pnl)")
            cur.execute("CREATE INDEX IF NOT EXISTS idx_smart_money_monitored ON smart_money_wallets(is_monitored)")
            cur.execute("CREATE INDEX IF NOT EXISTS idx_wallet_token_stats ON wallet_token_stats(wallet, token_mint)")
            cur.execute("CREATE INDEX IF NOT EXISTS idx_wallet_activity_wallet ON wallet_activity(wallet)")
            cur.execute("CREATE INDEX IF NOT EXISTS idx_wallet_activity_ts ON wallet_activity(timestamp)")
    
    # ========== Wallet Operations ==========
    
    def add_wallet(
        self,
        address: str,
        label: Optional[str] = None,
        tags: Optional[list[str]] = None,
        notes: Optional[str] = None,
    ) -> WalletInfo:
        """Add a wallet to the watchlist."""
        tags_json = json.dumps(tags or [])
        
        with self._cursor() as cur:
            cur.execute("""
                INSERT INTO wallets (address, label, tags, notes)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(address) DO UPDATE SET
                    label = COALESCE(excluded.label, wallets.label),
                    tags = excluded.tags,
                    notes = COALESCE(excluded.notes, wallets.notes),
                    is_active = 1,
                    updated_at = CURRENT_TIMESTAMP
            """, (address, label, tags_json, notes))
        
        return self.get_wallet(address)
    
    def get_wallet(self, address: str) -> Optional[WalletInfo]:
        """Get wallet information."""
        with self._cursor() as cur:
            cur.execute("SELECT * FROM wallets WHERE address = ?", (address,))
            row = cur.fetchone()
            
            if not row:
                return None
            
            return WalletInfo(
                address=row["address"],
                label=row["label"],
                first_seen_tx=row["first_seen_tx"],
                first_seen_ts=row["first_seen_ts"],
                tags=json.loads(row["tags"] or "[]"),
                notes=row["notes"],
                is_active=bool(row["is_active"]),
                created_at=datetime.fromisoformat(row["created_at"]),
                updated_at=datetime.fromisoformat(row["updated_at"]),
            )
    
    def get_active_wallets(self) -> list[WalletInfo]:
        """Get all active wallets."""
        with self._cursor() as cur:
            cur.execute("SELECT * FROM wallets WHERE is_active = 1")
            rows = cur.fetchall()
            
            return [
                WalletInfo(
                    address=row["address"],
                    label=row["label"],
                    first_seen_tx=row["first_seen_tx"],
                    first_seen_ts=row["first_seen_ts"],
                    tags=json.loads(row["tags"] or "[]"),
                    notes=row["notes"],
                    is_active=bool(row["is_active"]),
                    created_at=datetime.fromisoformat(row["created_at"]),
                    updated_at=datetime.fromisoformat(row["updated_at"]),
                )
                for row in rows
            ]
    
    def remove_wallet(self, address: str) -> bool:
        """Remove a wallet from the watchlist (soft delete)."""
        with self._cursor() as cur:
            cur.execute("""
                UPDATE wallets SET is_active = 0, updated_at = CURRENT_TIMESTAMP
                WHERE address = ?
            """, (address,))
            return cur.rowcount > 0
    
    def update_wallet_first_seen(
        self,
        address: str,
        tx_signature: str,
        timestamp: int,
    ) -> None:
        """Update wallet's first seen transaction."""
        with self._cursor() as cur:
            cur.execute("""
                UPDATE wallets 
                SET first_seen_tx = ?, first_seen_ts = ?, updated_at = CURRENT_TIMESTAMP
                WHERE address = ? AND (first_seen_ts IS NULL OR first_seen_ts > ?)
            """, (tx_signature, timestamp, address, timestamp))
    
    # ========== Token Operations ==========
    
    def add_tracked_token(
        self,
        mint: str,
        symbol: str,
        name: str,
        pool_address: Optional[str] = None,
        dex: Optional[str] = None,
    ) -> TrackedToken:
        """Add a token to track."""
        with self._cursor() as cur:
            cur.execute("""
                INSERT INTO tracked_tokens (mint, symbol, name, pool_address, dex)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(mint) DO UPDATE SET
                    symbol = excluded.symbol,
                    name = excluded.name,
                    pool_address = COALESCE(excluded.pool_address, tracked_tokens.pool_address),
                    dex = COALESCE(excluded.dex, tracked_tokens.dex),
                    is_active = 1
            """, (mint, symbol, name, pool_address, dex))
        
        return self.get_tracked_token(mint)
    
    def get_tracked_token(self, mint: str) -> Optional[TrackedToken]:
        """Get tracked token information."""
        with self._cursor() as cur:
            cur.execute("SELECT * FROM tracked_tokens WHERE mint = ?", (mint,))
            row = cur.fetchone()
            
            if not row:
                return None
            
            return TrackedToken(
                mint=row["mint"],
                symbol=row["symbol"],
                name=row["name"],
                pool_address=row["pool_address"],
                dex=row["dex"],
                created_at=datetime.fromisoformat(row["created_at"]),
                is_active=bool(row["is_active"]),
            )
    
    def get_active_tokens(self) -> list[TrackedToken]:
        """Get all actively tracked tokens."""
        with self._cursor() as cur:
            cur.execute("SELECT * FROM tracked_tokens WHERE is_active = 1")
            rows = cur.fetchall()
            
            return [
                TrackedToken(
                    mint=row["mint"],
                    symbol=row["symbol"],
                    name=row["name"],
                    pool_address=row["pool_address"],
                    dex=row["dex"],
                    created_at=datetime.fromisoformat(row["created_at"]),
                    is_active=bool(row["is_active"]),
                )
                for row in rows
            ]
    
    # ========== Swap Operations ==========
    
    def add_swap(
        self,
        signature: str,
        timestamp: int,
        wallet: str,
        token_mint: str,
        side: str,
        base_amount: float,
        quote_amount: float,
        quote_symbol: str = "SOL",
        dex: Optional[str] = None,
    ) -> bool:
        """Add a swap transaction. Returns True if inserted (not duplicate)."""
        try:
            with self._cursor() as cur:
                cur.execute("""
                    INSERT INTO swaps (signature, timestamp, wallet, token_mint, side, 
                                      base_amount, quote_amount, quote_symbol, dex)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(signature) DO NOTHING
                """, (signature, timestamp, wallet, token_mint, side, 
                      base_amount, quote_amount, quote_symbol, dex))
                return cur.rowcount > 0
        except Exception as e:
            logger.error(f"Failed to add swap {signature}: {e}")
            return False
    
    def get_wallet_swaps(
        self,
        wallet: str,
        token_mint: Optional[str] = None,
        limit: int = 100,
    ) -> list[SwapRecord]:
        """Get swaps for a wallet."""
        with self._cursor() as cur:
            if token_mint:
                cur.execute("""
                    SELECT * FROM swaps 
                    WHERE wallet = ? AND token_mint = ?
                    ORDER BY timestamp DESC
                    LIMIT ?
                """, (wallet, token_mint, limit))
            else:
                cur.execute("""
                    SELECT * FROM swaps 
                    WHERE wallet = ?
                    ORDER BY timestamp DESC
                    LIMIT ?
                """, (wallet, limit))
            
            rows = cur.fetchall()
            
            return [
                SwapRecord(
                    signature=row["signature"],
                    timestamp=row["timestamp"],
                    wallet=row["wallet"],
                    token_mint=row["token_mint"],
                    side=row["side"],
                    base_amount=row["base_amount"],
                    quote_amount=row["quote_amount"],
                    quote_symbol=row["quote_symbol"],
                    dex=row["dex"],
                    created_at=datetime.fromisoformat(row["created_at"]),
                )
                for row in rows
            ]
    
    def get_token_swaps(
        self,
        token_mint: str,
        since_timestamp: Optional[int] = None,
        limit: int = 1000,
    ) -> list[SwapRecord]:
        """Get all swaps for a token."""
        with self._cursor() as cur:
            if since_timestamp:
                cur.execute("""
                    SELECT * FROM swaps 
                    WHERE token_mint = ? AND timestamp >= ?
                    ORDER BY timestamp ASC
                    LIMIT ?
                """, (token_mint, since_timestamp, limit))
            else:
                cur.execute("""
                    SELECT * FROM swaps 
                    WHERE token_mint = ?
                    ORDER BY timestamp ASC
                    LIMIT ?
                """, (token_mint, limit))
            
            rows = cur.fetchall()
            
            return [
                SwapRecord(
                    signature=row["signature"],
                    timestamp=row["timestamp"],
                    wallet=row["wallet"],
                    token_mint=row["token_mint"],
                    side=row["side"],
                    base_amount=row["base_amount"],
                    quote_amount=row["quote_amount"],
                    quote_symbol=row["quote_symbol"],
                    dex=row["dex"],
                    created_at=datetime.fromisoformat(row["created_at"]),
                )
                for row in rows
            ]
    
    def get_earliest_buyers(
        self,
        token_mint: str,
        limit: int = 50,
    ) -> list[tuple[str, int, float]]:
        """Get earliest buyers for a token. Returns (wallet, first_buy_ts, total_bought)."""
        with self._cursor() as cur:
            cur.execute("""
                SELECT wallet, MIN(timestamp) as first_buy_ts, SUM(base_amount) as total_bought
                FROM swaps
                WHERE token_mint = ? AND side = 'BUY'
                GROUP BY wallet
                ORDER BY first_buy_ts ASC
                LIMIT ?
            """, (token_mint, limit))
            
            return [(row[0], row[1], row[2]) for row in cur.fetchall()]
    
    # ========== PnL Operations ==========
    
    def save_pnl_snapshot(self, snapshot: PnLSnapshot) -> None:
        """Save a PnL snapshot."""
        with self._cursor() as cur:
            cur.execute("""
                INSERT INTO pnl_snapshots (
                    wallet, token_mint, timestamp, realized_pnl, unrealized_pnl,
                    total_pnl, current_holdings, total_bought, total_sold,
                    avg_buy_price, current_price
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                snapshot.wallet, snapshot.token_mint, snapshot.timestamp,
                snapshot.realized_pnl, snapshot.unrealized_pnl, snapshot.total_pnl,
                snapshot.current_holdings, snapshot.total_bought, snapshot.total_sold,
                snapshot.avg_buy_price, snapshot.current_price
            ))
    
    def get_latest_pnl(
        self,
        wallet: str,
        token_mint: str,
    ) -> Optional[PnLSnapshot]:
        """Get most recent PnL snapshot for a wallet+token."""
        with self._cursor() as cur:
            cur.execute("""
                SELECT * FROM pnl_snapshots
                WHERE wallet = ? AND token_mint = ?
                ORDER BY timestamp DESC
                LIMIT 1
            """, (wallet, token_mint))
            
            row = cur.fetchone()
            if not row:
                return None
            
            return PnLSnapshot(
                wallet=row["wallet"],
                token_mint=row["token_mint"],
                timestamp=row["timestamp"],
                realized_pnl=row["realized_pnl"],
                unrealized_pnl=row["unrealized_pnl"],
                total_pnl=row["total_pnl"],
                current_holdings=row["current_holdings"],
                total_bought=row["total_bought"],
                total_sold=row["total_sold"],
                avg_buy_price=row["avg_buy_price"],
                current_price=row["current_price"],
            )
    
    def get_top_profitable_wallets(
        self,
        token_mint: str,
        limit: int = 20,
    ) -> list[PnLSnapshot]:
        """Get wallets with highest profit for a token."""
        with self._cursor() as cur:
            # Get latest snapshot for each wallet, ranked by total_pnl
            cur.execute("""
                SELECT p.* FROM pnl_snapshots p
                INNER JOIN (
                    SELECT wallet, MAX(timestamp) as max_ts
                    FROM pnl_snapshots
                    WHERE token_mint = ?
                    GROUP BY wallet
                ) latest ON p.wallet = latest.wallet AND p.timestamp = latest.max_ts
                WHERE p.token_mint = ?
                ORDER BY p.total_pnl DESC
                LIMIT ?
            """, (token_mint, token_mint, limit))
            
            rows = cur.fetchall()
            
            return [
                PnLSnapshot(
                    wallet=row["wallet"],
                    token_mint=row["token_mint"],
                    timestamp=row["timestamp"],
                    realized_pnl=row["realized_pnl"],
                    unrealized_pnl=row["unrealized_pnl"],
                    total_pnl=row["total_pnl"],
                    current_holdings=row["current_holdings"],
                    total_bought=row["total_bought"],
                    total_sold=row["total_sold"],
                    avg_buy_price=row["avg_buy_price"],
                    current_price=row["current_price"],
                )
                for row in rows
            ]
    
    # ========== Alert Operations ==========
    
    def add_alert(
        self,
        alert_type: str,
        message: str,
        wallet: Optional[str] = None,
        token_mint: Optional[str] = None,
        data: Optional[dict] = None,
    ) -> int:
        """Add an alert. Returns alert ID."""
        with self._cursor() as cur:
            cur.execute("""
                INSERT INTO alerts (alert_type, wallet, token_mint, message, data)
                VALUES (?, ?, ?, ?, ?)
            """, (alert_type, wallet, token_mint, message, json.dumps(data) if data else None))
            return cur.lastrowid
    
    def get_unsent_alerts(self, limit: int = 50) -> list[dict]:
        """Get unsent alerts."""
        with self._cursor() as cur:
            cur.execute("""
                SELECT * FROM alerts WHERE is_sent = 0
                ORDER BY created_at ASC
                LIMIT ?
            """, (limit,))
            
            return [
                {
                    "id": row["id"],
                    "alert_type": row["alert_type"],
                    "wallet": row["wallet"],
                    "token_mint": row["token_mint"],
                    "message": row["message"],
                    "data": json.loads(row["data"]) if row["data"] else None,
                    "created_at": row["created_at"],
                }
                for row in cur.fetchall()
            ]
    
    def mark_alert_sent(self, alert_id: int) -> None:
        """Mark an alert as sent."""
        with self._cursor() as cur:
            cur.execute("""
                UPDATE alerts SET is_sent = 1 WHERE id = ?
            """, (alert_id,))
    
    # ========== Utility ==========
    
    def close(self) -> None:
        """Close database connection."""
        if hasattr(self._local, 'conn') and self._local.conn:
            self._local.conn.close()
            self._local.conn = None
    
    def vacuum(self) -> None:
        """Optimize database."""
        with self._cursor() as cur:
            cur.execute("VACUUM")
    
    # ========== Smart Money Operations ==========
    
    def add_smart_money_wallet(
        self,
        address: str,
        primary_label: str = "unknown",
        labels: Optional[list[str]] = None,
        confidence_score: float = 0.0,
        sol_balance: float = 0.0,
        total_portfolio_value_usd: float = 0.0,
        total_pnl: float = 0.0,
        total_realized_pnl: float = 0.0,
        win_rate: float = 0.0,
        total_trades: int = 0,
        winning_trades: int = 0,
        tokens_traded: int = 0,
        first_seen_ts: Optional[int] = None,
        last_activity_ts: Optional[int] = None,
        notes: Optional[str] = None,
        is_monitored: bool = False,
    ) -> None:
        """Add or update a smart money wallet."""
        labels_json = json.dumps(labels or [])
        
        with self._cursor() as cur:
            cur.execute("""
                INSERT INTO smart_money_wallets (
                    address, primary_label, labels, confidence_score,
                    sol_balance, total_portfolio_value_usd, total_pnl,
                    total_realized_pnl, win_rate, total_trades, winning_trades,
                    tokens_traded, first_seen_ts, last_activity_ts, notes, is_monitored
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(address) DO UPDATE SET
                    primary_label = excluded.primary_label,
                    labels = excluded.labels,
                    confidence_score = excluded.confidence_score,
                    sol_balance = excluded.sol_balance,
                    total_portfolio_value_usd = excluded.total_portfolio_value_usd,
                    total_pnl = excluded.total_pnl,
                    total_realized_pnl = excluded.total_realized_pnl,
                    win_rate = excluded.win_rate,
                    total_trades = excluded.total_trades,
                    winning_trades = excluded.winning_trades,
                    tokens_traded = excluded.tokens_traded,
                    first_seen_ts = COALESCE(smart_money_wallets.first_seen_ts, excluded.first_seen_ts),
                    last_activity_ts = MAX(COALESCE(smart_money_wallets.last_activity_ts, 0), COALESCE(excluded.last_activity_ts, 0)),
                    notes = COALESCE(excluded.notes, smart_money_wallets.notes),
                    is_monitored = MAX(smart_money_wallets.is_monitored, excluded.is_monitored),
                    updated_at = CURRENT_TIMESTAMP
            """, (
                address, primary_label, labels_json, confidence_score,
                sol_balance, total_portfolio_value_usd, total_pnl,
                total_realized_pnl, win_rate, total_trades, winning_trades,
                tokens_traded, first_seen_ts, last_activity_ts, notes,
                1 if is_monitored else 0
            ))
    
    def get_smart_money_wallet(self, address: str) -> Optional[dict]:
        """Get a smart money wallet by address."""
        with self._cursor() as cur:
            cur.execute("SELECT * FROM smart_money_wallets WHERE address = ?", (address,))
            row = cur.fetchone()
            
            if not row:
                return None
            
            return {
                "address": row["address"],
                "primary_label": row["primary_label"],
                "labels": json.loads(row["labels"] or "[]"),
                "confidence_score": row["confidence_score"],
                "sol_balance": row["sol_balance"],
                "total_portfolio_value_usd": row["total_portfolio_value_usd"],
                "total_pnl": row["total_pnl"],
                "total_realized_pnl": row["total_realized_pnl"],
                "win_rate": row["win_rate"],
                "total_trades": row["total_trades"],
                "winning_trades": row["winning_trades"],
                "tokens_traded": row["tokens_traded"],
                "first_seen_ts": row["first_seen_ts"],
                "last_activity_ts": row["last_activity_ts"],
                "notes": row["notes"],
                "is_monitored": bool(row["is_monitored"]),
                "created_at": row["created_at"],
                "updated_at": row["updated_at"],
            }
    
    def get_smart_money_wallets(
        self,
        label: Optional[str] = None,
        min_pnl: float = 0.0,
        is_monitored: Optional[bool] = None,
        limit: int = 100,
        order_by: str = "total_pnl",
    ) -> list[dict]:
        """Get smart money wallets with filters."""
        with self._cursor() as cur:
            conditions = ["1=1"]
            params = []
            
            if label:
                conditions.append("primary_label = ?")
                params.append(label)
            
            if min_pnl > 0:
                conditions.append("total_pnl >= ?")
                params.append(min_pnl)
            
            if is_monitored is not None:
                conditions.append("is_monitored = ?")
                params.append(1 if is_monitored else 0)
            
            where_clause = " AND ".join(conditions)
            
            # Validate order_by to prevent SQL injection
            valid_order = ["total_pnl", "win_rate", "total_trades", "sol_balance", "last_activity_ts"]
            if order_by not in valid_order:
                order_by = "total_pnl"
            
            params.append(limit)
            
            cur.execute(f"""
                SELECT * FROM smart_money_wallets
                WHERE {where_clause}
                ORDER BY {order_by} DESC
                LIMIT ?
            """, params)
            
            rows = cur.fetchall()
            
            return [
                {
                    "address": row["address"],
                    "primary_label": row["primary_label"],
                    "labels": json.loads(row["labels"] or "[]"),
                    "confidence_score": row["confidence_score"],
                    "sol_balance": row["sol_balance"],
                    "total_portfolio_value_usd": row["total_portfolio_value_usd"],
                    "total_pnl": row["total_pnl"],
                    "total_realized_pnl": row["total_realized_pnl"],
                    "win_rate": row["win_rate"],
                    "total_trades": row["total_trades"],
                    "winning_trades": row["winning_trades"],
                    "tokens_traded": row["tokens_traded"],
                    "first_seen_ts": row["first_seen_ts"],
                    "last_activity_ts": row["last_activity_ts"],
                    "is_monitored": bool(row["is_monitored"]),
                }
                for row in rows
            ]
    
    def set_wallet_monitored(self, address: str, is_monitored: bool) -> None:
        """Set whether a wallet should be monitored."""
        with self._cursor() as cur:
            cur.execute("""
                UPDATE smart_money_wallets
                SET is_monitored = ?, updated_at = CURRENT_TIMESTAMP
                WHERE address = ?
            """, (1 if is_monitored else 0, address))
    
    def update_wallet_label(
        self,
        address: str,
        primary_label: str,
        labels: Optional[list[str]] = None,
    ) -> None:
        """Update wallet classification labels."""
        with self._cursor() as cur:
            if labels:
                cur.execute("""
                    UPDATE smart_money_wallets
                    SET primary_label = ?, labels = ?, updated_at = CURRENT_TIMESTAMP
                    WHERE address = ?
                """, (primary_label, json.dumps(labels), address))
            else:
                cur.execute("""
                    UPDATE smart_money_wallets
                    SET primary_label = ?, updated_at = CURRENT_TIMESTAMP
                    WHERE address = ?
                """, (primary_label, address))
    
    # ========== Wallet Token Stats ==========
    
    def add_wallet_token_stats(
        self,
        wallet: str,
        token_mint: str,
        token_symbol: Optional[str] = None,
        entry_ts: Optional[int] = None,
        entry_price: float = 0.0,
        exit_ts: Optional[int] = None,
        exit_price: float = 0.0,
        holdings: float = 0.0,
        total_bought: float = 0.0,
        total_sold: float = 0.0,
        realized_pnl: float = 0.0,
        unrealized_pnl: float = 0.0,
        total_pnl: float = 0.0,
        roi_percent: float = 0.0,
        trade_count: int = 0,
    ) -> None:
        """Add or update wallet token statistics."""
        with self._cursor() as cur:
            cur.execute("""
                INSERT INTO wallet_token_stats (
                    wallet, token_mint, token_symbol, entry_ts, entry_price,
                    exit_ts, exit_price, holdings, total_bought, total_sold,
                    realized_pnl, unrealized_pnl, total_pnl, roi_percent, trade_count
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(wallet, token_mint) DO UPDATE SET
                    token_symbol = COALESCE(excluded.token_symbol, wallet_token_stats.token_symbol),
                    entry_ts = COALESCE(wallet_token_stats.entry_ts, excluded.entry_ts),
                    entry_price = CASE WHEN wallet_token_stats.entry_price = 0 THEN excluded.entry_price ELSE wallet_token_stats.entry_price END,
                    exit_ts = excluded.exit_ts,
                    exit_price = excluded.exit_price,
                    holdings = excluded.holdings,
                    total_bought = excluded.total_bought,
                    total_sold = excluded.total_sold,
                    realized_pnl = excluded.realized_pnl,
                    unrealized_pnl = excluded.unrealized_pnl,
                    total_pnl = excluded.total_pnl,
                    roi_percent = excluded.roi_percent,
                    trade_count = excluded.trade_count,
                    is_active = CASE WHEN excluded.holdings > 0 THEN 1 ELSE 0 END,
                    updated_at = CURRENT_TIMESTAMP
            """, (
                wallet, token_mint, token_symbol, entry_ts, entry_price,
                exit_ts, exit_price, holdings, total_bought, total_sold,
                realized_pnl, unrealized_pnl, total_pnl, roi_percent, trade_count
            ))
    
    def get_wallet_token_stats(
        self,
        wallet: str,
        token_mint: Optional[str] = None,
    ) -> list[dict]:
        """Get wallet's token statistics."""
        with self._cursor() as cur:
            if token_mint:
                cur.execute("""
                    SELECT * FROM wallet_token_stats
                    WHERE wallet = ? AND token_mint = ?
                """, (wallet, token_mint))
            else:
                cur.execute("""
                    SELECT * FROM wallet_token_stats
                    WHERE wallet = ?
                    ORDER BY total_pnl DESC
                """, (wallet,))
            
            rows = cur.fetchall()
            
            return [
                {
                    "wallet": row["wallet"],
                    "token_mint": row["token_mint"],
                    "token_symbol": row["token_symbol"],
                    "entry_ts": row["entry_ts"],
                    "entry_price": row["entry_price"],
                    "exit_ts": row["exit_ts"],
                    "exit_price": row["exit_price"],
                    "holdings": row["holdings"],
                    "total_bought": row["total_bought"],
                    "total_sold": row["total_sold"],
                    "realized_pnl": row["realized_pnl"],
                    "unrealized_pnl": row["unrealized_pnl"],
                    "total_pnl": row["total_pnl"],
                    "roi_percent": row["roi_percent"],
                    "trade_count": row["trade_count"],
                    "is_active": bool(row["is_active"]),
                }
                for row in rows
            ]
    
    def get_top_wallets_for_token(
        self,
        token_mint: str,
        order_by: str = "total_pnl",
        limit: int = 15,
    ) -> list[dict]:
        """Get top wallets for a specific token."""
        with self._cursor() as cur:
            # Validate order_by
            valid_order = ["total_pnl", "holdings", "roi_percent", "entry_ts", "realized_pnl"]
            if order_by not in valid_order:
                order_by = "total_pnl"
            
            order_dir = "ASC" if order_by == "entry_ts" else "DESC"
            
            cur.execute(f"""
                SELECT wts.*, smw.primary_label, smw.labels, smw.sol_balance, 
                       smw.confidence_score, smw.win_rate as wallet_win_rate
                FROM wallet_token_stats wts
                LEFT JOIN smart_money_wallets smw ON wts.wallet = smw.address
                WHERE wts.token_mint = ?
                ORDER BY wts.{order_by} {order_dir}
                LIMIT ?
            """, (token_mint, limit))
            
            rows = cur.fetchall()
            
            return [
                {
                    "wallet": row["wallet"],
                    "token_mint": row["token_mint"],
                    "token_symbol": row["token_symbol"],
                    "entry_ts": row["entry_ts"],
                    "entry_price": row["entry_price"],
                    "holdings": row["holdings"],
                    "total_bought": row["total_bought"],
                    "total_sold": row["total_sold"],
                    "realized_pnl": row["realized_pnl"],
                    "unrealized_pnl": row["unrealized_pnl"],
                    "total_pnl": row["total_pnl"],
                    "roi_percent": row["roi_percent"],
                    "trade_count": row["trade_count"],
                    "primary_label": row["primary_label"] or "unknown",
                    "labels": json.loads(row["labels"] or "[]") if row["labels"] else [],
                    "sol_balance": row["sol_balance"] or 0,
                    "confidence_score": row["confidence_score"] or 0,
                    "wallet_win_rate": row["wallet_win_rate"] or 0,
                }
                for row in rows
            ]
    
    # ========== Wallet Activity ==========
    
    def add_wallet_activity(
        self,
        wallet: str,
        activity_type: str,
        timestamp: int,
        token_mint: Optional[str] = None,
        token_symbol: Optional[str] = None,
        side: Optional[str] = None,
        amount: float = 0.0,
        value_sol: float = 0.0,
        value_usd: float = 0.0,
        tx_signature: Optional[str] = None,
    ) -> int:
        """Record wallet activity."""
        with self._cursor() as cur:
            cur.execute("""
                INSERT INTO wallet_activity (
                    wallet, activity_type, token_mint, token_symbol,
                    side, amount, value_sol, value_usd, tx_signature, timestamp
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                wallet, activity_type, token_mint, token_symbol,
                side, amount, value_sol, value_usd, tx_signature, timestamp
            ))
            return cur.lastrowid
    
    def get_wallet_activity(
        self,
        wallet: str,
        since_ts: Optional[int] = None,
        activity_type: Optional[str] = None,
        limit: int = 100,
    ) -> list[dict]:
        """Get wallet activity history."""
        with self._cursor() as cur:
            conditions = ["wallet = ?"]
            params = [wallet]
            
            if since_ts:
                conditions.append("timestamp >= ?")
                params.append(since_ts)
            
            if activity_type:
                conditions.append("activity_type = ?")
                params.append(activity_type)
            
            where_clause = " AND ".join(conditions)
            params.append(limit)
            
            cur.execute(f"""
                SELECT * FROM wallet_activity
                WHERE {where_clause}
                ORDER BY timestamp DESC
                LIMIT ?
            """, params)
            
            rows = cur.fetchall()
            
            return [
                {
                    "id": row["id"],
                    "wallet": row["wallet"],
                    "activity_type": row["activity_type"],
                    "token_mint": row["token_mint"],
                    "token_symbol": row["token_symbol"],
                    "side": row["side"],
                    "amount": row["amount"],
                    "value_sol": row["value_sol"],
                    "value_usd": row["value_usd"],
                    "tx_signature": row["tx_signature"],
                    "timestamp": row["timestamp"],
                }
                for row in rows
            ]
    
    def get_recent_smart_money_activity(
        self,
        since_ts: Optional[int] = None,
        labels: Optional[list[str]] = None,
        limit: int = 50,
    ) -> list[dict]:
        """Get recent activity from smart money wallets."""
        with self._cursor() as cur:
            conditions = ["1=1"]
            params = []
            
            if since_ts:
                conditions.append("wa.timestamp >= ?")
                params.append(since_ts)
            
            if labels:
                placeholders = ",".join(["?" for _ in labels])
                conditions.append(f"smw.primary_label IN ({placeholders})")
                params.extend(labels)
            
            where_clause = " AND ".join(conditions)
            params.append(limit)
            
            cur.execute(f"""
                SELECT wa.*, smw.primary_label, smw.total_pnl as wallet_total_pnl,
                       smw.win_rate as wallet_win_rate, smw.sol_balance
                FROM wallet_activity wa
                INNER JOIN smart_money_wallets smw ON wa.wallet = smw.address
                WHERE {where_clause}
                ORDER BY wa.timestamp DESC
                LIMIT ?
            """, params)
            
            rows = cur.fetchall()
            
            return [
                {
                    "wallet": row["wallet"],
                    "activity_type": row["activity_type"],
                    "token_mint": row["token_mint"],
                    "token_symbol": row["token_symbol"],
                    "side": row["side"],
                    "amount": row["amount"],
                    "value_sol": row["value_sol"],
                    "value_usd": row["value_usd"],
                    "tx_signature": row["tx_signature"],
                    "timestamp": row["timestamp"],
                    "wallet_label": row["primary_label"],
                    "wallet_total_pnl": row["wallet_total_pnl"],
                    "wallet_win_rate": row["wallet_win_rate"],
                    "wallet_sol_balance": row["sol_balance"],
                }
                for row in rows
            ]
    
    def get_monitored_wallets(self) -> list[str]:
        """Get list of wallet addresses that are being monitored."""
        with self._cursor() as cur:
            cur.execute("""
                SELECT address FROM smart_money_wallets
                WHERE is_monitored = 1
            """)
            return [row["address"] for row in cur.fetchall()]
    
    def get_smart_money_stats(self) -> dict:
        """Get aggregated smart money statistics."""
        with self._cursor() as cur:
            cur.execute("""
                SELECT 
                    COUNT(*) as total_wallets,
                    SUM(total_pnl) as total_pnl,
                    AVG(total_pnl) as avg_pnl,
                    AVG(win_rate) as avg_win_rate,
                    SUM(total_trades) as total_trades,
                    COUNT(CASE WHEN is_monitored = 1 THEN 1 END) as monitored_count
                FROM smart_money_wallets
            """)
            row = cur.fetchone()
            
            # Get counts by label
            cur.execute("""
                SELECT primary_label, COUNT(*) as count
                FROM smart_money_wallets
                GROUP BY primary_label
            """)
            labels = {r["primary_label"]: r["count"] for r in cur.fetchall()}
            
            return {
                "total_wallets": row["total_wallets"] or 0,
                "total_pnl": row["total_pnl"] or 0,
                "avg_pnl": row["avg_pnl"] or 0,
                "avg_win_rate": row["avg_win_rate"] or 0,
                "total_trades": row["total_trades"] or 0,
                "monitored_count": row["monitored_count"] or 0,
                "by_label": labels,
            }
