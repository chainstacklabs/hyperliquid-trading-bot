import asyncio
from types import SimpleNamespace

from core.engine import TradingEngine


def stopped_engine(started):
    calls = []

    async def get_positions():
        return []

    async def cancel_all_orders():
        calls.append("cancel_all_orders")
        return 0

    async def disconnect():
        calls.append("disconnect")

    async def subscribe(*args):
        return None

    engine = TradingEngine({"strategy": {"symbol": "xyz:OPENAI"}})
    engine.exchange = SimpleNamespace(
        get_positions=get_positions,
        cancel_all_orders=cancel_all_orders,
        disconnect=disconnect,
        account_address="0x0",
    )
    engine.market_data = SimpleNamespace(
        subscribe_price_updates=subscribe,
        subscribe_channel=subscribe,
        disconnect=disconnect,
    )
    engine.strategy = SimpleNamespace(stop=lambda: None)

    async def run():
        if started:
            engine._trading_loop = subscribe
            await engine.start()
        await engine.stop()

    asyncio.run(run())
    return calls


def test_failed_start_leaves_existing_orders_alone():
    assert stopped_engine(started=False) == ["disconnect", "disconnect"]


def test_stop_after_trading_started_cancels_orders():
    assert stopped_engine(started=True) == ["cancel_all_orders", "disconnect", "disconnect"]
