import asyncio
import sys
import types
from typing import Any, Dict, List, Optional

from core.engine import TradingEngine
from exchanges.hyperliquid.adapter import HyperliquidAdapter
from interfaces.exchange import Balance, MarketInfo, Order, OrderSide, OrderStatus, OrderType
from interfaces.strategy import MarketData, Position, SignalType, TradingSignal, TradingStrategy


class _RecordingStrategy(TradingStrategy):
    def __init__(self) -> None:
        super().__init__("recorder", {})
        self.fills: List[tuple] = []

    def generate_signals(
        self, market_data: MarketData, positions: List[Position], balance: float
    ) -> List[TradingSignal]:
        return []

    def on_trade_executed(
        self, signal: TradingSignal, executed_price: float, executed_size: float
    ) -> None:
        self.fills.append((signal.asset, executed_price, executed_size))


class _FakeAdapter:
    def __init__(self) -> None:
        self.is_connected = True
        self.account_address = "0x" + "1" * 40
        self.positions: List[Position] = []
        self.grid_open_orders: List[Order] = []
        self.trigger_oids: List[str] = []
        self.cancelled: List[tuple] = []
        self.tpsl_calls: List[tuple] = []
        self._next_oid = 100

    async def place_order(self, order: Order) -> str:
        self._next_oid += 1
        return str(self._next_oid)

    async def get_positions(self, dex: Optional[str] = None) -> List[Position]:
        if dex is None:
            return [p for p in self.positions if not p.dex]
        return [p for p in self.positions if p.dex == dex]

    async def get_open_orders(self, dex: Optional[str] = None) -> List[Order]:
        return list(self.grid_open_orders)

    async def register_position_tpsl(
        self,
        asset: str,
        position_size: float,
        tp_price: Optional[float] = None,
        sl_price: Optional[float] = None,
        dex: Optional[str] = None,
    ) -> bool:
        self._next_oid += 2
        oids = [str(self._next_oid - 1), str(self._next_oid)]
        self.trigger_oids = list(oids)
        self.tpsl_calls.append((asset, position_size, tp_price, sl_price, dex, oids))
        return True

    def get_last_tpsl_oids(self, asset: str, dex: Optional[str] = None) -> List[str]:
        return list(self.trigger_oids)

    def get_open_trigger_oids(self, dex: Optional[str] = None) -> set:
        return set(self.trigger_oids)

    async def cancel_order(
        self, exchange_order_id: str, dex: Optional[str] = None
    ) -> bool:
        self.cancelled.append((exchange_order_id, dex))
        if exchange_order_id in self.trigger_oids:
            self.trigger_oids.remove(exchange_order_id)
        return True


def test_partial_fills_deliver_every_slice_before_clearing_oid() -> None:
    engine = TradingEngine({"log_level": "WARNING"})
    strat = _RecordingStrategy()
    adapter = _FakeAdapter()
    engine.strategy = strat
    engine.exchange = adapter
    engine.running = True

    sig = TradingSignal(
        signal_type=SignalType.BUY,
        asset="BTC",
        size=1.0,
        price=95000.0,
        reason="grid_buy",
    )
    asyncio.run(engine._place_order(sig))
    oid = next(iter(engine._signals_by_oid.keys()))

    asyncio.run(
        engine._handle_user_fill(
            {
                "isSnapshot": False,
                "fills": [
                    {"oid": int(oid), "coin": "BTC", "side": "B", "px": "95000", "sz": "0.25", "dir": "Open Long"},
                    {"oid": int(oid), "coin": "BTC", "side": "B", "px": "94995", "sz": "0.35", "dir": "Open Long"},
                    {"oid": int(oid), "coin": "BTC", "side": "B", "px": "94990", "sz": "0.40", "dir": "Open Long"},
                ],
            }
        )
    )

    assert len(strat.fills) == 3
    assert engine.executed_trades == 3
    assert oid not in engine._signals_by_oid


def test_grouped_tpsl_preserves_resting_grid_orders_and_supports_hip3() -> None:
    engine = TradingEngine(
        {
            "log_level": "WARNING",
            "risk_management": {
                "tpsl_mode": "grouped",
                "stop_loss_enabled": True,
                "stop_loss_pct": 5.0,
                "take_profit_enabled": True,
                "take_profit_pct": 10.0,
            },
        }
    )
    strat = _RecordingStrategy()
    adapter = _FakeAdapter()
    adapter.grid_open_orders = [
        Order(
            id="g1",
            asset="felix:CRCL",
            side=OrderSide.BUY,
            size=2.0,
            order_type=OrderType.LIMIT,
            price=98.0,
            status=OrderStatus.SUBMITTED,
            exchange_order_id="grid_oid_1",
            dex="felix",
        ),
        Order(
            id="g2",
            asset="felix:CRCL",
            side=OrderSide.SELL,
            size=2.0,
            order_type=OrderType.LIMIT,
            price=104.0,
            status=OrderStatus.SUBMITTED,
            exchange_order_id="grid_oid_2",
            dex="felix",
        ),
    ]
    adapter.positions = [
        Position(
            asset="felix:CRCL",
            size=2.0,
            entry_price=100.0,
            current_value=200.0,
            unrealized_pnl=0.0,
            timestamp=1.0,
            dex="felix",
            leverage=5.0,
        )
    ]
    engine.strategy = strat
    engine.exchange = adapter
    engine.running = True

    asyncio.run(
        engine._handle_user_fill(
            {
                "isSnapshot": False,
                "fills": [
                    {"oid": 999, "coin": "felix:CRCL", "side": "B", "px": "100.0", "sz": "2.0", "dir": "Open Long"}
                ],
            }
        )
    )
    assert len(adapter.tpsl_calls) == 1
    first_tpsl_oids = list(engine._tpsl_oids["felix:CRCL"]["oids"])
    assert "grid_oid_1" not in first_tpsl_oids
    assert "grid_oid_2" not in first_tpsl_oids

    engine._last_fill_ts["felix:CRCL"] = 0.0
    asyncio.run(engine._recover_orphaned_tpsl())
    assert len(adapter.tpsl_calls) == 1

    adapter.positions[0].size = 4.0
    asyncio.run(
        engine._handle_user_fill(
            {
                "isSnapshot": False,
                "fills": [
                    {"oid": 1000, "coin": "felix:CRCL", "side": "B", "px": "99.0", "sz": "2.0", "dir": "Open Long"}
                ],
            }
        )
    )
    cancelled_ids = [cid for cid, _ in adapter.cancelled]
    assert cancelled_ids == first_tpsl_oids
    assert "grid_oid_1" not in cancelled_ids
    assert "grid_oid_2" not in cancelled_ids


def test_adapter_extracts_tpsl_oids_and_cancels_frontend_trigger_orders() -> None:
    fake_signing = types.ModuleType("hyperliquid.utils.signing")
    fake_signing.OrderType = dict
    sys.modules.setdefault("hyperliquid", types.ModuleType("hyperliquid"))
    sys.modules.setdefault("hyperliquid.utils", types.ModuleType("hyperliquid.utils"))
    sys.modules["hyperliquid.utils.signing"] = fake_signing

    adapter = HyperliquidAdapter(private_key="0x" + "2" * 64, testnet=True)
    adapter.is_connected = True
    adapter.account_address = "0x" + "3" * 40
    adapter._perp_sz_decimals[("", "BTC")] = 5

    class _StubExchange:
        def bulk_orders(self, requests: Any, grouping: Any = "na") -> Dict[str, Any]:
            return {
                "status": "ok",
                "response": {
                    "data": {
                        "statuses": [
                            {"resting": {"oid": 7001}},
                            {"resting": {"oid": 7002}},
                        ]
                    }
                },
            }

        def cancel(self, name: str, oid: int) -> Dict[str, Any]:
            return {"status": "ok", "response": {"data": {"statuses": ["success"]}}}

    class _StubInfo:
        def open_orders(self, address: str, dex: str = "") -> List[Dict[str, Any]]:
            return []

        def frontend_open_orders(
            self, address: str, dex: str = ""
        ) -> List[Dict[str, Any]]:
            return [{"oid": 7001, "coin": "BTC", "isTrigger": True}]

    adapter.exchange = _StubExchange()
    adapter.info = _StubInfo()

    ok = asyncio.run(
        adapter.register_position_tpsl("BTC", 0.1, tp_price=105000.0, sl_price=92000.0)
    )
    assert ok is True
    assert adapter.get_last_tpsl_oids("BTC") == ["7001", "7002"]
    assert adapter.get_open_trigger_oids() == {"7001"}
    assert asyncio.run(adapter.cancel_order("7001")) is True


def test_partial_and_rejected_tpsl_batches_retain_handles_and_recover() -> None:
    fake_signing = types.ModuleType("hyperliquid.utils.signing")
    fake_signing.OrderType = dict
    sys.modules.setdefault("hyperliquid", types.ModuleType("hyperliquid"))
    sys.modules.setdefault("hyperliquid.utils", types.ModuleType("hyperliquid.utils"))
    sys.modules["hyperliquid.utils.signing"] = fake_signing

    adapter = HyperliquidAdapter(private_key="0x" + "2" * 64, testnet=True)
    adapter.is_connected = True
    adapter.account_address = "0x" + "3" * 40
    adapter._perp_sz_decimals[("", "BTC")] = 5

    responses = [
        # Attempt 1: TP accepted (8001), SL rejected -> mixed outcome!
        {
            "status": "ok",
            "response": {
                "data": {
                    "statuses": [
                        {"resting": {"oid": 8001}},
                        {"error": "BadTriggerPx"},
                    ]
                }
            },
        },
        # Attempt 2: Both legs rejected -> all-error outcome!
        {
            "status": "ok",
            "response": {
                "data": {
                    "statuses": [
                        {"error": "RateLimited"},
                        {"error": "RateLimited"},
                    ]
                }
            },
        },
        # Attempt 3: Recovery succeeds cleanly (8002, 8003)
        {
            "status": "ok",
            "response": {
                "data": {
                    "statuses": [
                        {"resting": {"oid": 8002}},
                        {"resting": {"oid": 8003}},
                    ]
                }
            },
        },
    ]
    cancelled_oids: List[int] = []
    live_triggers: Dict[int, Dict[str, Any]] = {}

    class _MixedExchange:
        def bulk_orders(self, requests: Any, grouping: Any = "na") -> Dict[str, Any]:
            resp = responses.pop(0)
            coin_name = requests[0]["coin"] if requests else "BTC"
            for st in resp.get("response", {}).get("data", {}).get("statuses", []):
                if isinstance(st, dict) and "resting" in st:
                    oid = int(st["resting"]["oid"])
                    live_triggers[oid] = {
                        "oid": oid,
                        "coin": coin_name,
                        "isTrigger": True,
                    }
            return resp

        def cancel(self, name: str, oid: int) -> Dict[str, Any]:
            cancelled_oids.append(oid)
            live_triggers.pop(oid, None)
            return {"status": "ok", "response": {"data": {"statuses": ["success"]}}}

    class _MixedInfo:
        def open_orders(self, address: str, dex: str = "") -> List[Dict[str, Any]]:
            return []

        def frontend_open_orders(
            self, address: str, dex: str = ""
        ) -> List[Dict[str, Any]]:
            return list(live_triggers.values())

    adapter.exchange = _MixedExchange()
    adapter.info = _MixedInfo()

    async def _fake_positions(dex: Optional[str] = None) -> List[Position]:
        return [
            Position(
                asset="BTC",
                size=0.1,
                entry_price=95000.0,
                current_value=9500.0,
                unrealized_pnl=0.0,
                timestamp=1.0,
                leverage=5.0,
            )
        ]

    async def _fake_open_orders(dex: Optional[str] = None) -> List[Order]:
        return []

    adapter.get_positions = _fake_positions  # type: ignore[method-assign]
    adapter.get_open_orders = _fake_open_orders  # type: ignore[method-assign]

    engine = TradingEngine(
        {
            "log_level": "WARNING",
            "risk_management": {
                "tpsl_mode": "grouped",
                "stop_loss_enabled": True,
                "stop_loss_pct": 5.0,
                "take_profit_enabled": True,
                "take_profit_pct": 10.0,
            },
        }
    )
    engine.strategy = _RecordingStrategy()
    engine.exchange = adapter
    engine.running = True

    # 1. Mixed partial batch records accepted leg 8001 & marks pending_recovery=True
    asyncio.run(engine._maybe_arm_grouped_tpsl({"coin": "BTC", "dir": "Open Long"}))
    assert engine._tpsl_oids["BTC"]["oids"] == ["8001"]
    assert engine._tpsl_oids["BTC"]["pending_recovery"] is True

    # 2. Recovery tick cancels half-armed leg 8001; all-leg rejection keeps BTC eligible for retry!
    engine._last_fill_ts["BTC"] = 0.0
    asyncio.run(engine._recover_orphaned_tpsl())
    assert cancelled_oids == [8001]
    assert engine._tpsl_oids["BTC"]["oids"] == []
    assert engine._tpsl_oids["BTC"]["pending_recovery"] is True

    # 3. Next recovery tick arms full pair [8002, 8003] and clears pending_recovery
    asyncio.run(engine._recover_orphaned_tpsl())
    assert engine._tpsl_oids["BTC"]["oids"] == ["8002", "8003"]
    assert engine._tpsl_oids["BTC"]["pending_recovery"] is False

    # 4. If cancel fails AND frontend_open_orders liveness lookup errors, retain failed OIDs & keep pending_recovery=True
    responses.append(
        {
            "status": "ok",
            "response": {
                "data": {
                    "statuses": [
                        {"resting": {"oid": 8004}},
                        {"resting": {"oid": 8005}},
                    ]
                }
            },
        }
    )

    class _FlakyLivenessInfo:
        def open_orders(self, address: str, dex: str = "") -> List[Dict[str, Any]]:
            return []

        def frontend_open_orders(
            self, address: str, dex: str = ""
        ) -> List[Dict[str, Any]]:
            raise RuntimeError("frontendOpenOrders 503")

    adapter.info = _FlakyLivenessInfo()
    asyncio.run(engine._maybe_arm_grouped_tpsl({"coin": "BTC", "dir": "Open Long"}))
    assert engine._tpsl_oids["BTC"]["oids"] == ["8002", "8003", "8004", "8005"]
    assert engine._tpsl_oids["BTC"]["pending_recovery"] is True
