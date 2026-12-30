"""
Trading Engine

Main orchestration component that connects strategies, exchanges, and infrastructure.
Clean, focused responsibility - no confusing naming like "enhanced" or "advanced".
"""

import asyncio
import time
from itertools import groupby
from typing import Dict, List, Optional, Any, Set, Tuple
import logging

from interfaces.strategy import (
    TradingStrategy,
    TradingSignal,
    SignalType,
    MarketData,
    Position,
)
from interfaces.exchange import (
    ExchangeAdapter,
    Order,
    OrderSide,
    OrderType,
    OrderStatus,
)
from exchanges.hyperliquid import HyperliquidMarketData
from core.key_manager import key_manager
from utils.exceptions import ExchangeError
from core.risk_manager import RiskManager, RiskEvent, RiskAction, AccountMetrics


class TradingEngine:
    """
    Main trading engine that orchestrates everything

    Responsibilities:
    - Connect strategies to market data
    - Execute trading signals via exchange adapters
    - Manage order lifecycle
    - Coordinate between all components

    This is the main "bot" - clean and focused.
    """

    PRICE_INTERVAL_S = 2
    PRICE_TIMEOUT_S = 30
    MAX_BOOK_SHARE = 0.1

    def __init__(self, config: Dict[str, Any]):
        self.config = config
        self._symbol = config.get("strategy", {}).get("symbol", "BTC")
        self.running = False
        self._trading_started = False

        # Core components
        self.strategy: Optional[TradingStrategy] = None
        self.exchange: Optional[ExchangeAdapter] = None
        self.market_data: Optional[HyperliquidMarketData] = None
        self.risk_manager: Optional[RiskManager] = None

        # State tracking
        self.current_positions: List[Position] = []
        self.pending_orders: Dict[str, Order] = {}
        # exchange_order_id -> (originating signal, created_at). Used to
        # correlate userFills back to the strategy. Periodically swept so
        # never-filled cancelled orders don't leak.
        self._signals_by_oid: Dict[str, Tuple[TradingSignal, float]] = {}
        # asset -> {"oids": [...], "dex": str, "armed": bool}. Tracks the trigger pair we
        # registered and the dex it lives on. Used to (a) cancel-and-rearm on
        # partial-fill, and (b) detect external cancellation so we can re-arm.
        # Storing the dex avoids paying the cost of an all-dexes scan during
        # orphan recovery (209+ HIP-3 dexes on testnet).
        self._tpsl_oids: Dict[str, Dict[str, Any]] = {}
        # asset -> wallclock of the most recent processed fill on that coin.
        # Recovery skips coins with a fill in the last RECOVERY_FILL_DEBOUNCE_S
        # seconds to avoid racing the userFills Close callback when a
        # trigger fires (open_orders drops the trigger before the WS
        # delivers the Close fill that clears _tpsl_oids).
        self._last_fill_ts: Dict[str, float] = {}
        self._signals_oid_ttl_sec = 24 * 3600
        self.RECOVERY_FILL_DEBOUNCE_S = 10
        self.executed_trades = 0
        self.total_pnl = 0.0
        self._started_at_ms = int(time.time() * 1000)
        self._realized_pnl = 0.0
        self._counted_fills: Set[int] = set()
        self._emergency_exit_done = False
        self._latest_price: Optional[MarketData] = None
        self._new_price = asyncio.Event()
        self._price_task: Optional[asyncio.Task] = None

        # Setup logging
        self.logger = logging.getLogger(__name__)
        logging.basicConfig(
            level=getattr(logging, config.get("log_level", "INFO")),
            format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
        )
        # httpx logs every HTTP request at INFO and includes the full URL,
        # which would leak the Chainstack token path. Silence below WARNING.
        logging.getLogger("httpx").setLevel(logging.WARNING)

    async def initialize(self) -> bool:
        """Initialize all components"""

        try:
            self.logger.info("🚀 Initializing trading engine")

            # Initialize exchange adapter
            if not await self._initialize_exchange():
                return False

            # Initialize market data
            if not await self._initialize_market_data():
                return False

            await self._size_allocation()
            await self._check_liquidity()

            # Initialize strategy
            if not self._initialize_strategy():
                return False

            # Initialize risk manager
            if not self._initialize_risk_manager():
                return False

            self.logger.info("✅ Trading engine initialized successfully")
            return True

        except Exception as e:
            self.logger.error(f"❌ Failed to initialize trading engine: {e}")
            return False

    async def _initialize_exchange(self) -> bool:
        """Initialize exchange adapter"""

        exchange_config = self.config.get("exchange", {})
        testnet = exchange_config.get("testnet", True)

        try:
            # Get private key using KeyManager
            bot_config = self.config.get("bot_config")  # Optional bot-specific config
            private_key = key_manager.get_private_key(testnet, bot_config)
        except ValueError as e:
            self.logger.error(f"❌ {e}")
            return False

        # Use factory pattern to create exchange adapter
        from exchanges import create_exchange_adapter

        exchange_type = exchange_config.get("type", "hyperliquid")
        exchange_config_with_key = {**exchange_config, "private_key": private_key}
        self.exchange = create_exchange_adapter(exchange_type, exchange_config_with_key)

        if await self.exchange.connect():
            self.logger.info("✅ Exchange adapter connected")
            try:
                await self.exchange.check_builder_fee()
            except Exception as e:
                self.logger.error(f"❌ Builder code: {e}")
                return False
            leverage = exchange_config.get("leverage")
            if leverage is not None:
                margin_mode = exchange_config.get("margin_mode", "isolated")
                try:
                    await self.exchange.set_leverage(self._symbol, leverage, margin_mode)
                except Exception as e:
                    self.logger.error(f"❌ Failed to set leverage for {self._symbol}: {e}")
                    return False
                self.logger.info(f"✅ {self._symbol} leverage: {leverage}x {margin_mode}")
            return True
        else:
            self.logger.error("❌ Failed to connect to exchange")
            return False

    async def _initialize_market_data(self) -> bool:
        """Initialize market data provider"""

        testnet = self.config.get("exchange", {}).get("testnet", True)
        self.market_data = HyperliquidMarketData(testnet)

        if await self.market_data.connect():
            self.logger.info("✅ Market data provider connected")
            return True
        else:
            self.logger.error("❌ Failed to connect to market data")
            return False

    async def _size_allocation(self) -> None:
        """Turn the configured allocation percentage into USD"""

        strategy_config = self.config.get("strategy", {})
        pct = strategy_config.get("allocation_pct")
        if pct is None:
            return
        balance = await self.exchange.get_balance("USD")
        strategy_config["total_allocation"] = balance.total * pct / 100
        self.logger.info(
            f"💰 Allocation: ${strategy_config['total_allocation']:.2f} "
            f"({pct}% of ${balance.total:.2f})"
        )
        dex = self._symbol.rpartition(":")[0]
        if dex and balance.total <= 0:
            self.logger.error(
                f"❌ The {dex!r} balance is empty, so the bot can't trade {self._symbol}. "
                f"Accounts in standard mode keep a separate balance for each perp dex: "
                f"move USDC to {dex!r}, then restart the bot"
            )

    async def _check_liquidity(self) -> None:
        """Raise if the grid is large next to the order book.

        Only warns on testnet, where books are often empty, and when the account
        already has a position that the bot should keep watching.
        """

        allocation = self.config.get("strategy", {}).get("total_allocation")
        if not allocation:
            return
        needed = allocation / self.MAX_BOOK_SHARE
        depth = await self.exchange.get_book_depth(self._symbol, needed)
        if depth >= needed:
            return
        problem = (
            f"{self._symbol} is too thin for a ${allocation:,.0f} grid: only "
            f"${depth:,.0f} of orders within 1% of the price on the thinner side, "
            f"and the grid should be at most {self.MAX_BOOK_SHARE:.0%} of that. "
            f"Lower max_allocation_pct or choose a deeper market"
        )
        testnet = self.config.get("exchange", {}).get("testnet", True)
        if not testnet and not any(
            p.asset == self._symbol
            for p in await self.exchange.get_positions(raise_on_error=True)
        ):
            raise ExchangeError(problem)
        self.logger.warning(f"⚠️ {problem}")

    def _initialize_strategy(self) -> bool:
        """Initialize trading strategy"""

        strategy_config = self.config.get("strategy", {})
        strategy_type = strategy_config.get("type", "basic_grid")

        try:
            from strategies import create_strategy

            self.strategy = create_strategy(strategy_type, strategy_config)

            self.strategy.start()
            self.logger.info(f"✅ Strategy initialized: {strategy_type}")
            return True

        except Exception as e:
            self.logger.error(f"❌ Failed to initialize strategy: {e}")
            return False

    def _initialize_risk_manager(self) -> bool:
        """Initialize risk manager"""

        try:
            self.risk_manager = RiskManager(self.config)
            self.logger.info("✅ Risk manager initialized")
            return True

        except Exception as e:
            self.logger.error(f"❌ Failed to initialize risk manager: {e}")
            return False

    async def start(self) -> None:
        """Start the trading engine"""

        if not self.strategy or not self.exchange or not self.market_data:
            raise RuntimeError("Engine not initialized")

        self.running = True
        self._trading_started = True
        self.logger.info("🎬 Trading engine started")

        # Subscribe to market data for strategy asset
        await self.market_data.subscribe_price_updates(
            self._symbol, self._on_price
        )
        self._price_task = asyncio.create_task(self._process_prices())

        # Subscribe to real fill events; on_trade_executed now fires when the
        # matching engine actually fills, not when an oid comes back from
        # place_order. Required for any strategy that compounds on fills.
        await self.market_data.subscribe_channel(
            {"type": "userFills", "user": self.exchange.account_address},
            self._handle_user_fill,
        )

        # Main trading loop
        await self._trading_loop()

    async def stop(self) -> None:
        """Stop the trading engine gracefully"""

        if getattr(self, "_stopped", False):
            return
        self._stopped = True

        self.running = False
        self.logger.info("🛑 Stopping trading engine")

        if self._price_task:
            self._price_task.cancel()

        # Stop strategy
        if self.strategy:
            self.strategy.stop()

        # Handle positions and orders cleanup
        if self.exchange and self._trading_started:
            try:
                # Get current positions before shutdown
                current_positions = await self.exchange.get_positions()

                if current_positions:
                    self.logger.info(
                        f"📊 Found {len(current_positions)} open positions"
                    )

                    # Option 1: Close all positions (more aggressive)
                    # for pos in current_positions:
                    #     await self.exchange.close_position(pos.asset)
                    #     self.logger.info(f"✅ Closed position: {pos.asset}")

                    # Option 2: Just cancel orders and leave positions (more conservative)
                    self.logger.info(
                        "⚠️ Leaving positions open - only cancelling orders"
                    )

                # Cancel all pending orders
                cancelled_orders = await self.exchange.cancel_all_orders()
                if cancelled_orders > 0:
                    self.logger.info(f"✅ Cancelled {cancelled_orders} pending orders")

            except Exception as e:
                self.logger.error(f"❌ Error during cleanup: {e}")

        # Disconnect components
        if self.market_data:
            await self.market_data.disconnect()
        if self.exchange:
            await self.exchange.disconnect()

        self.logger.info("✅ Trading engine stopped")

    def _on_price(self, market_data: MarketData) -> None:
        self._latest_price = market_data
        self._new_price.set()

    async def _process_prices(self) -> None:
        """Handle the newest price, at most once per PRICE_INTERVAL_S.

        Handling a price takes several API requests, so prices that arrive
        meanwhile are skipped instead of queued.
        """

        while self.running:
            try:
                await asyncio.wait_for(self._new_price.wait(), self.PRICE_TIMEOUT_S)
            except asyncio.TimeoutError:
                self.logger.error(
                    f"❌ No {self._symbol} price for {self.PRICE_TIMEOUT_S} seconds, "
                    f"so the bot is not trading. Check the connection and the symbol"
                )
                continue
            self._new_price.clear()
            await self._handle_price_update(self._latest_price)
            await asyncio.sleep(self.PRICE_INTERVAL_S)

    async def _handle_price_update(self, market_data: MarketData) -> None:
        """Handle incoming price updates"""

        if not self.running or not self.strategy:
            return

        try:
            # Update current positions from exchange
            self.current_positions = await self.exchange.get_positions()

            # Get current balance
            balance_info = await self.exchange.get_balance(
                "USD"
            )  # Assuming USD balance
            balance = balance_info.available

            # Risk management check
            if self.risk_manager:
                await self._handle_risk_events(market_data)

            # Generate trading signals from strategy
            signals = self.strategy.generate_signals(
                market_data, self.current_positions, balance
            )

            # Execute signals, sending consecutive orders as one batch
            for is_close, group in groupby(
                signals, key=lambda s: s.signal_type == SignalType.CLOSE
            ):
                if is_close:
                    results = [await self._execute_close(s) for s in group]
                    if not all(results):
                        break
                else:
                    await self._place_orders(list(group))

        except Exception as e:
            self.logger.error(f"❌ Error handling price update: {e}")

    async def _handle_risk_events(self, market_data: MarketData) -> None:
        """Handle risk management events"""

        try:
            # Get account metrics
            account_metrics_data = await self.exchange.get_account_metrics()
            total_value = account_metrics_data.get("total_value", 0.0)
            unrealized_pnl = account_metrics_data.get("unrealized_pnl", 0.0)
            total_pnl = self._realized_pnl + unrealized_pnl
            account_metrics = AccountMetrics(
                total_value=total_value,
                total_pnl=total_pnl,
                unrealized_pnl=unrealized_pnl,
                realized_pnl=self._realized_pnl,
                drawdown_pct=self._drawdown_pct(total_value, total_pnl),
                positions_count=account_metrics_data.get("positions_count", 0),
                largest_position_pct=account_metrics_data.get(
                    "largest_position_pct", 0.0
                ),
            )

            # Evaluate risk events
            market_data_dict = {market_data.asset: market_data}
            own_positions = [
                p for p in self.current_positions if p.asset == self._symbol
            ]
            risk_events = self.risk_manager.evaluate_risks(
                own_positions, market_data_dict, account_metrics
            )

            # Handle risk events
            for event in risk_events:
                await self._execute_risk_action(event)

        except Exception as e:
            self.logger.error(f"❌ Error handling risk events: {e}")

    @staticmethod
    def _drawdown_pct(total_value: float, total_pnl: float) -> float:
        """Loss since the bot started, as % of the account value without it.

        Comparing with the value minus PnL, not with the value at startup,
        keeps deposits and withdrawals from looking like profit or loss.
        """
        if total_value <= 0 or total_pnl >= 0:
            return 0.0
        return -total_pnl / (total_value - total_pnl) * 100

    def _record_realized_pnl(self, fill: Dict[str, Any]) -> None:
        """Add a fill's closed PnL and fee, once, if it is on the bot's perp dex"""

        coin = fill.get("coin", "")
        if "/" in coin or coin.startswith(("@", "#")):
            return
        if coin.rpartition(":")[0] != self._symbol.rpartition(":")[0]:
            return
        if fill.get("time", 0) < self._started_at_ms or fill["tid"] in self._counted_fills:
            return
        self._counted_fills.add(fill["tid"])
        self._realized_pnl += float(fill["closedPnl"]) - float(fill["fee"])

    async def _execute_risk_action(self, event: RiskEvent) -> None:
        """Execute action based on risk event"""

        if event.action == RiskAction.EMERGENCY_EXIT and self._emergency_exit_done:
            return

        try:
            self.logger.warning(f"🚨 Risk Event: {event.reason}")

            if event.action == RiskAction.CLOSE_POSITION:
                success = await self.exchange.close_position(event.asset)
                if success:
                    self.logger.info(f"✅ Position closed for {event.asset}")
                else:
                    self.logger.error(f"❌ Failed to close position for {event.asset}")

            elif event.action == RiskAction.REDUCE_POSITION:
                # For now, close 50% of position
                reduction_pct = 0.5
                current_positions = await self.exchange.get_positions()
                for pos in current_positions:
                    if pos.asset == event.asset:
                        reduce_size = abs(pos.size) * reduction_pct
                        success = await self.exchange.close_position(
                            event.asset, reduce_size
                        )
                        if success:
                            self.logger.info(
                                f"✅ Position reduced by {reduction_pct * 100}% for {event.asset}"
                            )
                        break

            elif event.action == RiskAction.CANCEL_ORDERS:
                cancelled = await self.exchange.cancel_all_orders()
                self.logger.info(f"✅ Cancelled {cancelled} orders")

            elif event.action == RiskAction.PAUSE_TRADING:
                self.logger.critical(f"⏸️ Trading paused due to: {event.reason}")
                if self.strategy:
                    self.strategy.is_active = False

            elif event.action == RiskAction.EMERGENCY_EXIT:
                self.logger.critical(f"🚨 EMERGENCY EXIT: {event.reason}")
                # Get fresh positions from exchange and close all
                current_positions = await self.exchange.get_positions()
                for pos in current_positions:
                    await self.exchange.close_position(pos.asset)
                # Cancel all orders
                await self.exchange.cancel_all_orders()
                # Stop trading
                if self.strategy:
                    self.strategy.is_active = False
                self._emergency_exit_done = not (
                    await self.exchange.get_positions(raise_on_error=True)
                    or await self.exchange.get_open_orders(raise_on_error=True)
                )

        except Exception as e:
            self.logger.error(
                f"❌ Error executing risk action for {event.rule_name}: {e}"
            )

    async def _execute_close(self, signal: TradingSignal) -> bool:
        """Execute a close signal. Returns False if it failed."""

        try:
            await self._close_positions(signal)
            return True

        except Exception as e:
            self.logger.error(f"❌ Error executing signal: {e}")
            # Notify strategy of error
            if self.strategy:
                self.strategy.on_error(e, {"signal": signal})
            return False

    async def _place_orders(self, signals: List[TradingSignal]) -> None:
        """Place orders for BUY and SELL signals"""

        signals = [s for s in signals if s.signal_type != SignalType.HOLD]
        current_time = time.time()
        orders = [
            Order(
                id=f"order_{int(current_time * 1000)}_{i}",
                asset=signal.asset,
                side=OrderSide.BUY
                if signal.signal_type == SignalType.BUY
                else OrderSide.SELL,
                size=signal.size,
                order_type=OrderType.LIMIT if signal.price else OrderType.MARKET,
                price=signal.price,
                created_at=current_time,
                dex=signal.dex,
            )
            for i, signal in enumerate(signals)
        ]
        if not orders:
            return

        try:
            results = await self.exchange.place_orders(orders)
        except Exception as e:
            self.logger.error(f"❌ Error placing {len(orders)} orders: {e}")
            if self.strategy:
                self.strategy.on_error(e, {"signals": signals})
            return

        for signal, order, result in zip(signals, orders, results):
            if isinstance(result, Exception):
                self.logger.error(
                    f"❌ {order.side.value} order {order.size} {order.asset} "
                    f"@ ${order.price} failed: {result}"
                )
                if self.strategy:
                    self.strategy.on_error(result, {"signal": signal})
                continue

            order.exchange_order_id = result
            order.status = OrderStatus.SUBMITTED
            self.pending_orders[order.id] = order
            self.logger.info(
                f"📝 Placed {order.side.value} order: {order.size} {order.asset} @ ${order.price}"
            )

            # Track signal so the userFills callback can correlate the real fill.
            self._signals_by_oid[result] = (signal, current_time)

    async def _handle_user_fill(self, payload: Dict[str, Any]) -> None:
        """Handle a userFills WS event.

        The userFills subscription delivers a snapshot of historical fills on
        connect (isSnapshot=True) followed by live update messages. We skip
        the snapshot to avoid re-acting to fills that landed before the
        engine started (false TPSL arms, double on_trade_executed calls).
        Only the realized PnL is read from it, so closed losses that landed
        during a reconnect still count towards the drawdown limit.

        Each fill carries: coin, oid, side, sz, px, dir ("Open Long"/
        "Close Long"/"Open Short"/"Close Short"), startPosition, hash, time,
        fee. We notify the strategy and, with grouped tpsl_mode, re-arm the
        paired TP/SL to match the new position size.
        """
        if not self.running or not self.strategy or not self.exchange:
            return

        fills = payload.get("fills") or []
        for fill in fills:
            try:
                self._record_realized_pnl(fill)
                if payload.get("isSnapshot"):
                    continue

                # Fill events deliver oid as int; the adapter returns it as
                # str — normalize both sides on the str form.
                oid = str(fill.get("oid", ""))
                tracked = self._signals_by_oid.pop(oid, None)
                px = float(fill.get("px", 0))
                sz = float(fill.get("sz", 0))

                if tracked is not None:
                    signal, _placed_at = tracked
                    self.strategy.on_trade_executed(signal, px, sz)
                    self.executed_trades += 1
                    self.logger.info(
                        f"💱 Filled {fill.get('coin')} {fill.get('side')} "
                        f"sz={sz} @ ${px} oid={oid}"
                    )

                coin = fill.get("coin")
                if coin:
                    self._last_fill_ts[coin] = time.time()
                await self._maybe_arm_grouped_tpsl(fill)
            except Exception as e:
                self.logger.error(
                    f"❌ Error handling fill {fill}: {e}"
                )

    @staticmethod
    def _tpsl_prices(
        entry: float,
        is_long: bool,
        tp_pct: Optional[float],
        sl_pct: Optional[float],
        leverage: float = 1.0,
    ) -> Tuple[Optional[float], Optional[float]]:
        """Compute absolute TP/SL trigger prices from margin-relative offsets.

        `tp_pct` / `sl_pct` are margin-relative percentages (matching how
        StopLossRule / TakeProfitRule interpret the same config keys: a 5%
        stop on a 10x leveraged perp = stop at 5% loss against committed
        margin = 0.5% adverse price move). Divides by `leverage` so the
        same config is consistent between polling and grouped tpsl_mode.

        For a long: TP is above entry, SL is below. For a short: inverted.
        """
        leverage = leverage if leverage > 0 else 1.0
        tp_price_pct = tp_pct / leverage if tp_pct is not None else None
        sl_price_pct = sl_pct / leverage if sl_pct is not None else None

        if tp_price_pct is not None:
            tp = entry * (1 + tp_price_pct / 100) if is_long else entry * (1 - tp_price_pct / 100)
        else:
            tp = None
        if sl_price_pct is not None:
            sl = entry * (1 - sl_price_pct / 100) if is_long else entry * (1 + sl_price_pct / 100)
        else:
            sl = None
        return tp, sl

    async def _maybe_arm_grouped_tpsl(self, fill: Dict[str, Any]) -> None:
        """Place paired TP/SL trigger orders for the live position.

        Re-arms on every fill against the *current* position size so added
        size is protected and partial closes don't leave stale triggers. Cancels the prior
        trigger pair before placing the new one. No-op when the asset isn't
        the bot's own market, isn't actually open, or grouped tpsl_mode isn't
        enabled. A failed attempt stays recorded as not armed, so
        `_recover_orphaned_tpsl` retries it.
        """
        risk_cfg = self.config.get("risk_management", {})
        if risk_cfg.get("tpsl_mode", "polling") != "grouped":
            return

        coin = fill.get("coin")
        if coin != self._symbol:
            return

        sl_pct = risk_cfg.get("stop_loss_pct") if risk_cfg.get("stop_loss_enabled") else None
        tp_pct = risk_cfg.get("take_profit_pct") if risk_cfg.get("take_profit_enabled") else None
        if sl_pct is None and tp_pct is None:
            return

        entry = self._tpsl_oids.setdefault(coin, {"oids": [], "dex": None})
        entry["armed"] = False
        prior_oids = set(entry["oids"])

        try:
            positions = await self.exchange.get_positions(raise_on_error=True)
            position = next((p for p in positions if p.asset == coin), None)
            if position is None or position.size == 0:
                self._tpsl_oids.pop(coin, None)
                return
            entry["dex"] = position.dex

            # Snapshot before cancelling anything: if this read fails, the
            # prior trigger pair stays in place.
            existing_oids = {
                o.exchange_order_id
                for o in await self.exchange.get_open_orders(
                    dex=position.dex, raise_on_error=True
                )
            }

            # Cancel any prior trigger pair so size and prices reflect the new
            # entry / position size after this partial.
            for prior_oid in prior_oids & existing_oids:
                await self.exchange.cancel_order(prior_oid, dex=position.dex)

            tp_price, sl_price = self._tpsl_prices(
                position.entry_price,
                position.size > 0,
                tp_pct,
                sl_pct,
                leverage=position.leverage,
            )

            try:
                await self.exchange.register_position_tpsl(
                    coin, position.size, tp_price=tp_price, sl_price=sl_price
                )
                entry["armed"] = True
            finally:
                # Track the new triggers, plus any prior ones that survived
                # cancellation, even when only one leg was accepted.
                entry["oids"] = [
                    o.exchange_order_id
                    for o in await self.exchange.get_open_orders(
                        dex=position.dex, raise_on_error=True
                    )
                    if o.asset == coin
                    and (
                        o.exchange_order_id in prior_oids
                        or o.exchange_order_id not in existing_oids
                    )
                ]
            self.logger.info(
                f"🎯 Armed grouped TP/SL on {coin}: "
                f"tp={tp_price} sl={sl_price} sz={position.size}"
            )
        except Exception as e:
            self.logger.error(
                f"❌ Failed to arm grouped TP/SL on {coin}, will retry: {e}"
            )

    async def _close_positions(self, signal: TradingSignal) -> None:
        """Close positions (e.g., cancel all orders for rebalancing)"""

        if signal.metadata.get("action") == "cancel_all":
            cancelled = await self.exchange.cancel_all_orders()
            self.logger.info(f"🗑️ Cancelled {cancelled} orders for rebalancing")
            remaining = [
                o
                for o in await self.exchange.get_open_orders(raise_on_error=True)
                if o.asset == self._symbol
            ]
            if remaining:
                raise RuntimeError(
                    f"{len(remaining)} {self._symbol} orders are still open; "
                    f"new grid not placed, will retry"
                )

    async def _trading_loop(self) -> None:
        """Main trading loop for periodic tasks"""

        while self.running:
            try:
                # Periodic health checks, order status updates, etc.
                await asyncio.sleep(60)  # Check every minute

                # Update order statuses (simplified)
                await self._update_order_statuses()
                self._sweep_signals_by_oid()
                await self._recover_orphaned_tpsl()

                # Log status
                if self.executed_trades > 0:
                    self.logger.info(f"📊 Total trades: {self.executed_trades}")

            except Exception as e:
                self.logger.error(f"❌ Error in trading loop: {e}")
                await asyncio.sleep(60)

    def _sweep_signals_by_oid(self) -> None:
        """Drop tracked signals older than the TTL.

        Orders that get cancelled out-of-band (or never fill) never trigger
        the userFills cleanup; without this sweep, the dict grows unbounded.
        """
        cutoff = time.time() - self._signals_oid_ttl_sec
        stale = [oid for oid, (_, t) in self._signals_by_oid.items() if t < cutoff]
        for oid in stale:
            self._signals_by_oid.pop(oid, None)

    async def _recover_orphaned_tpsl(self) -> None:
        """Re-arm grouped TPSL when the registered trigger orders are gone.

        If a user cancels the trigger pair via the UI while the position is
        open, `_tpsl_oids` keeps stale ids; this loop tick re-arms.

        Two safeguards:
        - Debounce by recent-fill window: don't recover for a coin that had a
          fill within RECOVERY_FILL_DEBOUNCE_S seconds. This avoids racing the
          userFills callback that clears `_tpsl_oids` after a legitimate
          trigger fire (open_orders drops the trigger before the WS delivers
          the Close fill).
        - Aggregate across HIP-3 dexes via `all_dexes=True`. Without it, a
          position on a builder-deployed dex would always look orphaned and
          re-arm on every tick.
        """
        risk_cfg = self.config.get("risk_management", {})
        if risk_cfg.get("tpsl_mode", "polling") != "grouped":
            return
        if not self._tpsl_oids:
            return

        now = time.time()
        # Iterate per-coin and only query the dex we know that coin lives on
        # (recorded at arming time). Avoids fanning out across 200+ dexes.
        for coin, entry in list(self._tpsl_oids.items()):
            last_fill = self._last_fill_ts.get(coin, 0)
            if now - last_fill < self.RECOVERY_FILL_DEBOUNCE_S:
                continue
            dex = entry.get("dex")
            try:
                positions = await self.exchange.get_positions(
                    dex=dex, raise_on_error=True
                )
                open_orders = await self.exchange.get_open_orders(
                    dex=dex, raise_on_error=True
                )
            except Exception as e:
                self.logger.debug(f"orphan-recovery skipped on {coin}: {e}")
                continue
            position = next((p for p in positions if p.asset == coin), None)
            if position is None or position.size == 0:
                self._tpsl_oids.pop(coin, None)
                continue
            live_oids = {
                o.exchange_order_id for o in open_orders if o.exchange_order_id
            }
            oids = set(entry.get("oids", []))
            if not entry.get("armed") or not oids or not oids <= live_oids:
                self.logger.warning(
                    f"⚠️ TPSL pair on {coin} is missing or incomplete; re-arming"
                )
                # Fake an "Open" fill payload to reuse the arming logic.
                await self._maybe_arm_grouped_tpsl(
                    {
                        "coin": coin,
                        "dir": "Open Long" if position.size > 0 else "Open Short",
                    }
                )

    async def _update_order_statuses(self) -> None:
        """Update status of pending orders"""

        # This would query the exchange for order statuses
        # For now, we'll just clean up old orders
        current_time = time.time()

        for order_id in list(self.pending_orders.keys()):
            order = self.pending_orders[order_id]

            # Remove orders older than 1 hour (they're probably filled or cancelled)
            if current_time - order.created_at > 3600:
                del self.pending_orders[order_id]

    def get_status(self) -> Dict[str, Any]:
        """Get engine status"""

        return {
            "running": self.running,
            "strategy": self.strategy.get_status() if self.strategy else None,
            "exchange": self.exchange.get_status() if self.exchange else None,
            "market_data": self.market_data.get_status() if self.market_data else None,
            "risk_manager": self.risk_manager.get_status()
            if self.risk_manager
            else None,
            "executed_trades": self.executed_trades,
            "pending_orders": len(self.pending_orders),
            "current_positions": len(self.current_positions),
            "total_pnl": self.total_pnl,
        }
