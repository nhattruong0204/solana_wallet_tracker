"""
Phase 1 CLI commands.

Commands for Telegram ingestion and data inspection.
"""
from __future__ import annotations
import asyncio
import logging
import sys
from typing import Optional

from rich.console import Console
from rich.table import Table
from rich.panel import Panel
from rich.live import Live

from .config import load_phase1_config, setup_logging, Phase1Config
from .database import Database
from .ingestion import TelegramIngestion, ChannelConfig
from .parser import MessageParser, parse_message

console = Console()
logger = logging.getLogger(__name__)


async def cmd_init_db(config: Phase1Config) -> int:
    """Initialize the database schema."""
    console.print("[bold blue]Initializing database schema...[/bold blue]")
    
    db = Database(config.database_dsn)
    try:
        await db.connect()
        await db.init_schema()
        console.print("[bold green]✓ Database schema initialized successfully[/bold green]")
        return 0
    except Exception as e:
        console.print(f"[bold red]✗ Failed to initialize database: {e}[/bold red]")
        return 1
    finally:
        await db.disconnect()


async def cmd_stats(config: Phase1Config) -> int:
    """Show ingestion statistics."""
    db = Database(config.database_dsn)
    try:
        await db.connect()
        stats = await db.get_ingestion_stats()
        
        # Create stats table
        table = Table(title="Ingestion Statistics")
        table.add_column("Metric", style="cyan")
        table.add_column("Value", style="green", justify="right")
        
        table.add_row("Total Messages", str(stats["total_messages"]))
        table.add_row("Parsed Messages", str(stats["parsed_messages"]))
        table.add_row("Active Wallets", str(stats["active_wallets"]))
        table.add_row("Total Tokens", str(stats["total_tokens"]))
        
        console.print(table)
        
        # Messages by source
        if stats["messages_by_source"]:
            source_table = Table(title="Messages by Source")
            source_table.add_column("Source Bot", style="cyan")
            source_table.add_column("Count", style="green", justify="right")
            
            for source, count in stats["messages_by_source"].items():
                source_table.add_row(source, str(count))
            
            console.print(source_table)
        
        return 0
    except Exception as e:
        console.print(f"[bold red]✗ Failed to get stats: {e}[/bold red]")
        return 1
    finally:
        await db.disconnect()


async def cmd_list_wallets(
    config: Phase1Config,
    source: Optional[str] = None,
    limit: int = 50,
) -> int:
    """List discovered wallets."""
    db = Database(config.database_dsn)
    try:
        await db.connect()
        
        if source:
            wallets = await db.get_wallets_by_source(f"telegram:{source}", limit=limit)
        else:
            # Get all wallets (using raw query for simplicity)
            async with db.acquire() as conn:
                rows = await conn.fetch(
                    """
                    SELECT * FROM wallets 
                    WHERE is_active = TRUE AND is_ignored = FALSE
                    ORDER BY created_at DESC
                    LIMIT $1
                    """,
                    limit,
                )
                wallets = [dict(row) for row in rows]
        
        if not wallets:
            console.print("[yellow]No wallets found[/yellow]")
            return 0
        
        table = Table(title=f"Discovered Wallets (showing {len(wallets)})")
        table.add_column("Address", style="cyan", no_wrap=True)
        table.add_column("Source", style="green")
        table.add_column("First Action", style="yellow")
        table.add_column("First Token", style="magenta", max_width=20)
        table.add_column("Created", style="dim")
        
        for w in wallets:
            # Truncate address for display
            addr = w["address"][:8] + "..." + w["address"][-8:] if len(w["address"]) > 20 else w["address"]
            token = w.get("first_seen_token", "")
            if token and len(token) > 16:
                token = token[:8] + "..."
            
            table.add_row(
                addr,
                w.get("source", "unknown"),
                w.get("first_seen_action", "-"),
                token or "-",
                str(w.get("created_at", ""))[:19],
            )
        
        console.print(table)
        return 0
    except Exception as e:
        console.print(f"[bold red]✗ Failed to list wallets: {e}[/bold red]")
        return 1
    finally:
        await db.disconnect()


async def cmd_list_messages(
    config: Phase1Config,
    unparsed_only: bool = False,
    limit: int = 20,
) -> int:
    """List raw Telegram messages."""
    db = Database(config.database_dsn)
    try:
        await db.connect()
        
        async with db.acquire() as conn:
            if unparsed_only:
                rows = await conn.fetch(
                    """
                    SELECT * FROM raw_telegram_messages 
                    WHERE is_parsed = FALSE
                    ORDER BY message_timestamp DESC
                    LIMIT $1
                    """,
                    limit,
                )
            else:
                rows = await conn.fetch(
                    """
                    SELECT * FROM raw_telegram_messages 
                    ORDER BY message_timestamp DESC
                    LIMIT $1
                    """,
                    limit,
                )
            messages = [dict(row) for row in rows]
        
        if not messages:
            console.print("[yellow]No messages found[/yellow]")
            return 0
        
        for msg in messages:
            # Display each message in a panel
            text_preview = msg["raw_text"][:200]
            if len(msg["raw_text"]) > 200:
                text_preview += "..."
            
            title = f"[{msg['id']}] {msg['chat_title'] or 'Unknown'} | {msg['source_bot'] or 'unknown'}"
            subtitle = f"Telegram ID: {msg['telegram_message_id']} | {msg['message_timestamp']}"
            
            panel = Panel(
                text_preview,
                title=title,
                subtitle=subtitle,
                style="green" if msg["is_parsed"] else "yellow",
            )
            console.print(panel)
        
        return 0
    except Exception as e:
        console.print(f"[bold red]✗ Failed to list messages: {e}[/bold red]")
        return 1
    finally:
        await db.disconnect()


async def cmd_parse_test(text: str) -> int:
    """Test the message parser with sample text."""
    console.print("[bold blue]Testing message parser...[/bold blue]")
    console.print()
    
    result = parse_message(text)
    
    # Display results
    console.print(Panel(text, title="Input Text"))
    
    info_table = Table(title="Parse Result")
    info_table.add_column("Field", style="cyan")
    info_table.add_column("Value", style="green")
    
    info_table.add_row("Detected Bot", result.detected_bot or "unknown")
    info_table.add_row("Action", result.action.value)
    info_table.add_row("SOL Amount", str(result.sol_amount) if result.sol_amount else "-")
    
    console.print(info_table)
    
    if result.wallets:
        wallet_table = Table(title="Extracted Wallets")
        wallet_table.add_column("Address", style="cyan")
        wallet_table.add_column("Action", style="yellow")
        wallet_table.add_column("Token", style="magenta")
        
        for w in result.wallets:
            wallet_table.add_row(
                w.address,
                w.action.value if w.action else "-",
                w.token_mint[:16] + "..." if w.token_mint and len(w.token_mint) > 16 else (w.token_mint or "-"),
            )
        console.print(wallet_table)
    else:
        console.print("[yellow]No wallets extracted[/yellow]")
    
    if result.tokens:
        token_table = Table(title="Extracted Tokens")
        token_table.add_column("Mint Address", style="cyan")
        token_table.add_column("Symbol", style="green")
        
        for t in result.tokens:
            token_table.add_row(
                t.mint_address[:16] + "..." if len(t.mint_address) > 16 else t.mint_address,
                t.symbol or "-",
            )
        console.print(token_table)
    else:
        console.print("[yellow]No tokens extracted[/yellow]")
    
    return 0


async def cmd_ingest(
    config: Phase1Config,
    fetch_history: bool = False,
    history_limit: int = 100,
) -> int:
    """Start Telegram message ingestion."""
    
    # Parse channel configs
    channels = []
    for ch in config.channel_configs:
        channels.append(ChannelConfig(
            id=ch["id"],
            name=ch["name"],
            source_bot=ch.get("source_bot"),
        ))
    
    if not channels:
        console.print("[bold red]✗ No channels configured. Set TELEGRAM_CHANNELS env var.[/bold red]")
        console.print("Format: TELEGRAM_CHANNELS='123456:ChannelName:graybot,789012:OtherChannel:raybot'")
        return 1
    
    console.print(f"[bold blue]Starting ingestion for {len(channels)} channel(s)...[/bold blue]")
    for ch in channels:
        console.print(f"  • {ch.name} (ID: {ch.id}, Bot: {ch.source_bot or 'generic'})")
    
    db = Database(config.database_dsn)
    
    try:
        await db.connect()
        await db.init_schema()
        
        ingestion = TelegramIngestion(
            api_id=config.telegram_api_id,
            api_hash=config.telegram_api_hash,
            session_name=config.telegram_session_name,
            db=db,
            channels=channels,
            phone=config.telegram_phone,
        )
        
        await ingestion.connect()
        
        # Optionally fetch history first
        if fetch_history:
            console.print(f"[bold blue]Fetching history (limit: {history_limit})...[/bold blue]")
            for ch in channels:
                try:
                    count = await ingestion.fetch_history(ch.id, limit=history_limit)
                    console.print(f"  • {ch.name}: {count} new messages")
                except Exception as e:
                    console.print(f"  • {ch.name}: [red]Error: {e}[/red]")
        
        console.print("[bold green]✓ Listening for new messages (Ctrl+C to stop)...[/bold green]")
        
        # Add a callback to display new messages
        async def on_message(msg, parse_result):
            preview = (msg.text or "")[:80]
            if len(msg.text or "") > 80:
                preview += "..."
            console.print(f"[dim][{msg.date}][/dim] {preview}")
            if parse_result.wallets:
                console.print(f"  → [green]{len(parse_result.wallets)} wallet(s)[/green]")
        
        ingestion.add_message_callback(on_message)
        
        # Start listening
        await ingestion.start_listening()
        
        return 0
        
    except KeyboardInterrupt:
        console.print("\n[yellow]Stopping ingestion...[/yellow]")
        return 0
    except Exception as e:
        console.print(f"[bold red]✗ Ingestion error: {e}[/bold red]")
        logger.exception("Ingestion error")
        return 1
    finally:
        await db.disconnect()


def run_phase1_cli(args: list[str]) -> int:
    """
    Entry point for Phase 1 CLI commands.
    
    Commands:
        init-db             Initialize database schema
        stats               Show ingestion statistics
        wallets [--source]  List discovered wallets
        messages [--unparsed] List raw messages
        parse-test <text>   Test message parser
        ingest [--history]  Start live ingestion
    """
    if not args:
        console.print("[bold]Phase 1: Telegram Ingestion[/bold]")
        console.print()
        console.print("Commands:")
        console.print("  init-db             Initialize database schema")
        console.print("  stats               Show ingestion statistics")
        console.print("  wallets             List discovered wallets")
        console.print("  messages            List raw Telegram messages")
        console.print("  parse-test <text>   Test message parser")
        console.print("  ingest              Start live ingestion")
        return 0
    
    cmd = args[0]
    
    # Commands that don't require Telegram credentials
    db_only_commands = ("init-db", "stats", "wallets", "messages")
    
    # Load config for most commands
    config = None
    if cmd not in ("parse-test",):
        try:
            require_telegram = cmd not in db_only_commands
            config = load_phase1_config(require_telegram=require_telegram)
            setup_logging(config)
        except ValueError as e:
            console.print(f"[bold red]Configuration error: {e}[/bold red]")
            return 1
    
    # Route to command handlers
    if cmd == "init-db":
        return asyncio.run(cmd_init_db(config))
    
    elif cmd == "stats":
        return asyncio.run(cmd_stats(config))
    
    elif cmd == "wallets":
        source = None
        limit = 50
        for i, arg in enumerate(args[1:], 1):
            if arg == "--source" and i + 1 < len(args):
                source = args[i + 1]
            elif arg == "--limit" and i + 1 < len(args):
                limit = int(args[i + 1])
        return asyncio.run(cmd_list_wallets(config, source=source, limit=limit))
    
    elif cmd == "messages":
        unparsed = "--unparsed" in args
        limit = 20
        for i, arg in enumerate(args[1:], 1):
            if arg == "--limit" and i + 1 < len(args):
                limit = int(args[i + 1])
        return asyncio.run(cmd_list_messages(config, unparsed_only=unparsed, limit=limit))
    
    elif cmd == "parse-test":
        if len(args) < 2:
            console.print("[red]Usage: parse-test <message text>[/red]")
            return 1
        text = " ".join(args[1:])
        return asyncio.run(cmd_parse_test(text))
    
    elif cmd == "ingest":
        fetch_history = "--history" in args
        history_limit = 100
        for i, arg in enumerate(args[1:], 1):
            if arg == "--history-limit" and i + 1 < len(args):
                history_limit = int(args[i + 1])
        return asyncio.run(cmd_ingest(config, fetch_history=fetch_history, history_limit=history_limit))
    
    else:
        console.print(f"[red]Unknown command: {cmd}[/red]")
        return 1
