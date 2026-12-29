import asyncio

import pytest
from eth_account import Account
from hyperliquid.api import API

from exchanges.hyperliquid.adapter import HyperliquidAdapter

ISOLATED_POSITION = {
    "position": {
        "coin": "BTC",
        "szi": "0.00093",
        "entryPx": "48142.0",
        "unrealizedPnl": "-1.45",
        "marginUsed": "14.9",
        "leverage": {"type": "isolated", "value": 3},
    }
}


def connected_adapter(monkeypatch, mode, clearinghouse, spot_balances=()):
    def post(self, path, payload=None):
        return {
            "spotMeta": {"tokens": [], "universe": []},
            "perpDexs": [None],
            "meta": {"universe": [{"name": "BTC", "szDecimals": 5}], "collateralToken": 0},
            "allMids": {"BTC": "48000"},
            "userAbstraction": mode,
            "clearinghouseState": clearinghouse,
            "spotClearinghouseState": {"balances": list(spot_balances)},
        }[payload["type"]]

    monkeypatch.setattr(API, "post", post)
    adapter = HyperliquidAdapter(Account.create().key.hex(), testnet=True)
    assert asyncio.run(adapter.connect())
    return adapter


@pytest.mark.parametrize("mode", ["default", "disabled"])
def test_standard_account_value_includes_isolated_margin(monkeypatch, mode):
    adapter = connected_adapter(
        monkeypatch,
        mode,
        {
            "marginSummary": {"accountValue": "29.0", "totalMarginUsed": "14.9"},
            "crossMarginSummary": {"accountValue": "14.1", "totalMarginUsed": "0.0"},
            "assetPositions": [ISOLATED_POSITION],
        },
    )
    metrics = asyncio.run(adapter.get_account_metrics())
    balance = asyncio.run(adapter.get_balance("USD"))
    assert metrics["total_value"] == 29.0
    assert metrics["largest_position_pct"] == pytest.approx(0.00093 * 48000 / 29.0 * 100)
    assert (balance.total, balance.locked) == (29.0, 14.9)
    assert balance.available == pytest.approx(14.1)


@pytest.mark.parametrize("mode", ["unifiedAccount", "portfolioMargin"])
def test_unified_account_value_comes_from_the_spot_balance(monkeypatch, mode):
    adapter = connected_adapter(
        monkeypatch,
        mode,
        {
            "marginSummary": {"accountValue": "14.9", "totalMarginUsed": "14.9"},
            "crossMarginSummary": {"accountValue": "0.0", "totalMarginUsed": "0.0"},
            "assetPositions": [ISOLATED_POSITION],
        },
        [
            {"coin": "HYPE", "token": 150, "total": "7.0", "hold": "0.0"},
            {"coin": "USDC", "token": 0, "total": "200.0", "hold": "14.9"},
        ],
    )
    metrics = asyncio.run(adapter.get_account_metrics())
    balance = asyncio.run(adapter.get_balance("USD"))
    assert metrics["total_value"] == 200.0
    assert (balance.total, balance.locked) == (200.0, 14.9)
    assert balance.available == pytest.approx(185.1)
