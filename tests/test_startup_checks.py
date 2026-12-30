import asyncio
import logging

import pytest
from eth_account import Account
from hyperliquid.api import API

from core.engine import TradingEngine
from exchanges.hyperliquid.adapter import HyperliquidAdapter
from test_run_config import engine_config

NVDA = "xyz:NVDA"
POSITION = {"coin": NVDA, "szi": "1", "entryPx": "100"}


def level(px, usd):
    return {"px": str(px), "sz": str(usd / px)}


def book(usd):
    return {"levels": [[level(99.5, usd), level(90, 1e6)], [level(100.5, usd), level(110, 1e6)]]}


def fake_api(monkeypatch, balance="1000", books=None, mode="default", positions=(), spot="0"):
    books = books or {None: book(1e6)}

    def post(self, path, payload=None):
        kind = payload["type"]
        if kind == "l2Book":
            return books[payload.get("nSigFigs")]
        return {
            "spotMeta": {"tokens": [], "universe": []},
            "perpDexs": [None, {"name": "xyz"}],
            "meta": {"universe": [{"name": NVDA, "szDecimals": 3}], "collateralToken": 0},
            "userAbstraction": mode,
            "allMids": {NVDA: "100"},
            "spotClearinghouseState": {"balances": [{"token": 0, "coin": "USDC", "total": spot, "hold": "0"}]},
            "clearinghouseState": {
                "marginSummary": {"accountValue": balance, "totalMarginUsed": "0"},
                "assetPositions": [{"position": p} for p in positions],
            },
        }[kind]

    monkeypatch.setattr(API, "post", post)


def started(monkeypatch, tmp_path, testnet=False, **api):
    fake_api(monkeypatch, **api)

    async def market_data_ready(self):
        return True

    monkeypatch.setattr(TradingEngine, "_initialize_market_data", market_data_ready)
    config = engine_config(tmp_path, grid={"symbol": NVDA}, exchange={"testnet": testnet})
    config["bot_config"]["testnet_private_key"] = Account.create().key.hex()
    config["bot_config"]["mainnet_private_key"] = Account.create().key.hex()
    return asyncio.run(TradingEngine(config).initialize())


def test_bot_does_not_start_on_mainnet_when_the_book_is_thin(monkeypatch, tmp_path, caplog):
    assert started(monkeypatch, tmp_path, books={None: book(500)}) is False
    assert "too thin" in caplog.text


def test_bot_starts_on_mainnet_when_the_book_is_deep_enough(monkeypatch, tmp_path):
    assert started(monkeypatch, tmp_path, books={None: book(1500)}) is True


def test_thin_book_is_only_a_warning_on_testnet(monkeypatch, tmp_path, caplog):
    assert started(monkeypatch, tmp_path, testnet=True, books={None: book(500)}) is True
    assert "too thin" in caplog.text


def test_bot_with_an_open_position_starts_on_a_thin_book(monkeypatch, tmp_path, caplog):
    assert started(monkeypatch, tmp_path, books={None: book(500)}, positions=[POSITION]) is True
    assert "too thin" in caplog.text


def test_empty_dex_balance_is_explained(monkeypatch, tmp_path, caplog):
    with caplog.at_level(logging.ERROR):
        started(monkeypatch, tmp_path, balance="0")
    assert "'xyz' balance is empty" in caplog.text


def test_unified_account_is_not_told_to_fund_the_dex(monkeypatch, tmp_path, caplog):
    assert started(monkeypatch, tmp_path, balance="0", mode="unifiedAccount", spot="1000") is True
    assert "balance is empty" not in caplog.text


def depth(monkeypatch, books, enough):
    fake_api(monkeypatch, books=books)

    async def scenario():
        adapter = HyperliquidAdapter(Account.create().key.hex(), testnet=True, dex="xyz")
        assert await adapter.connect()
        return await adapter.get_book_depth(NVDA, enough)

    return asyncio.run(scenario())


def full_side(best, step, usd):
    return [level(best + i * step, usd) for i in range(20)]


def test_depth_is_the_thinner_side_within_one_percent(monkeypatch):
    levels = [[level(99.9, 300), level(98, 1e6)], [level(100.1, 200), level(102, 1e6)]]
    assert depth(monkeypatch, {None: {"levels": levels}}, 1000) == pytest.approx(200)


def test_wider_levels_are_read_when_the_first_ones_end_too_early(monkeypatch):
    books = {
        None: {"levels": [full_side(99.99, -0.01, 10), full_side(100.01, 0.01, 10)]},
        4: {"levels": [full_side(99.9, -0.1, 100), full_side(100.1, 0.1, 100)]},
    }
    assert depth(monkeypatch, books, 900) == pytest.approx(1000, rel=0.11)


def test_an_empty_side_has_no_depth(monkeypatch):
    assert depth(monkeypatch, {None: {"levels": [[level(99.9, 300)], []]}}, 1000) == 0
