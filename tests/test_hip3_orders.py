import asyncio

from eth_account import Account
from hyperliquid.api import API

from exchanges.hyperliquid.adapter import HyperliquidAdapter
from interfaces.exchange import Order, OrderSide, OrderType

NVDA_ASSET_ID = 110_001


def test_order_uses_the_hip3_asset_id(monkeypatch):
    actions = []

    def post(self, path, payload=None):
        if path == "/exchange":
            actions.append(payload["action"])
            return {"status": "ok", "response": {"data": {"statuses": [{"resting": {"oid": 1}}]}}}
        names = ["xyz:XYZ100", "xyz:NVDA"] if payload.get("dex") == "xyz" else ["BTC"]
        return {
            "spotMeta": {"tokens": [], "universe": []},
            "perpDexs": [None, {"name": "xyz"}],
            "meta": {"universe": [{"name": name, "szDecimals": 3} for name in names]},
            "clearinghouseState": {"assetPositions": []},
        }[payload["type"]]

    monkeypatch.setattr(API, "post", post)
    adapter = HyperliquidAdapter(Account.create().key.hex(), testnet=True, dex="xyz")
    assert asyncio.run(adapter.connect())
    order = Order(
        id="1", asset="xyz:NVDA", side=OrderSide.BUY, size=1, order_type=OrderType.LIMIT, price=200.0
    )
    asyncio.run(adapter.place_order(order))
    assert actions[0]["orders"][0]["a"] == NVDA_ASSET_ID
