import asyncio
from pathlib import Path

import pytest
import yaml
from eth_account import Account
from hyperliquid.api import API

from core.engine import TradingEngine
from core.enhanced_config import EnhancedBotConfig
from exchanges.hyperliquid.adapter import HyperliquidAdapter
from interfaces.exchange import Order, OrderSide, OrderType
from run_bot import GridTradingBot

BASE_CONFIG = Path(__file__).resolve().parents[1] / "bots" / "btc_conservative.yaml"
BUILDER = "0x" + "Ab" * 20
OK = {"status": "ok", "response": {"data": {"statuses": [{"resting": {"oid": 1}}]}}}


def engine_config(tmp_path, **exchange):
    data = yaml.safe_load(BASE_CONFIG.read_text())
    data["exchange"].update(exchange)
    data["testnet_private_key"] = Account.create().key.hex()
    path = tmp_path / "bot.yaml"
    path.write_text(yaml.safe_dump(data))
    bot = GridTradingBot(str(path))
    bot.config = EnhancedBotConfig.from_yaml(path)
    return bot._convert_config()


def fake_api(monkeypatch, approved=0):
    actions, questions = [], []

    def post(self, path, payload=None):
        if path == "/exchange":
            actions.append(payload["action"])
            return OK
        questions.append(payload["type"])
        return {
            "spotMeta": {"tokens": [], "universe": []},
            "perpDexs": [None],
            "meta": {"universe": [{"name": "BTC", "szDecimals": 5}]},
            "clearinghouseState": {"assetPositions": []},
            "maxBuilderFee": approved,
        }[payload["type"]]

    monkeypatch.setattr(API, "post", post)
    return actions, questions


def place_limit_order(adapter):
    order = Order(
        id="1", asset="BTC", side=OrderSide.BUY, size=0.001, order_type=OrderType.LIMIT, price=90_000.0
    )
    asyncio.run(adapter.place_order(order))


def test_orders_carry_the_builder_code(monkeypatch):
    actions, _ = fake_api(monkeypatch)
    adapter = HyperliquidAdapter(
        Account.create().key.hex(), testnet=True, builder_address=BUILDER, builder_fee=10
    )
    assert asyncio.run(adapter.connect())
    place_limit_order(adapter)
    asyncio.run(adapter.register_position_tpsl("BTC", 0.001, 99_000.0, 85_000.0))
    assert [action["builder"] for action in actions] == [{"b": BUILDER.lower(), "f": 10}] * 2


def test_orders_have_no_builder_field_by_default(monkeypatch):
    actions, _ = fake_api(monkeypatch)
    adapter = HyperliquidAdapter(Account.create().key.hex(), testnet=True)
    assert asyncio.run(adapter.connect())
    place_limit_order(adapter)
    assert "builder" not in actions[0]


def test_bot_starts_when_the_fee_is_approved(tmp_path, monkeypatch):
    fake_api(monkeypatch, approved=10)
    config = engine_config(tmp_path, builder_address=BUILDER, builder_fee=10)
    assert asyncio.run(TradingEngine(config)._initialize_exchange())


def test_bot_does_not_start_when_the_fee_is_not_approved(tmp_path, monkeypatch):
    actions, _ = fake_api(monkeypatch, approved=5)
    config = engine_config(tmp_path, builder_address=BUILDER, builder_fee=10)
    assert not asyncio.run(TradingEngine(config)._initialize_exchange())
    assert actions == []


def test_configs_without_a_builder_code_skip_the_check(tmp_path, monkeypatch):
    _, questions = fake_api(monkeypatch)
    assert asyncio.run(TradingEngine(engine_config(tmp_path))._initialize_exchange())
    assert "maxBuilderFee" not in questions


@pytest.mark.parametrize(
    "exchange",
    [
        {"builder_address": BUILDER},
        {"builder_fee": 10},
        {"builder_address": "0x123", "builder_fee": 10},
        {"builder_address": BUILDER, "builder_fee": 0},
        {"builder_address": BUILDER, "builder_fee": 1001},
        {"builder_address": BUILDER, "builder_fee": 1.5},
        {"builder_address": BUILDER, "builder_fee": True},
    ],
)
def test_invalid_builder_settings_are_rejected(tmp_path, exchange):
    with pytest.raises(ValueError, match="builder"):
        engine_config(tmp_path, **exchange)


def test_unapproved_fee_stops_the_bot_before_leverage_changes(tmp_path, monkeypatch):
    actions, _ = fake_api(monkeypatch, approved=0)
    config = engine_config(tmp_path, builder_address=BUILDER, builder_fee=10, leverage=2)
    assert not asyncio.run(TradingEngine(config)._initialize_exchange())
    assert actions == []
