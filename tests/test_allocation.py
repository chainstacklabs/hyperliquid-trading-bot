import asyncio

import pytest
from eth_account import Account
from hyperliquid.api import API

from core.engine import TradingEngine
from test_run_config import engine_config


def allocated(monkeypatch, tmp_path, balance, pct):
    def post(self, path, payload=None):
        return {
            "spotMeta": {"tokens": [], "universe": []},
            "perpDexs": [None],
            "meta": {"universe": [{"name": "BTC", "szDecimals": 5}]},
            "userAbstraction": "default",
            "l2Book": {
                "levels": [[{"px": "99.9", "sz": "1000"}], [{"px": "100.1", "sz": "1000"}]]
            },
            "clearinghouseState": {
                "marginSummary": {"accountValue": balance, "totalMarginUsed": "0"},
                "assetPositions": [],
            },
        }[payload["type"]]

    async def market_data_ready(self):
        return True

    monkeypatch.setattr(API, "post", post)
    monkeypatch.setattr(TradingEngine, "_initialize_market_data", market_data_ready)
    config = engine_config(tmp_path, account={"max_allocation_pct": pct})
    config["bot_config"]["testnet_private_key"] = Account.create().key.hex()
    engine = TradingEngine(config)
    started = asyncio.run(engine.initialize())
    return started and engine.strategy.grid_config.total_allocation


@pytest.mark.parametrize(
    "balance, pct, expected", [("200", 25.0, 50.0), ("5000", 10.0, 500.0)]
)
def test_grid_is_sized_from_the_account_balance(monkeypatch, tmp_path, balance, pct, expected):
    assert allocated(monkeypatch, tmp_path, balance, pct) == pytest.approx(expected)


def test_bot_does_not_start_when_the_balance_is_unreadable(monkeypatch, tmp_path):
    assert allocated(monkeypatch, tmp_path, "unreadable", 10.0) is False
