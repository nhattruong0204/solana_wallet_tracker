# Sol Wallet Tracker - Repository Structure

```
sol-wallet-tracker/
├── pyproject.toml          # Project configuration & dependencies
├── README.md               # Documentation
├── .env.example            # Example environment configuration
├── .gitignore              # Git ignore rules
│
├── wallet_tracker/         # Main package
│   ├── __init__.py         # Package initialization & exports
│   ├── cli.py              # Command-line interface
│   ├── config.py           # Configuration management
│   ├── tracker.py          # Core tracking engine
│   ├── helius.py           # Helius API client (REST + WebSocket)
│   ├── dexscreener.py      # DexScreener API client
│   ├── solana_rpc.py       # Solana RPC client
│   ├── telegram.py         # Telegram bot client
│   ├── pnl.py              # PnL calculations (FIFO)
│   ├── storage.py          # SQLite database storage
│   └── watchlist.txt       # Default watchlist file
│
└── tests/                  # Test suite (TODO)
    ├── __init__.py
    ├── test_helius.py
    ├── test_pnl.py
    └── test_storage.py
```

## Module Descriptions

### Core Modules

- **cli.py** - Rich CLI with commands: scan, watch, wallet, leaderboard, bot
- **tracker.py** - Main engine coordinating all components
- **config.py** - Pydantic-based configuration with environment variables

### API Clients

- **helius.py** - Helius Enhanced Transactions API + WebSocket support
- **dexscreener.py** - DexScreener API with caching and async support
- **solana_rpc.py** - Solana RPC client for balance queries
- **telegram.py** - Full-featured Telegram bot with inline keyboards

### Data & Logic

- **storage.py** - SQLite storage for wallets, swaps, and PnL snapshots
- **pnl.py** - FIFO-based profit/loss calculations with position tracking
