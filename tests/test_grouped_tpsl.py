import asyncio

import pytest
from eth_account import Account
from hyperliquid.api import API

from core.engine import TradingEngine
from exchanges.hyperliquid.adapter import HyperliquidAdapter

GRID_OIDS = {1, 2}
CONFIG = {
    "strategy": {"symbol": "BTC"},
    "risk_management": {
        "tpsl_mode": "grouped",
        "stop_loss_enabled": True,
        "stop_loss_pct": 8.0,
        "take_profit_enabled": True,
        "take_profit_pct": 25.0,
    },
}
FILL = {"coin": "BTC", "dir": "Open Long"}


class FakeVenue:
    def __init__(self):
        self.open_oids = set(GRID_OIDS)
        self.next_oid = 100
        self.fault = None

    def post(self, path, payload):
        if path == "/exchange":
            return self.execute(payload["action"])
        if payload["type"] == self.fault:
            raise ConnectionError("unavailable")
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
            statuses = []
            for leg in range(len(action["orders"])):
                if self.fault == "one leg rejected" and leg == 1:
                    statuses.append({"error": "rejected"})
                else:
                    self.open_oids.add(self.next_oid)
                    self.next_oid += 1
                    statuses.append("waitingForTrigger")
        return {"status": "ok", "response": {"data": {"statuses": statuses}}}


@pytest.fixture
def venue(monkeypatch):
    fake = FakeVenue()
    monkeypatch.setattr(API, "post", lambda self, path, payload=None: fake.post(path, payload))
    return fake


async def armed_engine():
    engine = TradingEngine(CONFIG)
    engine.exchange = HyperliquidAdapter(Account.create().key.hex(), testnet=True)
    assert await engine.exchange.connect()
    await engine._maybe_arm_grouped_tpsl(FILL)
    return engine


def assert_grid_and_fresh_pair(venue):
    assert GRID_OIDS <= venue.open_oids
    triggers = venue.open_oids - GRID_OIDS
    assert len(triggers) == 2 and not triggers & {100, 101}


def test_partial_close_and_new_fill_leave_one_trigger_pair(venue):
    async def scenario():
        engine = await armed_engine()
        engine.running = True
        engine.strategy = object()
        for direction in ("Close Long", "Open Long"):
            await engine._handle_user_fill({"fills": [{"coin": "BTC", "dir": direction}]})

    asyncio.run(scenario())
    assert_grid_and_fresh_pair(venue)


@pytest.mark.parametrize("fault", ["clearinghouseState", "openOrders", "one leg rejected"])
def test_failed_rearm_is_retried_and_keeps_grid_orders(venue, fault):
    async def scenario():
        engine = await armed_engine()
        venue.fault = fault
        await engine._maybe_arm_grouped_tpsl(FILL)
        venue.fault = None
        await engine._recover_orphaned_tpsl()

    asyncio.run(scenario())
    assert_grid_and_fresh_pair(venue)
