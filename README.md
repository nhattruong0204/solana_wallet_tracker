# Sol Wallet Tracker 🔍

A high-performance Solana wallet tracker for monitoring early buyers and their profits. Similar to ray_blue_bot, this tool helps you identify profitable wallets and track their activity in real-time.

## Features

- 🚀 **Real-time Monitoring** - Fast polling with 2-second intervals (WebSocket support planned)
- 🎯 **Early Buyer Detection** - Automatically find wallets that bought tokens early
- 💰 **PnL Tracking** - Calculate realized/unrealized profits using FIFO method
- 📊 **Leaderboard** - Rank wallets by profitability
- � **Smart Money Classification** - Automatically classify wallets (Smart Money, Whale, Developer, Sniper, etc.)
- 📈 **Wallet Monitoring** - Track activity from classified smart money wallets
- �🤖 **Telegram Bot** - Interactive bot for monitoring on the go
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

### Smart Money Commands

#### Analyze & Classify Smart Money
Extract top profitable wallets and classify them automatically:

```bash
# Basic smart money analysis
wallet-tracker smart-money --mint <TOKEN_MINT_ADDRESS>

# Save to database and enable monitoring
wallet-tracker smart-money --mint <MINT> --save --monitor

# Export results to CSV
wallet-tracker smart-money --mint <MINT> --export smart_wallets.csv --top 15
```

**Wallet Classifications:**
- 🧠 **Smart Money** - High PnL, good win rate, early buyer
- 🐋 **Whale** - Large SOL balance (>100 SOL)
- 👨‍💻 **Developer** - Pool creator/insider
- 🎯 **Sniper** - Very early entry (first 30 seconds)
- 💎 **Diamond Hands** - Long hold duration, >50% holdings
- 📄 **Paper Hands** - Sold >90% of position
- 🆕 **New Wallet** - Account age <30 days
- 📋 **Copy Trader** - Similar trades to smart money
- 🤖 **MEV Bot** - Multiple swaps in same block
- ⚖️ **Market Maker** - Many small balanced trades

#### List Saved Smart Money Wallets

```bash
# List all saved wallets
wallet-tracker smart-money-list

# Filter by label
wallet-tracker smart-money-list --label smart_money

# Sort by different metrics
wallet-tracker smart-money-list --sort win_rate --min-pnl 10
```

#### Monitor Smart Money Activity

```bash
# Monitor all flagged wallets
wallet-tracker monitor-smart-money

# Custom polling interval
wallet-tracker monitor-smart-money --interval 3.0
```

### Telegram Bot Commands

- `/scan <mint>` - Analyze token & find early buyers
- `/watch <mint> [count]` - Start watching a token
- `/stop` - Stop all watching
- `/wallet <address> <mint>` - Get wallet PnL
- `/leaderboard <mint>` - Show top wallets
- `/smartmoney <mint> [save]` - Analyze & classify smart money
- `/smartlist [label]` - List saved smart money wallets
- `/monitor <wallet> [on/off]` - Toggle wallet monitoring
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
├── storage.py      # SQLite database
├── smart_money.py  # Smart money detection & classification
└── phase1/         # Phase 1: Telegram Ingestion
    ├── database.py   # PostgreSQL async database
    ├── parser.py     # Message parsing for Graybot/Raybot
    ├── ingestion.py  # Telethon-based Telegram listener
    ├── config.py     # Phase 1 configuration
    └── cli.py        # Phase 1 CLI commands
```

## Phase 1: Telegram Ingestion

Phase 1 provides foundational data ingestion from Telegram tracking bots (Graybot, Raybot).

### Setup

1. **Install dependencies**:
   ```bash
   pip install -e .
   ```

2. **Set up PostgreSQL**:
   ```bash
   createdb wallet_tracker
   ```

3. **Get Telegram API credentials** from [my.telegram.org](https://my.telegram.org)

4. **Configure environment** (copy from `.env.example`):
   ```bash
   cp .env.example .env
   # Edit .env with your credentials
   ```

### Phase 1 Commands

```bash
# Initialize database schema
wallet-tracker phase1 init-db

# Start live ingestion from Telegram channels
wallet-tracker phase1 ingest

# Fetch historical messages first, then listen
wallet-tracker phase1 ingest --history --history-limit 500

# View ingestion statistics
wallet-tracker phase1 stats

# List discovered wallets
wallet-tracker phase1 wallets
wallet-tracker phase1 wallets --source graybot --limit 100

# List raw messages
wallet-tracker phase1 messages
wallet-tracker phase1 messages --unparsed --limit 50

# Test message parser
wallet-tracker phase1 parse-test "Wallet 7xKXtg... bought 1.5 SOL of \$BONK"
```

### Configuration

Set in `.env`:
```bash
# PostgreSQL
POSTGRES_HOST=localhost
POSTGRES_PORT=5432
POSTGRES_USER=postgres
POSTGRES_PASSWORD=your_password
POSTGRES_DATABASE=wallet_tracker

# Telegram API (from my.telegram.org)
TELEGRAM_API_ID=12345678
TELEGRAM_API_HASH=your_api_hash
TELEGRAM_PHONE=+1234567890

# Channels to monitor (format: id:name:bot_type)
TELEGRAM_CHANNELS=-1001234567890:GraybotAlerts:graybot,-1009876543210:RaybotAlerts:raybot
```

### Phase 1 Architecture

- **Raw messages stored first** - Immutable storage, re-parsable at any time
- **Idempotent operations** - Safe to re-run, duplicates handled gracefully
- **No PnL calculations** - Phase 1 focuses only on data collection
- **PostgreSQL + asyncpg** - High-performance async database access
- **Telethon** - Listen to Telegram channels as a user (not bot)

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
- [x] Smart Money wallet classification
- [x] Wallet activity monitoring
- [ ] Webhook support for serverless deployment
- [ ] Multi-token watching
- [ ] Price alerts
- [ ] Portfolio tracking
- [ ] Web dashboard
- [ ] Copy trading alerts

## License

MIT License - see [LICENSE](LICENSE) for details.

## Disclaimer

This tool is for educational and informational purposes only. Cryptocurrency trading involves significant risk. Always do your own research before making investment decisions.

