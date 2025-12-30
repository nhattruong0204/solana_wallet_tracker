"""
Profit and Loss calculation module with advanced metrics.

Features:
- FIFO cost basis calculation
- ROI and performance metrics
- Position tracking
- Unrealized/realized PnL separation
"""
from __future__ import annotations
from dataclasses import dataclass, field
from typing import List, Tuple, Optional
from datetime import datetime


@dataclass
class TradeLot:
    """Represents a purchase lot for FIFO calculation."""
    quantity: float
    cost_per_unit: float  # In quote currency
    total_cost: float
    timestamp: int
    tx_signature: str
    
    @property
    def remaining_qty(self) -> float:
        return self.quantity


@dataclass
class Position:
    """Represents a trading position in a token."""
    token_mint: str
    lots: List[TradeLot] = field(default_factory=list)
    
    # Running totals
    total_bought_qty: float = 0.0
    total_bought_cost: float = 0.0
    total_sold_qty: float = 0.0
    total_sold_proceeds: float = 0.0
    realized_pnl: float = 0.0
    
    @property
    def current_qty(self) -> float:
        """Current holdings based on FIFO lots."""
        return sum(lot.quantity for lot in self.lots)
    
    @property
    def remaining_cost_basis(self) -> float:
        """Total cost basis of remaining lots."""
        return sum(lot.total_cost for lot in self.lots)
    
    @property
    def avg_cost_per_unit(self) -> float:
        """Average cost per unit of remaining position."""
        qty = self.current_qty
        if qty <= 0:
            return 0.0
        return self.remaining_cost_basis / qty
    
    @property
    def total_avg_buy_price(self) -> float:
        """Average price of all purchases."""
        if self.total_bought_qty <= 0:
            return 0.0
        return self.total_bought_cost / self.total_bought_qty
    
    def add_buy(
        self,
        quantity: float,
        cost_per_unit: float,
        timestamp: int,
        tx_signature: str,
    ) -> None:
        """Record a buy transaction."""
        if quantity <= 0:
            return
        
        total_cost = quantity * cost_per_unit
        
        self.lots.append(TradeLot(
            quantity=quantity,
            cost_per_unit=cost_per_unit,
            total_cost=total_cost,
            timestamp=timestamp,
            tx_signature=tx_signature,
        ))
        
        self.total_bought_qty += quantity
        self.total_bought_cost += total_cost
    
    def add_sell(
        self,
        quantity: float,
        proceeds_per_unit: float,
        timestamp: int,
        tx_signature: str,
    ) -> float:
        """
        Record a sell transaction using FIFO.
        Returns the realized PnL from this sale.
        """
        if quantity <= 0 or not self.lots:
            return 0.0
        
        total_proceeds = quantity * proceeds_per_unit
        remaining = quantity
        cost_basis = 0.0
        
        # Process lots in FIFO order
        while remaining > 1e-12 and self.lots:
            lot = self.lots[0]
            
            take_qty = min(lot.quantity, remaining)
            take_cost = (take_qty / lot.quantity) * lot.total_cost if lot.quantity > 0 else 0
            
            cost_basis += take_cost
            lot.quantity -= take_qty
            lot.total_cost -= take_cost
            remaining -= take_qty
            
            # Remove exhausted lot
            if lot.quantity <= 1e-12:
                self.lots.pop(0)
        
        sale_pnl = total_proceeds - cost_basis
        
        self.total_sold_qty += quantity
        self.total_sold_proceeds += total_proceeds
        self.realized_pnl += sale_pnl
        
        return sale_pnl
    
    def calculate_unrealized_pnl(self, current_price: float) -> float:
        """Calculate unrealized PnL at current price."""
        current_value = self.current_qty * current_price
        return current_value - self.remaining_cost_basis
    
    def calculate_total_pnl(self, current_price: float) -> float:
        """Calculate total PnL (realized + unrealized)."""
        return self.realized_pnl + self.calculate_unrealized_pnl(current_price)


@dataclass
class PnLReport:
    """Comprehensive PnL report."""
    # Position info
    current_holdings: float
    avg_cost_basis: float  # Per unit
    total_cost_basis: float  # Remaining
    
    # Trade totals
    total_bought_qty: float
    total_bought_value: float
    total_sold_qty: float
    total_sold_value: float
    
    # PnL
    realized_pnl: float
    unrealized_pnl: float
    total_pnl: float
    
    # Metrics
    roi_percent: float  # Return on investment
    win_rate: Optional[float] = None  # Percentage of profitable sells
    
    # Price info
    current_price: float = 0.0
    avg_buy_price: float = 0.0
    avg_sell_price: float = 0.0
    
    # Timing
    first_buy_ts: Optional[int] = None
    last_trade_ts: Optional[int] = None
    
    @property
    def is_profitable(self) -> bool:
        return self.total_pnl > 0
    
    @property
    def multiple(self) -> float:
        """Return multiple (e.g., 2x, 10x)."""
        if self.total_cost_basis <= 0:
            return 0.0
        current_value = self.current_holdings * self.current_price
        total_value = current_value + self.total_sold_value
        return total_value / self.total_bought_value if self.total_bought_value > 0 else 0


def calculate_pnl(
    buys: List[Tuple[float, float, int, str]],  # (qty, price, timestamp, signature)
    sells: List[Tuple[float, float, int, str]],  # (qty, price, timestamp, signature)
    current_holdings: float,
    current_price: float,
    token_mint: str = "",
) -> PnLReport:
    """
    Calculate comprehensive PnL from trade history.
    
    Args:
        buys: List of (quantity, price_per_unit, timestamp, tx_signature)
        sells: List of (quantity, price_per_unit, timestamp, tx_signature)
        current_holdings: Current token balance (from chain)
        current_price: Current price per unit
        token_mint: Token address for position tracking
    
    Returns:
        PnLReport with all metrics
    """
    position = Position(token_mint=token_mint)
    
    # Combine and sort all trades by timestamp
    all_trades = []
    for qty, price, ts, sig in buys:
        all_trades.append(("BUY", qty, price, ts, sig))
    for qty, price, ts, sig in sells:
        all_trades.append(("SELL", qty, price, ts, sig))
    
    all_trades.sort(key=lambda x: x[3])  # Sort by timestamp
    
    first_buy_ts = None
    last_trade_ts = None
    profitable_sells = 0
    total_sells = 0
    
    # Process trades in chronological order
    for side, qty, price, ts, sig in all_trades:
        if qty <= 0:
            continue
        
        last_trade_ts = ts
        
        if side == "BUY":
            if first_buy_ts is None:
                first_buy_ts = ts
            position.add_buy(qty, price, ts, sig)
        else:
            pnl = position.add_sell(qty, price, ts, sig)
            total_sells += 1
            if pnl > 0:
                profitable_sells += 1
    
    # Calculate metrics
    unrealized = position.calculate_unrealized_pnl(current_price)
    total_pnl = position.realized_pnl + unrealized
    
    # ROI calculation
    if position.total_bought_cost > 0:
        total_returns = position.total_sold_proceeds + (current_holdings * current_price)
        roi = ((total_returns / position.total_bought_cost) - 1) * 100
    else:
        roi = 0.0
    
    # Average prices
    avg_buy = position.total_bought_cost / position.total_bought_qty if position.total_bought_qty > 0 else 0
    avg_sell = position.total_sold_proceeds / position.total_sold_qty if position.total_sold_qty > 0 else 0
    
    # Win rate
    win_rate = (profitable_sells / total_sells * 100) if total_sells > 0 else None
    
    return PnLReport(
        current_holdings=current_holdings,
        avg_cost_basis=position.avg_cost_per_unit,
        total_cost_basis=position.remaining_cost_basis,
        total_bought_qty=position.total_bought_qty,
        total_bought_value=position.total_bought_cost,
        total_sold_qty=position.total_sold_qty,
        total_sold_value=position.total_sold_proceeds,
        realized_pnl=position.realized_pnl,
        unrealized_pnl=unrealized,
        total_pnl=total_pnl,
        roi_percent=roi,
        win_rate=win_rate,
        current_price=current_price,
        avg_buy_price=avg_buy,
        avg_sell_price=avg_sell,
        first_buy_ts=first_buy_ts,
        last_trade_ts=last_trade_ts,
    )


def fifo_pnl(
    buys: List[Tuple[float, float]],   # (qty, cost_quote)
    sells: List[Tuple[float, float]],  # (qty, proceeds_quote)
    current_qty: float,
    current_price_in_quote: float,
) -> PnLReport:
    """
    Simplified FIFO PnL calculation (backwards compatible).
    
    This is a simpler interface that doesn't require timestamps.
    Assumes trades are already in chronological order.
    """
    # Convert to new format with dummy timestamps
    buys_extended = [(qty, cost/qty if qty > 0 else 0, i, f"buy_{i}") 
                     for i, (qty, cost) in enumerate(buys)]
    sells_extended = [(qty, proceeds/qty if qty > 0 else 0, len(buys) + i, f"sell_{i}") 
                      for i, (qty, proceeds) in enumerate(sells)]
    
    return calculate_pnl(
        buys=buys_extended,
        sells=sells_extended,
        current_holdings=current_qty,
        current_price=current_price_in_quote,
    )


class PositionTracker:
    """
    Track multiple positions across tokens.
    """
    
    def __init__(self):
        self._positions: dict[str, Position] = {}
    
    def get_position(self, token_mint: str) -> Position:
        """Get or create position for a token."""
        if token_mint not in self._positions:
            self._positions[token_mint] = Position(token_mint=token_mint)
        return self._positions[token_mint]
    
    def record_swap(
        self,
        token_mint: str,
        side: str,
        quantity: float,
        price: float,
        timestamp: int,
        tx_signature: str,
    ) -> Optional[float]:
        """
        Record a swap transaction.
        Returns realized PnL if it's a sell, None otherwise.
        """
        position = self.get_position(token_mint)
        
        if side == "BUY":
            position.add_buy(quantity, price, timestamp, tx_signature)
            return None
        elif side == "SELL":
            return position.add_sell(quantity, price, timestamp, tx_signature)
        
        return None
    
    def get_pnl_report(
        self,
        token_mint: str,
        current_holdings: float,
        current_price: float,
    ) -> PnLReport:
        """Generate PnL report for a token position."""
        position = self.get_position(token_mint)
        
        unrealized = position.calculate_unrealized_pnl(current_price)
        total_pnl = position.realized_pnl + unrealized
        
        # ROI calculation
        if position.total_bought_cost > 0:
            total_returns = position.total_sold_proceeds + (current_holdings * current_price)
            roi = ((total_returns / position.total_bought_cost) - 1) * 100
        else:
            roi = 0.0
        
        return PnLReport(
            current_holdings=current_holdings,
            avg_cost_basis=position.avg_cost_per_unit,
            total_cost_basis=position.remaining_cost_basis,
            total_bought_qty=position.total_bought_qty,
            total_bought_value=position.total_bought_cost,
            total_sold_qty=position.total_sold_qty,
            total_sold_value=position.total_sold_proceeds,
            realized_pnl=position.realized_pnl,
            unrealized_pnl=unrealized,
            total_pnl=total_pnl,
            roi_percent=roi,
            current_price=current_price,
        )
    
    def get_all_positions(self) -> dict[str, Position]:
        """Get all tracked positions."""
        return self._positions.copy()
