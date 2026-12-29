import asyncio
import time

from core.engine import TradingEngine
from core.risk_manager import RiskManager
from interfaces.strategy import MarketData, Position

CONFIG = {
    "strategy": {"symbol": "BTC"},
    "risk_management": {"max_drawdown_pct": 15.0, "max_position_size_pct": 100.0},
}
MARKET = MarketData(asset="BTC", price=100, volume_24h=0, timestamp=0)


class FakeExchange:
    def __init__(self, value, unrealized=0.0):
        self.value, self.unrealized = value, unrealized
        self.positions = [Position("BTC", 1, 100, 100, unrealized, 0)]
        self.orders = ["resting"]
        self.closes_work = True
        self.close_calls = 0
        self.cancel_calls = 0

    async def get_account_metrics(self):
        return {
            "total_value": self.value,
            "total_pnl": self.unrealized,
            "unrealized_pnl": self.unrealized,
        }

    async def get_positions(self, raise_on_error=False):
        return list(self.positions)

    async def get_open_orders(self, raise_on_error=False):
        return list(self.orders)

    async def close_position(self, asset, size=None):
        self.close_calls += 1
        if self.closes_work:
            self.positions = []
        return self.closes_work

    async def cancel_all_orders(self):
        self.cancel_calls += 1
        self.orders = []
        return 1


class FakeStrategy:
    is_active = True

    def on_trade_executed(self, *args):
        pass


def engine_with(exchange):
    engine = TradingEngine(CONFIG)
    engine.exchange = exchange
    engine.risk_manager = RiskManager(CONFIG)
    engine.strategy = FakeStrategy()
    engine.running = True
    return engine


def fill(tid, pnl, coin="BTC", fee="0", at=None):
    return {
        "coin": coin,
        "tid": tid,
        "oid": tid,
        "px": "100",
        "sz": "1",
        "closedPnl": str(pnl),
        "fee": fee,
        "time": at if at is not None else int(time.time() * 1000) + 1000,
    }


def trades_after(exchange, *payloads, ticks=1):
    engine = engine_with(exchange)

    async def run():
        for payload in payloads:
            await engine._handle_user_fill(payload)
        for _ in range(ticks):
            await engine._handle_risk_events(MARKET)

    asyncio.run(run())
    return engine.strategy.is_active


def test_closed_losses_trigger_the_drawdown_limit():
    assert not trades_after(
        FakeExchange(value=84), {"fills": [fill(1, -8)]}, {"fills": [fill(2, -7, fee="1")]}
    )


def test_closed_and_open_losses_add_up():
    assert not trades_after(FakeExchange(value=84, unrealized=-8), {"fills": [fill(1, -8)]})


def test_closed_profit_offsets_an_open_loss():
    assert trades_after(FakeExchange(value=100, unrealized=-16), {"fills": [fill(1, 16)]})


def test_losses_missed_while_disconnected_are_counted_once():
    missed = fill(2, -8)
    snapshot = {"isSnapshot": True, "fills": [fill(1, -50, at=1), missed]}
    assert trades_after(FakeExchange(value=92), snapshot, {"fills": [missed]}, snapshot)


def test_other_markets_do_not_count():
    fills = [fill(1, -90, coin="xyz:NVDA"), fill(2, -90, coin="@107"), fill(3, -90, coin="PURR/USDC")]
    assert trades_after(FakeExchange(value=100), {"fills": fills})


def test_unreadable_account_value_does_not_trigger_the_limit():
    assert trades_after(FakeExchange(value=0), {"fills": [fill(1, -8)]})


def test_emergency_exit_runs_once_when_it_succeeds():
    exchange = FakeExchange(value=80)
    trades_after(exchange, {"fills": [fill(1, -20)]}, ticks=3)
    assert (exchange.close_calls, exchange.cancel_calls) == (1, 1)


def test_emergency_exit_is_retried_until_the_position_is_closed():
    exchange = FakeExchange(value=80)
    exchange.closes_work = False
    trades_after(exchange, {"fills": [fill(1, -20)]}, ticks=3)
    assert exchange.close_calls == 3
