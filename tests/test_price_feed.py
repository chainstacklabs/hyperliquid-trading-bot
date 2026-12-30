import asyncio
import base64
import json
import logging
import zlib

import pytest
import websockets

from core.endpoint_router import HyperliquidEndpointRouter
from core.engine import TradingEngine
from exchanges.hyperliquid import market_data as feed
from exchanges.hyperliquid.market_data import HyperliquidMarketData
from interfaces.strategy import MarketData


def message(contexts):
    packer = zlib.compressobj(wbits=-15)
    packed = packer.compress(json.dumps(contexts).encode()) + packer.flush()
    return {"channel": "fastAssetCtxs", "data": base64.b64encode(packed).decode()}


def published(asset, *updates):
    prices = []

    async def scenario():
        market_data = HyperliquidMarketData(testnet=True)
        await market_data.subscribe_price_updates(asset, lambda data: prices.append(data.price))
        for update in updates:
            await market_data._process_message(message(update))

    asyncio.run(scenario())
    return prices


def test_prices_of_markets_on_any_dex_reach_the_callback():
    update = {
        "BTC": {"markPx": "48000", "midPx": "48001"},
        "xyz:NVDA": {"markPx": "140.4", "midPx": "140.5"},
    }
    assert published("xyz:NVDA", update) == [140.5]
    assert published("BTC", update) == [48001.0]


def test_an_unchanged_price_is_published_again():
    first = {"BTC": {"markPx": "48000", "midPx": "48001"}}
    assert published("BTC", first, {"ETH": {"midPx": "2000"}}, {"BTC": {"markPx": "47999"}}) == [
        48001.0,
        48001.0,
        48001.0,
    ]


def test_mark_price_is_used_while_the_book_has_no_mid_price():
    updates = [
        {"BTC": {"markPx": "48000", "midPx": None}},
        {"BTC": {"midPx": "48001"}},
        {"BTC": {"midPx": None}},
    ]
    assert published("BTC", *updates) == [48000.0, 48001.0, 48000.0]


def test_nothing_is_published_before_the_first_price():
    assert published("BTC", {"ETH": {"midPx": "2000"}}) == []


def test_an_asset_subscribed_after_the_snapshot_gets_its_price():
    prices = []

    async def scenario():
        market_data = HyperliquidMarketData(testnet=True)
        await market_data._process_message(message({"BTC": {"midPx": "48001"}}))
        await market_data.subscribe_price_updates("BTC", lambda data: prices.append(data.price))
        await market_data._process_message(message({}))

    asyncio.run(scenario())
    assert prices == [48001.0]


def test_prices_continue_after_the_server_closes_the_connection(monkeypatch):
    requests, prices = [], []

    async def scenario():
        async def serve(socket):
            requests.append(json.loads(await socket.recv()))
            await socket.send(json.dumps(message({"BTC": {"midPx": str(len(requests))}})))
            if len(requests) > 1:
                await socket.wait_closed()

        async with websockets.serve(serve, "127.0.0.1", 0) as server:
            port = server.sockets[0].getsockname()[1]
            market_data = HyperliquidMarketData(testnet=True)
            market_data.reconnect_delay = 0
            monkeypatch.setattr(market_data, "_resolve_ws_url", lambda: f"ws://127.0.0.1:{port}")
            assert await market_data.connect()
            await market_data.subscribe_price_updates("BTC", lambda data: prices.append(data.price))
            for _ in range(200):
                if len(prices) > 1:
                    break
                await asyncio.sleep(0.01)
            await market_data.disconnect()

    asyncio.run(asyncio.wait_for(scenario(), 10))
    assert prices == [1.0, 2.0]
    assert [r["subscription"] for r in requests] == [{"type": "fastAssetCtxs"}] * 2


@pytest.mark.parametrize("testnet", [True, False])
def test_prices_come_from_the_public_websocket_when_a_chainstack_one_is_set(monkeypatch, testnet):
    prefix = "HYPERLIQUID_TESTNET_" if testnet else "HYPERLIQUID_"
    monkeypatch.setenv(f"{prefix}CHAINSTACK_WS_URL", "wss://chainstack.example/ws")
    monkeypatch.setenv(f"{prefix}PUBLIC_WS_URL", "wss://public.example/ws")
    monkeypatch.setattr(feed, "get_endpoint_router", HyperliquidEndpointRouter)
    assert HyperliquidMarketData(testnet)._resolve_ws_url() == "wss://public.example/ws"


def price(value):
    return MarketData(asset="BTC", price=value, volume_24h=0, timestamp=0)


def running_engine():
    engine = TradingEngine({"strategy": {"symbol": "BTC"}})
    engine.running = True
    return engine


def test_only_the_newest_price_is_handled_after_a_slow_update():
    handled = []

    async def scenario():
        engine = running_engine()
        engine.PRICE_INTERVAL_S = 0.01

        async def handle(data):
            handled.append(data.price)
            if data.price == 1:
                for value in (2, 3, 4):
                    engine._on_price(price(value))
            else:
                engine.running = False

        engine._handle_price_update = handle
        engine._on_price(price(1))
        await asyncio.wait_for(engine._process_prices(), 5)

    asyncio.run(scenario())
    assert handled == [1, 4]


def test_missing_prices_are_reported(caplog):
    async def scenario():
        engine = running_engine()
        engine.PRICE_TIMEOUT_S = 0.01
        task = asyncio.create_task(engine._process_prices())
        await asyncio.sleep(0.05)
        task.cancel()

    with caplog.at_level(logging.ERROR):
        asyncio.run(scenario())
    assert "No BTC price" in caplog.text
