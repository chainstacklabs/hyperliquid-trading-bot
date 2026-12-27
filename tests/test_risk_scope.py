import asyncio
from types import SimpleNamespace

from core.engine import TradingEngine
from core.risk_manager import RiskManager
from interfaces.strategy import MarketData, Position


def test_stop_loss_closes_only_the_bots_own_market():
    config = {
        "strategy": {"symbol": "BTC"},
        "risk_management": {"stop_loss_enabled": True, "stop_loss_pct": 5.0},
    }
    closed = []

    async def close_position(asset):
        closed.append(asset)
        return True

    async def get_account_metrics():
        return {}

    engine = TradingEngine(config)
    engine.risk_manager = RiskManager(config)
    engine.exchange = SimpleNamespace(
        close_position=close_position, get_account_metrics=get_account_metrics
    )
    engine.current_positions = [
        Position(
            asset=asset,
            size=1,
            entry_price=100,
            current_value=90,
            unrealized_pnl=-10,
            timestamp=0,
            return_on_equity=-0.5,
        )
        for asset in ("ETH", "BTC")
    ]
    market = MarketData(asset="BTC", price=90, volume_24h=0, timestamp=0)
    asyncio.run(engine._handle_risk_events(market))
    assert closed == ["BTC"]
