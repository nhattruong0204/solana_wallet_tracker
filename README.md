# Sol Wallet Tracker 🔍

A high-performance Solana wallet tracker for monitoring early buyers and their profits. Similar to ray_blue_bot, this tool helps you identify profitable wallets and track their activity in real-time.

## Features

- 🚀 **Real-time Monitoring** - Fast polling with 2-second intervals (WebSocket support planned)
- 🎯 **Early Buyer Detection** - Automatically find wallets that bought tokens early
- 💰 **PnL Tracking** - Calculate realized/unrealized profits using FIFO method
- 📊 **Leaderboard** - Rank wallets by profitability
- 🤖 **Telegram Bot** - Interactive bot for monitoring on the go
- 💾 **Persistent Storage** - SQLite database for historical data
- ⚡ **Async Architecture** - Built for speed with async/await

## Installation

```bash
# Clone the repository
git clone https://github.com/yourusername/sol-wallet-tracker.git
cd sol-wallet-tracker

# Install dependencies
pip install -e .

# Or with dev dependencies
pip install -e ".[dev]"
```

## Configuration

Set the following environment variables:

```bash
# Required
export HELIUS_API_KEY="your-helius-api-key"

# Optional - for Telegram notifications
export TELEGRAM_BOT_TOKEN="your-bot-token"
export TELEGRAM_CHAT_ID="your-chat-id"

# Optional - custom RPC
export SOLANA_RPC_URL="https://your-rpc-endpoint.com"
```

### Getting API Keys

1. **Helius API Key**: Sign up at [helius.dev](https://helius.dev) (free tier available)
2. **Telegram Bot**: Create a bot via [@BotFather](https://t.me/botfather)

## Usage

### CLI Commands

#### Scan a Token
Find early buyers and their profits for any token:

```bash
# Basic scan
wallet-tracker scan --mint <TOKEN_MINT_ADDRESS>

# Advanced options
wallet-tracker scan --mint <MINT> \
    --scan-txs 10000 \
    --earliest-wallets 500 \
    --top 50 \
    --export wallets.txt
```

#### Watch Token Activity
Monitor real-time activity from profitable wallets:

```bash
# Auto-discover and watch early buyers
wallet-tracker watch --mint <TOKEN_MINT_ADDRESS> --auto-earliest 100

# Watch specific wallets from file
wallet-tracker watch --mint <MINT> --watchlist wallets.txt

# Faster polling
wallet-tracker watch --mint <MINT> --interval 1.0
```

#### Check Wallet PnL
Get detailed profit/loss for a specific wallet:

```bash
wallet-tracker wallet --wallet <WALLET_ADDRESS> --mint <TOKEN_MINT>
```

#### View Leaderboard
Show top profitable wallets:

```bash
wallet-tracker leaderboard --mint <TOKEN_MINT> --top 20
```

#### Run Telegram Bot
Interactive monitoring via Telegram:

```bash
wallet-tracker bot
```

### Telegram Bot Commands

- `/scan <mint>` - Analyze token & find early buyers
- `/watch <mint> [count]` - Start watching a token
- `/stop` - Stop all watching
- `/wallet <address> <mint>` - Get wallet PnL
- `/leaderboard <mint>` - Show top wallets
- `/help` - Show help

## Example Output

```
🔍 Scanning Token: 7GCihgDB8fe6...

Token: BONK (Bonk)
Pair: BONK/SOL on raydium
Pool: 8QaXeHBhgq...
Price: $0.00001234 (0.00000012 SOL)
Liquidity: $1,234,567

┌────────────────────────────────────────────────────────┐
│    Top 20 Profitable Wallets (Early Buyers)            │
├────┬──────────┬─────────┬──────────┬──────────┬────────┤
│ #  │ Wallet   │ First   │ Holdings │ Total    │ ROI    │
│    │          │ Buy     │          │ PnL      │        │
├────┼──────────┼─────────┼──────────┼──────────┼────────┤
│ 🥇 │ 7xK...2j │ 12:34   │ 1.2M     │ +45.23   │ +892%  │
│ 🥈 │ 9aB...4k │ 12:35   │ 500K     │ +32.11   │ +654%  │
│ 🥉 │ 3cD...6m │ 12:36   │ 800K     │ +28.45   │ +521%  │
└────┴──────────┴─────────┴──────────┴──────────┴────────┘
```

## Architecture

```
wallet_tracker/
├── cli.py          # Command-line interface
├── config.py       # Configuration management
├── tracker.py      # Core tracking engine
├── helius.py       # Helius API client (REST + WebSocket)
├── dexscreener.py  # DexScreener API client
├── solana_rpc.py   # Solana RPC client
├── telegram.py     # Telegram bot client
├── pnl.py          # PnL calculations (FIFO)
└── storage.py      # SQLite database
```

## Performance Tips

1. **Use Helius paid tier** for higher rate limits
2. **Reduce scan depth** with `--scan-txs` for faster analysis
3. **Export watchlists** to avoid re-scanning
4. **Use multiple RPC endpoints** for reliability

## Development

```bash
# Run tests
pytest

# Format code
black wallet_tracker/
ruff check wallet_tracker/

# Type checking
mypy wallet_tracker/
```

## Roadmap

- [ ] WebSocket real-time streaming
- [ ] Webhook support for serverless deployment
- [ ] Multi-token watching
- [ ] Price alerts
- [ ] Portfolio tracking
- [ ] Web dashboard

## License

MIT License - see [LICENSE](LICENSE) for details.

## Disclaimer

This tool is for educational and informational purposes only. Cryptocurrency trading involves significant risk. Always do your own research before making investment decisions.

