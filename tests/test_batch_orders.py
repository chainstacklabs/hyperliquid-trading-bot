import asyncio

import pytest
from eth_account import Account
from hyperliquid.api import API

from core.engine import TradingEngine
from exchanges.hyperliquid.adapter import HyperliquidAdapter
from interfaces.exchange import Order, OrderSide, OrderType
from interfaces.strategy import MarketData
from strategies import create_strategy

STRATEGY = {"symbol": "BTC", "levels": 4, "range_pct": 5.0, "total_allocation": 100.0}


class FakeVenue:
    def __init__(self):
        self.orders = {}
        self.actions = []
        self.next_oid = 1
        self.reply = None

    def post(self, path, payload):
        if path == "/exchange":
            self.actions.append(payload["action"])
            if isinstance(self.reply, Exception):
                raise self.reply
            statuses = self.reply or self.execute(payload["action"])
            return {"status": "ok", "response": {"data": {"statuses": statuses}}}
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
                {"coin": "BTC", "oid": oid, "side": "B", "sz": "0.001", "limitPx": "1"}
                for oid in self.orders
            ],
        }[payload["type"]]

    def execute(self, action):
        if action["type"] == "cancel":
            for cancel in action["cancels"]:
                del self.orders[cancel["o"]]
            return ["success"] * len(action["cancels"])
        statuses = []
        for _ in action["orders"]:
            self.orders[self.next_oid] = True
            statuses.append({"resting": {"oid": self.next_oid}})
            self.next_oid += 1
        return statuses


@pytest.fixture
def venue(monkeypatch):
    venue = FakeVenue()
    monkeypatch.setattr(API, "post", lambda self, path, payload=None: venue.post(path, payload))
    return venue


@pytest.fixture
def adapter(venue):
    adapter = HyperliquidAdapter(Account.create().key.hex(), testnet=True)
    assert asyncio.run(adapter.connect())
    return adapter


def limit_orders(count, size=0.001):
    return [
        Order(str(i), "BTC", OrderSide.BUY, size, OrderType.LIMIT, price=90_000.0 + i)
        for i in range(count)
    ]


def test_orders_go_out_in_one_request(venue, adapter):
    assert asyncio.run(adapter.place_orders(limit_orders(3))) == ["1", "2", "3"]
    assert [len(action["orders"]) for action in venue.actions] == [3]


def test_one_rejected_order_does_not_affect_the_others(venue, adapter):
    venue.reply = [{"resting": {"oid": 7}}, {"error": "too small"}, {"filled": {"oid": 9}}]
    first, second, third = asyncio.run(adapter.place_orders(limit_orders(3)))
    assert (first, third) == ("7", "9")
    assert "too small" in str(second)


def test_an_order_too_small_to_round_is_left_out_of_the_batch(venue, adapter):
    orders = limit_orders(2) + limit_orders(1, size=0.000001)
    first, second, third = asyncio.run(adapter.place_orders(orders))
    assert (first, second) == ("1", "2")
    assert isinstance(third, Exception)


def test_a_single_error_for_the_batch_applies_to_every_order(venue, adapter):
    venue.reply = [{"error": "bad price"}]
    results = asyncio.run(adapter.place_orders(limit_orders(3)))
    assert ["bad price" in str(result) for result in results] == [True] * 3


def test_cancel_all_uses_one_request_and_counts_successes(venue, adapter):
    asyncio.run(adapter.place_orders(limit_orders(3)))
    venue.actions.clear()
    venue.reply = ["success", {"error": "already filled"}, "success"]
    assert asyncio.run(adapter.cancel_all_orders()) == 2
    assert [len(action["cancels"]) for action in venue.actions] == [3]


def test_cancel_all_sends_nothing_without_open_orders(venue, adapter):
    assert asyncio.run(adapter.cancel_all_orders()) == 0
    assert venue.actions == []


def running_engine(adapter):
    engine = TradingEngine({"strategy": STRATEGY})
    engine.exchange = adapter
    engine.strategy = create_strategy("basic_grid", STRATEGY)
    engine.strategy.start()
    engine.running = True
    return engine


def tick(engine):
    market = MarketData(asset="BTC", price=100_000, volume_24h=0, timestamp=0)
    asyncio.run(engine._handle_price_update(market))


def test_the_grid_is_placed_in_one_request_and_every_order_is_tracked(venue, adapter):
    engine = running_engine(adapter)
    tick(engine)
    assert [len(action["orders"]) for action in venue.actions] == [4]
    assert set(engine._signals_by_oid) == {"1", "2", "3", "4"}
    assert len(engine.pending_orders) == 4


def test_a_lost_reply_leads_to_a_clean_grid_on_the_next_price(venue, adapter):
    engine = running_engine(adapter)
    venue.orders = {101: True, 102: True}
    venue.reply = ConnectionError("reply lost")
    tick(engine)
    venue.reply = None
    tick(engine)
    assert set(venue.orders) == {1, 2, 3, 4}


def test_rejected_orders_are_not_retried(venue, adapter):
    engine = running_engine(adapter)
    venue.reply = [{"error": "Insufficient margin"}] * 4
    tick(engine)
    tick(engine)
    assert len(venue.actions) == 1


def test_cancel_all_falls_back_to_single_cancels(venue, adapter, monkeypatch):
    asyncio.run(adapter.place_orders(limit_orders(3)))

    def refuse(requests):
        raise ConnectionError("batch refused")

    monkeypatch.setattr(adapter.exchange, "bulk_cancel", refuse)
    monkeypatch.setattr(
        adapter.exchange, "cancel", lambda name, oid: {
            "status": "ok",
            "response": {"data": {"statuses": venue.execute({"type": "cancel", "cancels": [{"o": oid}]})}},
        }
    )
    assert asyncio.run(adapter.cancel_all_orders()) == 3
    assert venue.orders == {}
