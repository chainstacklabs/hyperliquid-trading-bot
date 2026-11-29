# CLAUDE.md

## Development Workflow

Before implementing anything, send me your plan of action for approval.
Start implementing things only after my explicit approval.

Follow test driven development.

## Package Management

Use UV package manager for all commands in this repo.

## Development Patterns & Style

### Code Style
- **NO COMMENTS** in code unless explicitly requested

### Error Handling
- Use custom exceptions from `utils/exceptions.py`
- Clean shutdown on signals (SIGINT, SIGTERM)

### Testing Requirements
- **Validate against Hyperliquid testnet** using provided test private key
- **Test all learning examples** ensure they work with real API responses
- **Configuration validation** verify all parameters actually work
- **Integration testing** test end-to-end trading workflows

### Debugging Guidelines
- Test with small position sizes on testnet
- Check precision and tick size handling for order placement

## Learning Examples

  **Development style for learning examples**:
  - Place imports always at the top
  - Use short docstrings

## API Configuration

**Hyperliquid API Usage:**
- **Testnet**: `https://api.hyperliquid-testnet.xyz` (for development)
- **WebSocket**: `wss://api.hyperliquid-testnet.xyz/ws` (for real-time data)
- **Authentication**: Uses Ethereum private keys for transaction signing
- **Rate Limits**: Handled automatically by SDK and adapter layer

**Critical SDK Method Names:**
- `exchange.order()` - Place orders (NOT `limit_order()`)
- `exchange.cancel()` - Cancel orders by `(name, oid)` (NOT `cancel_order()`)
- `info.all_mids()` - Get all asset prices
- `info.open_orders()` - Get open orders

## Environment Setup

**Required Environment Variables:**
```bash
# .env file
HYPERLIQUID_TESTNET_PRIVATE_KEY=0x...  # For testnet trading
HYPERLIQUID_TESTNET=true               # Enable testnet mode
```

**Optional Environment Variables** (see `.env.example` for full list):
- `HYPERLIQUID_{TESTNET,MAINNET}_PUBLIC_{BASE,INFO,EXCHANGE,WS,EVM}_URL` and `..._CHAINSTACK_{INFO,EVM}_URL` - Provider endpoints. `endpoint_router.py` prefers Chainstack for INFO/EVM/WS when set; EXCHANGE (trading) always uses public; falls back to public on failure
- `ENDPOINT_HEALTH_CHECK_INTERVAL` / `ENDPOINT_HEALTH_CHECK_TIMEOUT` - Endpoint health-check tuning (default 300s / 10s)
- `HYPERLIQUID_PRIORITY_FEE_BPS` - Default priority fee in bps applied to orders
- `HYPERLIQUID_EXPIRES_AFTER_MS` / `HYPERLIQUID_EXPIRES_AFTER_TTL_MS` - Order expiry deadline (absolute / moving TTL)
- `HYPERLIQUID_MAINNET_PRIVATE_KEY`, `HYPERLIQUID_{TESTNET,MAINNET}_KEY_FILE`, `HYPERLIQUID_PRIVATE_KEY` (legacy) - Alternate key sources

**Development Workflow:**
1. Set up environment variables
2. Test with learning examples first
3. Configure bot with small allocation percentages
4. Validate configuration with `--validate` flag
5. Test on testnet before any mainnet deployment

## Important Development Notes

- **Private Key Security**: Never commit private keys to git
- **Precision Handling**: BTC requires 5 decimal places, handle tick sizes properly
- **Order Status**: Check `result.status == "ok"` for successful operations
- **WebSocket Reliability**: Implement reconnection logic for production use
- **Risk Management**: Always use conservative settings for initial testing