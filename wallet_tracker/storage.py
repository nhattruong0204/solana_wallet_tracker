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
            
            # Create indexes
            cur.execute("CREATE INDEX IF NOT EXISTS idx_swaps_wallet ON swaps(wallet)")
            cur.execute("CREATE INDEX IF NOT EXISTS idx_swaps_token ON swaps(token_mint)")
            cur.execute("CREATE INDEX IF NOT EXISTS idx_swaps_timestamp ON swaps(timestamp)")
            cur.execute("CREATE INDEX IF NOT EXISTS idx_pnl_wallet_token ON pnl_snapshots(wallet, token_mint)")
            cur.execute("CREATE INDEX IF NOT EXISTS idx_alerts_unsent ON alerts(is_sent) WHERE is_sent = 0")
    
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
