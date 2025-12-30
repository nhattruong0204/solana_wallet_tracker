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
    
    # Set bot commands
    await telegram.set_commands([
        ("start", "Start the bot"),
        ("scan", "Scan a token for early buyers"),
        ("watch", "Start watching a token"),
        ("stop", "Stop watching"),
        ("wallet", "Get wallet PnL"),
        ("leaderboard", "Show top wallets"),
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
    
    return parser


def main() -> None:
    """Main entry point."""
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
    else:
        parser.print_help()


if __name__ == "__main__":
    main()

