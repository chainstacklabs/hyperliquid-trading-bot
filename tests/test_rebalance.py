import asyncio

import pytest
from eth_account import Account
from hyperliquid.api import API

from core.engine import TradingEngine
from exchanges.hyperliquid.adapter import HyperliquidAdapter
from interfaces.strategy import MarketData
from strategies import create_strategy

STRATEGY = {
    "symbol": "BTC",
    "levels": 4,
    "range_pct": 5.0,
    "total_allocation": 100.0,
    "rebalance_threshold_pct": 12.0,
}


class FakeVenue:
    def __init__(self):
        self.orders = {}
        self.next_oid = 1
        self.fault = None

    def post(self, path, payload):
        if path == "/exchange":
            return {
                "status": "ok",
                "response": {"data": {"statuses": self.execute(payload["action"])}},
            }
        if payload["type"] == "openOrders" and self.fault == "orders unreadable":
            raise ConnectionError("unavailable")
        return {
            "spotMeta": {"tokens": [], "universe": []},
            "perpDexs": [None],
            "meta": {"universe": [{"name": "BTC", "szDecimals": 5}]},
            "userAbstraction": "default",
            "clearinghouseState": {
                "marginSummary": {"accountValue": "1000", "totalMarginUsed": "0"},
                "assetPositions": [],
            },
            "openOrders": [
                {"coin": "BTC", "oid": oid, "side": "B", "sz": "0.001", "limitPx": price}
                for oid, price in self.orders.items()
            ],
        }[payload["type"]]

    def execute(self, action):
        if action["type"] == "cancel":
            return [self.cancel(cancel["o"]) for cancel in action["cancels"]]
        return [self.place(order["p"]) for order in action["orders"]]

    def cancel(self, oid):
        if self.fault == "one cancel rejected" and oid == 2:
            return {"error": "rejected"}
        del self.orders[oid]
        return "success"

    def place(self, price):
        oid = self.next_oid
        self.next_oid += 1
        self.orders[oid] = price
        return {"resting": {"oid": oid}}


@pytest.mark.parametrize("fault", ["one cancel rejected", "orders unreadable"])
def test_new_grid_waits_until_the_old_one_is_cancelled(monkeypatch, fault):
    venue = FakeVenue()
    monkeypatch.setattr(API, "post", lambda self, path, payload=None: venue.post(path, payload))

    async def scenario():
        engine = TradingEngine({"strategy": STRATEGY})
        engine.exchange = HyperliquidAdapter(Account.create().key.hex(), testnet=True)
        assert await engine.exchange.connect()
        engine.strategy = create_strategy("basic_grid", STRATEGY)
        engine.strategy.start()
        engine.running = True

        async def tick(price):
            await engine._handle_price_update(
                MarketData(asset="BTC", price=price, volume_24h=0, timestamp=0)
            )

        await tick(100_000)
        old_grid = set(venue.orders)
        assert len(old_grid) == 4
        venue.fault = fault
        await tick(120_000)
        assert set(venue.orders) <= old_grid
        venue.fault = None
        await tick(120_000)
        assert len(venue.orders) == len(old_grid) and not set(venue.orders) & old_grid

    asyncio.run(scenario())
