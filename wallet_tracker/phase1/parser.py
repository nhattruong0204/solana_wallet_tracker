"""
Message parser for Telegram tracking bots.

Extracts:
- Wallet addresses (Solana base58)
- Token mint addresses
- Action context (buy/sell)
- Token symbols/names

Supported bots:
- Graybot
- Raybot
- Generic Solana wallet trackers

The parser is idempotent and does NOT store data directly.
It returns structured results for the caller to persist.
"""
from __future__ import annotations
import re
import logging
from dataclasses import dataclass, field
from typing import Optional
from enum import Enum

logger = logging.getLogger(__name__)


# Solana base58 address pattern (32-44 characters, case-sensitive)
# Solana addresses are typically 32-44 chars of base58 alphabet
SOLANA_ADDRESS_PATTERN = re.compile(r"\b[1-9A-HJ-NP-Za-km-z]{32,44}\b")

# Common patterns for wallet/token context
BUY_PATTERNS = re.compile(r"\b(bought|buy|buying|buys|bid|purchase|purchased)\b", re.IGNORECASE)
SELL_PATTERNS = re.compile(r"\b(sold|sell|selling|sells|ask|dumped|dumping)\b", re.IGNORECASE)
TRANSFER_PATTERNS = re.compile(r"\b(transfer|transferred|send|sent|receive|received)\b", re.IGNORECASE)

# SOL amount patterns (e.g., "1.5 SOL", "0.25SOL")
SOL_AMOUNT_PATTERN = re.compile(r"(\d+(?:\.\d+)?)\s*SOL", re.IGNORECASE)

# Token symbol pattern (usually $SYMBOL or just SYMBOL in specific context)
TOKEN_SYMBOL_PATTERN = re.compile(r"\$([A-Z0-9]{1,10})\b", re.IGNORECASE)

# Known bot signature patterns for source identification
BOT_SIGNATURES = {
    "graybot": [
        re.compile(r"graybot", re.IGNORECASE),
        re.compile(r"🔔.*wallet.*alert", re.IGNORECASE),
    ],
    "raybot": [
        re.compile(r"raybot", re.IGNORECASE),
        re.compile(r"raydium.*tracker", re.IGNORECASE),
    ],
    "cielo": [
        re.compile(r"cielo", re.IGNORECASE),
    ],
    "photon": [
        re.compile(r"photon", re.IGNORECASE),
    ],
}


class Action(str, Enum):
    """Detected action type from message."""
    BUY = "buy"
    SELL = "sell"
    TRANSFER = "transfer"
    UNKNOWN = "unknown"


@dataclass
class ExtractedWallet:
    """A wallet address extracted from a message."""
    address: str
    action: Optional[Action] = None
    token_mint: Optional[str] = None
    context: Optional[str] = None  # Surrounding text for debugging
    label: Optional[str] = None  # Wallet label if available


@dataclass
class ExtractedToken:
    """A token extracted from a message."""
    mint_address: str
    symbol: Optional[str] = None
    name: Optional[str] = None
    
    @property
    def address(self) -> str:
        """Alias for mint_address for compatibility."""
        return self.mint_address


@dataclass
class ParseResult:
    """Result of parsing a Telegram message."""
    wallets: list[ExtractedWallet] = field(default_factory=list)
    tokens: list[ExtractedToken] = field(default_factory=list)
    detected_bot: Optional[str] = None
    action: Action = Action.UNKNOWN
    sol_amount: Optional[float] = None
    raw_text: str = ""
    parse_errors: list[str] = field(default_factory=list)
    
    @property
    def has_content(self) -> bool:
        """Check if any useful data was extracted."""
        return bool(self.wallets or self.tokens)


class MessageParser:
    """
    Parser for Telegram bot messages.
    
    Extracts wallet addresses, token addresses, and context.
    Does NOT store data - returns structured results.
    """
    
    # Known wallet labels that indicate non-user wallets
    EXCLUDED_WALLET_LABELS = {
        "raydium",
        "jupiter", 
        "pump",
        "pumpfun",
        "meteora",
        "orca",
        "serum",
        "openbook",
    }
    
    # Known token mints to identify (helps distinguish wallet vs token addresses)
    KNOWN_TOKEN_MINTS = {
        "So11111111111111111111111111111111111111112",  # WSOL
        "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v",  # USDC
        "Es9vMFrzaCERmJfrF4H2FYD4KCoNkY11McCe8BenwNYB",  # USDT
    }
    
    def __init__(self):
        self._address_cache: dict[str, bool] = {}
    
    def parse(self, text: str) -> ParseResult:
        """
        Parse a Telegram message and extract wallets/tokens.
        
        Args:
            text: Raw message text
        
        Returns:
            ParseResult with extracted data
        """
        result = ParseResult(raw_text=text)
        
        if not text or not text.strip():
            return result
        
        # Detect source bot
        result.detected_bot = self._detect_bot(text)
        
        # Detect overall action
        result.action = self._detect_action(text)
        
        # Extract SOL amount if present
        sol_match = SOL_AMOUNT_PATTERN.search(text)
        if sol_match:
            try:
                result.sol_amount = float(sol_match.group(1))
            except ValueError:
                pass
        
        # Extract all Solana addresses
        addresses = self._extract_addresses(text)
        
        # Classify addresses as wallets or tokens
        self._classify_addresses(text, addresses, result)
        
        # Extract token symbols
        self._extract_token_symbols(text, result)
        
        logger.debug(
            "Parsed message",
            extra={
                "wallet_count": len(result.wallets),
                "token_count": len(result.tokens),
                "action": result.action.value,
                "detected_bot": result.detected_bot,
            }
        )
        
        return result
    
    def _detect_bot(self, text: str) -> Optional[str]:
        """Detect which bot sent the message based on signatures."""
        for bot_name, patterns in BOT_SIGNATURES.items():
            for pattern in patterns:
                if pattern.search(text):
                    return bot_name
        return None
    
    def _detect_action(self, text: str) -> Action:
        """Detect the primary action in the message."""
        if BUY_PATTERNS.search(text):
            return Action.BUY
        if SELL_PATTERNS.search(text):
            return Action.SELL
        if TRANSFER_PATTERNS.search(text):
            return Action.TRANSFER
        return Action.UNKNOWN
    
    def _extract_addresses(self, text: str) -> list[tuple[str, int]]:
        """
        Extract all potential Solana addresses with their positions.
        
        Returns:
            List of (address, position) tuples
        """
        addresses = []
        for match in SOLANA_ADDRESS_PATTERN.finditer(text):
            addr = match.group()
            if self._is_valid_solana_address(addr):
                addresses.append((addr, match.start()))
        return addresses
    
    def _is_valid_solana_address(self, address: str) -> bool:
        """
        Validate if a string is a valid Solana address.
        
        Basic validation - checks format, not on-chain existence.
        """
        # Check cache
        if address in self._address_cache:
            return self._address_cache[address]
        
        # Basic validation
        valid = (
            len(address) >= 32 
            and len(address) <= 44
            and all(c in "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz" for c in address)
        )
        
        self._address_cache[address] = valid
        return valid
    
    def _classify_addresses(
        self, 
        text: str, 
        addresses: list[tuple[str, int]], 
        result: ParseResult
    ) -> None:
        """
        Classify extracted addresses as wallets or tokens.
        
        Uses context clues from surrounding text.
        """
        text_lower = text.lower()
        
        for addr, pos in addresses:
            # Get context window around the address
            context_start = max(0, pos - 50)
            context_end = min(len(text), pos + len(addr) + 50)
            context = text[context_start:context_end]
            context_lower = context.lower()
            
            # Check if it's a known token
            if addr in self.KNOWN_TOKEN_MINTS:
                result.tokens.append(ExtractedToken(mint_address=addr))
                continue
            
            # Check context for classification hints
            is_token = False
            is_wallet = False
            
            # Token indicators
            token_indicators = ["token", "mint", "ca:", "contract", "$"]
            for indicator in token_indicators:
                if indicator in context_lower:
                    is_token = True
                    break
            
            # Wallet indicators
            wallet_indicators = ["wallet", "address", "buyer", "seller", "trader", "holder"]
            for indicator in wallet_indicators:
                if indicator in context_lower:
                    is_wallet = True
                    break
            
            # If explicitly token
            if is_token and not is_wallet:
                result.tokens.append(ExtractedToken(mint_address=addr))
            # If explicitly wallet or unclear (default to wallet for tracking)
            else:
                # Check if this looks like an excluded system wallet
                excluded = False
                for label in self.EXCLUDED_WALLET_LABELS:
                    if label in context_lower:
                        excluded = True
                        break
                
                if not excluded:
                    wallet = ExtractedWallet(
                        address=addr,
                        action=result.action,
                        context=context,
                    )
                    
                    # Try to associate with a token from the same message
                    # First token found is likely the token being traded
                    if result.tokens:
                        wallet.token_mint = result.tokens[0].mint_address
                    
                    result.wallets.append(wallet)
    
    def _extract_token_symbols(self, text: str, result: ParseResult) -> None:
        """Extract token symbols (e.g., $BONK, $WIF)."""
        for match in TOKEN_SYMBOL_PATTERN.finditer(text):
            symbol = match.group(1).upper()
            
            # Associate with existing tokens if possible
            for token in result.tokens:
                if token.symbol is None:
                    token.symbol = symbol
                    break
            else:
                # No unassigned tokens, just log the symbol
                logger.debug(f"Found symbol {symbol} but no token to associate")


def parse_message(text: str) -> ParseResult:
    """
    Convenience function to parse a message.
    
    Creates a parser instance and parses the text.
    For batch parsing, create a MessageParser instance and reuse it.
    """
    parser = MessageParser()
    return parser.parse(text)


# =============================================================================
# SPECIALIZED PARSERS FOR KNOWN BOTS
# =============================================================================

class GraybotParser(MessageParser):
    """
    Specialized parser for Graybot messages.
    
    Graybot format typically:
    🔔 Wallet Alert
    Wallet: <address>
    Action: Bought/Sold
    Token: <symbol> (<mint>)
    Amount: X SOL
    """
    
    # Graybot-specific patterns
    GRAYBOT_WALLET = re.compile(r"wallet[:\s]+([1-9A-HJ-NP-Za-km-z]{32,44})", re.IGNORECASE)
    GRAYBOT_TOKEN = re.compile(r"token[:\s]+(\$?\w+)[\s(]+([1-9A-HJ-NP-Za-km-z]{32,44})", re.IGNORECASE)
    GRAYBOT_ACTION = re.compile(r"action[:\s]+(bought|sold|buy|sell)", re.IGNORECASE)
    
    def parse(self, text: str) -> ParseResult:
        """Parse Graybot-formatted message."""
        result = super().parse(text)
        result.detected_bot = "graybot"
        
        # Try Graybot-specific patterns for more accurate extraction
        wallet_match = self.GRAYBOT_WALLET.search(text)
        if wallet_match:
            # Clear generic wallets and use specific one
            addr = wallet_match.group(1)
            
            # Get action
            action_match = self.GRAYBOT_ACTION.search(text)
            action = Action.UNKNOWN
            if action_match:
                action_str = action_match.group(1).lower()
                if action_str in ("bought", "buy"):
                    action = Action.BUY
                elif action_str in ("sold", "sell"):
                    action = Action.SELL
            
            # Get token
            token_mint = None
            token_match = self.GRAYBOT_TOKEN.search(text)
            if token_match:
                symbol = token_match.group(1).strip("$")
                token_mint = token_match.group(2)
                
                # Update or add token
                token_exists = False
                for t in result.tokens:
                    if t.mint_address == token_mint:
                        t.symbol = symbol
                        token_exists = True
                        break
                if not token_exists:
                    result.tokens.append(ExtractedToken(mint_address=token_mint, symbol=symbol))
            
            # Update wallet
            wallet_exists = False
            for w in result.wallets:
                if w.address == addr:
                    w.action = action
                    w.token_mint = token_mint
                    wallet_exists = True
                    break
            
            if not wallet_exists:
                result.wallets.append(ExtractedWallet(
                    address=addr,
                    action=action,
                    token_mint=token_mint,
                ))
        
        return result


class RaybotParser(MessageParser):
    """
    Specialized parser for Raybot messages.
    
    Raybot typically tracks Raydium swaps.
    """
    
    def parse(self, text: str) -> ParseResult:
        """Parse Raybot-formatted message."""
        result = super().parse(text)
        result.detected_bot = "raybot"
        return result


def get_parser_for_bot(bot_name: Optional[str]) -> MessageParser:
    """
    Get the appropriate parser for a bot.
    
    Args:
        bot_name: Name of the bot (e.g., "graybot", "raybot")
    
    Returns:
        Specialized parser or generic MessageParser
    """
    if bot_name == "graybot":
        return GraybotParser()
    elif bot_name == "raybot":
        return RaybotParser()
    else:
        return MessageParser()
