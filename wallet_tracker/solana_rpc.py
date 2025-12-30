"""
Solana RPC module with async support and caching.

Features:
- Async RPC client
- Token balance queries
- Account info fetching
- Connection pooling
"""
from __future__ import annotations
import asyncio
import logging
from typing import Optional, Any
from dataclasses import dataclass

from solana.rpc.async_api import AsyncClient
from solana.rpc.commitment import Commitment
from solders.pubkey import Pubkey

logger = logging.getLogger(__name__)


@dataclass
class TokenBalance:
    """Token balance information."""
    mint: str
    owner: str
    amount: float
    decimals: int
    ui_amount: float


@dataclass
class AccountInfo:
    """Account information."""
    pubkey: str
    lamports: int
    owner: str
    data: Any
    executable: bool


class SolanaClient:
    """
    Async Solana RPC client with connection management.
    """
    
    def __init__(
        self,
        rpc_url: str = "https://api.mainnet-beta.solana.com",
        commitment: str = "confirmed",
        timeout: float = 30.0,
    ):
        self.rpc_url = rpc_url
        self.commitment = Commitment(commitment)
        self.timeout = timeout
        self._client: Optional[AsyncClient] = None
    
    async def _get_client(self) -> AsyncClient:
        """Get or create the async client."""
        if self._client is None:
            self._client = AsyncClient(
                self.rpc_url,
                commitment=self.commitment,
                timeout=self.timeout,
            )
        return self._client
    
    async def close(self) -> None:
        """Close the RPC connection."""
        if self._client:
            await self._client.close()
            self._client = None
    
    async def get_token_balance(
        self,
        wallet: str,
        mint: str,
    ) -> float:
        """
        Get SPL token balance for a wallet.
        Returns the UI amount (adjusted for decimals).
        """
        client = await self._get_client()
        
        try:
            owner = Pubkey.from_string(wallet)
            mint_pk = Pubkey.from_string(mint)
            
            resp = await client.get_token_accounts_by_owner(
                owner,
                {"mint": str(mint_pk)},
                encoding="jsonParsed",
            )
            
            total = 0.0
            for acc in resp.value:
                info = acc.account.data.parsed["info"]
                amt = info["tokenAmount"]
                total += float(amt.get("uiAmount") or 0.0)
            
            return total
            
        except Exception as e:
            logger.error(f"Failed to get token balance for {wallet[:8]}...: {e}")
            return 0.0
    
    async def get_token_balances(
        self,
        wallet: str,
        mints: list[str],
    ) -> dict[str, float]:
        """Get token balances for multiple mints."""
        tasks = [
            self.get_token_balance(wallet, mint)
            for mint in mints
        ]
        
        results = await asyncio.gather(*tasks, return_exceptions=True)
        
        balances = {}
        for mint, result in zip(mints, results):
            if isinstance(result, Exception):
                logger.warning(f"Failed to get balance for {mint[:8]}...: {result}")
                balances[mint] = 0.0
            else:
                balances[mint] = result
        
        return balances
    
    async def get_all_token_accounts(
        self,
        wallet: str,
    ) -> list[TokenBalance]:
        """Get all SPL token accounts for a wallet."""
        client = await self._get_client()
        
        try:
            owner = Pubkey.from_string(wallet)
            
            # Use token program to get all token accounts
            from solders.pubkey import Pubkey as SoldersPubkey
            TOKEN_PROGRAM_ID = SoldersPubkey.from_string(
                "TokenkegQfeZyiNwAJbNbGKPFXCWuBvf9Ss623VQ5DA"
            )
            
            resp = await client.get_token_accounts_by_owner(
                owner,
                {"programId": str(TOKEN_PROGRAM_ID)},
                encoding="jsonParsed",
            )
            
            balances = []
            for acc in resp.value:
                info = acc.account.data.parsed["info"]
                token_amt = info["tokenAmount"]
                
                ui_amount = float(token_amt.get("uiAmount") or 0.0)
                if ui_amount > 0:  # Only include non-zero balances
                    balances.append(TokenBalance(
                        mint=info["mint"],
                        owner=str(info["owner"]),
                        amount=float(token_amt.get("amount", 0)),
                        decimals=int(token_amt.get("decimals", 0)),
                        ui_amount=ui_amount,
                    ))
            
            return balances
            
        except Exception as e:
            logger.error(f"Failed to get token accounts for {wallet[:8]}...: {e}")
            return []
    
    async def get_sol_balance(self, wallet: str) -> float:
        """Get SOL balance for a wallet."""
        client = await self._get_client()
        
        try:
            pubkey = Pubkey.from_string(wallet)
            resp = await client.get_balance(pubkey)
            
            return resp.value / 1e9  # Convert lamports to SOL
            
        except Exception as e:
            logger.error(f"Failed to get SOL balance for {wallet[:8]}...: {e}")
            return 0.0
    
    async def get_account_info(self, address: str) -> Optional[AccountInfo]:
        """Get account information."""
        client = await self._get_client()
        
        try:
            pubkey = Pubkey.from_string(address)
            resp = await client.get_account_info(pubkey, encoding="jsonParsed")
            
            if resp.value is None:
                return None
            
            return AccountInfo(
                pubkey=address,
                lamports=resp.value.lamports,
                owner=str(resp.value.owner),
                data=resp.value.data,
                executable=resp.value.executable,
            )
            
        except Exception as e:
            logger.error(f"Failed to get account info for {address[:8]}...: {e}")
            return None
    
    async def get_recent_blockhash(self) -> Optional[str]:
        """Get recent blockhash."""
        client = await self._get_client()
        
        try:
            resp = await client.get_latest_blockhash()
            return str(resp.value.blockhash)
        except Exception as e:
            logger.error(f"Failed to get recent blockhash: {e}")
            return None
    
    async def get_slot(self) -> int:
        """Get current slot."""
        client = await self._get_client()
        
        try:
            resp = await client.get_slot()
            return resp.value
        except Exception as e:
            logger.error(f"Failed to get slot: {e}")
            return 0
    
    async def is_valid_address(self, address: str) -> bool:
        """Check if an address is valid."""
        try:
            Pubkey.from_string(address)
            return True
        except Exception:
            return False


async def get_token_balance(
    client: AsyncClient,
    wallet: str,
    mint: str,
) -> float:
    """
    Legacy function for backwards compatibility.
    Sum SPL token accounts for wallet+mint.
    """
    try:
        owner = Pubkey.from_string(wallet)
        mint_pk = Pubkey.from_string(mint)

        resp = await client.get_token_accounts_by_owner(
            owner,
            {"mint": str(mint_pk)},
            encoding="jsonParsed",
        )
        
        total = 0.0
        for acc in resp.value:
            info = acc.account.data.parsed["info"]
            amt = info["tokenAmount"]
            total += float(amt.get("uiAmount") or 0.0)
        
        return total
        
    except Exception as e:
        logger.error(f"Failed to get token balance: {e}")
        return 0.0


class MultiRpcClient:
    """
    Multi-endpoint RPC client with fallback support.
    Useful for high-availability setups.
    """
    
    def __init__(self, rpc_urls: list[str]):
        self.rpc_urls = rpc_urls
        self._clients: list[SolanaClient] = [
            SolanaClient(url) for url in rpc_urls
        ]
        self._current_index = 0
    
    async def _get_working_client(self) -> SolanaClient:
        """Get a working client, rotating on failure."""
        for _ in range(len(self._clients)):
            client = self._clients[self._current_index]
            try:
                # Quick health check
                await client.get_slot()
                return client
            except Exception:
                self._current_index = (self._current_index + 1) % len(self._clients)
        
        # All failed, return first one anyway
        return self._clients[0]
    
    async def get_token_balance(self, wallet: str, mint: str) -> float:
        """Get token balance with failover."""
        for i in range(len(self._clients)):
            try:
                client = self._clients[(self._current_index + i) % len(self._clients)]
                return await client.get_token_balance(wallet, mint)
            except Exception as e:
                logger.warning(f"RPC {i} failed: {e}")
        
        return 0.0
    
    async def close(self) -> None:
        """Close all clients."""
        for client in self._clients:
            await client.close()
