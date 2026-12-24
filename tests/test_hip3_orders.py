import asyncio

import pytest
from hyperliquid.api import API

from exchanges.hyperliquid.adapter import HyperliquidAdapter
from interfaces.exchange import Order, OrderSide, OrderType

KEY = "0x" + "01" * 32
NVDA_ASSET_ID = 110_001
OID = 77


class FakeHyperliquid:
    def __init__(self):
        self.actions = []

    def post(self, path, payload):
        if path == "/exchange":
            self.actions.append(payload["action"])
            return self.exchange_response(payload["action"])
        dex = payload.get("dex") or ""
        return {
            "spotMeta": {"tokens": [], "universe": []},
            "perpDexs": [None, {"name": "xyz"}],
            "meta": self.meta(dex),
            "allMids": {"xyz:NVDA": "5.1234"} if dex == "xyz" else {"BTC": "100000"},
            "clearinghouseState": {"assetPositions": []},
            "openOrders": [{"coin": "xyz:NVDA", "oid": OID, "side": "B", "sz": "10", "limitPx": "5"}]
            if dex == "xyz"
            else [],
        }[payload["type"]]

    @staticmethod
    def meta(dex):
        names = ["xyz:XYZ100", "xyz:NVDA"] if dex == "xyz" else ["BTC"]
        return {"universe": [{"name": name, "szDecimals": 3} for name in names]}

    @staticmethod
    def exchange_response(action):
        status = "success" if action["type"] == "cancel" else {"resting": {"oid": OID}}
        return {"status": "ok", "response": {"data": {"statuses": [status]}}}


@pytest.fixture
def venue(monkeypatch):
    fake = FakeHyperliquid()
    monkeypatch.setattr(API, "post", lambda self, path, payload=None: fake.post(path, payload))
    return fake


def connected_adapter(dex):
    adapter = HyperliquidAdapter(KEY, testnet=True, dex=dex)
    assert asyncio.run(adapter.connect())
    return adapter


def buy(asset, order_type, price=None):
    return Order(id="1", asset=asset, side=OrderSide.BUY, size=10, order_type=order_type, price=price)


def test_limit_order_uses_the_hip3_asset_id(venue):
    adapter = connected_adapter("xyz")
    asyncio.run(adapter.place_order(buy("xyz:NVDA", OrderType.LIMIT, 5.0)))
    assert venue.actions[0]["orders"][0]["a"] == NVDA_ASSET_ID


def test_market_order_price_keeps_perp_precision(venue):
    adapter = connected_adapter("xyz")
    asyncio.run(adapter.place_order(buy("xyz:NVDA", OrderType.MARKET)))
    assert venue.actions[0]["orders"][0]["p"] == "5.38"


def test_cancel_all_cancels_hip3_orders(venue):
    adapter = connected_adapter("xyz")
    assert asyncio.run(adapter.cancel_all_orders()) == 1
    assert venue.actions[0]["cancels"] == [{"a": NVDA_ASSET_ID, "o": OID}]


def test_main_dex_order_is_unchanged(venue):
    adapter = connected_adapter(None)
    asyncio.run(adapter.place_order(buy("BTC", OrderType.LIMIT, 100000)))
    assert venue.actions[0]["orders"][0]["a"] == 0
