import asyncio

import pytest
from hyperliquid.api import API

from core.engine import TradingEngine
from exchanges.hyperliquid.adapter import HyperliquidAdapter

KEY = "0x" + "01" * 32
GRID_OIDS = {1, 2}
RISK = {"tpsl_mode": "grouped", "stop_loss_enabled": True, "stop_loss_pct": 8.0}


class FakeVenue:
    def __init__(self):
        self.open_oids = set(GRID_OIDS)
        self.next_oid = 100

    def post(self, path, payload):
        if path == "/exchange":
            return self.execute(payload["action"])
        return {
            "spotMeta": {"tokens": [], "universe": []},
            "perpDexs": [None],
            "meta": {"universe": [{"name": "BTC", "szDecimals": 5}]},
            "allMids": {"BTC": "100000"},
            "clearinghouseState": {
                "assetPositions": [
                    {"position": {"coin": "BTC", "szi": "0.001", "entryPx": "100000"}}
                ]
            },
            "openOrders": [
                {"coin": "BTC", "oid": oid, "side": "B", "sz": "0.001", "limitPx": "99000"}
                for oid in sorted(self.open_oids)
            ],
        }[payload["type"]]

    def execute(self, action):
        if action["type"] == "cancel":
            self.open_oids -= {cancel["o"] for cancel in action["cancels"]}
            statuses = ["success"]
        else:
            self.open_oids.add(self.next_oid)
            self.next_oid += 1
            statuses = ["waitingForTrigger"]
        return {"status": "ok", "response": {"data": {"statuses": statuses}}}


@pytest.fixture
def venue(monkeypatch):
    fake = FakeVenue()
    monkeypatch.setattr(API, "post", lambda self, path, payload=None: fake.post(path, payload))
    return fake


def test_rearming_replaces_the_trigger_and_keeps_grid_orders(venue):
    async def two_opening_fills():
        engine = TradingEngine({"risk_management": RISK})
        engine.exchange = HyperliquidAdapter(KEY, testnet=True)
        assert await engine.exchange.connect()
        for _ in range(2):
            await engine._maybe_arm_grouped_tpsl({"coin": "BTC", "dir": "Open Long"})

    asyncio.run(two_opening_fills())
    assert venue.open_oids == GRID_OIDS | {101}
