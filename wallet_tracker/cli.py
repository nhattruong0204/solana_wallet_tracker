"""
Command Line Interface for Sol Wallet Tracker.

Commands:
- scan: Analyze a token and find profitable early buyers
- watch: Monitor wallet activity in real-time
- leaderboard: Show top profitable wallets
- wallet: Get wallet PnL details
"""
from __future__ import annotations
import argparse
import asyncio
import logging
import os
import signal
import sys
from datetime import datetime
from pathlib import Path

from rich.console import Console
from rich.table import Table
from rich.panel import Panel
from rich.live import Live
from rich.layout import Layout
from rich import box

from wallet_tracker.config import get_settings
from wallet_tracker.tracker import WalletTrackerEngine
from wallet_tracker.telegram import TelegramClient
from wallet_tracker.smart_money import SmartMoneyTracker, WalletLabel
from wallet_tracker.solscan import SolscanClient, ActivityTracker

console = Console()
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
    datefmt="%H:%M:%S",
)
logger = logging.getLogger(__name__)


def format_address(addr: str, length: int = 8) -> str:
    """Format address for display."""
    if len(addr) <= length * 2:
        return addr
    return f"{addr[:length]}...{addr[-4:]}"


def format_timestamp(ts: int) -> str:
    """Format Unix timestamp."""
    if not ts:
        return "N/A"
    dt = datetime.fromtimestamp(ts)
    return dt.strftime("%Y-%m-%d %H:%M:%S")


def format_pnl(value: float, decimals: int = 4) -> str:
    """Format PnL value with color indicator."""
    if value >= 0:
        return f"[green]+{value:,.{decimals}f}[/green]"
    return f"[red]{value:,.{decimals}f}[/red]"


async def cmd_scan(args: argparse.Namespace) -> None:
    """Scan a token to find profitable early buyers."""
    console.print(Panel(f"🔍 Scanning Token: [bold]{args.mint}[/bold]", style="blue"))
    
    engine = WalletTrackerEngine()
    
    try:
        with console.status("[bold green]Analyzing token..."):
            pair, wallet_stats = await engine.analyze_token(
                mint=args.mint,
                scan_txs=args.scan_txs,
                earliest_wallets=args.earliest_wallets,
            )
        
        # Display token info
        console.print()
        console.print(f"[bold]Token:[/bold] {pair.base_symbol} ({pair.base_name})")
        console.print(f"[bold]Pair:[/bold] {pair.base_symbol}/{pair.quote_symbol} on {pair.dex_id}")
        console.print(f"[bold]Pool:[/bold] {format_address(pair.pair_address, 12)}")
        console.print(f"[bold]Price:[/bold] ${pair.price_usd:,.8f} ({pair.price_native:,.8f} SOL)")
        console.print(f"[bold]Liquidity:[/bold] ${pair.liquidity_usd:,.0f}")
        console.print(f"[bold]24h Change:[/bold] {format_pnl(pair.price_change_24h, 2)}%")
        if pair.url:
            console.print(f"[bold]DexScreener:[/bold] {pair.url}")
        console.print()
        
        # Display leaderboard
        table = Table(
            title=f"Top {args.top} Profitable Wallets (Early Buyers)",
            box=box.ROUNDED,
            show_header=True,
            header_style="bold magenta",
        )
        
        table.add_column("#", justify="right", style="cyan", width=4)
        table.add_column("Wallet", style="dim")
        table.add_column("First Buy", justify="right")
        table.add_column("Buys", justify="right")
        table.add_column("Sells", justify="right")
        table.add_column("Holdings", justify="right")
        table.add_column("Realized", justify="right")
        table.add_column("Unrealized", justify="right")
        table.add_column("Total PnL (SOL)", justify="right", style="bold")
        table.add_column("ROI %", justify="right")
        
        for i, stats in enumerate(wallet_stats[:args.top], 1):
            # Medal for top 3
            rank = "🥇" if i == 1 else "🥈" if i == 2 else "🥉" if i == 3 else str(i)
            
            pnl_color = "green" if stats.total_pnl >= 0 else "red"
            roi_color = "green" if stats.roi_percent >= 0 else "red"
            
            table.add_row(
                rank,
                format_address(stats.address),
                format_timestamp(stats.first_buy_ts),
                str(stats.total_buys),
                str(stats.total_sells),
                f"{stats.current_holdings:,.2f}",
                f"[{pnl_color}]{stats.realized_pnl:+,.4f}[/{pnl_color}]",
                f"[{pnl_color}]{stats.unrealized_pnl:+,.4f}[/{pnl_color}]",
                f"[{pnl_color}]{stats.total_pnl:+,.4f}[/{pnl_color}]",
                f"[{roi_color}]{stats.roi_percent:+,.1f}%[/{roi_color}]",
            )
        
        console.print(table)
        
        # Summary
        total_profit = sum(s.total_pnl for s in wallet_stats if s.total_pnl > 0)
        profitable_count = sum(1 for s in wallet_stats if s.total_pnl > 0)
        
        console.print()
        console.print(f"[bold]Summary:[/bold]")
        console.print(f"  • Wallets analyzed: {len(wallet_stats)}")
        console.print(f"  • Profitable wallets: {profitable_count} ({profitable_count/len(wallet_stats)*100:.1f}%)")
        console.print(f"  • Total profit (profitable wallets): {total_profit:,.4f} SOL")
        
        # Offer to export
        if args.export:
            export_path = Path(args.export)
            with open(export_path, "w") as f:
                for stats in wallet_stats:
                    f.write(f"{stats.address}\n")
            console.print(f"\n[green]✓[/green] Exported {len(wallet_stats)} wallets to {export_path}")
        
    finally:
        await engine.close()


async def cmd_watch(args: argparse.Namespace) -> None:
    """Watch a token for wallet activity."""
    console.print(Panel(f"👁️ Watching Token: [bold]{args.mint}[/bold]", style="green"))
    
    engine = WalletTrackerEngine()
    
    # Load watchlist from file if provided
    watch_wallets: set[str] = set()
    if args.watchlist:
        watchlist_path = Path(args.watchlist)
        if watchlist_path.exists():
            with open(watchlist_path, "r") as f:
                for line in f:
                    wallet = line.strip()
                    if wallet and not wallet.startswith("#"):
                        watch_wallets.add(wallet)
            console.print(f"Loaded {len(watch_wallets)} wallets from {watchlist_path}")
    
    # Setup shutdown handler
    shutdown_event = asyncio.Event()
    
    def signal_handler(sig, frame):
        console.print("\n[yellow]Shutting down...[/yellow]")
        shutdown_event.set()
    
    signal.signal(signal.SIGINT, signal_handler)
    signal.signal(signal.SIGTERM, signal_handler)
    
    try:
        # Start watching
        await engine.start_watching(
            mint=args.mint,
            watch_wallets=watch_wallets if watch_wallets else None,
            auto_discover_earliest=args.auto_earliest,
            scan_txs=args.scan_txs,
        )
        
        # Register swap event handler
        def on_swap(swap):
            emoji = "🟢" if swap.side == "BUY" else "🔴"
            console.print(
                f"{emoji} [{datetime.now().strftime('%H:%M:%S')}] "
                f"{swap.side} {swap.base_amount:,.4f} tokens by {format_address(swap.user)} "
                f"({swap.quote_amount:,.4f} {swap.quote_symbol})"
            )
        
        engine.on_event("swap", on_swap)
        
        console.print(f"\n[bold green]✓ Watching started![/bold green]")
        console.print(f"  Polling interval: {args.interval}s")
        console.print(f"  Press Ctrl+C to stop\n")
        
        # Run polling loop
        polling_task = asyncio.create_task(
            engine.run_polling_loop(
                poll_interval=args.interval,
                poll_limit=args.poll_limit,
            )
        )
        
        # Wait for shutdown signal
        await shutdown_event.wait()
        
        # Cleanup
        engine.stop()
        polling_task.cancel()
        
        try:
            await polling_task
        except asyncio.CancelledError:
            pass
        
    finally:
        await engine.close()
        console.print("[green]✓ Shutdown complete[/green]")


async def cmd_wallet(args: argparse.Namespace) -> None:
    """Get PnL details for a specific wallet."""
    console.print(Panel(f"👛 Wallet Analysis: [bold]{format_address(args.wallet)}[/bold]", style="cyan"))
    
    engine = WalletTrackerEngine()
    
    try:
        # Get wallet swaps from storage
        swaps = engine.storage.get_wallet_swaps(args.wallet, args.mint, limit=1000)
        
        if not swaps:
            console.print("[yellow]No swap history found for this wallet/token combination[/yellow]")
            console.print("Tip: Run 'scan' command first to populate the database")
            return
        
        # Get current pair info
        with console.status("[bold]Fetching current price..."):
            pair = await engine.dex.get_best_pair(args.mint)
            if not pair:
                console.print("[red]Could not find trading pair[/red]")
                return
            
            pnl_report = await engine.get_wallet_pnl(args.wallet, args.mint)
        
        if not pnl_report:
            console.print("[yellow]Could not calculate PnL[/yellow]")
            return
        
        # Display wallet info
        console.print()
        console.print(f"[bold]Token:[/bold] {pair.base_symbol}")
        console.print(f"[bold]Current Price:[/bold] {pair.price_native:,.8f} SOL (${pair.price_usd:,.8f})")
        console.print()
        
        # PnL Summary
        pnl_color = "green" if pnl_report.total_pnl >= 0 else "red"
        
        console.print(f"[bold]Position:[/bold]")
        console.print(f"  • Holdings: {pnl_report.current_holdings:,.4f} {pair.base_symbol}")
        console.print(f"  • Avg Buy Price: {pnl_report.avg_buy_price:,.8f} SOL")
        console.print(f"  • Total Bought: {pnl_report.total_bought_qty:,.4f} tokens ({pnl_report.total_bought_value:,.4f} SOL)")
        console.print(f"  • Total Sold: {pnl_report.total_sold_qty:,.4f} tokens ({pnl_report.total_sold_value:,.4f} SOL)")
        console.print()
        
        console.print(f"[bold]PnL (SOL):[/bold]")
        console.print(f"  • Realized: [{pnl_color}]{pnl_report.realized_pnl:+,.4f}[/{pnl_color}]")
        console.print(f"  • Unrealized: [{pnl_color}]{pnl_report.unrealized_pnl:+,.4f}[/{pnl_color}]")
        console.print(f"  • [bold]Total: [{pnl_color}]{pnl_report.total_pnl:+,.4f}[/{pnl_color}][/bold]")
        console.print(f"  • ROI: [{pnl_color}]{pnl_report.roi_percent:+,.1f}%[/{pnl_color}]")
        
        if pnl_report.total_bought_value > 0:
            multiple = (pnl_report.total_sold_value + pnl_report.current_holdings * pair.price_native) / pnl_report.total_bought_value
            console.print(f"  • Multiple: [{pnl_color}]{multiple:,.2f}x[/{pnl_color}]")
        
        # Recent trades
        console.print()
        console.print("[bold]Recent Trades:[/bold]")
        
        trades_table = Table(box=box.SIMPLE)
        trades_table.add_column("Time", style="dim")
        trades_table.add_column("Side")
        trades_table.add_column("Amount", justify="right")
        trades_table.add_column("Price (SOL)", justify="right")
        trades_table.add_column("Signature", style="dim")
        
        for swap in swaps[:10]:
            side_style = "green" if swap.side == "BUY" else "red"
            price = swap.quote_amount / swap.base_amount if swap.base_amount > 0 else 0
            
            trades_table.add_row(
                format_timestamp(swap.timestamp),
                f"[{side_style}]{swap.side}[/{side_style}]",
                f"{swap.base_amount:,.4f}",
                f"{price:,.8f}",
                format_address(swap.signature, 8),
            )
        
        console.print(trades_table)
        
    finally:
        await engine.close()


async def cmd_leaderboard(args: argparse.Namespace) -> None:
    """Show top profitable wallets for a token."""
    console.print(Panel(f"🏆 Leaderboard: [bold]{args.mint[:8]}...[/bold]", style="yellow"))
    
    engine = WalletTrackerEngine()
    
    try:
        with console.status("[bold]Calculating leaderboard..."):
            results = await engine.get_leaderboard(args.mint, top_n=args.top)
        
        if not results:
            console.print("[yellow]No data found. Run 'scan' command first.[/yellow]")
            return
        
        # Get token info
        pair = await engine.dex.get_best_pair(args.mint)
        symbol = pair.base_symbol if pair else "TOKEN"
        
        table = Table(
            title=f"Top {args.top} Profitable Wallets - {symbol}",
            box=box.ROUNDED,
        )
        
        table.add_column("#", justify="right", style="cyan", width=4)
        table.add_column("Wallet")
        table.add_column("Holdings", justify="right")
        table.add_column("Total PnL (SOL)", justify="right", style="bold")
        table.add_column("ROI %", justify="right")
        
        for i, (wallet, pnl) in enumerate(results, 1):
            rank = "🥇" if i == 1 else "🥈" if i == 2 else "🥉" if i == 3 else str(i)
            pnl_color = "green" if pnl.total_pnl >= 0 else "red"
            
            table.add_row(
                rank,
                format_address(wallet),
                f"{pnl.current_holdings:,.2f}",
                f"[{pnl_color}]{pnl.total_pnl:+,.4f}[/{pnl_color}]",
                f"[{pnl_color}]{pnl.roi_percent:+,.1f}%[/{pnl_color}]",
            )
        
        console.print(table)
        
    finally:
        await engine.close()


async def cmd_smart_money(args: argparse.Namespace) -> None:
    """Analyze a token and extract smart money wallets."""
    console.print(Panel(f"🧠 Smart Money Analysis: [bold]{args.mint[:12]}...[/bold]", style="magenta"))
    
    engine = WalletTrackerEngine()
    smart_tracker = SmartMoneyTracker(
        storage=engine.storage,
        helius_client=engine.helius,
        dex_client=engine.dex,
        solana_client=engine.solana,
    )
    
    try:
        # Analyze token for smart money
        with console.status("[bold magenta]Analyzing smart money..."):
            analysis = await smart_tracker.analyze_token_smart_money(
                mint=args.mint,
                top_n=args.top,
                scan_txs=args.scan_txs,
            )
        
        # Display token info
        console.print()
        console.print(f"[bold]Token:[/bold] {analysis.token_symbol} ({analysis.token_name})")
        console.print(f"[bold]Price:[/bold] ${analysis.current_price_usd:,.8f}")
        console.print()
        
        if not analysis.top_profitable:
            console.print("[yellow]No profitable wallets found for this token.[/yellow]")
            console.print("Try increasing --scan-txs or check if the token has enough trading activity.")
            return
        
        profiles = analysis.top_profitable[:args.top]
        
        # Display top smart money wallets
        table = Table(
            title=f"🏆 Top {len(profiles)} Smart Money Wallets - {analysis.token_symbol}",
            box=box.ROUNDED,
            show_header=True,
            header_style="bold magenta",
        )
        
        table.add_column("#", justify="right", style="cyan", width=4)
        table.add_column("Wallet", style="dim")
        table.add_column("Label", justify="center")
        table.add_column("Score", justify="right")
        table.add_column("SOL Bal", justify="right")
        table.add_column("Total PnL", justify="right", style="bold")
        table.add_column("Win Rate", justify="right")
        
        label_emoji = {
            WalletLabel.SMART_MONEY: "🧠",
            WalletLabel.WHALE: "🐋",
            WalletLabel.DEVELOPER: "👨‍💻",
            WalletLabel.SNIPER: "🎯",
            WalletLabel.DIAMOND_HANDS: "💎",
            WalletLabel.PAPER_HANDS: "📄",
            WalletLabel.NEW_WALLET: "🆕",
            WalletLabel.BOT: "🤖",
            WalletLabel.EARLY_BUYER: "⚡",
            WalletLabel.INFLUENCER: "⭐",
            WalletLabel.EXCHANGE: "🏦",
            WalletLabel.UNKNOWN: "❓",
        }
        
        for i, profile in enumerate(profiles, 1):
            rank = "🥇" if i == 1 else "🥈" if i == 2 else "🥉" if i == 3 else str(i)
            pnl_color = "green" if profile.total_pnl >= 0 else "red"
            
            emoji = label_emoji.get(profile.primary_label, "❓")
            label_str = f"{emoji} {profile.primary_label.value}"
            
            table.add_row(
                rank,
                format_address(profile.address),
                label_str,
                f"{profile.confidence_score:.2f}",
                f"{profile.sol_balance:,.2f}",
                f"[{pnl_color}]{profile.total_pnl:+,.4f}[/{pnl_color}]",
                f"{profile.win_rate:.1f}%",
            )
        
        console.print(table)
        
        # Label distribution
        console.print()
        console.print("[bold]📊 Wallet Classification Summary:[/bold]")
        label_counts: dict[str, int] = {}
        for p in profiles:
            label = p.primary_label.value
            label_counts[label] = label_counts.get(label, 0) + 1
        
        for label, count in sorted(label_counts.items(), key=lambda x: -x[1]):
            pct = count / len(profiles) * 100
            console.print(f"  • {label}: {count} wallets ({pct:.1f}%)")
        
        # Summary stats
        smart_money_wallets = [p for p in profiles if p.primary_label == WalletLabel.SMART_MONEY]
        whale_wallets = [p for p in profiles if p.primary_label == WalletLabel.WHALE]
        
        console.print()
        console.print(f"[bold]Summary:[/bold]")
        console.print(f"  • Total wallets analyzed: {len(profiles)}")
        console.print(f"  • Smart Money wallets: {len(smart_money_wallets)}")
        console.print(f"  • Whale wallets: {len(whale_wallets)}")
        
        if smart_money_wallets:
            avg_pnl = sum(p.total_pnl for p in smart_money_wallets) / len(smart_money_wallets)
            console.print(f"  • Avg Smart Money PnL: {format_pnl(avg_pnl, 4)}")
        
        # Save to database if requested
        if args.save:
            console.print()
            with console.status("[bold green]Saving to database..."):
                for profile in profiles:
                    engine.storage.add_smart_money_wallet(
                        address=profile.address,
                        primary_label=profile.primary_label.value,
                        labels=[l.value for l in profile.labels],
                        confidence_score=profile.confidence_score,
                        sol_balance=profile.sol_balance,
                        total_portfolio_value_usd=profile.total_portfolio_value_usd,
                        total_pnl=profile.total_pnl,
                        total_realized_pnl=profile.total_realized_pnl,
                        win_rate=profile.win_rate,
                        total_trades=profile.total_trades,
                        winning_trades=profile.winning_trades,
                        tokens_traded=profile.tokens_traded,
                        first_seen_ts=profile.first_seen_ts,
                        last_activity_ts=profile.last_activity_ts,
                        is_monitored=args.monitor,
                    )
            
            console.print(f"[green]✓[/green] Saved {len(profiles)} wallet profiles to database")
            
            if args.monitor:
                console.print(f"[green]✓[/green] Enabled monitoring for all wallets")
        
        # Export to file
        if args.export:
            export_path = Path(args.export)
            with open(export_path, "w") as f:
                f.write("address,label,score,sol_balance,total_pnl,win_rate\n")
                for p in profiles:
                    f.write(f"{p.address},{p.primary_label.value},{p.confidence_score:.4f},{p.sol_balance:.4f},{p.total_pnl:.4f},{p.win_rate:.2f}\n")
            console.print(f"[green]✓[/green] Exported to {export_path}")
        
    finally:
        await engine.close()


async def cmd_top_traders(args: argparse.Namespace) -> None:
    """Fetch top N most profitable traders for a token and save to database."""
    console.print(Panel(f"💰 Top Traders Analysis: [bold]{args.mint[:12]}...[/bold]", style="green"))
    
    engine = WalletTrackerEngine()
    smart_tracker = SmartMoneyTracker(
        storage=engine.storage,
        helius_client=engine.helius,
        dex_client=engine.dex,
        solana_client=engine.solana,
    )
    
    try:
        # Get token info first for display
        pair = await engine.dex.get_best_pair(args.mint)
        if pair:
            console.print(f"[bold]Token:[/bold] {pair.base_symbol} ({pair.base_name})")
            console.print(f"[bold]Price:[/bold] ${pair.price_usd:,.8f} ({pair.price_native:.8f} SOL)")
            console.print()
        
        # Determine scan limit
        scan_limit = None if args.all else args.scan_txs
        scan_msg = "ALL" if args.all else str(args.scan_txs)
        
        # Fetch top traders
        with console.status(f"[bold green]Scanning {scan_msg} transactions and calculating PnL for top {args.top} traders..."):
            top_traders = await smart_tracker.get_top_traders(
                mint=args.mint,
                top_n=args.top,
                scan_txs=scan_limit,
                save_to_db=True,  # Always save to database
                add_to_watchlist=args.watchlist,
            )
        
        if not top_traders:
            console.print("[yellow]No traders found for this token.[/yellow]")
            console.print("The token might have very limited trading activity.")
            return
        
        # Display results
        symbol = pair.base_symbol if pair else "TOKEN"
        
        table = Table(
            title=f"🏆 Top {len(top_traders)} Most Profitable Traders - {symbol}",
            box=box.ROUNDED,
            show_header=True,
            header_style="bold green",
        )
        
        table.add_column("#", justify="right", style="cyan", width=4)
        table.add_column("Wallet Address", style="dim")
        table.add_column("Label", justify="center")
        table.add_column("Realized PnL", justify="right")
        table.add_column("Unrealized PnL", justify="right")
        table.add_column("Total PnL", justify="right", style="bold")
        table.add_column("ROI %", justify="right")
        table.add_column("Holdings", justify="right")
        table.add_column("Trades", justify="right")
        
        label_emoji = {
            WalletLabel.SMART_MONEY: "🧠",
            WalletLabel.WHALE: "🐋",
            WalletLabel.DEVELOPER: "👨‍💻",
            WalletLabel.SNIPER: "🎯",
            WalletLabel.DIAMOND_HANDS: "💎",
            WalletLabel.PAPER_HANDS: "📄",
            WalletLabel.NEW_WALLET: "🆕",
            WalletLabel.BOT: "🤖",
            WalletLabel.EARLY_BUYER: "⚡",
            WalletLabel.INFLUENCER: "⭐",
            WalletLabel.EXCHANGE: "🏦",
            WalletLabel.UNKNOWN: "❓",
        }
        
        total_pnl_sum = 0.0
        for i, profile in enumerate(top_traders, 1):
            rank = "🥇" if i == 1 else "🥈" if i == 2 else "🥉" if i == 3 else str(i)
            
            # PnL colors
            realized_color = "green" if profile.token_realized_pnl >= 0 else "red"
            unrealized_color = "green" if profile.token_unrealized_pnl >= 0 else "red"
            total_color = "green" if profile.token_total_pnl >= 0 else "red"
            roi_color = "green" if profile.token_roi_percent >= 0 else "red"
            
            emoji = label_emoji.get(profile.primary_label, "❓")
            label_str = f"{emoji} {profile.primary_label.value}"
            
            table.add_row(
                rank,
                format_address(profile.address),
                label_str,
                f"[{realized_color}]{profile.token_realized_pnl:+,.4f}[/{realized_color}] SOL",
                f"[{unrealized_color}]{profile.token_unrealized_pnl:+,.4f}[/{unrealized_color}] SOL",
                f"[{total_color}]{profile.token_total_pnl:+,.4f}[/{total_color}] SOL",
                f"[{roi_color}]{profile.token_roi_percent:+,.1f}%[/{roi_color}]",
                f"{profile.token_holdings:,.2f}",
                str(profile.total_trades),
            )
            total_pnl_sum += profile.token_total_pnl
        
        console.print(table)
        
        # Summary stats
        console.print()
        avg_pnl = total_pnl_sum / len(top_traders) if top_traders else 0
        profitable_count = sum(1 for t in top_traders if t.token_total_pnl > 0)
        avg_roi = sum(t.token_roi_percent for t in top_traders) / len(top_traders) if top_traders else 0
        
        console.print("[bold]📊 Summary:[/bold]")
        console.print(f"  • Wallets analyzed: {len(top_traders)}")
        console.print(f"  • Profitable wallets: {profitable_count}/{len(top_traders)} ({profitable_count/len(top_traders)*100:.1f}%)")
        console.print(f"  • Combined PnL: {format_pnl(total_pnl_sum, 4)}")
        console.print(f"  • Average PnL: {format_pnl(avg_pnl, 4)}")
        console.print(f"  • Average ROI: {avg_roi:+,.1f}%")
        
        # Wallet labels breakdown
        label_counts: dict[str, int] = {}
        for p in top_traders:
            label = p.primary_label.value
            label_counts[label] = label_counts.get(label, 0) + 1
        
        console.print()
        console.print("[bold]🏷️ Trader Classification:[/bold]")
        for label, count in sorted(label_counts.items(), key=lambda x: -x[1]):
            emoji = label_emoji.get(WalletLabel(label), "❓")
            console.print(f"  • {emoji} {label}: {count} wallets")
        
        # Confirmation messages
        console.print()
        console.print(f"[green]✓[/green] Saved {len(top_traders)} top traders to database (smart_money_wallets table)")
        
        if args.watchlist:
            console.print(f"[green]✓[/green] Added {len(top_traders)} wallets to watchlist for monitoring")
        
        # Export if requested
        if args.export:
            export_path = Path(args.export)
            with open(export_path, "w") as f:
                f.write("address,label,realized_pnl,unrealized_pnl,total_pnl,roi_percent,holdings,trades\n")
                for p in top_traders:
                    f.write(f"{p.address},{p.primary_label.value},{p.token_realized_pnl:.6f},{p.token_unrealized_pnl:.6f},{p.token_total_pnl:.6f},{p.token_roi_percent:.2f},{p.token_holdings:.6f},{p.total_trades}\n")
            console.print(f"[green]✓[/green] Exported to {export_path}")
        
        # Tips and warnings
        console.print()
        if not args.all and args.scan_txs < 10000:
            console.print("[yellow]⚠️  Note: Only scanned most recent transactions. For more accurate results:[/yellow]")
            console.print("[dim]   • Use --scan-txs 10000 (or higher) to scan more history[/dim]")
            console.print("[dim]   • Use --all to scan ALL transactions (may take longer)[/dim]")
        console.print()
        console.print("[dim]💡 Tip: Use 'wallet-tracker smart-money-list' to view all saved wallets[/dim]")
        console.print("[dim]💡 Tip: Use 'wallet-tracker monitor-smart-money' to track their activity[/dim]")
        
    finally:
        await engine.close()


async def cmd_earliest_buyers(args: argparse.Namespace) -> None:
    """Fetch earliest buyers/investors for a token with their current PnL."""
    console.print(Panel(f"⚡ Earliest Buyers Analysis: [bold]{args.mint[:12]}...[/bold]", style="yellow"))
    
    engine = WalletTrackerEngine()
    smart_tracker = SmartMoneyTracker(
        storage=engine.storage,
        helius_client=engine.helius,
        dex_client=engine.dex,
        solana_client=engine.solana,
    )
    
    try:
        # Get token info first for display
        pair = await engine.dex.get_best_pair(args.mint)
        if pair:
            console.print(f"[bold]Token:[/bold] {pair.base_symbol} ({pair.base_name})")
            console.print(f"[bold]Price:[/bold] ${pair.price_usd:,.8f} ({pair.price_native:.8f} SOL)")
            
            # Show token creation time
            if pair.created_at:
                from datetime import datetime
                # Handle both seconds and milliseconds timestamps
                ts = pair.created_at / 1000 if pair.created_at > 10**10 else pair.created_at
                creation_time = datetime.fromtimestamp(ts)
                console.print(f"[bold]Pool Created:[/bold] {creation_time.strftime('%Y-%m-%d %H:%M:%S UTC')}")
            console.print()
        
        # Determine scan limit
        scan_limit = None if args.all else args.scan_txs
        scan_msg = "ALL" if args.all else str(args.scan_txs)
        
        # Fetch earliest buyers
        with console.status(f"[bold yellow]Scanning {scan_msg} transactions to find first {args.top} buyers..."):
            earliest = await smart_tracker.get_earliest_buyers(
                mint=args.mint,
                top_n=args.top,
                scan_txs=scan_limit,
                save_to_db=args.save,
            )
        
        if not earliest:
            console.print("[yellow]No buyers found for this token.[/yellow]")
            return
        
        # Display results
        symbol = pair.base_symbol if pair else "TOKEN"
        
        table = Table(
            title=f"⚡ First {len(earliest)} Buyers - {symbol}",
            box=box.ROUNDED,
            show_header=True,
            header_style="bold yellow",
        )
        
        table.add_column("#", justify="right", style="cyan", width=4)
        table.add_column("Wallet Address", style="dim")
        table.add_column("Entry Time", justify="right")
        table.add_column("Entry Price", justify="right")
        table.add_column("Label", justify="center")
        table.add_column("Total PnL", justify="right", style="bold")
        table.add_column("ROI %", justify="right")
        table.add_column("Still Holds", justify="center")
        table.add_column("Trades", justify="right")
        
        label_emoji = {
            WalletLabel.SMART_MONEY: "🧠",
            WalletLabel.WHALE: "🐋",
            WalletLabel.DEVELOPER: "👨‍💻",
            WalletLabel.SNIPER: "🎯",
            WalletLabel.DIAMOND_HANDS: "💎",
            WalletLabel.PAPER_HANDS: "📄",
            WalletLabel.NEW_WALLET: "🆕",
            WalletLabel.BOT: "🤖",
            WalletLabel.EARLY_BUYER: "⚡",
            WalletLabel.INFLUENCER: "⭐",
            WalletLabel.EXCHANGE: "🏦",
            WalletLabel.UNKNOWN: "❓",
        }
        
        total_pnl_sum = 0.0
        still_holding_count = 0
        
        for i, profile in enumerate(earliest, 1):
            # Calculate time since entry
            if profile.token_entry_ts:
                from datetime import datetime
                entry_time = datetime.fromtimestamp(profile.token_entry_ts)
                entry_str = entry_time.strftime("%Y-%m-%d %H:%M")
            else:
                entry_str = "Unknown"
            
            # PnL colors
            total_color = "green" if profile.token_total_pnl >= 0 else "red"
            roi_color = "green" if profile.token_roi_percent >= 0 else "red"
            
            emoji = label_emoji.get(profile.primary_label, "❓")
            label_str = f"{emoji} {profile.primary_label.value}"
            
            still_holds = "✅" if profile.token_holdings > 0 else "❌"
            if profile.token_holdings > 0:
                still_holding_count += 1
            
            table.add_row(
                str(i),
                format_address(profile.address),
                entry_str,
                f"${profile.token_entry_price * (pair.price_usd / pair.price_native):.8f}" if pair and profile.token_entry_price > 0 else "N/A",
                label_str,
                f"[{total_color}]{profile.token_total_pnl:+,.4f}[/{total_color}] SOL",
                f"[{roi_color}]{profile.token_roi_percent:+,.1f}%[/{roi_color}]",
                still_holds,
                str(profile.total_trades),
            )
            total_pnl_sum += profile.token_total_pnl
        
        console.print(table)
        
        # Summary stats
        console.print()
        avg_pnl = total_pnl_sum / len(earliest) if earliest else 0
        profitable_count = sum(1 for t in earliest if t.token_total_pnl > 0)
        avg_roi = sum(t.token_roi_percent for t in earliest) / len(earliest) if earliest else 0
        
        console.print("[bold]📊 Summary:[/bold]")
        console.print(f"  • Earliest buyers analyzed: {len(earliest)}")
        console.print(f"  • Still holding: {still_holding_count}/{len(earliest)} ({still_holding_count/len(earliest)*100:.1f}%)")
        console.print(f"  • Profitable: {profitable_count}/{len(earliest)} ({profitable_count/len(earliest)*100:.1f}%)")
        console.print(f"  • Combined PnL: {format_pnl(total_pnl_sum, 4)}")
        console.print(f"  • Average PnL: {format_pnl(avg_pnl, 4)}")
        console.print(f"  • Average ROI: {avg_roi:+,.1f}%")
        
        # Classification breakdown
        label_counts: dict[str, int] = {}
        for p in earliest:
            label = p.primary_label.value
            label_counts[label] = label_counts.get(label, 0) + 1
        
        console.print()
        console.print("[bold]🏷️ Buyer Classification:[/bold]")
        for label, count in sorted(label_counts.items(), key=lambda x: -x[1]):
            emoji = label_emoji.get(WalletLabel(label), "❓")
            console.print(f"  • {emoji} {label}: {count} wallets")
        
        # Save confirmation
        if args.save:
            console.print()
            console.print(f"[green]✓[/green] Saved {len(earliest)} earliest buyers to database")
        
        # Export if requested
        if args.export:
            export_path = Path(args.export)
            with open(export_path, "w") as f:
                f.write("rank,address,entry_time,entry_price_sol,label,total_pnl,roi_percent,holdings,trades\n")
                for i, p in enumerate(earliest, 1):
                    entry_time = datetime.fromtimestamp(p.token_entry_ts).isoformat() if p.token_entry_ts else ""
                    f.write(f"{i},{p.address},{entry_time},{p.token_entry_price:.8f},{p.primary_label.value},{p.token_total_pnl:.6f},{p.token_roi_percent:.2f},{p.token_holdings:.6f},{p.total_trades}\n")
            console.print(f"[green]✓[/green] Exported to {export_path}")
        
        # Tips and warnings
        console.print()
        if not args.all and args.scan_txs < 10000:
            console.print("[yellow]⚠️  Note: Limited scan may miss the very first buyers.[/yellow]")
            console.print("[dim]   • Use --all to scan ALL transactions for complete history[/dim]")
        console.print()
        console.print("[dim]💡 Tip: Look for 'sniper' or 'early_buyer' labels - they got in very early![/dim]")
        console.print("[dim]💡 Tip: Diamond hands (💎) are still holding their position[/dim]")
        
    finally:
        await engine.close()


async def cmd_smart_money_list(args: argparse.Namespace) -> None:
    """List saved smart money wallets."""
    console.print(Panel("🧠 Smart Money Wallet Database", style="magenta"))
    
    engine = WalletTrackerEngine()
    
    try:
        wallets = engine.storage.get_smart_money_wallets(
            label=args.label,
            min_pnl=args.min_pnl,
            is_monitored=True if args.monitored_only else None,
            limit=args.limit,
            order_by=args.sort,
        )
        
        if not wallets:
            console.print("[yellow]No smart money wallets found.[/yellow]")
            console.print("Run 'smart-money --save' on a token first.")
            return
        
        table = Table(
            title=f"Smart Money Wallets ({len(wallets)} shown)",
            box=box.ROUNDED,
        )
        
        table.add_column("#", justify="right", style="cyan", width=4)
        table.add_column("Wallet", style="dim")
        table.add_column("Label", justify="center")
        table.add_column("Score", justify="right")
        table.add_column("SOL Bal", justify="right")
        table.add_column("Total PnL", justify="right", style="bold")
        table.add_column("Win Rate", justify="right")
        table.add_column("Trades", justify="right")
        table.add_column("Monitor", justify="center")
        
        for i, w in enumerate(wallets, 1):
            pnl_color = "green" if w["total_pnl"] >= 0 else "red"
            monitor_icon = "✅" if w["is_monitored"] else "❌"
            
            table.add_row(
                str(i),
                format_address(w["address"]),
                w["primary_label"],
                f"{w['confidence_score']:.2f}",
                f"{w['sol_balance']:,.2f}",
                f"[{pnl_color}]{w['total_pnl']:+,.4f}[/{pnl_color}]",
                f"{w['win_rate']:.1f}%",
                str(w["total_trades"]),
                monitor_icon,
            )
        
        console.print(table)
        
        # Stats
        stats = engine.storage.get_smart_money_stats()
        console.print()
        console.print("[bold]Database Statistics:[/bold]")
        console.print(f"  • Total wallets: {stats['total_wallets']}")
        console.print(f"  • Monitored: {stats['monitored_count']}")
        console.print(f"  • Total PnL: {format_pnl(stats['total_pnl'], 4)}")
        console.print(f"  • Avg Win Rate: {stats['avg_win_rate']:.1f}%")
        
        if stats['by_label']:
            console.print()
            console.print("[bold]By Label:[/bold]")
            for label, count in sorted(stats['by_label'].items(), key=lambda x: -x[1]):
                console.print(f"  • {label}: {count}")
        
    finally:
        await engine.close()


async def cmd_monitor_smart_money(args: argparse.Namespace) -> None:
    """Monitor smart money wallet activity."""
    console.print(Panel("👁️ Smart Money Activity Monitor", style="cyan"))
    
    engine = WalletTrackerEngine()
    smart_tracker = SmartMoneyTracker(
        storage=engine.storage,
        helius_client=engine.helius,
        dex_client=engine.dex,
        solana_client=engine.solana,
    )
    
    # Setup shutdown handler
    shutdown_event = asyncio.Event()
    
    def signal_handler(sig, frame):
        console.print("\n[yellow]Shutting down monitor...[/yellow]")
        shutdown_event.set()
    
    signal.signal(signal.SIGINT, signal_handler)
    signal.signal(signal.SIGTERM, signal_handler)
    
    try:
        # Get monitored wallets
        monitored = engine.storage.get_monitored_wallets()
        
        if not monitored:
            console.print("[yellow]No wallets are being monitored.[/yellow]")
            console.print("Run 'smart-money --save --monitor' on a token first.")
            return
        
        console.print(f"[bold green]Monitoring {len(monitored)} wallets[/bold green]")
        console.print(f"Polling interval: {args.interval}s")
        console.print("Press Ctrl+C to stop\n")
        
        label_emoji = {
            "smart_money": "🧠",
            "whale": "🐋",
            "developer": "👨‍💻",
            "sniper": "🎯",
            "diamond_hands": "💎",
            "paper_hands": "📄",
            "new_wallet": "🆕",
            "copy_trader": "📋",
            "mev_bot": "🤖",
            "market_maker": "⚖️",
            "unknown": "❓",
        }
        
        last_check = 0
        
        while not shutdown_event.is_set():
            # Check for new transactions
            current_time = int(datetime.now().timestamp())
            
            for wallet_addr in monitored:
                try:
                    # Get recent transactions
                    txs = await engine.helius.get_signatures(wallet_addr, limit=5)
                    
                    for tx in txs:
                        tx_ts = tx.get("timestamp", 0)
                        if tx_ts <= last_check:
                            continue
                        
                        # Parse swap if any
                        parsed = await engine.helius.get_parsed_transaction(tx["signature"])
                        if not parsed:
                            continue
                        
                        swap = engine.helius.parse_swap_event(parsed)
                        if not swap:
                            continue
                        
                        # Get wallet info
                        wallet_info = engine.storage.get_smart_money_wallet(wallet_addr)
                        label = wallet_info["primary_label"] if wallet_info else "unknown"
                        emoji = label_emoji.get(label, "❓")
                        
                        # Get token info
                        pair = await engine.dex.get_best_pair(swap.base_mint)
                        symbol = pair.base_symbol if pair else swap.base_mint[:8]
                        
                        # Display activity
                        side_emoji = "🟢" if swap.side == "BUY" else "🔴"
                        time_str = datetime.now().strftime("%H:%M:%S")
                        
                        console.print(
                            f"[{time_str}] {emoji} {side_emoji} "
                            f"[bold]{label}[/bold] {format_address(wallet_addr)} "
                            f"{swap.side} {swap.base_amount:,.2f} {symbol} "
                            f"({swap.quote_amount:,.4f} SOL)"
                        )
                        
                        # Record activity
                        engine.storage.add_wallet_activity(
                            wallet=wallet_addr,
                            activity_type="swap",
                            timestamp=tx_ts,
                            token_mint=swap.base_mint,
                            token_symbol=symbol,
                            side=swap.side,
                            amount=swap.base_amount,
                            value_sol=swap.quote_amount,
                            value_usd=swap.quote_amount * 180,  # Approximate
                            tx_signature=swap.signature,
                        )
                        
                except Exception as e:
                    logger.debug(f"Error checking wallet {wallet_addr}: {e}")
            
            last_check = current_time
            
            # Wait for interval or shutdown
            try:
                await asyncio.wait_for(shutdown_event.wait(), timeout=args.interval)
            except asyncio.TimeoutError:
                pass
        
    finally:
        await engine.close()
        console.print("[green]✓ Monitor stopped[/green]")


async def cmd_bot(args: argparse.Namespace) -> None:
    """Run as interactive Telegram bot."""
    settings = get_settings()
    
    if not settings.telegram_bot_token:
        console.print("[red]TELEGRAM_BOT_TOKEN not set[/red]")
        return
    
    engine = WalletTrackerEngine()
    telegram = TelegramClient(
        bot_token=settings.telegram_bot_token,
        default_chat_id=settings.telegram_chat_id,
    )
    
    # Register commands
    @telegram.command("start")
    async def cmd_start(message: dict, args: str):
        await telegram.send_message(
            "👋 <b>Welcome to Sol Wallet Tracker!</b>\n\n"
            "Commands:\n"
            "/scan <mint> - Analyze token & find early buyers\n"
            "/watch <mint> - Start watching a token\n"
            "/stop - Stop watching\n"
            "/wallet <address> <mint> - Get wallet PnL\n"
            "/leaderboard <mint> - Show top wallets\n"
            "/help - Show help",
            chat_id=str(message["chat"]["id"]),
        )
    
    @telegram.command("help")
    async def cmd_help(message: dict, args: str):
        await telegram.send_message(
            "📖 <b>Available Commands</b>\n\n"
            "<b>/scan</b> &lt;mint&gt;\n"
            "Analyze a token and find the most profitable early buyers.\n\n"
            "<b>/watch</b> &lt;mint&gt; [count]\n"
            "Start monitoring a token. Optionally specify how many early buyers to track.\n\n"
            "<b>/stop</b>\n"
            "Stop all active monitoring.\n\n"
            "<b>/wallet</b> &lt;wallet&gt; &lt;mint&gt;\n"
            "Get detailed PnL for a specific wallet.\n\n"
            "<b>/leaderboard</b> &lt;mint&gt;\n"
            "Show top 20 most profitable wallets.\n\n"
            "<b>🧠 Smart Money Commands:</b>\n\n"
            "<b>/smartmoney</b> &lt;mint&gt; [save]\n"
            "Analyze and classify wallets. Add 'save' to store.\n\n"
            "<b>/smartlist</b> [label]\n"
            "List saved smart money wallets. Filter by label.\n\n"
            "<b>/monitor</b> &lt;wallet&gt; [on/off]\n"
            "Enable/disable monitoring for a wallet.\n\n"
            "💡 <i>Tip: You can send just a token mint address to auto-scan it.</i>",
            chat_id=str(message["chat"]["id"]),
        )
    
    @telegram.command("scan")
    async def handle_scan(message: dict, args: str):
        chat_id = str(message["chat"]["id"])
        
        if not args:
            await telegram.send_message("Usage: /scan <token_mint>", chat_id=chat_id)
            return
        
        mint = args.split()[0]
        
        await telegram.send_message(f"🔍 Scanning token {mint[:8]}...", chat_id=chat_id)
        
        try:
            pair, stats = await engine.analyze_token(mint, scan_txs=3000, earliest_wallets=100)
            
            # Format results
            entries = [(s.address, s.total_pnl, s.current_holdings) for s in stats[:10]]
            leaderboard_msg = TelegramClient.format_leaderboard(
                f"Top 10 Early Buyers - {pair.base_symbol}",
                entries,
                "SOL"
            )
            
            await telegram.send_message(
                TelegramClient.format_token_info(
                    symbol=pair.base_symbol,
                    name=pair.base_name,
                    mint=mint,
                    price_usd=pair.price_usd,
                    price_sol=pair.price_native,
                    liquidity_usd=pair.liquidity_usd,
                    volume_24h=pair.volume_24h,
                    price_change_24h=pair.price_change_24h,
                    market_cap=pair.market_cap,
                    dex=pair.dex_id,
                    pair_age_hours=pair.age_hours,
                ),
                chat_id=chat_id,
            )
            
            await telegram.send_message(leaderboard_msg, chat_id=chat_id)
            
        except Exception as e:
            await telegram.send_message(f"❌ Error: {e}", chat_id=chat_id)
    
    @telegram.command("watch")
    async def handle_watch(message: dict, args: str):
        chat_id = str(message["chat"]["id"])
        parts = args.split()
        
        if not parts:
            await telegram.send_message("Usage: /watch <token_mint> [earliest_count]", chat_id=chat_id)
            return
        
        mint = parts[0]
        auto_earliest = int(parts[1]) if len(parts) > 1 else 50
        
        try:
            await engine.start_watching(
                mint=mint,
                auto_discover_earliest=auto_earliest,
                scan_txs=3000,
            )
            
            # Start polling in background
            asyncio.create_task(engine.run_polling_loop())
            
        except Exception as e:
            await telegram.send_message(f"❌ Error: {e}", chat_id=chat_id)
    
    @telegram.command("stop")
    async def handle_stop(message: dict, args: str):
        chat_id = str(message["chat"]["id"])
        engine.stop()
        await telegram.send_message("✅ Stopped watching all tokens", chat_id=chat_id)
    
    # Handle callback queries
    @telegram.callback("pnl:")
    async def handle_pnl_callback(callback: dict, data: str):
        parts = data.split(":")
        if len(parts) < 3:
            return
        
        _, wallet, mint = parts
        
        try:
            pnl = await engine.get_wallet_pnl(wallet, mint)
            if pnl:
                pair = await engine.dex.get_best_pair(mint)
                msg = TelegramClient.format_wallet_summary(
                    wallet=wallet,
                    token_symbol=pair.base_symbol if pair else "TOKEN",
                    holdings=pnl.current_holdings,
                    avg_buy_price=pnl.avg_buy_price,
                    current_price=pnl.current_price,
                    realized_pnl=pnl.realized_pnl,
                    unrealized_pnl=pnl.unrealized_pnl,
                    total_pnl=pnl.total_pnl,
                )
                await telegram.answer_callback(callback["id"])
                await telegram.send_message(
                    msg,
                    chat_id=str(callback["message"]["chat"]["id"]),
                )
            else:
                await telegram.answer_callback(callback["id"], "No PnL data available", show_alert=True)
        except Exception as e:
            await telegram.answer_callback(callback["id"], f"Error: {e}", show_alert=True)
    
    # Smart Money Telegram commands
    smart_tracker = SmartMoneyTracker(
        storage=engine.storage,
        helius_client=engine.helius,
        dex_client=engine.dex,
        solana_client=engine.solana,
    )
    
    @telegram.command("smartmoney")
    async def handle_smartmoney(message: dict, args: str):
        """Analyze token and classify wallets."""
        chat_id = str(message["chat"]["id"])
        
        if not args:
            await telegram.send_message(
                "Usage: /smartmoney <token_mint> [save]\n"
                "Example: /smartmoney So11...abc save",
                chat_id=chat_id
            )
            return
        
        parts = args.split()
        mint = parts[0]
        should_save = len(parts) > 1 and parts[1].lower() == "save"
        
        await telegram.send_message(f"🧠 Analyzing smart money for {mint[:8]}...", chat_id=chat_id)
        
        try:
            # Analyze token
            pair, wallet_stats = await engine.analyze_token(mint, scan_txs=3000, earliest_wallets=100)
            
            # Classify wallets
            profiles = await smart_tracker.analyze_token_wallets(
                mint=mint,
                wallet_stats=wallet_stats,
                current_price=pair.price_native,
                helius_client=engine.helius,
                solana_client=engine.solana,
            )
            
            # Format results
            label_emoji = {
                WalletLabel.SMART_MONEY: "🧠",
                WalletLabel.WHALE: "🐋",
                WalletLabel.DEVELOPER: "👨‍💻",
                WalletLabel.SNIPER: "🎯",
                WalletLabel.DIAMOND_HANDS: "💎",
                WalletLabel.PAPER_HANDS: "📄",
                WalletLabel.NEW_WALLET: "🆕",
                WalletLabel.COPY_TRADER: "📋",
                WalletLabel.MEV_BOT: "🤖",
                WalletLabel.MARKET_MAKER: "⚖️",
                WalletLabel.UNKNOWN: "❓",
            }
            
            # Top 10 by PnL
            sorted_profiles = sorted(profiles, key=lambda p: p.total_pnl, reverse=True)[:10]
            
            msg = f"<b>🧠 Smart Money Analysis - {pair.base_symbol}</b>\n\n"
            
            for i, p in enumerate(sorted_profiles, 1):
                emoji = label_emoji.get(p.primary_label, "❓")
                pnl_sign = "+" if p.total_pnl >= 0 else ""
                addr = f"{p.address[:6]}...{p.address[-4:]}"
                
                msg += (
                    f"{i}. {emoji} <code>{addr}</code>\n"
                    f"   Label: <b>{p.primary_label.value}</b> | Score: {p.confidence_score:.2f}\n"
                    f"   PnL: <b>{pnl_sign}{p.total_pnl:.4f} SOL</b> | Win: {p.win_rate:.0f}%\n\n"
                )
            
            # Summary
            smart_count = len([p for p in profiles if p.primary_label == WalletLabel.SMART_MONEY])
            whale_count = len([p for p in profiles if p.primary_label == WalletLabel.WHALE])
            
            msg += (
                f"\n📊 <b>Summary:</b>\n"
                f"• Total wallets: {len(profiles)}\n"
                f"• Smart Money: {smart_count}\n"
                f"• Whales: {whale_count}\n"
            )
            
            await telegram.send_message(msg, chat_id=chat_id)
            
            # Save if requested
            if should_save:
                for p in profiles:
                    engine.storage.add_smart_money_wallet(
                        address=p.address,
                        primary_label=p.primary_label.value,
                        labels=[l.value for l in p.labels],
                        confidence_score=p.confidence_score,
                        sol_balance=p.sol_balance,
                        total_pnl=p.total_pnl,
                        win_rate=p.win_rate,
                        total_trades=p.total_trades,
                    )
                await telegram.send_message(f"✅ Saved {len(profiles)} wallet profiles", chat_id=chat_id)
            
        except Exception as e:
            await telegram.send_message(f"❌ Error: {e}", chat_id=chat_id)
    
    @telegram.command("smartlist")
    async def handle_smartlist(message: dict, args: str):
        """List saved smart money wallets."""
        chat_id = str(message["chat"]["id"])
        
        parts = args.split() if args else []
        label_filter = parts[0] if parts else None
        
        wallets = engine.storage.get_smart_money_wallets(
            label=label_filter,
            limit=20,
            order_by="total_pnl",
        )
        
        if not wallets:
            await telegram.send_message(
                "No smart money wallets found.\n"
                "Use /smartmoney <mint> save to analyze and save wallets.",
                chat_id=chat_id
            )
            return
        
        label_emoji = {
            "smart_money": "🧠",
            "whale": "🐋",
            "developer": "👨‍💻",
            "sniper": "🎯",
            "diamond_hands": "💎",
            "paper_hands": "📄",
            "new_wallet": "🆕",
            "copy_trader": "📋",
            "mev_bot": "🤖",
            "market_maker": "⚖️",
            "unknown": "❓",
        }
        
        msg = "<b>🧠 Smart Money Database</b>\n\n"
        
        for i, w in enumerate(wallets, 1):
            emoji = label_emoji.get(w["primary_label"], "❓")
            pnl_sign = "+" if w["total_pnl"] >= 0 else ""
            addr = f"{w['address'][:6]}...{w['address'][-4:]}"
            monitor = "👁️" if w["is_monitored"] else ""
            
            msg += (
                f"{i}. {emoji} <code>{addr}</code> {monitor}\n"
                f"   PnL: <b>{pnl_sign}{w['total_pnl']:.4f} SOL</b> | Win: {w['win_rate']:.0f}%\n"
            )
        
        # Stats
        stats = engine.storage.get_smart_money_stats()
        msg += f"\n📊 Total: {stats['total_wallets']} wallets | Monitored: {stats['monitored_count']}"
        
        await telegram.send_message(msg, chat_id=chat_id)
    
    @telegram.command("monitor")
    async def handle_monitor(message: dict, args: str):
        """Toggle monitoring for a wallet."""
        chat_id = str(message["chat"]["id"])
        
        if not args:
            await telegram.send_message(
                "Usage: /monitor <wallet_address> [on/off]\n"
                "Example: /monitor ABC123...xyz on",
                chat_id=chat_id
            )
            return
        
        parts = args.split()
        wallet = parts[0]
        action = parts[1].lower() if len(parts) > 1 else "on"
        
        # Check if wallet exists
        existing = engine.storage.get_smart_money_wallet(wallet)
        
        if not existing:
            await telegram.send_message(
                f"Wallet not found in database.\n"
                f"Use /smartmoney <mint> save first.",
                chat_id=chat_id
            )
            return
        
        is_monitored = action == "on"
        engine.storage.set_wallet_monitored(wallet, is_monitored)
        
        status = "enabled" if is_monitored else "disabled"
        await telegram.send_message(
            f"{'✅' if is_monitored else '❌'} Monitoring {status} for {wallet[:8]}...",
            chat_id=chat_id
        )
    
    # Set bot commands
    await telegram.set_commands([
        ("start", "Start the bot"),
        ("scan", "Scan a token for early buyers"),
        ("watch", "Start watching a token"),
        ("stop", "Stop watching"),
        ("wallet", "Get wallet PnL"),
        ("leaderboard", "Show top wallets"),
        ("smartmoney", "Analyze & classify smart money"),
        ("smartlist", "List saved smart money wallets"),
        ("monitor", "Toggle wallet monitoring"),
        ("help", "Show help"),
    ])
    
    console.print("[bold green]🤖 Telegram bot started![/bold green]")
    console.print("Press Ctrl+C to stop")
    
    # Setup shutdown
    shutdown_event = asyncio.Event()
    
    def signal_handler(sig, frame):
        console.print("\n[yellow]Shutting down bot...[/yellow]")
        shutdown_event.set()
    
    signal.signal(signal.SIGINT, signal_handler)
    signal.signal(signal.SIGTERM, signal_handler)
    
    try:
        # Start polling
        polling_task = asyncio.create_task(telegram.start_polling())
        
        # Wait for shutdown
        await shutdown_event.wait()
        
        telegram.stop_polling()
        polling_task.cancel()
        
        try:
            await polling_task
        except asyncio.CancelledError:
            pass
        
    finally:
        await engine.close()
        await telegram.close()
        console.print("[green]✓ Bot stopped[/green]")


async def cmd_activity_summary(args: argparse.Namespace) -> None:
    """Generate activity summary for multiple wallets over a time period."""
    settings = get_settings()
    
    # Use Helius API key (already required for the app)
    if not settings.helius_api_key:
        console.print("[red]❌ HELIUS_API_KEY environment variable is required![/red]")
        return
    
    # Load wallets from file or database
    wallets = []
    wallet_labels = {}
    
    if args.watchlist:
        # Load from watchlist file
        watchlist_path = Path(args.watchlist)
        if not watchlist_path.exists():
            console.print(f"[red]Watchlist file not found: {watchlist_path}[/red]")
            return
        
        with open(watchlist_path, "r") as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith("#"):
                    continue
                # Support "address label" or just "address" format
                parts = line.split(maxsplit=1)
                addr = parts[0]
                wallets.append(addr)
                if len(parts) > 1:
                    wallet_labels[addr] = parts[1]
    
    elif args.from_db:
        # Load from smart money database
        engine = WalletTrackerEngine()
        try:
            db_wallets = engine.storage.get_smart_money_wallets(
                is_monitored=True if args.monitored_only else None,
                limit=args.limit or 100,
                order_by="total_pnl",
            )
            for w in db_wallets:
                wallets.append(w["address"])
                wallet_labels[w["address"]] = w.get("label") or w.get("primary_label", "")
        finally:
            await engine.close()
    
    else:
        console.print("[red]Specify --watchlist <file> or --from-db to load wallets[/red]")
        return
    
    if not wallets:
        console.print("[yellow]No wallets found to analyze.[/yellow]")
        return
    
    console.print(Panel(f"📊 Activity Summary Generator", style="blue"))
    console.print(f"[bold]Wallets:[/bold] {len(wallets)}")
    console.print(f"[bold]Time Range:[/bold] Last {args.hours} hours")
    console.print()
    
    # Initialize Helius client for activity tracking
    client = SolscanClient(
        api_key=settings.helius_api_key,
        max_concurrent=3,  # Conservative rate limit
    )
    
    tracker = ActivityTracker(client, wallet_labels)
    
    try:
        # Progress tracking
        with console.status("[bold green]Fetching wallet activities...") as status:
            def progress(current, total, wallet):
                label = wallet_labels.get(wallet, wallet[:8])
                status.update(f"[bold green]Fetching {current}/{total}: {label}...")
            
            await tracker.fetch_activities(
                wallets=wallets,
                hours=args.hours,
                max_pages_per_wallet=args.max_pages,
                progress_callback=progress,
            )
        
        # Display summary
        console.print()
        active_count = len(tracker.get_active_wallets())
        total_activities = len(tracker.all_activities)
        
        if total_activities == 0:
            console.print("[yellow]No trading activity found in the specified time range.[/yellow]")
            return
        
        console.print(f"[bold green]✓[/bold green] Found {total_activities} transactions from {active_count} active wallets")
        console.print()
        
        # === Most Traded Tokens ===
        top_tokens = tracker.get_top_traded_tokens(args.top_tokens)
        if top_tokens:
            table_tokens = Table(
                title="🔥 Most Traded Tokens",
                box=box.ROUNDED,
                show_header=True,
                header_style="bold magenta",
            )
            
            table_tokens.add_column("Token", style="cyan")
            table_tokens.add_column("Volume (SOL)", justify="right", style="bold")
            table_tokens.add_column("Buy", justify="right", style="green")
            table_tokens.add_column("Sell", justify="right", style="red")
            table_tokens.add_column("Wallets", justify="right")
            table_tokens.add_column("Txs", justify="right")
            
            for token in top_tokens:
                wallet_count = len(token.wallets)
                table_tokens.add_row(
                    token.symbol,
                    f"{token.total_volume_sol:.2f}",
                    f"{token.buy_volume_sol:.2f}",
                    f"{token.sell_volume_sol:.2f}",
                    str(wallet_count),
                    str(token.tx_count),
                )
            
            console.print(table_tokens)
            console.print()
        
        # === Top Performing Wallets ===
        sorted_wallets = sorted(
            tracker.get_active_wallets(),
            key=lambda w: w.net_pnl_sol,
            reverse=True
        )
        
        if sorted_wallets:
            table_wallets = Table(
                title="💰 Wallet Performance",
                box=box.ROUNDED,
                show_header=True,
                header_style="bold magenta",
            )
            
            table_wallets.add_column("#", justify="right", style="dim", width=4)
            table_wallets.add_column("Wallet", style="cyan")
            table_wallets.add_column("Net P&L", justify="right", style="bold")
            table_wallets.add_column("Bought", justify="right", style="red")
            table_wallets.add_column("Sold", justify="right", style="green")
            table_wallets.add_column("Txs", justify="right")
            table_wallets.add_column("Tokens", justify="right")
            
            for i, wallet in enumerate(sorted_wallets[:args.top_wallets], 1):
                pnl = wallet.net_pnl_sol
                pnl_color = "green" if pnl >= 0 else "red"
                sign = "+" if pnl >= 0 else ""
                label = wallet.label or format_address(wallet.address)
                
                table_wallets.add_row(
                    str(i),
                    label,
                    f"[{pnl_color}]{sign}{pnl:.2f}[/{pnl_color}]",
                    f"{wallet.total_buy_sol:.2f}",
                    f"{wallet.total_sell_sol:.2f}",
                    str(wallet.tx_count),
                    str(len(wallet.tokens_traded)),
                )
            
            console.print(table_wallets)
            console.print()
        
        # Export options
        if args.export_text:
            summary_text = tracker.generate_summary_text(args.hours)
            with open(args.export_text, "w") as f:
                f.write(summary_text)
            console.print(f"[green]✓[/green] Exported plain text summary to {args.export_text}")
        
        if args.export_telegram:
            bot_username = args.bot_username or "ray_blue_bot"
            telegram_text = tracker.generate_telegram_summary(args.hours, bot_username)
            with open(args.export_telegram, "w") as f:
                f.write(telegram_text)
            console.print(f"[green]✓[/green] Exported Telegram summary to {args.export_telegram}")
        
        # Display Telegram-ready summary if requested
        if args.telegram_format:
            console.print()
            console.print(Panel("📱 Telegram Format (copy below):", style="blue"))
            console.print()
            bot_username = args.bot_username or "ray_blue_bot"
            print(tracker.generate_telegram_summary(args.hours, bot_username))
        
    finally:
        await client.close()


def build_parser() -> argparse.ArgumentParser:
    """Build the argument parser."""
    parser = argparse.ArgumentParser(
        prog="wallet-tracker",
        description="Solana Wallet Tracker - Monitor early buyers and track profits",
    )
    
    parser.add_argument(
        "-v", "--verbose",
        action="store_true",
        help="Enable verbose logging",
    )
    
    subparsers = parser.add_subparsers(dest="command", required=True)
    
    # Scan command
    scan = subparsers.add_parser(
        "scan",
        help="Analyze a token and find profitable early buyers",
    )
    scan.add_argument(
        "--mint", "-m",
        required=True,
        help="Token mint address",
    )
    scan.add_argument(
        "--scan-txs",
        type=int,
        default=5000,
        help="Number of pool transactions to scan (default: 5000)",
    )
    scan.add_argument(
        "--earliest-wallets",
        type=int,
        default=200,
        help="Number of earliest buyers to analyze (default: 200)",
    )
    scan.add_argument(
        "--top",
        type=int,
        default=20,
        help="Number of top wallets to display (default: 20)",
    )
    scan.add_argument(
        "--export",
        type=str,
        default=None,
        help="Export wallet addresses to file",
    )
    
    # Watch command
    watch = subparsers.add_parser(
        "watch",
        help="Monitor wallet activity in real-time",
    )
    watch.add_argument(
        "--mint", "-m",
        required=True,
        help="Token mint address",
    )
    watch.add_argument(
        "--watchlist", "-w",
        type=str,
        default=None,
        help="Path to file with wallet addresses (one per line)",
    )
    watch.add_argument(
        "--auto-earliest",
        type=int,
        default=50,
        help="Auto-discover and watch N earliest buyers (default: 50)",
    )
    watch.add_argument(
        "--scan-txs",
        type=int,
        default=5000,
        help="Pool transactions to scan for auto-discovery",
    )
    watch.add_argument(
        "--interval",
        type=float,
        default=2.0,
        help="Polling interval in seconds (default: 2.0)",
    )
    watch.add_argument(
        "--poll-limit",
        type=int,
        default=50,
        help="Transactions to fetch per poll (default: 50)",
    )
    
    # Wallet command
    wallet = subparsers.add_parser(
        "wallet",
        help="Get PnL details for a specific wallet",
    )
    wallet.add_argument(
        "--wallet", "-w",
        required=True,
        help="Wallet address",
    )
    wallet.add_argument(
        "--mint", "-m",
        required=True,
        help="Token mint address",
    )
    
    # Leaderboard command
    leaderboard = subparsers.add_parser(
        "leaderboard",
        help="Show top profitable wallets for a token",
    )
    leaderboard.add_argument(
        "--mint", "-m",
        required=True,
        help="Token mint address",
    )
    leaderboard.add_argument(
        "--top",
        type=int,
        default=20,
        help="Number of wallets to show (default: 20)",
    )
    
    # Bot command
    bot = subparsers.add_parser(
        "bot",
        help="Run as interactive Telegram bot",
    )
    
    # Smart Money command
    smart = subparsers.add_parser(
        "smart-money",
        help="Analyze token and extract smart money wallets",
    )
    smart.add_argument(
        "--mint", "-m",
        required=True,
        help="Token mint address",
    )
    smart.add_argument(
        "--scan-txs",
        type=int,
        default=5000,
        help="Number of pool transactions to scan (default: 5000)",
    )
    smart.add_argument(
        "--earliest-wallets",
        type=int,
        default=200,
        help="Number of earliest buyers to analyze (default: 200)",
    )
    smart.add_argument(
        "--top",
        type=int,
        default=15,
        help="Number of top wallets to display (default: 15)",
    )
    smart.add_argument(
        "--save",
        action="store_true",
        help="Save wallet profiles to database",
    )
    smart.add_argument(
        "--monitor",
        action="store_true",
        help="Enable monitoring for discovered wallets (requires --save)",
    )
    smart.add_argument(
        "--export",
        type=str,
        default=None,
        help="Export wallet data to CSV file",
    )
    
    # Smart Money List command
    smart_list = subparsers.add_parser(
        "smart-money-list",
        help="List saved smart money wallets",
    )
    smart_list.add_argument(
        "--label", "-l",
        type=str,
        choices=["smart_money", "whale", "developer", "sniper", "diamond_hands", "paper_hands", "new_wallet", "copy_trader", "mev_bot", "market_maker"],
        default=None,
        help="Filter by wallet label",
    )
    smart_list.add_argument(
        "--min-pnl",
        type=float,
        default=0.0,
        help="Minimum total PnL filter (in SOL)",
    )
    smart_list.add_argument(
        "--monitored-only",
        action="store_true",
        help="Show only monitored wallets",
    )
    smart_list.add_argument(
        "--sort",
        choices=["total_pnl", "win_rate", "total_trades", "sol_balance", "last_activity_ts"],
        default="total_pnl",
        help="Sort order (default: total_pnl)",
    )
    smart_list.add_argument(
        "--limit",
        type=int,
        default=50,
        help="Maximum wallets to show (default: 50)",
    )
    
    # Monitor Smart Money command
    monitor = subparsers.add_parser(
        "monitor-smart-money",
        help="Monitor smart money wallet activity in real-time",
    )
    monitor.add_argument(
        "--interval",
        type=float,
        default=5.0,
        help="Polling interval in seconds (default: 5.0)",
    )
    
    # Top Traders command
    top_traders = subparsers.add_parser(
        "top-traders",
        help="Find and save top N most profitable traders for a token",
    )
    top_traders.add_argument(
        "--mint", "-m",
        required=True,
        help="Token mint address",
    )
    top_traders.add_argument(
        "--top",
        type=int,
        default=15,
        help="Number of top traders to find (default: 15)",
    )
    top_traders.add_argument(
        "--scan-txs",
        type=int,
        default=5000,
        help="Number of pool transactions to scan (default: 5000, use 0 for ALL)",
    )
    top_traders.add_argument(
        "--all",
        action="store_true",
        help="Scan ALL transactions (ignores --scan-txs, WARNING: may take a long time)",
    )
    top_traders.add_argument(
        "--watchlist",
        action="store_true",
        help="Also add wallets to the regular watchlist for tracking",
    )
    top_traders.add_argument(
        "--export",
        type=str,
        default=None,
        help="Export results to CSV file",
    )
    
    # Earliest Buyers command
    earliest = subparsers.add_parser(
        "earliest-buyers",
        help="Find the first buyers/investors of a token with their current PnL",
    )
    earliest.add_argument(
        "--mint", "-m",
        required=True,
        help="Token mint address",
    )
    earliest.add_argument(
        "--top",
        type=int,
        default=20,
        help="Number of earliest buyers to find (default: 20)",
    )
    earliest.add_argument(
        "--scan-txs",
        type=int,
        default=10000,
        help="Number of pool transactions to scan (default: 10000, use 0 for ALL)",
    )
    earliest.add_argument(
        "--all",
        action="store_true",
        help="Scan ALL transactions (ignores --scan-txs, recommended for accurate results)",
    )
    earliest.add_argument(
        "--save",
        action="store_true",
        help="Save wallet profiles to database",
    )
    earliest.add_argument(
        "--export",
        type=str,
        default=None,
        help="Export results to CSV file",
    )
    
    # Activity Summary command
    activity = subparsers.add_parser(
        "activity-summary",
        help="Generate trading activity summary for multiple wallets over a time period",
    )
    activity.add_argument(
        "--watchlist", "-w",
        type=str,
        help="Path to watchlist file (one address per line, optional label after space)",
    )
    activity.add_argument(
        "--from-db",
        action="store_true",
        help="Load wallets from smart money database",
    )
    activity.add_argument(
        "--monitored-only",
        action="store_true",
        help="When using --from-db, only include monitored wallets",
    )
    activity.add_argument(
        "--limit",
        type=int,
        default=100,
        help="Max wallets to load from database (default: 100)",
    )
    activity.add_argument(
        "--hours",
        type=int,
        default=24,
        help="Time range in hours (default: 24)",
    )
    activity.add_argument(
        "--max-pages",
        type=int,
        default=10,
        help="Max pages to fetch per wallet (default: 10, 100 txs/page)",
    )
    activity.add_argument(
        "--top-tokens",
        type=int,
        default=20,
        help="Number of top tokens to display (default: 20)",
    )
    activity.add_argument(
        "--top-wallets",
        type=int,
        default=30,
        help="Number of top wallets to display (default: 30)",
    )
    activity.add_argument(
        "--telegram-format",
        action="store_true",
        help="Display Telegram-ready summary",
    )
    activity.add_argument(
        "--bot-username",
        type=str,
        default="ray_blue_bot",
        help="Telegram bot username for deeplinks (default: ray_blue_bot)",
    )
    activity.add_argument(
        "--export-telegram",
        type=str,
        help="Export Telegram summary to file",
    )
    activity.add_argument(
        "--export-text",
        type=str,
        help="Export plain text summary to file",
    )
    
    return parser


def main() -> None:
    """Main entry point."""
    # Check for phase1 subcommand first
    if len(sys.argv) > 1 and sys.argv[1] == "phase1":
        from wallet_tracker.phase1.cli import run_phase1_cli
        sys.exit(run_phase1_cli(sys.argv[2:]))
    
    parser = build_parser()
    args = parser.parse_args()
    
    if args.verbose:
        logging.getLogger().setLevel(logging.DEBUG)
    
    # Run appropriate command
    if args.command == "scan":
        asyncio.run(cmd_scan(args))
    elif args.command == "watch":
        asyncio.run(cmd_watch(args))
    elif args.command == "wallet":
        asyncio.run(cmd_wallet(args))
    elif args.command == "leaderboard":
        asyncio.run(cmd_leaderboard(args))
    elif args.command == "bot":
        asyncio.run(cmd_bot(args))
    elif args.command == "smart-money":
        asyncio.run(cmd_smart_money(args))
    elif args.command == "smart-money-list":
        asyncio.run(cmd_smart_money_list(args))
    elif args.command == "monitor-smart-money":
        asyncio.run(cmd_monitor_smart_money(args))
    elif args.command == "top-traders":
        asyncio.run(cmd_top_traders(args))
    elif args.command == "earliest-buyers":
        asyncio.run(cmd_earliest_buyers(args))
    elif args.command == "activity-summary":
        asyncio.run(cmd_activity_summary(args))
    else:
        parser.print_help()


if __name__ == "__main__":
    main()

