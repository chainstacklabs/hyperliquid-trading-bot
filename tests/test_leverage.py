import asyncio
from pathlib import Path

import pytest
import yaml
from eth_account import Account
from hyperliquid.api import API

from core.engine import TradingEngine
from core.enhanced_config import EnhancedBotConfig
from run_bot import GridTradingBot

BOTS = Path(__file__).resolve().parents[1] / "bots"
OPENAI_ASSET_ID = 110_001


def engine_config(tmp_path, base="xyz_openai.yaml", **exchange):
    data = yaml.safe_load((BOTS / base).read_text())
    data["exchange"].update(testnet=True, **exchange)
    data["testnet_private_key"] = Account.create().key.hex()
    path = tmp_path / "bot.yaml"
    path.write_text(yaml.safe_dump(data))
    bot = GridTradingBot(str(path))
    bot.config = EnhancedBotConfig.from_yaml(path)
    return bot._convert_config()


def start(monkeypatch, config, current, reply=None):
    actions = []

    def post(self, path, payload=None):
        if path == "/exchange":
            actions.append(payload["action"])
            return reply or {"status": "ok", "response": {"type": "default"}}
        names = ["xyz:XYZ100", "xyz:OPENAI"] if payload.get("dex") == "xyz" else ["BTC"]
        return {
            "spotMeta": {"tokens": [], "universe": []},
            "perpDexs": [None, {"name": "xyz"}],
            "meta": {"universe": [{"name": name, "szDecimals": 3} for name in names]},
            "clearinghouseState": {"assetPositions": []},
            "activeAssetData": {"leverage": dict(zip(("type", "value"), current))},
        }[payload["type"]]

    monkeypatch.setattr(API, "post", post)
    return asyncio.run(TradingEngine(config)._initialize_exchange()), actions


@pytest.mark.parametrize("mode, is_cross", [(None, False), ("isolated", False), ("cross", True)])
def test_leverage_is_set_before_trading(tmp_path, monkeypatch, mode, is_cross):
    config = engine_config(tmp_path, leverage=2, margin_mode=mode)
    started, actions = start(monkeypatch, config, ("isolated", 5))
    assert started
    assert actions == [
        {"type": "updateLeverage", "asset": OPENAI_ASSET_ID, "isCross": is_cross, "leverage": 2}
    ]


def test_leverage_already_set_is_left_alone(tmp_path, monkeypatch):
    config = engine_config(tmp_path, leverage=2)
    assert start(monkeypatch, config, ("isolated", 2)) == (True, [])


def test_bot_does_not_start_when_leverage_is_rejected(tmp_path, monkeypatch):
    config = engine_config(tmp_path, leverage=2)
    rejected = {"status": "err", "response": "Cannot switch leverage type with open position."}
    started, _ = start(monkeypatch, config, ("cross", 2), rejected)
    assert not started


@pytest.mark.parametrize("base", ["btc_conservative.yaml", "xyz_nvda_conservative.yaml"])
def test_configs_without_leverage_leave_the_account_setting(tmp_path, monkeypatch, base):
    assert start(monkeypatch, engine_config(tmp_path, base), ("cross", 20)) == (True, [])


@pytest.mark.parametrize(
    "exchange",
    [
        {"leverage": 0},
        {"leverage": 2.5},
        {"leverage": True},
        {"leverage": 2, "margin_mode": "both"},
        {"leverage": None, "margin_mode": "isolated"},
    ],
)
def test_invalid_leverage_settings_are_rejected(tmp_path, exchange):
    with pytest.raises(ValueError, match="leverage|margin_mode"):
        engine_config(tmp_path, **exchange)
