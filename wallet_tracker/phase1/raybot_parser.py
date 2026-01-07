"""
Specialized parser for Ray Bot messages (ray_blue_bot, ray_pearl_bot, etc.)

Extracts detailed trade information including:
- Action (BUY/SELL)
- Wallet label and address
- Token symbol and address
- Swap amounts and USD values
- Market cap, holdings, PnL
- Transaction signature
- DEX used
"""
from __future__ import annotations
import re
import logging
from dataclasses import dataclass, field
from typing import Optional
from enum import Enum

logger = logging.getLogger(__name__)


class TradeAction(str, Enum):
    BUY = "buy"
    SELL = "sell"
    UNKNOWN = "unknown"


@dataclass
class TokenInfo:
    """Token information extracted from message."""
    symbol: str
    address: str
    name: Optional[str] = None
    market_cap: Optional[float] = None  # In USD
    market_cap_str: Optional[str] = None  # Original string like "$2.01M"
    price: Optional[float] = None


@dataclass
class WalletInfo:
    """Wallet information extracted from message."""
    address: str
    label: Optional[str] = None


@dataclass
class SwapDetails:
    """Details of the swap transaction."""
    from_amount: float
    from_symbol: str
    to_amount: float
    to_symbol: str
    from_address: Optional[str] = None
    from_usd: Optional[float] = None
    to_address: Optional[str] = None
    to_usd: Optional[float] = None
    price: Optional[float] = None  # Price per token


@dataclass
class HoldingsInfo:
    """Current holdings information."""
    amount: Optional[float] = None
    amount_str: Optional[str] = None  # e.g., "1.81M"
    percentage: Optional[float] = None  # Percentage of supply
    unrealized_pnl: Optional[float] = None
    unrealized_pnl_str: Optional[str] = None


@dataclass
class RayBotMessage:
    """Fully parsed Ray bot message."""
    # Action
    action: TradeAction = TradeAction.UNKNOWN
    
    # Wallet
    wallet: Optional[WalletInfo] = None
    
    # Token being traded (the non-stablecoin token)
    token: Optional[TokenInfo] = None
    
    # Quote token (SOL, USDC, etc.)
    quote_token: Optional[TokenInfo] = None
    
    # Swap details
    swap: Optional[SwapDetails] = None
    
    # Holdings
    holdings: Optional[HoldingsInfo] = None
    
    # Transaction
    tx_signature: Optional[str] = None
    dex: Optional[str] = None
    
    # Timing
    time_seen: Optional[str] = None  # e.g., "42m", "2mo"
    
    # Raw text for debugging
    raw_text: str = ""
    
    # Parsing errors
    parse_errors: list[str] = field(default_factory=list)
    
    @property
    def is_valid(self) -> bool:
        """Check if the message was parsed successfully."""
        return self.wallet is not None and self.token is not None


class RayBotParser:
    """
    Parser for Ray Bot messages.
    
    Supports ray_blue_bot, ray_pearl_bot, ray_cyan_bot, etc.
    
    Messages are in Markdown format with:
    - **bold** text
    - [link text](url) links
    """
    
    # Regex patterns for Markdown format
    
    # Action: 🟢 BUY or 🔴 SELL followed by token name (may be a link)
    # e.g., "🟢 [BUY PUMPVILLE](...)" or "🆕🟢 [BUY PUMPVILLE](...)"
    ACTION_PATTERN = re.compile(r"[🟢🔴🆕]+\s*\[?(BUY|SELL)\s+(\w+)\]?", re.IGNORECASE)
    
    # Alternative: plain action format "🟢 BUY TOKEN" without link
    PLAIN_ACTION_PATTERN = re.compile(r"^[🟢🔴🆕]+\s*(BUY|SELL)\s+(\w+)", re.IGNORECASE | re.MULTILINE)
    
    # DEX name: "on JUPITER", "on Trojan", "on Axiom"
    DEX_PATTERN = re.compile(r"\]\s*on\s+(\w+)|$\s*on\s+(\w+)", re.IGNORECASE)
    
    # Transaction signature from solscan.io/tx/ (in link format)
    TX_PATTERN = re.compile(r"solscan\.io/tx/([A-Za-z0-9]{43,90})")
    
    # Wallet address from solscan.io/account/
    WALLET_PATTERN = re.compile(r"solscan\.io/account/([A-HJ-NP-Za-km-z1-9]{32,44})")
    
    # Wallet label in Markdown: **label** before or after link
    # e.g., "[**Gake_180tx**](https://solscan.io/account/...)"
    # or "🔹 **Gake_180tx** • 206.60 SOL"
    WALLET_LABEL_PATTERN = re.compile(r"\[?\*\*([A-Za-z0-9_]+)\*\*\]?\s*(?:\(https://solscan\.io/account/|•)", re.IGNORECASE)
    
    # Alternative: label in swap line "[**label**](url) swapped"
    SWAP_LABEL_PATTERN = re.compile(r"\[\*\*([A-Za-z0-9_]+)\*\*\].*?swapped", re.IGNORECASE)
    
    # Token address from solscan.io/token/ (skip SOL)
    TOKEN_ADDRESS_PATTERN = re.compile(r"solscan\.io/token/([A-HJ-NP-Za-km-z1-9]{32,44})")
    
    # Swap details in Markdown format:
    # "swapped **35.07** [**SOL**](...) for **18,035,862.08** ($4,753.49) [**PUMPVILLE**](...) @$0.000263"
    # OR "swapped **X** ($Y) [**TOKEN**](...) for **Z** [**SOL**](...)"
    SWAP_WITH_USD_PATTERN = re.compile(
        r"swapped\s+\*\*([\d,\.]+)\*\*\s*(?:\(\$([\d,\.]+)\))?\s*\[\*\*(\w+)\*\*\].*?for\s+\*\*([\d,\.]+)\*\*\s*(?:\(\$([\d,\.]+)\))?\s*\[\*\*(\w+)\*\*\].*?(?:@\$([\d,\.]+))?",
        re.IGNORECASE | re.DOTALL
    )
    
    # Market cap: "**MC**: $262.49K" or "MC: $262.49K"
    MC_PATTERN = re.compile(r"\*\*MC\*\*:\s*\$([\d,\.]+[KMB]?)|MC:\s*\$([\d,\.]+[KMB]?)", re.IGNORECASE)
    
    # Time seen: "**Seen**: 1mo:" or "Seen: 17m:"
    SEEN_PATTERN = re.compile(r"(?:\*\*)?Seen(?:\*\*)?:\s*(\d+\w+)", re.IGNORECASE)
    
    # Holdings: "✊Holds: 18.04M (1.81%)" - may have **bold**
    HOLDINGS_PATTERN = re.compile(r"Holds:\s*\*?\*?([\d,\.]+[KMB]?)\*?\*?\s*\(([\d,\.]+)%\)", re.IGNORECASE)
    
    # Unrealized PnL: "📉uPnL: **$-45.07**" or "📈uPnL: **$+203.45**"
    UPNL_PATTERN = re.compile(r"uPnL:\s*\*?\*?\$([-+]?[\d,\.]+)\*?\*?", re.IGNORECASE)
    
    # Realized PnL: "📈PnL: **$+721.02** (+201.14%)"
    PNL_PATTERN = re.compile(r"(?<!u)PnL:\s*\*?\*?\$([-+]?[\d,\.]+)\*?\*?", re.IGNORECASE)
    
    # Sold percentage: "➖Sold: 100%" or "Sold: 50%"
    SOLD_PATTERN = re.compile(r"Sold:\s*(\d+)%", re.IGNORECASE)
    
    # Token address at end of message (may have backticks)
    STANDALONE_TOKEN_PATTERN = re.compile(r"`?([A-HJ-NP-Za-km-z1-9]{32,44})`?$", re.MULTILINE)
    
    # Known stablecoins/quote tokens
    QUOTE_TOKENS = {"SOL", "USDC", "USDT", "WSOL"}
    
    def parse(self, text: str) -> RayBotMessage:
        """
        Parse a Ray bot message.
        
        Args:
            text: Raw message text
            
        Returns:
            RayBotMessage with extracted data
        """
        result = RayBotMessage(raw_text=text)
        
        if not text or not text.strip():
            return result
        
        # Extract action (BUY/SELL) and token symbol
        self._extract_action(text, result)
        
        # Extract DEX
        self._extract_dex(text, result)
        
        # Extract transaction signature
        self._extract_tx(text, result)
        
        # Extract wallet info
        self._extract_wallet(text, result)
        
        # Extract swap details
        self._extract_swap(text, result)
        
        # Extract token addresses
        self._extract_tokens(text, result)
        
        # Extract market data
        self._extract_market_data(text, result)
        
        # Extract holdings
        self._extract_holdings(text, result)
        
        return result
    
    def _extract_action(self, text: str, result: RayBotMessage) -> None:
        """Extract BUY/SELL action and token symbol."""
        # Try Markdown format first
        match = self.ACTION_PATTERN.search(text)
        if not match:
            match = self.PLAIN_ACTION_PATTERN.search(text)
        
        if match:
            action_str = match.group(1).upper()
            result.action = TradeAction.BUY if action_str == "BUY" else TradeAction.SELL
            
            # Token symbol
            symbol = match.group(2)
            result.token = TokenInfo(symbol=symbol, address="")
    
    def _extract_dex(self, text: str, result: RayBotMessage) -> None:
        """Extract DEX name."""
        match = self.DEX_PATTERN.search(text)
        if match:
            # Get non-None group
            dex = match.group(1) or match.group(2)
            if dex:
                result.dex = dex.upper()
        else:
            # Try simple pattern
            simple_match = re.search(r"on\s+(\w+)", text, re.IGNORECASE)
            if simple_match:
                result.dex = simple_match.group(1).upper()
    
    def _extract_tx(self, text: str, result: RayBotMessage) -> None:
        """Extract transaction signature."""
        match = self.TX_PATTERN.search(text)
        if match:
            result.tx_signature = match.group(1)
    
    def _extract_wallet(self, text: str, result: RayBotMessage) -> None:
        """Extract wallet address and label."""
        # Get wallet address
        addr_match = self.WALLET_PATTERN.search(text)
        if addr_match:
            address = addr_match.group(1)
            
            # Try to get label from Markdown bold
            label = None
            label_match = self.WALLET_LABEL_PATTERN.search(text)
            if label_match:
                label = label_match.group(1)
            else:
                # Try swap line pattern
                alt_match = self.SWAP_LABEL_PATTERN.search(text)
                if alt_match:
                    label = alt_match.group(1)
            
            result.wallet = WalletInfo(address=address, label=label)
    
    def _extract_swap(self, text: str, result: RayBotMessage) -> None:
        """Extract swap details."""
        match = self.SWAP_WITH_USD_PATTERN.search(text)
        if match:
            from_amount = self._parse_number(match.group(1))
            from_usd = self._parse_number(match.group(2)) if match.group(2) else None
            from_symbol = match.group(3)
            to_amount = self._parse_number(match.group(4))
            to_usd = self._parse_number(match.group(5)) if match.group(5) else None
            to_symbol = match.group(6)
            price = self._parse_number(match.group(7)) if match.group(7) else None
            
            result.swap = SwapDetails(
                from_amount=from_amount,
                from_symbol=from_symbol,
                to_amount=to_amount,
                to_symbol=to_symbol,
                from_usd=from_usd,
                to_usd=to_usd,
                price=price,
            )
    
    def _extract_tokens(self, text: str, result: RayBotMessage) -> None:
        """Extract token addresses."""
        # Find all token addresses in order they appear
        token_matches = list(self.TOKEN_ADDRESS_PATTERN.finditer(text))
        addresses = [m.group(1) for m in token_matches]
        
        # Also check for standalone token address at end
        standalone = self.STANDALONE_TOKEN_PATTERN.findall(text)
        for addr in standalone:
            if addr not in addresses:
                addresses.append(addr)
        
        if not addresses:
            return
        
        # SOL address to skip for main token
        SOL_ADDR = "So11111111111111111111111111111111111111112"
        
        # Determine which is the main token and which is quote
        if result.swap and len(addresses) >= 2:
            # Addresses appear in order: first is "from" token, second is "to" token
            from_addr = addresses[0]
            to_addr = addresses[1]
            
            result.swap.from_address = from_addr
            result.swap.to_address = to_addr
            
            if result.swap.from_symbol in self.QUOTE_TOKENS:
                # Buying: from is quote (SOL/USDC), to is main token
                result.quote_token = TokenInfo(
                    symbol=result.swap.from_symbol,
                    address=from_addr
                )
                if result.token:
                    result.token.address = to_addr
                else:
                    result.token = TokenInfo(
                        symbol=result.swap.to_symbol,
                        address=to_addr
                    )
            elif result.swap.to_symbol in self.QUOTE_TOKENS:
                # Selling: from is main token, to is quote
                if result.token:
                    result.token.address = from_addr
                else:
                    result.token = TokenInfo(
                        symbol=result.swap.from_symbol,
                        address=from_addr
                    )
                result.quote_token = TokenInfo(
                    symbol=result.swap.to_symbol,
                    address=to_addr
                )
        elif addresses:
            # Fallback: use standalone address or first non-SOL address
            for addr in (standalone + addresses):
                if addr != SOL_ADDR:
                    if result.token:
                        result.token.address = addr
                    else:
                        result.token = TokenInfo(symbol="UNKNOWN", address=addr)
                    break
    
    def _extract_market_data(self, text: str, result: RayBotMessage) -> None:
        """Extract market cap and time seen."""
        # Market cap
        mc_match = self.MC_PATTERN.search(text)
        if mc_match and result.token:
            mc_str = mc_match.group(1)
            result.token.market_cap_str = f"${mc_str}"
            result.token.market_cap = self._parse_amount_with_suffix(mc_str)
        
        # Time seen
        seen_match = self.SEEN_PATTERN.search(text)
        if seen_match:
            result.time_seen = seen_match.group(1)
        
        # Price from swap
        if result.swap and result.swap.price and result.token:
            result.token.price = result.swap.price
    
    def _extract_holdings(self, text: str, result: RayBotMessage) -> None:
        """Extract holdings and PnL."""
        holdings_match = self.HOLDINGS_PATTERN.search(text)
        upnl_match = self.UPNL_PATTERN.search(text)
        
        if holdings_match or upnl_match:
            result.holdings = HoldingsInfo()
            
            if holdings_match:
                result.holdings.amount_str = holdings_match.group(1)
                result.holdings.amount = self._parse_amount_with_suffix(holdings_match.group(1))
                result.holdings.percentage = self._parse_number(holdings_match.group(2))
            
            if upnl_match:
                result.holdings.unrealized_pnl_str = f"${upnl_match.group(1)}"
                result.holdings.unrealized_pnl = self._parse_number(upnl_match.group(1))
    
    def _parse_number(self, s: str) -> float:
        """Parse a number string, removing commas."""
        if not s:
            return 0.0
        try:
            return float(s.replace(",", ""))
        except ValueError:
            return 0.0
    
    def _parse_amount_with_suffix(self, s: str) -> float:
        """Parse amount with K/M/B suffix."""
        if not s:
            return 0.0
        
        s = s.replace(",", "").replace("$", "").strip()
        multiplier = 1.0
        
        if s.endswith("K"):
            multiplier = 1_000
            s = s[:-1]
        elif s.endswith("M"):
            multiplier = 1_000_000
            s = s[:-1]
        elif s.endswith("B"):
            multiplier = 1_000_000_000
            s = s[:-1]
        
        try:
            return float(s) * multiplier
        except ValueError:
            return 0.0


def parse_raybot_message(text: str) -> RayBotMessage:
    """Convenience function to parse a Ray bot message."""
    parser = RayBotParser()
    return parser.parse(text)


# For testing
if __name__ == "__main__":
    # Real sample from Ray Blue bot (Markdown format)
    sample = """🆕🟢 [BUY PUMPVILLE](https://solscan.io/tx/GQkk7ue8jncb2BhvxUQShGom9cAr61SsnDCnPzTATvCT5pWAfGp4mLuVH6nuW5jVfPGFAR9uK2vhjpm9HUqn2m2) on Trojan
[🔹](https://solscan.io/account/DNfuF1L62WWyW3pNakVkyGGFzVVhj4Yr52jSmdTyeBHm?exclude_amount_zero=true&remove_spam=true#transfers) **Gake_180tx** • 206.60 SOL

🔹[**Gake_180tx**](https://solscan.io/account/DNfuF1L62WWyW3pNakVkyGGFzVVhj4Yr52jSmdTyeBHm?exclude_amount_zero=true&remove_spam=true#transfers) swapped **35.07** [**SOL**](https://solscan.io/token/So11111111111111111111111111111111111111112) (+fee 0.33 SOL) for **18,035,862.08** ($4,753.49) [**PUMPVILLE**](https://solscan.io/token/72FkeF1cpBMtbordhTVNVbBGdaN5DfHcchstHwPWpump) @$0.000263
✊Holds: 18.04M (1.81%) 📉uPnL: **$-45.07**

💊 **#PUMPVILLE** | **MC**: $262.49K | **Seen**: 1mo: [BE](https://birdeye.so/token/72FkeF1cpBMtbordhTVNVbBGdaN5DfHcchstHwPWpump?chain=solana) | [DS](https://dexscreener.com/solana/9mDRoWdHmJ7Q4Fj8zMhzKuVfdXgYTckABwGRWxhuyvg5?maker=DNfuF1L62WWyW3pNakVkyGGFzVVhj4Yr52jSmdTyeBHm)
`72FkeF1cpBMtbordhTVNVbBGdaN5DfHcchstHwPWpump`"""

    result = parse_raybot_message(sample)
    
    print("=" * 60)
    print("PARSED RAY BOT MESSAGE (BUY)")
    print("=" * 60)
    print(f"Action: {result.action.value.upper()}")
    print(f"DEX: {result.dex}")
    print(f"TX: {result.tx_signature[:30]}..." if result.tx_signature else "TX: None")
    print()
    
    if result.wallet:
        print(f"Wallet Label: {result.wallet.label}")
        print(f"Wallet Address: {result.wallet.address}")
    else:
        print("Wallet: NOT FOUND")
    print()
    
    if result.token:
        print(f"Token Symbol: {result.token.symbol}")
        print(f"Token Address: {result.token.address}")
        print(f"Market Cap: {result.token.market_cap_str}")
        print(f"Price: ${result.token.price}")
    else:
        print("Token: NOT FOUND")
    print()
    
    if result.swap:
        print(f"Swap: {result.swap.from_amount} {result.swap.from_symbol} (${result.swap.from_usd})")
        print(f"  ->  {result.swap.to_amount} {result.swap.to_symbol} (${result.swap.to_usd})")
    else:
        print("Swap: NOT FOUND")
    print()
    
    if result.holdings:
        print(f"Holdings: {result.holdings.amount_str} ({result.holdings.percentage}%)")
        print(f"Unrealized PnL: {result.holdings.unrealized_pnl_str}")
    else:
        print("Holdings: NOT FOUND")
    print()
    
    print(f"Time Seen: {result.time_seen}")
    
    # Test SELL message
    print("\n" + "=" * 60)
    print("PARSED RAY BOT MESSAGE (SELL)")
    print("=" * 60)
    
    sell_sample = """🔴 [SELL BEAVER](https://solscan.io/tx/2BQfLdznGrMpEpQ3J3b3fYaQJgUFcEJvLNXaqsCMnoCUPBdijXcTFcjw7kEjSEbHgRES6CpxD1GhW1FqGruk9Xey) on Axiom
[🔹](https://solscan.io/account/4nwfXw7n98jEQn93VWY7Cuf1jnn1scHXuXCPGVYS9k6T?exclude_amount_zero=true&remove_spam=true#transfers) **unknown_6M** • 136.80 SOL

🔹[**unknown_6M**](https://solscan.io/account/4nwfXw7n98jEQn93VWY7Cuf1jnn1scHXuXCPGVYS9k6T?exclude_amount_zero=true&remove_spam=true#transfers) swapped **11,585,477.47** ($284.42) [**BEAVER**](https://solscan.io/token/B4MRTuY4xNqUMskHdR8R8SL9uPW3Vo5sVKxS7BMobonk) for **2.09** [**SOL**](https://solscan.io/token/So11111111111111111111111111111111111111112) @$0.0000245
➖Sold: 100%
📈PnL: **$+721.02** (+201.14%)
✊Holds: 0 (0%)

🔗 **#BEAVER** | **MC**: $24.55K | **Seen**: 17m: [BE](https://birdeye.so/token/B4MRTuY4xNqUMskHdR8R8SL9uPW3Vo5sVKxS7BMobonk?chain=solana)
`B4MRTuY4xNqUMskHdR8R8SL9uPW3Vo5sVKxS7BMobonk`"""

    sell_result = parse_raybot_message(sell_sample)
    
    print(f"Action: {sell_result.action.value.upper()}")
    print(f"DEX: {sell_result.dex}")
    print(f"TX: {sell_result.tx_signature[:30]}..." if sell_result.tx_signature else "TX: None")
    print()
    
    if sell_result.wallet:
        print(f"Wallet Label: {sell_result.wallet.label}")
        print(f"Wallet Address: {sell_result.wallet.address}")
    print()
    
    if sell_result.token:
        print(f"Token Symbol: {sell_result.token.symbol}")
        print(f"Token Address: {sell_result.token.address}")
        print(f"Market Cap: {sell_result.token.market_cap_str}")
    print()
    
    if sell_result.swap:
        print(f"Swap: {sell_result.swap.from_amount} {sell_result.swap.from_symbol} (${sell_result.swap.from_usd})")
        print(f"  ->  {sell_result.swap.to_amount} {sell_result.swap.to_symbol} (${sell_result.swap.to_usd})")
    print()
    
    if sell_result.holdings:
        print(f"Holdings: {sell_result.holdings.amount_str} ({sell_result.holdings.percentage}%)")
        print(f"Unrealized PnL: {sell_result.holdings.unrealized_pnl_str}")
