## Extensible grid trading bot for [Hyperliquid DEX](https://hyperliquid.xyz)

> ⚠️ This software is for educational and research purposes. Trading cryptocurrencies involves substantial risk of loss. Never trade with funds you cannot afford to lose. Always thoroughly test strategies on testnet before live deployment.

This project is under active development. Feel free to submit questions, suggestions, and issues through GitHub.

You're welcome to use the best docs on Hyperliquid API via [Chainstack MCP server](https://docs.chainstack.com/docs/chainstack-mcp-server?utm_source=github&utm_medium=referral&utm_campaign=hyperliquid-trading-bot).

> **Also by Chainstack**
> - [**hyperliquid-hip-4**](https://github.com/chainstacklabs/hyperliquid-hip-4) — examples and a market-maker bot for Hyperliquid's outcome markets.
> - [**polyclaw**](https://github.com/chainstacklabs/polyclaw) — agent skill for trading Polymarket prediction markets from chat.

## 🚀 Quick start

### **Prerequisites**
- [uv package manager](https://github.com/astral-sh/uv)
- Hyperliquid testnet account with testnet funds (see [Chainstack Hyperliquid faucet](https://faucet.chainstack.com/hyperliquid-testnet-faucet?utm_source=github&utm_medium=referral&utm_campaign=hyperliquid-trading-bot))
- Optional: a Hyperliquid node from your [Chainstack account](https://console.chainstack.com/sign-up?utm_source=github&utm_medium=referral&utm_campaign=hyperliquid-trading-bot) for the `HYPERLIQUID_*_CHAINSTACK_*_URL` endpoints in `.env`

### **Installation**

```bash
# Clone the repository
git clone https://github.com/chainstacklabs/hyperliquid-trading-bot
cd hyperliquid-trading-bot

# Install dependencies using uv
uv sync

# Set up environment variables
cp .env.example .env
# Edit .env with your Hyperliquid testnet private key
```

### **Configuration**

Create your environment file:
```bash
# .env
HYPERLIQUID_TESTNET_PRIVATE_KEY=0xYOUR_PRIVATE_KEY_HERE
HYPERLIQUID_TESTNET=true
```

The bot comes with a pre-configured conservative BTC grid strategy in `bots/btc_conservative.yaml`. Review and adjust parameters as needed.

### **Running the bot**

```bash
# Auto-discover and run the first active configuration
uv run src/run_bot.py

# Validate configuration before running
uv run src/run_bot.py --validate

# Run specific configuration
uv run src/run_bot.py bots/btc_conservative.yaml
```

## ⚙️ Configuration

Bot configurations use YAML format with comprehensive parameter documentation:

```yaml
# Conservative BTC Grid Strategy
name: "btc_conservative_clean"
active: true  # Enable/disable this strategy

exchange:
  testnet: true
  # leverage: 2              # Optional. Set on the account before the first order
  # margin_mode: "isolated"  # Optional. "isolated" (default) or "cross"

account:
  max_allocation_pct: 10.0  # Grid size as % of account balance

grid:
  symbol: "BTC"
  levels: 10               # Number of grid levels
  price_range:
    mode: "auto"           # Auto-calculate from current price
    auto:
      range_pct: 5.0      # ±5% price range (conservative)

risk_management:
  # Exit Strategies
  stop_loss_enabled: false      # Auto-close positions on loss threshold
  stop_loss_pct: 8.0           # Loss % before closing (1-20%)
  take_profit_enabled: false   # Auto-close positions on profit threshold
  take_profit_pct: 25.0        # Profit % before closing (5-100%)
  
  # Account Protection
  max_drawdown_pct: 15.0       # Stop trading on account drawdown % (5-50%)
  max_position_size_pct: 40.0  # Max position as % of account (10-100%)
  
  # Grid Rebalancing
  rebalance:
    price_move_threshold_pct: 12.0  # Rebalance trigger

monitoring:
  log_level: "INFO"       # DEBUG/INFO/WARNING/ERROR
```

### **Grid size**

At startup the bot reads the account balance and spreads `max_allocation_pct` of it across the grid. With $1,000 and 10%, the whole grid is $100 of orders. On trade.xyz markets, accounts in standard mode use the balance on the `xyz` dex. The size stays the same until you restart the bot.

Each level needs at least $10.50, so a small balance gets fewer levels. Below $21 in total the bot places no orders: raise `max_allocation_pct` or add funds. At 10% you need a balance of at least $210.

`max_allocation_pct` can go up to 50. To use more, lower the reserve, which is 50% by default:

```yaml
grid:
  position_sizing:
    auto:
      balance_reserve_pct: 20.0  # Allows max_allocation_pct up to 80
```

### **Stocks and commodities**

The bot also trades HIP-3 perps, which are markets that third parties deploy on Hyperliquid. For example, [trade.xyz](https://trade.xyz) lists stocks, indices, and commodities under the `xyz` prefix. Set `symbol` to the prefixed name:

```yaml
grid:
  symbol: "xyz:NVDA"  # or "xyz:GOLD", "xyz:XYZ100"
```

A ready-made example is in `bots/xyz_nvda_conservative.yaml`:

```bash
uv run src/run_bot.py bots/xyz_nvda_conservative.yaml
```

### **Private companies**

trade.xyz also lists perps on private companies, such as `xyz:OPENAI`, `xyz:ANDURIL`, and `xyz:STRIPE`. The price is the company's implied valuation in billions of USD. You don't own any shares, and there is no public share price behind these markets: trade.xyz sets the starting price, and the market's own trading moves it from there.

See them all with live valuations, spreads, and order book depth. This needs no key or account:

```bash
uv run learning_examples/02_market_data/get_private_company_markets.py
```

`bots/xyz_openai.yaml` is a ready-made grid for OpenAI:

```bash
uv run src/run_bot.py bots/xyz_openai.yaml
```

> ⚠️ These markets are not on testnet, so this bot trades real money on mainnet and needs `HYPERLIQUID_MAINNET_PRIVATE_KEY` in `.env`. Prices can move fast and order books are thin, so a stop loss can fill far from its price. trade.xyz is not available in the US, Canada, the UK, and other restricted jurisdictions.

### **Before you trade on trade.xyz**

Accounts in standard mode keep a separate balance for each perp dex, so move USDC to the `xyz` dex before trading.

At startup on mainnet the bot compares the grid with the order book. It doesn't start if the grid is larger than 10% of the orders within 1% of the price, on the thinner side of the book. Lower `max_allocation_pct` or choose a deeper market. On testnet, or if you already have a position in that market, it only warns.

Trading runs around the clock, but the outside price of a stock stops when its exchange closes. Until it reopens, the price moves with trade.xyz's own order book, within limits. It can jump at the open. On a stock split, trade.xyz settles open positions and cancels orders. The bot doesn't track trading hours, price limits, or splits, so check on it around those events.

Use a separate account or subaccount for the bot. On shutdown and when it rebalances, it cancels every open order the account has on that dex, including orders you placed yourself.

### **Builder codes**

A builder code sends a small fee from each fill to an address you choose. Apps and bot operators use it to earn from the orders they place for users. It is off unless you set both values:

```yaml
exchange:
  builder_address: "0x..."  # Address that receives the fee
  builder_fee: 10           # Tenths of a basis point: 10 = 0.01%. Max 100 on perps
```

The trading account pays the fee on top of Hyperliquid's own fees, and it must approve the builder first. The approval is signed by the main wallet, not an agent / API wallet:

```bash
uv run learning_examples/04_trading/approve_builder_fee.py 0xBUILDER 10            # show the approved fee
uv run learning_examples/04_trading/approve_builder_fee.py 0xBUILDER 10 --approve  # approve it
```

The script uses the main wallet's key from `.env` and shows the approval for that wallet's own address, on testnet. Add `--mainnet` for a mainnet account. If the bot trades with an agent wallet, run the script with the main wallet's key, not the agent's.

At startup the bot reads the approved fee and doesn't start if it is lower than `builder_fee`. Hyperliquid requires the builder address to hold at least 100 USDC in its perps account.

## 📚 Learning examples

Master the Hyperliquid API with standalone educational scripts:

```bash
# Market data and pricing
uv run learning_examples/02_market_data/get_all_prices.py
uv run learning_examples/02_market_data/get_market_metadata.py
uv run learning_examples/02_market_data/get_private_company_markets.py

# Account information
uv run learning_examples/03_account_info/get_user_state.py
uv run learning_examples/03_account_info/get_open_orders.py

# Trading operations
uv run learning_examples/04_trading/place_limit_order.py
uv run learning_examples/04_trading/cancel_orders.py
uv run learning_examples/04_trading/approve_builder_fee.py 0xBUILDER 10

# Real-time data
uv run learning_examples/01_websockets/realtime_prices.py
```

## 🛡️ Exit strategies

The bot includes automated risk management and position exit features:

**Position-level exits:**
- **Stop loss**: Automatically close positions when loss exceeds configured percentage of position margin (1-20%)
- **Take profit**: Automatically close positions when profit exceeds configured percentage of position margin (5-100%)

**Account-level protection:**
- **Max drawdown**: Close positions and stop trading when losses since the bot started, closed and open together, exceed threshold (5-50%). A restart starts the count again
- **Position size limits**: Prevent individual positions from exceeding percentage of account (10-100%)

**Operational exits:**
- **Grid rebalancing**: Cancel orders and recreate grid when price moves outside range
- **Graceful shutdown**: Cancel pending orders on bot termination (positions preserved by default)

All exit strategies are configurable per bot and disabled by default for safety.

## 🔧 Development

### **Package management**
This project uses [uv](https://github.com/astral-sh/uv) for fast, reliable dependency management:

```bash
uv sync              # Install/sync dependencies
uv add <package>     # Add new dependencies
uv run <command>     # Run commands in virtual environment
```

### **Testing**
All components are tested against Hyperliquid testnet:

```bash
# Run unit tests
uv run --extra test pytest

# Test learning examples
uv run learning_examples/04_trading/place_limit_order.py

# Validate bot configuration
uv run src/run_bot.py --validate

# Run bot in testnet mode (default)
uv run src/run_bot.py
```
